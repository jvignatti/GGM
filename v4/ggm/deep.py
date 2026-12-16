"""The deep run: re-read every document, the annual reports, every grant's landing-page links, each new grant's
own form addresses (once per grant) and the side panels of unlinked reports' candidate grants -- on COPIES of
the stores in data/staging/. It builds a
candidate dataset there and never publishes or touches the live stores; `apply` does that. Resumable: the
staged store is saved every DEEP_SAVE_EVERY documents and on exit, and a rerun continues the same pass."""
import json
import shutil
from datetime import datetime, timezone
from typing import Optional

from . import build, config, gears, runs, store
from .parse import document_key, guid_from_url
from .rules import _blocked_retry_due, unlinked_reports
from .update import refresh_parent_panels

AOT_COLUMNS = {   # report -> (number column, kind)
    "AOT RequisitionClaimsInvoices 2025": ("Invoice Number", "invoice"),
    "AOT MonitoringReporting 2025": ("Report Number", "qtr"),
}
STAGED_API = "api"            # candidate dataset folder inside staging
SUMMARY = "summary.json"


def deep_documents(register: list[dict], aot: dict[str, list[dict]]) -> list[dict]:
    docs = [{"id": document_key(r.get("Grant Number", "")), "kind": "grant",
             "status": r.get("Status", "").strip(), "url": r.get("Landing Page", ""),
             "guid": r.get("Document GUID", "").strip().lower()} for r in register]
    for name, rows in aot.items():
        col, kind = AOT_COLUMNS[name]
        for r in rows:
            u = r.get("Document URL", "")
            docs.append({"id": document_key(r.get(col, "")), "kind": kind,
                         "status": r.get("Status", "").strip(), "url": u, "guid": guid_from_url(u)})
    return [d for d in docs if d["id"] and d["url"]]


def deep_todo(docs: list[dict], doc_store: dict, now: Optional[datetime] = None,
              since: Optional[str] = None) -> list[dict]:
    """Documents still to read in this pass (started at `since`): not read since then, never fully read,
    or read before their status moved. A blocked document is retried (D-34)."""
    now = now or datetime.now(timezone.utc)

    def stale(d):
        rec = doc_store.get(d["guid"], {})
        if since and (rec.get("history_pulled_at") or "") < since:
            return True
        if rec.get("status", "").strip().lower() != d["status"].strip().lower():
            return True
        if d["kind"] == "grant" and "children" not in rec:
            return True    # side panel (invoice/QTR -> grant links) not read yet
        if rec.get("detail_blocked") and rec.get("has_history"):
            return _blocked_retry_due(rec, now)
        return not (rec.get("has_full") and rec.get("has_history"))
    return [d for d in docs if stale(d)]


def _staged_summary() -> dict:
    try:
        return json.loads((config.STAGING / SUMMARY).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _live_files() -> list[str]:
    """Files under data/ that make up the stores (relative names); the snapshots folder is added by callers."""
    return ["doc_store.json", "org_store.json", "cycle_status.json"] + [f"{n}.csv" for n in config.report_names()]


def prepare_staging(run_id: str) -> dict:
    """Resume an unfinished pass, or start a new one from copies of the live stores."""
    summary = _staged_summary()
    if summary and not summary.get("complete"):
        print(f"[Deep] resuming the pass started {summary['started']}")
        return summary
    shutil.rmtree(config.STAGING, ignore_errors=True)
    config.STAGING.mkdir(parents=True)
    live = config.LIVE_DATA
    for name in _live_files() + ["change_log.jsonl"]:
        if (live / name).exists():
            shutil.copy2(live / name, config.STAGING / name)
    for folder in ("snapshots", "legacy"):
        if (live / folder).is_dir():
            shutil.copytree(live / folder, config.STAGING / folder)
    summary = {"run_id": run_id, "started": datetime.now(timezone.utc).isoformat(), "complete": False}
    store.write_text_atomic(config.STAGING / SUMMARY, json.dumps(summary, indent=2))
    return summary


async def read_annual_reports(page) -> None:
    for guid, name in config.ANNUAL_REPORTS:
        store.write_csv(name, await gears.scrape_with_retry(page, guid, name))


async def capture_forms(page, doc_store: dict) -> int:
    """Each grant's own form addresses, once per grant (D-38): only forms not captured yet, never for a
    denied application. Returns how many grants gained addresses."""
    n = 0
    try:
        for rec in doc_store.values():
            if rec.get("kind") != "grant" or not rec.get("url") or rec.get("status", "").strip() == "Application Denied":
                continue
            have = rec.get("form_urls") or {}
            missing = {k: v for k, v in (rec.get("links") or {}).items() if k in gears.FORM_KEYS and k not in have}
            if not missing:
                continue
            got = await gears.capture_form_urls(page, rec["number"], rec["url"], missing)
            if got:
                rec["form_urls"] = {**have, **got}
                n += 1
                if n % config.DEEP_SAVE_EVERY == 0:
                    store.save_store(config.DOC_STORE, doc_store)
    finally:   # every capture is a form visit in GEARS: never lose one
        store.save_store(config.DOC_STORE, doc_store)
    runs.RUN["forms_captured"] = n
    print(f"[Deep] form addresses captured for {n} grant(s)")
    return n


async def run_deep(page, limit: Optional[int] = None, forms: bool = True) -> dict:
    """Runs against whatever config points at (the caller points it at staging). forms=False opens no GEARS
    form: grants without their own form address keep the landing-page link, and the pass still completes."""
    since = _staged_summary().get("started") if config.DATA_DIR == config.STAGING else None
    stamp = datetime.now(timezone.utc).isoformat()
    await gears.check_session(page)
    reports = await gears.read_cycle_reports(page)
    aot = {}
    for guid, name in config.URL_REPORTS:
        aot[name] = await gears.scrape_with_retry(page, guid, name)
        store.write_csv(name, aot[name])
    docs = deep_documents(reports[config.REGISTER_NAME], aot)

    doc_store, orgs = store.load_store(config.DOC_STORE), store.load_store(config.ORG_STORE)
    todo = deep_todo(docs, doc_store, since=since)
    print(f"[Deep] {len(docs)} documents, {len(docs) - len(todo)} already read in this pass, {len(todo)} to read")
    attempted, failed, blocked = 0, [], []
    try:
        for d in todo:
            if limit is not None and attempted >= limit:
                break
            attempted += 1
            doc = await gears.fetch_document(page, d["id"], d["url"], {"full", "history"})
            if doc is None:
                failed.append(d["id"])
                continue
            store.upsert_doc(doc_store, d["guid"], d["kind"], d["id"], d["status"], doc)
            if doc.get("detail_blocked"):
                blocked.append(d["id"])
            if attempted % config.DEEP_SAVE_EVERY == 0:
                store.save_store(config.DOC_STORE, doc_store)
                print(f"[Deep] {attempted}/{len(todo)} read, {len(failed)} failed")
    finally:
        store.save_store(config.DOC_STORE, doc_store)
    runs.RUN.update(pulled=attempted - len(failed), blocked=len(blocked))

    relinked = 0
    if limit is None:   # a --limit trial skips organizations, annual reports and parent links
        for r in reports[config.REGISTER_NAME]:
            g = r.get("Org GUID", "").strip().lower()
            if g and g not in orgs:
                orgs[g] = await gears.fetch_org(page, g)
                runs.RUN["org_fetches"] = runs.RUN.get("org_fetches", 0) + 1
        store.save_store(config.ORG_STORE, orgs)
        await read_annual_reports(page)
        if forms:
            await capture_forms(page, doc_store)
        else:
            print("[Deep] form addresses skipped (--no-forms): no GEARS form opened")
        orphans = unlinked_reports(doc_store)
        if orphans:
            relinked = (await refresh_parent_panels(page, doc_store, orphans))["linked"]
            store.save_store(config.DOC_STORE, doc_store)
        runs.RUN["relinked"] = relinked

    complete = attempted == len(todo) and not failed and limit is None
    if complete:   # the cycle's baseline; written before the build so the candidate embeds this status
        store.write_snapshots(reports)
        store.write_cycle_status(state="ok", last_success=stamp, last_attempt=stamp, pulled=attempted,
                                 pending=[], events=0, message="deep pass complete", run_id=runs.RUN.get("id", ""))
    # an incomplete pass writes its candidate for inspection but never makes it current
    result = build.build_and_publish({"deep": complete})
    print(f"[Deep] read {attempted - len(failed)} ({len(blocked)} detail-blocked by GEARS), "
          f"failed {len(failed)}, complete={complete}")
    return {"read": attempted - len(failed), "failed": failed, "blocked": blocked, "complete": complete,
            "dataset": result["file"]}


async def deep_staged(page, run_id: str, limit: Optional[int] = None, forms: bool = True) -> dict:
    """The deep command: stage, run, and write data/staging/summary.json."""
    summary = prepare_staging(run_id)
    config.set_dirs(config.STAGING, config.STAGING / STAGED_API)
    result = {}
    try:
        result = await run_deep(page, limit, forms)
    finally:
        config.set_dirs(config.LIVE_DATA, config.LIVE_API)
        summary.update(ended=datetime.now(timezone.utc).isoformat(), last_run_id=run_id,
                       complete=bool(result.get("complete")), read=result.get("read", 0),
                       failed=len(result.get("failed", [])), blocked=len(result.get("blocked", [])),
                       dataset=result.get("dataset"))
        summary.update(built=summary["ended"], file=summary["dataset"], diff=staged_diff(summary["dataset"]))
        store.write_text_atomic(config.STAGING / SUMMARY, json.dumps(summary, indent=2))
    return result


def staged_diff(candidate_file: Optional[str]) -> dict:
    """What publishing the candidate would change: record counts per collection and Needs-attention list sizes."""
    def load(path):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return {}
    manifest = load(config.LIVE_API / "manifest.json")
    live = load(config.LIVE_API / str(manifest.get("current"))) if manifest.get("current") else {}
    new = load(config.STAGING / STAGED_API / str(candidate_file)) if candidate_file else {}
    if not new:
        return {}
    diff = {}
    for name in ("grants", "invoices", "qtrs", "orgs"):
        a = {r.get("guid") or r.get("number"): r for r in live.get(name, [])}
        b = {r.get("guid") or r.get("number"): r for r in new.get(name, [])}
        diff[name] = {"live": len(a), "staged": len(b), "added": len(b.keys() - a.keys()),
                      "removed": len(a.keys() - b.keys()), "changed": sum(a[k] != b[k] for k in a.keys() & b.keys())}
    for name, items in (new.get("compliance") or {}).items():
        diff["needs attention: " + name] = {"live": len((live.get("compliance") or {}).get(name, [])), "staged": len(items)}
    return diff


def apply_staged(run_id: str) -> str:
    """Publish the staged candidate: back up the live stores to data/backup/<run_id>/, move the staged
    stores over them, publish the candidate dataset, clear staging. Returns the published file name."""
    summary = _staged_summary()
    if not summary:
        raise RuntimeError("nothing staged: run deep first")
    if not summary.get("complete"):
        raise RuntimeError("the staged deep run is incomplete: run deep again to finish it")
    candidate = config.STAGING / STAGED_API / str(summary.get("dataset"))
    if not candidate.is_file():
        raise RuntimeError("the staged candidate dataset is missing: run deep again")
    dataset = json.loads(candidate.read_text(encoding="utf-8"))

    live, backup = config.LIVE_DATA, config.BACKUP_DIR / run_id
    backup.mkdir(parents=True, exist_ok=True)
    for name in _live_files():
        if (live / name).exists():
            shutil.copy2(live / name, backup / name)
    if (live / "snapshots").is_dir():
        shutil.copytree(live / "snapshots", backup / "snapshots")
    for name in _live_files():
        if (config.STAGING / name).exists():
            shutil.move(config.STAGING / name, live / name)
    if (config.STAGING / "snapshots").is_dir():
        shutil.rmtree(live / "snapshots", ignore_errors=True)
        shutil.move(config.STAGING / "snapshots", live / "snapshots")

    result = build.publish_dataset(dataset, {})
    store.write_cycle_status(run_id=run_id)   # mirrors the applied status into api/ for the dashboard
    shutil.rmtree(config.STAGING)
    return result["file"]
