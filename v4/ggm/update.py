"""The update run: session check -> cycle reports + register -> diff against the snapshots -> pull rules
per changed document -> AOT URL lookup only if needed -> read those documents one at a time, plus every
blocked document (D-34) -> re-read the side panels of unlinked reports' candidate grants (D-27) ->
new organizations + insurance re-checks (D-33) -> snapshots and change log -> build + publish.
A failure or a lost session publishes nothing and advances nothing: the next run sees the same
differences and does the same work again."""
from datetime import datetime, timezone

from . import build, config, gears, runs, store
from .parse import classify_kind, document_key, guid_from_url, has_links, parse_form_links, parse_side_panel
from .rules import (blocked_due, decide_pull, mark_following, org_needs_no_refresh, orgs_due, parent_candidates,
                    unlinked_reports)

CYCLE_KEYS = {   # report -> the column that identifies a row
    "Application Status Report SHSO": "Application ID",
    "Status Report": "Application ID",
    "SHSO Financial Report": "Document Name",
    "Supervisors Report": "Document Name",
    config.REGISTER_NAME: "Grant Number",
}
URL_KEYS = {"AOT RequisitionClaimsInvoices 2025": "Invoice Number",
            "AOT MonitoringReporting 2025": "Report Number"}
ASR = "Application Status Report SHSO"


def has_base() -> bool:
    return config.DOC_STORE.exists() and store.read_snapshot(ASR) is not None


def plan_pulls(status_rows: list[dict], changed_ids: set[str], renamed: dict[str, str],
               docs: dict, register: list[dict], pending: list[dict]) -> list[dict]:
    """Work items {id, kind, status, parts, guid, url} for the changed rows of the Application Status
    Report, plus the last run's pending items."""
    by_number = {document_key(r.get("number", "")): g for g, r in docs.items()}
    reg = {document_key(r.get("Grant Number", "")): r for r in register}
    work, seen = [], set()
    for row in status_rows:
        num = document_key(row.get("Application ID", ""))
        if num not in changed_ids:
            continue
        kind, status = classify_kind(num), row.get("Status", "").strip()
        guid = by_number.get(num) or by_number.get(renamed.get(num, ""), "")
        url = ""
        if kind == "grant" and num in reg:
            guid = reg[num].get("Document GUID", "").strip().lower() or guid
            url = reg[num].get("Landing Page", "")
        prior = docs.get(guid) if guid else None
        try:
            parts = decide_pull(kind, prior, status, renamed=num in renamed)
        except ValueError as exc:
            print(f"[Update] WARNING: {exc} -- reading {num} in full")
            parts = {"full", "history"}
        if prior is not None:
            try:
                mark_following(prior, kind, status)
            except ValueError as exc:   # a status GEARS added: logged, the run goes on
                print(f"[Update] WARNING: {exc}")
            if not parts:
                store.upsert_doc(docs, guid, kind, num, status, None)
        if parts:
            work.append({"id": num, "kind": kind, "status": status, "parts": sorted(parts),
                         "guid": guid, "url": url or (prior or {}).get("url", "")})
            seen.add(num)
    status_by_id = {document_key(r.get("Application ID", "")): r.get("Status", "").strip() for r in status_rows}
    for item in pending:
        if item["id"] in seen:
            continue
        guid, url = "", ""
        if item["id"] in reg:
            guid = reg[item["id"]].get("Document GUID", "").strip().lower()
            url = reg[item["id"]].get("Landing Page", "")
        elif item["id"] in by_number:
            guid = by_number[item["id"]]
            url = docs[guid].get("url", "")
        work.append({**item, "guid": guid, "url": url,
                     "status": status_by_id.get(item["id"], item.get("status", ""))})
    return work


async def resolve_urls(page, work: list[dict]) -> None:
    """Invoice / QTR URLs come only from the AOT reports: read them only when a work item lacks one."""
    needs = {k for k in ("invoice", "qtr") if any(w["kind"] == k and not w["url"] for w in work)}
    urls = {}
    for guid, name in config.URL_REPORTS:
        kind = "invoice" if "Requisition" in name else "qtr"
        if kind in needs:
            for r in await gears.scrape_with_retry(page, guid, name):
                urls[document_key(r.get(URL_KEYS[name], ""))] = r.get("Document URL", "")
    for w in work:
        if not w["url"]:
            w["url"] = urls.get(w["id"], "")


async def refresh_orgs(page, register: list[dict], orgs: dict, now: datetime) -> int:
    fetched = 0
    statuses: dict[str, list[str]] = {}
    for r in register:
        g = r.get("Org GUID", "").strip().lower()
        if g:
            statuses.setdefault(g, []).append(r.get("Status", ""))
        if g and g not in orgs:
            orgs[g] = await gears.fetch_org(page, g)   # every organization is read once
            fetched += 1
    eligible = [g for g in orgs if not org_needs_no_refresh(orgs[g], statuses.get(g, []))]
    # organizations read before the VLCT box was captured
    for g in [g for g in eligible if "vlct" not in (orgs[g].get("insurance") or {})]:
        orgs[g] = await gears.fetch_org(page, g)
        fetched += 1
    for g in orgs_due(orgs, statuses, now):
        orgs[g] = await gears.fetch_org(page, g)
        fetched += 1
    return fetched


async def refresh_parent_panels(page, docs: dict, numbers: list[str]) -> dict:
    """Re-read the side panel of every candidate grant of these unlinked reports (D-27): a report created
    after its grant was read is missing from the stored panel. What GEARS shows there is the link.
    Returns {"read", "linked", "still_unlinked"}."""
    grants = {}
    for n in numbers:
        for g in parent_candidates(docs, n):
            grants[g["guid"]] = g
    for g in grants.values():
        try:
            html = await gears.landing(page, g["number"], g["url"])
        except Exception as exc:   # one slow page must not stop the rest
            print(f"[Parents] {g['number']}: {type(exc).__name__} -- skipped")
            continue
        panel = parse_side_panel(html)
        if any(panel.values()):   # an unrendered panel parses empty: keep what was stored
            g["children"] = panel
            g["children_pulled_at"] = datetime.now(timezone.utc).isoformat()
        links = parse_form_links(html, g["number"])
        if has_links(links):
            g["links"] = links
    still = set(unlinked_reports(docs))
    left = [n for n in numbers if n in still]
    print(f"[Parents] read {len(grants)} grant side panel(s); {len(numbers) - len(left)} of {len(numbers)} "
          f"report(s) now linked; {len(left)} still without a parent in GEARS")
    return {"read": len(grants), "linked": len(numbers) - len(left), "still_unlinked": left}


async def run_cycle(page, now: datetime) -> dict:
    stamp = now.astimezone(timezone.utc).isoformat()
    prior_status = store.write_cycle_status(last_attempt=stamp)
    window = (store.last_cycle_at() or "unknown", stamp)
    run_id = runs.RUN.get("id", "")
    try:
        if store.read_snapshot(ASR) is None:
            raise RuntimeError("no base: import a seed (seed-import) or run deep then apply")
        await gears.check_session(page)
        reports = await gears.read_cycle_reports(page)
        events = []
        for name, rows in reports.items():
            events += store.pair_renames(store.change_events(name, rows, store.read_snapshot(name) or [],
                                                             CYCLE_KEYS[name], window))
        status_events = [e for e in events if e["source"] == ASR]
        changed = {e["id"].split("#")[0] for e in status_events if e["field"] != "__removed__"}
        renamed = {e["new"]: e["old"] for e in status_events if e["field"] == "__renamed__"}

        docs, orgs = store.load_store(config.DOC_STORE), store.load_store(config.ORG_STORE)
        work = plan_pulls(reports[ASR], changed, renamed, docs, reports[config.REGISTER_NAME],
                          prior_status.get("pending", []))
        queued = {w["id"] for w in work}
        work += [b for b in blocked_due(docs, now.astimezone(timezone.utc)) if b["id"] not in queued and b["url"]]
        if work:
            await resolve_urls(page, work)
        pending, pulled, blocked = [], 0, 0
        try:
            for n, w in enumerate(work, 1):
                doc = await gears.fetch_document(page, w["id"], w["url"], set(w["parts"])) if w["url"] else None
                if doc is None:
                    pending.append({k: w[k] for k in ("id", "kind", "parts")})
                    continue
                store.upsert_doc(docs, w["guid"] or guid_from_url(w["url"]), w["kind"], w["id"], w["status"], doc)
                pulled += 1
                blocked += bool(doc.get("detail_blocked"))
                if n % config.DEEP_SAVE_EVERY == 0:   # keep progress if the browser or session goes away
                    store.save_store(config.DOC_STORE, docs)
        finally:
            store.save_store(config.DOC_STORE, docs)
        # every report GEARS links to no grant yet is re-checked on every run until GEARS links it
        orphans = unlinked_reports(docs)
        relinked = (await refresh_parent_panels(page, docs, orphans))["linked"] if orphans else 0
        org_fetches = await refresh_orgs(page, reports[config.REGISTER_NAME], orgs, now)
        store.save_store(config.DOC_STORE, docs)
        store.save_store(config.ORG_STORE, orgs)
        # snapshots and the change log first, so the published dataset carries this run's changes
        store.write_snapshots(reports)
        store.append_events(events)
        state = "ok" if (events or pulled or relinked) else "quiet"
        # the status the dataset embeds is this run's; documents still pending are retried next run
        status = store.write_cycle_status(state=state, last_success=stamp, pulled=pulled, pending=pending,
                                          events=len(events), message="", run_id=run_id)
        runs.RUN.update(pulled=pulled, blocked=blocked, changes=len(events), relinked=relinked,
                        org_fetches=org_fetches)
        if events or pulled or org_fetches or relinked:
            build.build_and_publish({"cycle": True, "no_pending": not pending})
        return status
    except gears.SessionExpired as exc:
        return store.write_cycle_status(state="session_expired", message=f"{exc} -- sign in again", run_id=run_id)
    except Exception as exc:
        if "IGXLogin" in (getattr(page, "url", "") or ""):
            return store.write_cycle_status(state="session_expired", message="redirected to login -- sign in again",
                                            run_id=run_id)
        store.write_cycle_status(state="failed", message=f"{type(exc).__name__}: {exc}", run_id=run_id)
        raise
