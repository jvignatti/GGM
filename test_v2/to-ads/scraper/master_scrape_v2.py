"""
master_scrape_v2.py — Vermont Grants Portal · Full Run (v2)
==========================================================
v2 changes vs master_scrape.py (production, untouched):
  • Adds a RUN_MODE switch (FULL / LIST) that selects which grant list drives
    the Step-2 scrape:
        FULL → list_to_work_allhistoric.xlsx  (FY25 + FY26, ~114 grants)
        LIST → list_to_work.xlsx              (FY26 only, ~58 grants — fast run)
  • Adds a one-line run-mode banner at startup.
Nothing else is changed. Step 1 (Excel exports), Step 2 carry-forward logic,
and Step 3 (merge → grants_data.json + legacy merge) are identical to production.

Financial Reimbursement form scraping (from CLAUDE_CODE_BRIEF.md) is NOT in this
file yet — deferred to a later pass.

Step 1: Export 8 Excel reports (grants_export_final logic)
Step 2: Scrape grants once → write Grants_Invoices.csv + Grants_QTR.csv
Step 3: Merge all files → grants_data.json (+ old GEARS legacy merge)

Run: py master_scrape_v2.py
"""

import csv
import os
import shutil
import sys
import time
import asyncio
import keyring
from pathlib import Path
from datetime import datetime
from collections import defaultdict

from playwright.sync_api import sync_playwright
from playwright.async_api import async_playwright, TimeoutError as PWTimeout
from bs4 import BeautifulSoup

# ── CONFIG ─────────────────────────────────────────────────────────────────────
BASE_URL      = "https://grants.vermont.gov"
LOGIN_URL     = f"{BASE_URL}/Account/Login"
SERVICE_NAME  = "grants.vermont.gov"
SCRIPTS_DIR   = Path(__file__).parent
OUTPUT_FOLDER = SCRIPTS_DIR         # hard time on this. wrapper

# ── RUN MODE ───────────────────────────────────────────────────────────────────
# FULL: scrape every grant (FY25 + FY26) from list_to_work_allhistoric.xlsx.
#       The complete "insurance" run that rebuilds Grants_Invoices.csv and
#       Grants_QTR.csv directly from the portal.
# LIST: scrape only the current FY26 grants from list_to_work.xlsx (fast run).
#       FY25 rows are carried forward unchanged from the existing CSVs by the
#       Step-2 carry-forward logic (see run_scrape_async → "Non-active grants").
#       ⚠ LIST mode relies on FY25 rows ALREADY existing in the CSVs. If the
#         CSVs are empty or deleted, run FULL first or FY25 data will be missing.
RUN_MODE      = "LIST"            # "FULL" or "LIST"

LIST_FILES    = {
    "FULL": SCRIPTS_DIR / "list_to_work_allhistoric.xlsx",
    "LIST": SCRIPTS_DIR / "list_to_work.xlsx",
}
if RUN_MODE not in LIST_FILES:
    raise ValueError(f"RUN_MODE must be 'FULL' or 'LIST', got {RUN_MODE!r}")
GRANT_LIST    = LIST_FILES[RUN_MODE]
# ────────────────────────────────────────────────────────────────────────────────

INV_FILE      = SCRIPTS_DIR / "Grants_Invoices.csv"
QTR_FILE      = SCRIPTS_DIR / "Grants_QTR.csv"

# ── DEPLOY ─────────────────────────────────────────────────────────────────────
# Where the dashboard reads its data from. Step 3 publishes here directly so that
# no one ever hand-copies or renames a file between this script and index.html.
#
# ► TO DEPLOY TO A WEB SERVER: change this one line to the served directory.
#   Nothing else in this script or in index.html needs to change.
#
# This is resolved from THIS FILE's own location — never from the current working
# directory, a drive letter, or a user name. The folder can be renamed, moved to
# another machine, or put on a network share and this still points at the right
# place. That is the whole reason the deployment is portable; do not replace it
# with an absolute path.
#
#   <this folder>/scraper/master_scrape_v2.py   →  SCRIPTS_DIR = <this folder>/scraper
#                                                  DEPLOY_DIR  = <this folder>
#
# index.html, data-manifest.json and grants_data_*.json all live in DEPLOY_DIR.
DEPLOY_DIR      = SCRIPTS_DIR.parent

# Published data files are dated, so every refresh gets a new URL and no browser
# or CDN can serve stale financial figures. Old versions are kept for rollback;
# without a cap the deploy folder would grow by ~8 MB on every run.
KEEP_VERSIONS   = 5
MANIFEST_NAME   = "data-manifest.json"
DATA_PREFIX     = "grants_data_"

PAGE_TIMEOUT  = 45_000
NAV_PAUSE     = 3.0
CONCURRENCY   = 4
HEADLESS      = False

INV_PARENT_ID = "5000008"
QTR_PARENT_ID = "5000009"

INV_HEADERS = ["Parent Grant Number","Grant Type","Invoice Number",
               "Invoice Status","Invoice Period","Invoice URL","Scrape Timestamp"]
QTR_HEADERS = ["Parent Grant Number","Grant Type","QTR Number",
               "QTR Status","QTR Period","QTR URL","Scrape Timestamp"]

INV_COMPARE = ["Invoice Number","Invoice Status","Invoice Period","Invoice URL"]
QTR_COMPARE = ["QTR Number","QTR Status","QTR Period","QTR URL"]

REPORTS = [
    (
        "https://grants.vermont.gov/CustomSearch?searchID=b484ec9e-ea0c-4acc-a6b6-b34955603b4e",
        "button.btn-primary:has-text('Search'), input[value='Search']",
        "a.exportOption:has-text('Export to Excel')",
        "DocumentList.xlsx"
    ),
    (
        "https://grants.vermont.gov/ReportBuilder/Report?stringGUID=e127fabb-2968-4ba7-8f08-2c1836922b92",
        "button.btn-primary:has-text('Search')",
        "span.k-button-text:has-text('Export to Excel')",
        "AOT MonitoringReporting 2025.xlsx"
    ),
    (
        "https://grants.vermont.gov/ReportBuilder/Report?stringGUID=e2cc3bec-e30d-46fb-a3ef-8f9dc254c6f5",
        "button.btn-primary:has-text('Search')",
        "span.k-button-text:has-text('Export to Excel')",
        "AOT RequisitionClaimsInvoices 2025.xlsx"
    ),
    (
        "https://grants.vermont.gov/ReportBuilder/Report?stringGUID=fd3132e6-4488-4dd1-959f-8a007e4d06d6",
        "button.btn-primary:has-text('Search')",
        "span.k-button-text:has-text('Export to Excel')",
        "SHSO Financial Report.xlsx"
    ),
    (
        "https://grants.vermont.gov/ReportBuilder/Report?stringGUID=dad180e9-a932-440d-904b-88e342ae3eb3",
        "button.btn-primary:has-text('Search')",
        "span.k-button-text:has-text('Export to Excel')",
        "Application Status Report SHSO.xlsx"
    ),
    (
        "https://grants.vermont.gov/ReportBuilder/Report?stringGUID=1f31100c-6611-4c5f-a611-1f90f7a2f734",
        "button.btn-primary:has-text('Search')",
        "span.k-button-text:has-text('Export to Excel')",
        "Status Report.xlsx"
    ),
    (
        "https://grants.vermont.gov/ReportBuilder/Report?stringGUID=cfc9c1b0-1ee6-4759-9a8d-d023f60146f7",
        "button.btn-primary:has-text('Search')",
        "span.k-button-text:has-text('Export to Excel')",
        "Organization Details Report.xlsx"
    ),
    (
        "https://grants.vermont.gov/ReportBuilder/Report?stringGUID=8f93cd85-22c7-485a-979f-07ecec53762d",
        "button.btn-primary:has-text('Search')",
        "span.k-button-text:has-text('Export to Excel')",
        "Supervisors Report.xlsx"
    ),
]


# ══════════════════════════════════════════════════════════════════════════════
# STEP 1 — EXCEL EXPORTS (sync)
# ══════════════════════════════════════════════════════════════════════════════

def export_report(page, url, search_selector, export_selector, filename):
    print(f"  → {filename}")
    page.goto(url)
    page.wait_for_load_state("networkidle")
    time.sleep(2)
    page.locator(search_selector).first.click()
    page.wait_for_load_state("networkidle")
    time.sleep(4)
    print(f"    ✓ Search done")

    if "exportOption" in export_selector:
        icon = page.locator(
            "[class*='export']:not(a), [title*='Export'], "
            "[class*='fa-download'], [class*='glyphicon-export'], "
            "button:has-text('Export')"
        ).first
        icon.wait_for(state="visible", timeout=10000)
        icon.click()
        time.sleep(1)

    with page.expect_download(timeout=60000) as dl:
        page.locator(export_selector).first.click()
    dl.value.save_as(os.path.join(OUTPUT_FOLDER, filename))
    print(f"    ✓ Saved")


def run_exports(username, password):
    print("\n" + "="*55)
    print("  STEP 1 — Excel Exports")
    print("="*55)

    temp_dir = os.path.join(OUTPUT_FOLDER, "_temp")
    os.makedirs(temp_dir, exist_ok=True)

    failed = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=HEADLESS, downloads_path=temp_dir)
        context = browser.new_context(accept_downloads=True)
        page    = context.new_page()

        page.goto(BASE_URL)
        page.wait_for_load_state("networkidle")
        page.locator("input[name='username'], input[type='text']").first.fill(username)
        page.locator("input[name='pass'], input[type='password']").first.fill(password)
        page.locator("#btnLogin").click()
        page.wait_for_load_state("networkidle")
        time.sleep(2)
        print("  ✓ Logged in\n")

        for url, search_sel, export_sel, filename in REPORTS:
            try:
                export_report(page, url, search_sel, export_sel, filename)
            except Exception as e:
                print(f"    ✗ FAILED: {filename} — {e}")
                failed.append(filename)

        browser.close()

    shutil.rmtree(temp_dir, ignore_errors=True)
    ok = len(REPORTS) - len(failed)
    print(f"\n  {ok}/{len(REPORTS)} exports completed")
    if failed:
        print(f"  Failed: {', '.join(failed)}")


# ══════════════════════════════════════════════════════════════════════════════
# STEP 2 — SCRAPE INVOICES + QTR (async, combined single pass)
# ══════════════════════════════════════════════════════════════════════════════

def load_csv(path, grant_key) -> dict[str, list[dict]]:
    known = defaultdict(list)
    if not path.exists():
        return known
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            known[row[grant_key]].append(row)
    return known


def rows_changed(existing, fresh, fields):
    def key(r): return tuple(r.get(f, "") for f in fields)
    return sorted(key(r) for r in existing) != sorted(key(r) for r in fresh)


def get_grant_type(grant_num):
    n = grant_num.upper()
    if n.startswith("EDUC"):                        return "EDUC"
    if n.startswith("EE-") or n.startswith("EE "): return "EE"
    if n.startswith("DRE"):                         return "DRE"
    if n.startswith("TRCC"):                        return "TRCC"
    return "EDUC"


def parse_invoices(soup, grant_num, ts):
    rows, gt, current_period = [], get_grant_type(grant_num), ""
    container = soup.find("div", {"class": "auxNavSubWindow",
                                  "data-aux-nav-parent-id": INV_PARENT_ID})
    if not container: return rows
    scrollable = container.find("div", class_="auxNavScrollable")
    if not scrollable: return rows
    for child in scrollable.children:
        if not hasattr(child, "get"): continue
        if "auxNavSubRow" in " ".join(child.get("class", [])):
            link = child.find("a")
            if link is None:
                current_period = child.get_text(strip=True).lstrip("\xa0").strip()
            else:
                aria = link.get("aria-label", "")
                href = link.get("href", "")
                url  = BASE_URL + href if href.startswith("/") else href
                inv_num, status = aria.split(": ", 1) if ": " in aria else (aria, "")
                rows.append({"Parent Grant Number": grant_num, "Grant Type": gt,
                             "Invoice Number": inv_num.strip(), "Invoice Status": status.strip(),
                             "Invoice Period": current_period, "Invoice URL": url,
                             "Scrape Timestamp": ts})
    return rows


def parse_qtrs(soup, grant_num, ts):
    rows, gt, current_period = [], get_grant_type(grant_num), ""
    container = soup.find("div", {"class": "auxNavSubWindow",
                                  "data-aux-nav-parent-id": QTR_PARENT_ID})
    if not container: return rows
    scrollable = container.find("div", class_="auxNavScrollable")
    if not scrollable: return rows
    for child in scrollable.children:
        if not hasattr(child, "get"): continue
        if "auxNavSubRow" in " ".join(child.get("class", [])):
            link = child.find("a")
            if link is None:
                current_period = child.get_text(strip=True).lstrip("\xa0").strip()
            else:
                aria = link.get("aria-label", "")
                href = link.get("href", "")
                url  = BASE_URL + href if href.startswith("/") else href
                qtr_num, status = aria.split(": ", 1) if ": " in aria else (aria, "")
                if qtr_num.startswith("DRE") and not qtr_num.startswith("DRE-"):
                    qtr_num = "DRE-" + qtr_num[3:]
                rows.append({"Parent Grant Number": grant_num, "Grant Type": gt,
                             "QTR Number": qtr_num.strip(), "QTR Status": status.strip(),
                             "QTR Period": current_period, "QTR URL": url,
                             "Scrape Timestamp": ts})
    return rows


async def scrape_grant(sem, context, grant_num, lp_url,
                       known_inv, known_qtr, results, lock):
    async with sem:
        ts   = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        page = await context.new_page()
        try:
            await page.goto(lp_url)
            await page.wait_for_load_state("networkidle", timeout=PAGE_TIMEOUT)
            try:
                await page.wait_for_selector("#auxNavContainer",
                                             state="visible", timeout=PAGE_TIMEOUT)
            except PWTimeout:
                pass
            await asyncio.sleep(NAV_PAUSE)

            soup     = BeautifulSoup(await page.content(), "html.parser")
            inv_rows = parse_invoices(soup, grant_num, ts)
            qtr_rows = parse_qtrs(soup, grant_num, ts)
            results[grant_num] = {"inv": inv_rows, "qtr": qtr_rows}

            # Build status message
            def status(existing, fresh, label):
                if not existing and not fresh: return f"no {label}"
                if not existing:               return f"NEW {len(fresh)}"
                if rows_changed(existing, fresh, INV_COMPARE if label=="inv" else QTR_COMPARE):
                    return f"UPDATED {len(fresh)}"
                return f"ok {len(fresh)}"

            inv_msg = status(known_inv.get(grant_num, []), inv_rows, "inv")
            qtr_msg = status(known_qtr.get(grant_num, []), qtr_rows, "qtr")

            async with lock:
                print(f"  ✓  {grant_num}  inv:{inv_msg}  qtr:{qtr_msg}")

        except Exception as e:
            async with lock:
                print(f"  ✗  {grant_num}  ERROR: {e}")
            results[grant_num] = None   # sentinel — distinct from genuine empty result
        finally:
            await page.close()


async def run_scrape_async(username, password):
    import pandas as pd

    grant_df = pd.read_excel(GRANT_LIST)
    grants   = list(zip(grant_df["Grant Number"], grant_df["Landing Page"]))
    total    = len(grants)
    print(f"\n  Loaded {total} grants")

    known_inv = load_csv(INV_FILE, "Parent Grant Number")
    known_qtr = load_csv(QTR_FILE, "Parent Grant Number")

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=HEADLESS)
        context = await browser.new_context()

        login_page = await context.new_page()
        await login_page.goto(LOGIN_URL)
        await login_page.wait_for_load_state("networkidle", timeout=PAGE_TIMEOUT)
        await login_page.fill("#UserName", username)
        await login_page.fill("#Password", password)
        await login_page.click("#btnLogin")
        await login_page.wait_for_load_state("networkidle", timeout=PAGE_TIMEOUT)
        await asyncio.sleep(2)
        await login_page.close()
        print(f"  ✓ Logged in — scraping {total} grants ({CONCURRENCY} tabs)\n")

        sem     = asyncio.Semaphore(CONCURRENCY)
        lock    = asyncio.Lock()
        results = {}
        MAX_RETRIES = 2

        await asyncio.gather(*[
            scrape_grant(sem, context, gn, url, known_inv, known_qtr, results, lock)
            for gn, url in grants
        ])

        # Retry any grants that returned None (timeout/error), up to MAX_RETRIES times
        for attempt in range(1, MAX_RETRIES + 1):
            failed = [(gn, url) for gn, url in grants if results.get(gn) is None]
            if not failed:
                break
            print(f"\n  ↻  Retry {attempt}/{MAX_RETRIES} — {len(failed)} grant(s) failed:")
            for gn, _ in failed:
                print(f"       {gn}")
            await asyncio.sleep(3)
            await asyncio.gather(*[
                scrape_grant(sem, context, gn, url, known_inv, known_qtr, results, lock)
                for gn, url in failed
            ])

        await browser.close()

    # Tally final failures after all retries
    active  = {gn for gn, _ in grants}
    failed_final = [gn for gn in active if results.get(gn) is None]
    if failed_final:
        print(f"\n  ⚠  {len(failed_final)} grant(s) still failed after retries — carrying forward previous data:")
        for gn in failed_final:
            print(f"       {gn}")

    # Active grants: use fresh result, or fall back to previous data for failures
    inv_rows, qtr_rows = [], []
    for gn, _ in grants:
        result = results.get(gn)
        if result is not None:
            inv_rows.extend(result["inv"])
            qtr_rows.extend(result["qtr"])
        else:
            inv_rows.extend(known_inv.get(gn, []))
            qtr_rows.extend(known_qtr.get(gn, []))

    # Non-active grants (FY25 and earlier) — carry as-is
    inv_rows += [r for gn, rows in known_inv.items() if gn not in active for r in rows]
    qtr_rows += [r for gn, rows in known_qtr.items() if gn not in active for r in rows]

    for path, headers, rows in [(INV_FILE, INV_HEADERS, inv_rows),
                                 (QTR_FILE, QTR_HEADERS, qtr_rows)]:
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=headers)
            writer.writeheader()
            writer.writerows(rows)
        print(f"  ✓ {path.name} — {len(rows)} rows")


def run_scrape(username, password):
    print("\n" + "="*55)
    print("  STEP 2 — Scrape Invoices + QTR (combined)")
    print("="*55)
    asyncio.run(run_scrape_async(username, password))



# ══════════════════════════════════════════════════════════════════════════════
# STEP 3 — MERGE ALL FILES INTO grants_data.json
# ══════════════════════════════════════════════════════════════════════════════

def merge_json():
    """
    Reads all output CSVs and writes a single grants_data.json.
    This is what the dashboard and Power Automate consume.
    JSON structure:
      { generated, grants, indirect, invoices, qtrs, financial, supervisors }
    """
    import json
    import pandas as pd
    from pathlib import Path

    out = {"generated": datetime.now().isoformat(), "grants": [], "indirect": [],
           "invoices": [], "qtrs": [], "financial": [], "supervisors": []}

    def read_csv(name):
        p = Path(OUTPUT_FOLDER) / name
        if not p.exists(): print(f"  ⚠  {name} not found — skipping"); return []
        return pd.read_csv(p).fillna("").to_dict(orient="records")

    def read_xlsx_sheet(name, sheet):
        p = OUTPUT_FOLDER / name
        if not p.exists(): print(f"  ⚠  {name} not found — skipping"); return []
        try: return pd.read_excel(p, sheet_name=sheet).fillna("").to_dict(orient="records")
        except Exception as e: print(f"  ⚠  {name} [{sheet}]: {e}"); return []

    # Static files (exported manually 1-2x/year as CSV)
    out["grants"]      = read_csv("Grant Summary.csv")
    out["indirect"]    = read_csv("Indirect Cost.csv")
    out["financial"] = read_xlsx_sheet("SHSO Financial Report.xlsx", 0)

    # Dynamic files (updated every scrape run)
    out["invoices"]    = read_csv("Grants_Invoices.csv")
    out["qtrs"]        = read_csv("Grants_QTR.csv")

    # Supervisors — xlsx or csv
    sup_csv = Path(OUTPUT_FOLDER) / "Supervisors Report.csv"
    sup_xlsx = Path(OUTPUT_FOLDER) / "Supervisors Report.xlsx"
    if sup_csv.exists():
        out["supervisors"] = pd.read_csv(sup_csv).fillna("").to_dict(orient="records")
    elif sup_xlsx.exists():
        out["supervisors"] = pd.read_excel(sup_xlsx).fillna("").to_dict(orient="records")
    else:
        print("  ⚠  Supervisors Report not found — skipping")

    json_path = OUTPUT_FOLDER / "grants_data.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, default=str)

    total = sum(len(v) for v in out.values() if isinstance(v, list))
    print(f"  ✓ grants_data.json — {total} total records across {len([k for k,v in out.items() if isinstance(v,list)])} sections")
    print(f"    grants:{len(out['grants'])} · indirect:{len(out['indirect'])} · financial:{len(out['financial'])}")
    print(f"    invoices:{len(out['invoices'])} · qtrs:{len(out['qtrs'])} · supervisors:{len(out['supervisors'])}")

    # ── STEP 3b — MERGE OLD GEARS LEGACY DATA ─────────────────────────────────
    # Reads old_gears_data.json (permanent, read-only — never modified here).
    # Appends legacy records that don't exist in new GEARS.
    # New GEARS always wins on conflict (same Grant Number = logic error, flagged).
    old_json_path = Path(__file__).parent / "old_gears_data.json"
    if not old_json_path.exists():
        print("  ⚠  old_gears_data.json not found — skipping legacy merge")
        publish(json_path)
        return

    print("\n  Merging old GEARS legacy data…")
    with open(old_json_path, "r", encoding="utf-8") as f:
        old = json.load(f)

    # Re-read the just-written grants_data.json as the merge base
    with open(json_path, "r", encoding="utf-8") as f:
        merged = json.load(f)

    conflicts = []

    def merge_section(new_records, old_records, key):
        """Append old records whose key doesn't exist in new. Flag conflicts."""
        new_keys = {str(r.get(key, "")).strip() for r in new_records}
        appended = 0
        for r in old_records:
            k = str(r.get(key, "")).strip()
            if not k:
                continue
            if k in new_keys:
                conflicts.append(f"CONFLICT [{key}={k}] — exists in both new and old GEARS. New GEARS wins.")
            else:
                new_records.append(r)
                appended += 1
        return appended

    grants_added   = merge_section(merged["grants"],      old.get("grants",      []), "Grant Number")
    invoices_added = merge_section(merged["invoices"],    old.get("invoices",    []), "Invoice Number")
    qtrs_added     = merge_section(merged["qtrs"],        old.get("qtrs",        []), "QTR Number")
    financial_added= merge_section(merged["financial"],   old.get("financial",   []), "Grant Number")
    # indirect and supervisors — old GEARS has none, but handle gracefully
    merge_section(merged["indirect"],    old.get("indirect",    []), "Grant Number")
    merge_section(merged["supervisors"], old.get("supervisors", []), "Grant Number")

    # Write final merged grants_data.json
    merged["generated"] = datetime.now().isoformat()
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, default=str)

    total_merged = sum(len(v) for v in merged.values() if isinstance(v, list))
    print(f"  ✓ Legacy merge complete — {total_merged} total records")
    print(f"    Added: grants:{grants_added} · invoices:{invoices_added} · qtrs:{qtrs_added} · financial:{financial_added}")

    if conflicts:
        print(f"\n  ⚠  {len(conflicts)} CONFLICT(S) DETECTED — new GEARS data used in all cases:")
        for c in conflicts:
            print(f"    — {c}")
    else:
        print("  ✓ No conflicts detected between new and old GEARS")

    publish(json_path)


# ══════════════════════════════════════════════════════════════════════════════
# STEP 3c — PUBLISH TO THE DASHBOARD
# ══════════════════════════════════════════════════════════════════════════════

def publish(json_path):
    """
    Copies the finished JSON into DEPLOY_DIR under a dated filename and writes the
    manifest that index.html reads.

    Write order matters. The data file is staged under a temporary name and moved
    into place with os.replace (atomic on the same volume), and the manifest is
    written only afterwards. A browser therefore never sees a manifest pointing at
    a file that is still being written — on a live server it would otherwise be
    possible to fetch a truncated 8 MB JSON.
    """
    import json
    import os
    import re
    import shutil as _shutil

    if not DEPLOY_DIR.exists():
        print(f"  ⚠  DEPLOY_DIR does not exist: {DEPLOY_DIR}")
        print("     Skipping publish. Create the folder or fix DEPLOY_DIR, then re-run.")
        return

    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    generated = data.get("generated") or datetime.now().isoformat()
    date_part = generated[:10]
    data_name = f"{DATA_PREFIX}{date_part}.json"
    target    = DEPLOY_DIR / data_name
    staging   = DEPLOY_DIR / (data_name + ".tmp")

    _shutil.copyfile(json_path, staging)
    os.replace(staging, target)

    records = sum(len(v) for v in data.values() if isinstance(v, list))
    manifest = {"current": data_name, "generated": generated, "records": records}
    with open(DEPLOY_DIR / MANIFEST_NAME, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    print(f"\n  ✓ Published to {DEPLOY_DIR}")
    print(f"    {data_name} — {records} records")
    print(f"    {MANIFEST_NAME} → current = {data_name}")

    # Retention: keep the newest KEEP_VERSIONS dated files, delete the rest.
    # The pattern is deliberately strict so nothing else in the folder can match.
    pattern = re.compile(rf"^{re.escape(DATA_PREFIX)}\d{{4}}-\d{{2}}-\d{{2}}\.json$")
    versions = sorted((p for p in DEPLOY_DIR.glob(f"{DATA_PREFIX}*.json") if pattern.match(p.name)),
                      key=lambda p: p.name, reverse=True)
    for old in versions[KEEP_VERSIONS:]:
        old.unlink()
        print(f"    removed old version: {old.name}")

# ══════════════════════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════════════════════

def main():
    # This script prints ✓ / ⚠ / → throughout. Windows defaults stdout to cp1252 when
    # output is not a terminal, so a scheduled or redirected run would crash with
    # UnicodeEncodeError partway through — after files had already been written.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    username = keyring.get_password(SERVICE_NAME, "username")
    password = keyring.get_password(SERVICE_NAME, "password")
    if not username or not password:
        raise ValueError("Credentials not found. Run keyring setup first.")

    start = time.time()
    print("\n" + "="*55)
    print("  Vermont Grants Portal — Full Run (v2)")
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"  RUN_MODE: {RUN_MODE}  →  {GRANT_LIST.name}")
    print("="*55)

    run_exports(username, password)
    run_scrape(username, password)

    print("\n" + "="*55)
    print("  STEP 3 — Merge → grants_data.json")
    print("="*55)
    merge_json()

    elapsed = round(time.time() - start)
    mins, secs = divmod(elapsed, 60)
    print("\n" + "="*55)
    print(f"  All done in {mins}m {secs}s")
    print("="*55)


if __name__ == "__main__":
    main()
