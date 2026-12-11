"""Offline build of the published dataset (schema 2) from the stores and reports, and its publish.
No browser, no network: reads only files under the data folder and the package."""
import json
import os
import re
from datetime import date, datetime, timezone
from typing import Optional

from . import config, runs
from .parse import (AGREEMENT_TYPE_RE, _last_text, _text, classify_kind, document_key, drop_report_columns,
                    normalise_number, scrub_sensitive)
from .rules import FIN_MONTHS, build_compliance, grant_money, invoice_buckets
from .store import load_store, read_csv_rows, read_cycle_status, recent_changes

SCHEMA_VERSION = 2
DATED_FILE_RE = re.compile(r"^ggm_data_(\d{4}-\d{2}-\d{2})(_\d{6}(-\d+)?)?\.json$")
KEEP_DATED_FILES = 5
SCORE_REPORTS = {"DRE Score Sheet Report": "DRE", "EE Score Sheet Report": "EE",
                 "TRCC-Education Score Sheet Report": "EDUC/TRCC"}
# State agencies serve the whole state; the map shows them apart.
STATEWIDE_RE = re.compile(r"^(Vermont |State of Vermont|Agency of |Department of )|"
                          r"(Department of|Agency of|State Police|Sheriffs' Association)", re.I)
CONTACT_COLUMNS = ("Project Director", "PD Phone", "PD Email", "Financial Officer", "FO Phone", "FO Email",
                   "Authorizing Official", "AO Phone", "AO Email")
# The SHSO Financial Report's numeric columns, scraped as display strings like "1,398.84".
FIN_NUMERIC_COLUMNS = ([f"Monthly {m}" for m in FIN_MONTHS] + [f"Monthly {m} Match" for m in FIN_MONTHS]
                       + ["Monthly Extra", "Monthly Extra Match", "Total Monthly", "Total Monthly Match"])
CORE_REPORTS = ("Application Status Report SHSO", "SHSO Financial Report")


def normalise_financial_row(row: dict) -> dict:
    out = dict(row)
    for col in FIN_NUMERIC_COLUMNS:
        if col in out:
            out[col] = normalise_number(out[col])
    return out


def load_county_lookup() -> dict[str, str]:
    return {r["city"].strip().lower(): r["county"].strip() for r in read_csv_rows(config.COUNTY_LOOKUP)}


def county_for(org: dict, lookup: dict[str, str]) -> str:
    if STATEWIDE_RE.search(org.get("name", "")):
        return "Statewide"
    return lookup.get(org.get("city", "").strip().lower(), "Unknown")


def qtr_measures(fields: dict) -> list[dict]:
    """EDUC-style per-measure rows; other programs keep their raw fields only."""
    cols = {"goal": "numDREGrantFundEvals", "previous": "Previous", "this_quarter": "ThisQuarter",
            "current_total": "CurrentTotal", "type": "Type"}
    lists = {k: fields.get(v) for k, v in cols.items()}
    if not isinstance(lists["current_total"], list):
        return []
    n = len(lists["current_total"])
    return [{k: (v[i] if isinstance(v, list) and i < len(v) else "") for k, v in lists.items()} for i in range(n)]


def _first_step_person(history: list[dict], *statuses: str) -> str:
    for step in history or []:
        if step["status"] in statuses:
            return step["person"]
    return ""


def _doc_common(row: dict, rec: dict) -> dict:
    number = document_key(row.get("Application ID", ""))
    return {"number": number, "guid": rec.get("guid", ""), "program": number.split("-")[0],
            "organization": row.get("Grantee", "").strip(), "status": row.get("Status", "").strip(),
            "status_date": row.get("Status Date", "").strip(), "url": rec.get("url", ""),
            "history": rec.get("history", []), "attachments": rec.get("attachments"),
            "pulled_at": rec.get("full_pulled_at"), "fields": rec.get("fields", {}),
            "detail_blocked": rec.get("detail_blocked")}


def _verified_links(links: dict) -> dict:
    """An agreement file recorded without its file name (before D-30) may be 'the first file on the page':
    not published until the grant's landing page is read again."""
    out = dict(links)
    if "agreement_pdf" in out and "agreement_pdf_name" not in out:
        out.pop("agreement_pdf")
    return out


def build_dataset(status_rows, register, store, orgs, reports, legacy, changes, cycle,
                  today: Optional[date] = None) -> dict:
    by_number = {document_key(r.get("number", "")): r for r in store.values()}
    asr = {document_key(r.get("Application ID", "")): r for r in status_rows}
    panel_parent = {document_key(c["number"]): document_key(r.get("number", ""))
                    for r in store.values() if r.get("kind") == "grant"
                    for lst in (r.get("children") or {}).values() for c in lst}

    def parent(num: str, from_fields: str) -> tuple[str, str]:
        if num in panel_parent:
            return panel_parent[num], "grant side panel"
        return (from_fields, "document fields") if from_fields else ("", "")
    invoices, qtrs = [], []
    for num, row in asr.items():
        kind = classify_kind(num)
        if kind == "grant":
            continue
        rec = by_number.get(num, {})
        doc = _doc_common(row, rec)
        fields = doc["fields"]
        if kind == "invoice":
            pg, src = parent(num, _last_text(fields.get("GrantNumber")))
            doc.update(parent_grant=pg, parent_source=src, buckets=invoice_buckets(fields),
                       comments=_text(fields.get("Comments")),
                       submitted_by=_first_step_person(doc["history"], "Invoice Submitted"),
                       period_from=_text(fields.get("ReportFrom")), period_to=_text(fields.get("ReportTo")))
            invoices.append(doc)
        else:
            pg, src = parent(num, _last_text(fields.get("lblGrantNumber") or fields.get("GrantNumber")))
            doc.update(parent_grant=pg, parent_source=src, measures=qtr_measures(fields),
                       submitted_by=_first_step_person(doc["history"], "Progress Report Submitted"))
            qtrs.append(doc)

    grants = []
    for r in register:
        number = document_key(r.get("Grant Number", ""))
        guid = r.get("Document GUID", "").strip().lower()
        rec, row = store.get(guid, {}), asr.get(number, {})
        type_match = AGREEMENT_TYPE_RE.search(number)
        grants.append({
            "guid": guid, "number": number, "number_history": rec.get("number_history", [number]),
            "program": number.split("-")[0], "agreement_type": type_match.group(1) if type_match else None,
            "fiscal_year": r.get("Sub Code", "").strip(), "grant_name": r.get("Grant Name", "").strip(),
            "organization": r.get("Organization", "").strip(), "org_guid": r.get("Org GUID", "").strip().lower(),
            "project_title": r.get("Project Title", "").strip(), "status": r.get("Status", "").strip(),
            "status_date": r.get("Status Date", "").strip(), "url": r.get("Landing Page", ""),
            "contacts": {k: row[k] for k in CONTACT_COLUMNS if k in row},
            "history": rec.get("history", []), "attachments": rec.get("attachments"),
            "fields": rec.get("fields", {}), "pulled_at": rec.get("full_pulled_at"),
            "detail_blocked": rec.get("detail_blocked"), "links": {**_verified_links(rec.get("links") or {}), **(rec.get("form_urls") or {})},   # own form addresses win (D-38)
        })

    # money per grant from its own linked invoices; the Financial Report and FAIN only as cross-checks
    financial = [normalise_financial_row(r) for r in reports.get("SHSO Financial Report", [])]
    fain_rows = drop_report_columns("FAIN Report", reports.get("FAIN Report", []))
    inv_by_parent: dict = {}
    for i in invoices:
        inv_by_parent.setdefault(document_key((i.get("parent_grant") or "").split("|")[0]), []).append(i)
    for g in grants:
        names = {document_key(n) for n in [g["number"], *g["number_history"]]}
        names |= {re.sub(r"(-(?:GR|LU|MU)\d+)-\d+$", r"\1", n) for n in names}   # amendment base number
        # ALL Financial Report rows of the grant: the report may carry the amendment number ("...-GR1997-1")
        # while the grant is on its base number, or the reverse -- exact match on any number, or number + "-<n>"
        fr = [r for r in financial if (dn := document_key(r.get("Document Name", ""))) in names
              or any(re.fullmatch(re.escape(n) + r"-\d+", dn) for n in names)]
        fn = [r for r in fain_rows if document_key(r.get("Application ID", "")) in names]
        inv = [i for n in names for i in inv_by_parent.get(n, [])]
        g["money"] = grant_money(g, inv, fr, fn)

    lookup = load_county_lookup()
    org_list = [{"guid": g, **o.get("org", {}), "county": county_for(o.get("org", {}), lookup),
                 "insurance": o.get("insurance", {}), "checked_at": o.get("checked_at")}
                for g, o in orgs.items()]
    scores = [{"program": program, **row} for name, program in SCORE_REPORTS.items()
              for row in reports.get(name, [])]
    compliance = build_compliance(grants, invoices, qtrs, org_list, today or date.today())
    # figures that disagree between GEARS sources: shown with both values, for review
    compliance["review"] = [
        {"kind": "money", "guid": g["guid"], "number": g["number"], "org": g["organization"], "reason": fl["text"],
         "code": fl["code"], "since": None, "due": None, "days": None,
         "key": f"review|{g['guid'] or g['number']}|{fl['code']}", "fy": g.get("fiscal_year") or None}
        for g in grants if g.get("status") != "Application Denied" for fl in g["money"]["flags"]]
    return {
        "schema": SCHEMA_VERSION, "generated": datetime.now(timezone.utc).isoformat(), "cycle": cycle,
        "grants": grants, "invoices": invoices, "qtrs": qtrs, "orgs": org_list,
        "financial": financial,
        "supervisors": reports.get("Supervisors Report", []), "scores": scores,
        "fain": fain_rows,
        "legacy": legacy, "changes": changes, "compliance": compliance,
    }


def assemble(now: datetime) -> tuple[dict, dict]:
    """Read every input under the data folder and build the dataset. Returns (dataset, input checks):
    a missing or empty core input is a failed check, so that build never becomes current."""
    names = [n for _, n in config.CYCLE_REPORTS + config.ANNUAL_REPORTS]
    reports = {n: read_csv_rows(config.DATA_DIR / f"{n}.csv") for n in names}
    checks = {}
    for core in CORE_REPORTS:
        if not reports.get(core):
            print(f"[Build] ERROR: {core}.csv is missing or empty -- this build will not become current")
            checks[f"input:{core}"] = False
    register_csv = config.DATA_DIR / f"{config.REGISTER_NAME}.csv"
    if not register_csv.exists():
        print("[Build] ERROR: grant_register.csv is missing -- this build will not become current")
        checks["input:grant_register"] = False
    legacy = {}
    if config.LEGACY_JSON.exists():
        with config.LEGACY_JSON.open("r", encoding="utf-8") as f:
            legacy = json.load(f)
    dataset = build_dataset(
        status_rows=reports["Application Status Report SHSO"], register=read_csv_rows(register_csv),
        store=load_store(config.DOC_STORE), orgs=load_store(config.ORG_STORE), reports=reports,
        legacy=legacy, changes=recent_changes(now), cycle=read_cycle_status(),
        today=now.astimezone().date())
    dataset["run_id"] = runs.RUN.get("id", "")
    return dataset, checks


def publish_dataset(dataset: dict, checks: dict) -> dict:
    """Write this run's own file atomically (always); point manifest.json at it only if every check
    passed -- a stale manifest is how a failed run shows. Each run gets a new file name, so a failed run
    can never overwrite the file the manifest names. Keeps the newest KEEP_DATED_FILES files plus, always,
    the manifest's current file."""
    dataset = scrub_sensitive(dataset)
    api = config.API_DIR
    api.mkdir(parents=True, exist_ok=True)
    stem = f"ggm_data_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}"
    name, n = f"{stem}.json", 1
    while True:   # reserve the name atomically: two runs can never write the same file
        try:
            with open(api / name, "x", encoding="utf-8"):
                break
        except FileExistsError:
            name, n = f"{stem}-{n}.json", n + 1
    tmp = api / f".{name}.{os.getpid()}.tmp"
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(dataset, f, ensure_ascii=False, default=str)
    os.replace(tmp, api / name)
    failed = [k for k, ok in checks.items() if not ok]
    if not failed:
        manifest = {"current": name, "generated": dataset.get("generated"), "schema": dataset.get("schema"),
                    "records": {k: len(v) for k, v in dataset.items() if isinstance(v, list)}}
        mtmp = api / f".manifest.json.{os.getpid()}.tmp"
        mtmp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        os.replace(mtmp, api / "manifest.json")
    else:
        print(f"[Publish] WARNING: {failed} failed -- manifest NOT updated")
    current = None
    try:
        current = json.loads((api / "manifest.json").read_text(encoding="utf-8")).get("current")
    except (OSError, ValueError):
        pass
    dated = sorted((p for p in api.iterdir() if DATED_FILE_RE.match(p.name)), key=lambda p: p.stat().st_mtime)
    for old in dated[:-KEEP_DATED_FILES]:
        if old.name != current:
            old.unlink()
    return {"file": name, "published": not failed, "failed": failed}


def build_and_publish(checks: dict) -> dict:
    dataset, input_checks = assemble(datetime.now(timezone.utc))
    result = publish_dataset(dataset, {**checks, **input_checks})
    if result["published"] and runs.RUN.get("id"):
        runs.RUN["published"] = result["file"]
    print(f"[Build] {result['file']} published={result['published']} "
          f"counts={ {k: len(v) for k, v in dataset.items() if isinstance(v, list)} }")
    return result
