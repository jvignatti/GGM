"""
master_scrape_v3.py — Vermont Grants Portal · v3 pipeline (Stages A, B, C)
=====================================================================
The v3 pipeline replaces Excel-export scraping with direct in-browser
scraping of the portal's own report grids. This file implements:
  Stage A: scraping the 7 "ReportBuilder" (Kendo grid) reports.
  Stage B: scraping the grant register (CustomSearch table#DocumentList
           grid) into v3/data/grant_register.csv — the join spine for
           the whole pipeline.
  Stage C: offline change detection — diffs a new register against a
           prior one, keyed on Document GUID, into
           v3/data/register_changes.json.
  (Stages C2, the status-report change feed, and D, the landing-page budget
   refresh, were removed 2026-11-11 on JC's decision: the 30-minute cycle
   diffs the reports against v3/data/snapshots/, and the Modification
   Summary carries every budget field. See docs/AUDIT-2026-11-11.md E10.)
  Stage G: offline build -> publish. Builds the dataset (schema 2,
           v3/docs/DATASET-CONTRACT.md) from the document and org
           stores, the cycle reports, the annual reports, the legacy
           FY19-FY24 file and the change log, and publishes
           v3/api/ggm_data_<date>_<time>.json + a gated manifest.json. 100%
           offline -- no browser, no CDP, no network, no login.

  Forced-API modes (2026-10-31, API-SPEC-2026-10-28.md):
    --deep   first deep pass: every document once, resumable
    --cycle  the 30-minute change-driven run (07:00-17:00 Mon-Fri)
    --annual Score Sheet + FAIN reports only

Stage A is READ-ONLY against the portal. The only two interactions it
performs are:
    1. Clicking the report's own "Search" button (button.btn-primary).
    2. Changing the grid's page-size dropdown (.k-pager-sizes), so all
       rows can be read without manual per-page clicking.
Stage B is likewise READ-ONLY: it clicks only the register's own Search
button and its own pagination buttons. No forms are submitted, nothing
is saved, nothing is downloaded, nothing is edited.

This script NEVER logs in and NEVER imports `keyring`. A human is
assumed to already be logged into a real Chrome window (MFA/step-up
auth is out of scope for automation). The ONLY supported way to run
this script is to attach to that already-logged-in browser over the
Chrome DevTools Protocol:

    py master_scrape_v3.py --cdp

If a CDP endpoint is not reachable at http://127.0.0.1:9222, the script
stops immediately and reports the failure. It never launches its own
browser and never attempts a login flow.

Invoices scrape, QTR reports scrape, and Financial Reimbursement form
scrape remain OUT OF SCOPE for this file (no stage letter assigned yet
— see the "not implemented yet" block near the bottom). Stage G (merge)
and publish are IMPLEMENTED below — Stage G reads the CSVs those future
stages would produce from wherever they already exist on disk today
(v3/data, or the production pipeline's read-only CSVs) so the
merge/publish/gating logic can be built and tested now.

VERIFIED FACTS about the ReportBuilder reports (recorded here so nobody
re-derives them by re-scraping and diffing):
  - The AOT reports (AOT MonitoringReporting 2025, AOT
    RequisitionClaimsInvoices 2025) match the Application Status Report
    in content (same keys, same statuses), BUT they are the only reports
    whose rows carry a documentGUID link (F-69). They are therefore the
    only source of invoice and QTR URLs and run whenever an invoice or
    QTR changed (URL_REPORTS). parse_kendo_grid keeps each row's link in
    a "Document URL" column.
  - The Application Status Report and SHSO Financial Report carry no
    document links.
"""

import argparse
import asyncio
import csv
import json
import os
import re
import shutil
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from bs4 import BeautifulSoup
from playwright.async_api import Page, async_playwright
from playwright.async_api import TimeoutError as PlaywrightTimeout

# ── CONFIG ───────────────────────────────────────────────────────────────
BASE_URL = "https://grants.vermont.gov"
# 127.0.0.1, NOT "localhost". Chrome binds --remote-debugging-port to IPv4 only,
# while "localhost" can resolve to IPv6 ::1 on Windows -- which fails with
# "connect ECONNREFUSED ::1:9222" even though the browser is running fine.
CDP_URL = "http://127.0.0.1:9222"

# Every path resolves from this file, never from a machine layout: the script must
# run unchanged on the operator's laptop and, later, on a server.
V3_ROOT = Path(__file__).resolve().parents[1]   # v3/
OUTPUT_DIR = V3_ROOT / "data"
LEGACY_JSON = OUTPUT_DIR / "legacy" / "old_gears_data.json"   # FY19-FY24, read-only, copied once

PAGE_TIMEOUT = 25_000   # ms — Playwright wait/locator timeout
NAV_PAUSE = 3.0          # seconds — settle time after navigation / Search
CONCURRENCY = 5          # reserved for later stages (B..G) — NOT used in Stage A.
                         # Stage A MUST run strictly sequentially, one report /
                         # one page at a time. The vendor's ReportBuilder pages
                         # misbehave when multiple report forms are driven at
                         # once. This is a hard requirement — do not parallelize
                         # Stage A regardless of CONCURRENCY's value.

# ReportBuilder (Kendo grid) reports, grouped by when they run.
# ⚠ The Organization Details Report is deliberately absent: it carries FEIN, DUNS
# and vendor IDs. The operator merges those by hand; the script never pulls it.
CYCLE_REPORTS = [   # every 30-minute cycle -- the change signal
    ("dad180e9-a932-440d-904b-88e342ae3eb3", "Application Status Report SHSO"),
    ("1f31100c-6611-4c5f-a611-1f90f7a2f734", "Status Report"),
    ("fd3132e6-4488-4dd1-959f-8a007e4d06d6", "SHSO Financial Report"),
    ("8f93cd85-22c7-485a-979f-07ecec53762d", "Supervisors Report"),
]
URL_REPORTS = [     # only when an invoice / QTR changed -- the only source of their URLs (F-69)
    ("e2cc3bec-e30d-46fb-a3ef-8f9dc254c6f5", "AOT RequisitionClaimsInvoices 2025"),
    ("e127fabb-2968-4ba7-8f08-2c1836922b92", "AOT MonitoringReporting 2025"),
]
ANNUAL_REPORTS = [  # once per fiscal-year review (D-22, D-24)
    ("ae3c2a8d-7ede-4053-b7c6-19dc6159ba0f", "DRE Score Sheet Report"),
    ("3c101543-3a80-46c2-9356-e3cc1653f219", "EE Score Sheet Report"),
    ("3ee2f11d-5181-4dd8-9657-6e90405b33ae", "TRCC-Education Score Sheet Report"),
    ("4fed20d1-7f88-456e-b49c-4375cb89c9da", "FAIN Report"),
]
# Columns dropped from a report before anything is returned or written.
REPORT_DROP_COLUMNS = {
    "FAIN Report": {"UEI/DUNS Number", "STARS Vendor Number", "Vision Vendor ID"},
}


# ── PURE PARSER (no I/O — testable offline against saved HTML dumps) ──────
class SessionExpired(Exception):
    """The portal redirected to its login page: the operator's session is gone."""


def _ensure_logged_in(page) -> None:
    if "IGXLogin" in (getattr(page, "url", "") or ""):
        raise SessionExpired(f"redirected to login ({page.url.split('?')[0]})")


def _absolute_url(href: str) -> str:
    """Portal anchors are relative ('../DocumentFramework?...' or '/Document...')."""
    href = href.strip()
    if href.startswith("http"):
        return href
    return BASE_URL + "/" + href.lstrip("./")


def check_aot_alignment(name: str, rows: list[dict]) -> None:
    """Fail loudly if an AOT report's cells landed under the wrong headers.
    Seen in the 2026-08-26 AOT MonitoringReporting extract: 'Organization' held
    the status and 'Status' held the year. A status is never a 4-digit year, and
    an organization name never starts like a document status."""
    for row in rows:
        status = str(row.get("Status", "")).strip()
        org = str(row.get("Organization", "")).strip()
        if re.fullmatch(r"\d{4}", status) or re.match(r"(Progress Report|Invoice|Payment)", org):
            raise ValueError(f"[{name}] column misalignment: Status={status!r} Organization={org!r} "
                             f"-- headers no longer match cells; refusing to map")


# Vendor defect, verified live 2026-11-01: the AOT MonitoringReporting grid's
# column TITLES are in a different order from its DATA (GEARS shows it this way
# on screen too). Relabel by position only when the titles arrive in exactly this
# known-wrong order; if the vendor fixes them, nothing is remapped and
# check_aot_alignment still guards the data.
VENDOR_HEADER_FIXES = {
    "AOT MonitoringReporting 2025": (
        ("Report Number", "Report Name", "Sub Code", "Organization", "Status", "Status Date"),
        ("Report Number", "Organization", "Report Name", "Status", "Sub Code", "Status Date"),
    ),
}


def correct_vendor_headers(name: str, rows: list[dict]) -> list[dict]:
    fix = VENDOR_HEADER_FIXES.get(name)
    if not fix or not rows:
        return rows
    wrong, right = fix
    if tuple(k for k in rows[0] if k != "Document URL") != wrong:
        return rows
    out = []
    for r in rows:
        fixed = {label: r[old] for old, label in zip(wrong, right)}
        fixed["Document URL"] = r.get("Document URL", "")
        out.append(fixed)
    return out


def drop_report_columns(name: str, rows: list[dict]) -> list[dict]:
    """Remove sensitive columns before a report leaves memory: the per-report
    list plus any header matching SENSITIVE_NAME_RE (UEI, EIN, DUNS, vendor IDs)."""
    drop = REPORT_DROP_COLUMNS.get(name, set())
    return [{k: v for k, v in r.items() if k not in drop and not SENSITIVE_NAME_RE.search(k)}
            for r in rows]


# Columns the pipeline reads from each report. A renamed or missing column must
# stop the run, never be read as blank: an empty Status would trigger ~1,900
# full reads, and an empty key would publish a dataset with no documents.
REQUIRED_COLUMNS = {
    "Application Status Report SHSO": ("Application ID", "Grantee", "Status", "Status Date"),
    "Status Report": ("Application ID", "Status"),
    "SHSO Financial Report": ("Document Name", "Grant Number"),
    "Supervisors Report": ("Document Name", "Funding Source"),
    "AOT RequisitionClaimsInvoices 2025": ("Invoice Number", "Status", "Document URL"),
    "AOT MonitoringReporting 2025": ("Report Number", "Status", "Document URL"),
}
REPORT_KEY_COLUMN = {"Application Status Report SHSO": "Application ID", "Status Report": "Application ID",
                     "AOT RequisitionClaimsInvoices 2025": "Invoice Number",
                     "AOT MonitoringReporting 2025": "Report Number"}
NONEMPTY_REPORTS = {"Application Status Report SHSO", "Status Report"}
REGISTER_HEADERS = ("Grant Number", "Organization", "Grant Name", "Status", "Sub Code", "Status Date")


def check_required_columns(name: str, headers: list[str], rows: list[dict]) -> None:
    if not rows and name in NONEMPTY_REPORTS:
        raise ValueError(f"[{name}] returned no rows -- refusing to treat GEARS as empty")
    if not rows:
        return
    for col in REQUIRED_COLUMNS.get(name, ()):
        if col not in headers:
            raise ValueError(f"[{name}] missing column '{col}' (got {headers!r}) -- the report changed")
    key = REPORT_KEY_COLUMN.get(name)
    if key and any(not str(r.get(key, "")).strip() for r in rows):
        raise ValueError(f"[{name}] blank '{key}' in some rows -- the report changed")


def check_register_headers(headers: list[str]) -> None:
    """The register parser reads cells by position, so its headers must be in order."""
    got = [h.lower() for h in headers[:len(REGISTER_HEADERS)]]
    if len(got) < len(REGISTER_HEADERS) or not all(
            g.startswith(want.lower()) for g, want in zip(got, REGISTER_HEADERS)):
        raise ValueError(f"register columns changed: expected {list(REGISTER_HEADERS)}, got {headers!r}")


def parse_kendo_grid(html: str) -> tuple[list[str], list[dict], int]:
    """Parse a ReportBuilder Kendo grid results page.

    Pure function: takes the full page HTML (or any HTML containing the
    grid) and returns:
        headers : list[str]  column headers, in DOM order
        rows    : list[dict] one dict per data row, keyed by header
        total   : int        total row count reported by the pager
                              (span.k-pager-info, e.g. "1 - 25 of 274 items")

    `total` may be larger than `len(rows)` when the grid is showing a
    partial page (e.g. page size 25 of a 274-row report) — callers use
    this to decide whether more paging/page-size work is needed.

    Raises ValueError if the grid, its header row, its data table, or the
    pager total cannot be found/parsed — callers should treat that as a
    hard failure rather than silently returning partial data.
    """
    soup = BeautifulSoup(html, "html.parser")

    grid = soup.select_one("div.k-grid")
    if grid is None:
        raise ValueError("parse_kendo_grid: no div.k-grid found in HTML")

    header_cells = grid.select("th")
    if not header_cells:
        raise ValueError("parse_kendo_grid: no header cells (th) found in div.k-grid")
    headers = [th.get_text(strip=True) for th in header_cells]

    table = grid.select_one("table.k-grid-table")
    if table is None:
        raise ValueError("parse_kendo_grid: no table.k-grid-table found in div.k-grid")

    rows: list[dict] = []
    for tr in table.find_all("tr"):
        cells = tr.find_all("td", recursive=False)
        if not cells:
            continue  # skip stray rows with no data cells (e.g. "no records" banner)
        values = [td.get_text(strip=True) for td in cells]
        link = tr.select_one("a[href*=documentGUID]")
        if len(values) != len(headers):
            raise ValueError(
                f"parse_kendo_grid: row has {len(values)} cells but there are "
                f"{len(headers)} headers — refusing to misalign data "
                f"(headers={headers!r}, row={values!r})"
            )
        row = dict(zip(headers, values))
        row["Document URL"] = _absolute_url(link.get("href", "")) if link else ""
        rows.append(row)

    pager = soup.select_one("span.k-pager-info")
    if pager is None:
        raise ValueError("parse_kendo_grid: no span.k-pager-info found — cannot determine total")
    pager_text = pager.get_text(strip=True)
    m = re.search(r"of\s+([\d,]+)\s+items", pager_text)
    if not m:
        raise ValueError(f"parse_kendo_grid: could not parse total out of pager text {pager_text!r}")
    total = int(m.group(1).replace(",", ""))

    return headers, rows, total


# ── LIVE SCRAPING (Playwright, async) ──────────────────────────────────────
async def get_first_row_text(page: Page) -> str:
    """Return the visible text of the grid's first data row, or '' if there is none."""
    try:
        row = page.locator("table.k-grid-table tr").first
        if await row.count() == 0:
            return ""
        return await row.inner_text()
    except Exception:
        return ""


async def get_row_count(page: Page) -> int:
    try:
        return await page.locator("table.k-grid-table tr").count()
    except Exception:
        return -1


async def wait_for_grid_change(
    page: Page, prev_text: str, prev_count: int, timeout_ms: int = PAGE_TIMEOUT
) -> None:
    """Poll until the grid's data actually changes: either the row COUNT
    changes (a page-size change, where the first row's content is
    typically unchanged since sort order is unaffected) or the first
    row's TEXT changes (a next-page click, where row count may be
    identical but the content is different).

    ⚠ PAGING TRAP: Kendo's pagination controls flip their "active" class
    BEFORE the AJAX row swap completes. Waiting on an active-class change,
    or on page.wait_for_load_state("networkidle") alone, produces a
    confidently-wrong read of stale rows. The only reliable signal is the
    DATA itself changing, so this polls the actual grid content (both row
    count and first-row text — checking text alone misses page-size
    changes where row 0 stays identical and only the row count grows).
    """
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        cur_count = await get_row_count(page)
        cur_text = await get_first_row_text(page)
        # -1 = the count could not be read (grid detached mid-redraw): not a change (review F-08)
        if (cur_count >= 0 and cur_count != prev_count) or (cur_text and cur_text != prev_text):
            return
        await asyncio.sleep(0.25)
    raise TimeoutError(
        f"wait_for_grid_change: grid did not change within {timeout_ms}ms "
        f"(prev_count={prev_count}, prev_text={prev_text!r})"
    )


async def run_search(page: Page) -> None:
    """Click the report's own Search button and wait for the grid to appear.

    Before Search is clicked, the ReportBuilder page has no div.k-grid /
    span.k-pager-info in the DOM at all (verified against saved dumps) —
    the grid is created fresh by the AJAX call Search triggers. So the
    correct wait here is simply "the pager info now exists", not a
    before/after text diff (there is no "before" row to diff against).
    """
    search_btn = page.locator("button.btn-primary", has_text="Search").first
    await search_btn.wait_for(state="visible", timeout=PAGE_TIMEOUT)
    await search_btn.click()
    await page.wait_for_selector("span.k-pager-info", timeout=PAGE_TIMEOUT)
    await asyncio.sleep(NAV_PAUSE)


async def set_page_size(page: Page, size) -> int:
    """Change the grid's page size ("changing the page-size dropdown").

    `size` is an int (e.g. 100) or the string "all" for every row.

    The underlying <select> in .k-pager-sizes is `display:none` — Kendo
    replaces it with a styled k-picker/k-dropdownlist widget whose popup
    list is VIRTUALIZED (DOM nodes are recycled as the list scrolls).
    Live testing against the real portal showed that a simulated click on
    that popup is flaky/nondeterministic: Playwright resolves the "All"
    option correctly by accessible name, but by the time the click lands
    the recycled DOM node may represent a different row ("element is not
    stable" / wrong item clicked / silent no-op).

    Instead this calls the Kendo Grid's own dataSource.pageSize(), which
    is the exact same call the dropdown's internal change handler makes —
    the resulting grid/pager state is identical to a user picking that
    size from the dropdown, just reached deterministically instead of via
    a flaky simulated click on a virtualized popup. This is still limited
    to the one permitted control (the page-size dropdown) and touches no
    other page state.
    """
    grid_id = await page.evaluate("() => document.querySelector('div.k-grid').id")
    new_size = await page.evaluate(
        """([gridId, size]) => {
            const g = window.jQuery('#' + gridId).data('kendoGrid');
            const target = (size === 'all') ? g.dataSource.total() : size;
            g.dataSource.pageSize(target);
            return g.dataSource.pageSize();
        }""",
        [grid_id, size],
    )
    return new_size


async def click_next_page(page: Page) -> bool:
    """Click the pager's "next page" button. Returns False if it is disabled/absent."""
    next_btn = page.locator("button[title='Go to the next page']").first
    if await next_btn.count() == 0:
        return False
    if await next_btn.get_attribute("aria-disabled") == "true":
        return False
    await next_btn.click()
    return True


async def _scrape_report_raw(page: Page, guid: str, name: str) -> list[dict]:
    """Scrape one ReportBuilder report to completion (all rows, verified against the pager total)."""
    url = f"{BASE_URL}/ReportBuilder/Report?stringGUID={guid}"
    print(f"[{name}] navigating -> {url}")
    await page.goto(url, timeout=PAGE_TIMEOUT)
    _ensure_logged_in(page)
    await asyncio.sleep(NAV_PAUSE)

    await run_search(page)

    html = await page.content()
    headers, rows, total = parse_kendo_grid(html)
    print(f"[{name}] after Search: {len(rows)} row(s) parsed, pager total={total}")

    if len(rows) >= total:
        _assert_total(name, rows, total)
        return rows

    # Strategy: try page size "All" first.
    prev_first = await get_first_row_text(page)
    prev_count = await get_row_count(page)
    try:
        await set_page_size(page, "all")
        await wait_for_grid_change(page, prev_first, prev_count, timeout_ms=PAGE_TIMEOUT)
        html = await page.content()
        headers, rows, total = parse_kendo_grid(html)
        print(f"[{name}] after page-size=All: {len(rows)} row(s) parsed, pager total={total}")
    except Exception as exc:
        print(f"[{name}] page-size=All did not work cleanly ({exc}); falling back to page-size=100 paging")
        rows = []

    if len(rows) == total:
        _assert_total(name, rows, total)
        return rows

    # Fallback: page size 100, iterate pages until the running total matches the pager total.
    print(f"[{name}] paging with page-size=100 (All gave {len(rows)}/{total} rows)")
    prev_first = await get_first_row_text(page)
    prev_count = await get_row_count(page)
    await set_page_size(page, 100)
    await wait_for_grid_change(page, prev_first, prev_count, timeout_ms=PAGE_TIMEOUT)

    all_rows: list[dict] = []
    page_num = 1
    while True:
        html = await page.content()
        headers, page_rows, total = parse_kendo_grid(html)
        all_rows.extend(page_rows)
        print(f"[{name}] page {page_num}: +{len(page_rows)} row(s), running total {len(all_rows)}/{total}")

        if len(all_rows) >= total:
            break

        prev_first = await get_first_row_text(page)
        prev_count = await get_row_count(page)
        advanced = await click_next_page(page)
        if not advanced:
            raise RuntimeError(
                f"[{name}] pager's next-page button is disabled/missing but only "
                f"{len(all_rows)}/{total} rows have been collected"
            )
        await wait_for_grid_change(page, prev_first, prev_count, timeout_ms=PAGE_TIMEOUT)
        page_num += 1

    _assert_total(name, all_rows, total)
    return all_rows


async def scrape_report(page: Page, guid: str, name: str) -> list[dict]:
    """Scrape one report, then guard it: AOT column alignment, sensitive columns dropped."""
    rows = correct_vendor_headers(name, await _scrape_report_raw(page, guid, name))
    check_required_columns(name, list(rows[0]) if rows else [], rows)
    if name in {n for _, n in URL_REPORTS}:
        check_aot_alignment(name, rows)
    return drop_report_columns(name, rows)


def _assert_total(name: str, rows: list[dict], total: int) -> None:
    if len(rows) != total:
        raise RuntimeError(
            f"[{name}] FINAL ROW-COUNT MISMATCH: parsed {len(rows)} rows but pager total says {total}"
        )


def write_csv(name: str, rows: list[dict]) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUTPUT_DIR / f"{name}.csv"
    headers = list(rows[0].keys()) if rows else []
    tmp = out_path.with_name(f".{out_path.name}.{os.getpid()}.tmp")   # atomic: no half-written report (F-17)
    with tmp.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp, out_path)
    return out_path


async def run_stage_a(page: Page, reports: list[tuple[str, str]]) -> dict[str, list[dict]]:
    """Scrape the given ReportBuilder reports, STRICTLY SEQUENTIALLY, one page at a time.

    Failures are collected (not raised inline) and ALL failed reports are
    retried once at the very end, per spec.
    """
    results: dict[str, list[dict]] = {}
    failed: list[tuple[str, str]] = []

    for guid, name in reports:
        try:
            results[name] = await scrape_report(page, guid, name)
        except Exception as exc:
            print(f"[{name}] FAILED: {exc}")
            failed.append((guid, name))

    if failed:
        print(f"\n=== Retrying {len(failed)} failed report(s): {[n for _, n in failed]} ===")
        still_failed: list[str] = []
        for guid, name in failed:
            try:
                results[name] = await scrape_report(page, guid, name)
                print(f"[{name}] retry SUCCEEDED")
            except Exception as exc:
                print(f"[{name}] retry FAILED: {exc}")
                still_failed.append(name)
        if still_failed:
            print(f"\n=== FINAL: {len(still_failed)} report(s) failed after retry: {still_failed} ===")
        else:
            print("\n=== All previously-failed reports succeeded on retry ===")

    print()
    for name, rows in results.items():
        out_path = write_csv(name, rows)
        print(f"[{name}] wrote {len(rows)} row(s) -> {out_path}")

    return results


# ═══════════════════════════════════════════════════════════════════════════
# STAGE B — grant register (CustomSearch table#DocumentList)
# ═══════════════════════════════════════════════════════════════════════════
# NOT a Kendo grid — plain HTML table. Stage A's Kendo helpers
# (parse_kendo_grid, set_page_size, wait_for_grid_change, etc.) do NOT
# apply here; this stage has its own parser and its own pagination logic.

REGISTER_SEARCH_ID = "b484ec9e-ea0c-4acc-a6b6-b34955603b4e"
REGISTER_URL = f"{BASE_URL}/CustomSearch?searchID={REGISTER_SEARCH_ID}"

REGISTER_COLUMNS = [
    "Grant Number", "Organization", "Grant Name", "Status", "Sub Code",
    "Status Date", "Landing Page", "Document GUID", "Org GUID",
    "Project Title", "Org Page",
]


# ── PURE PARSER (no I/O — testable offline against saved HTML dumps) ──────
def parse_register_page(html: str) -> list[dict]:
    """Parse one page of the grant register (CustomSearch table#DocumentList).

    Pure function; returns a list of dicts, one per row, with these 11 keys
    (in order): Grant Number, Organization, Grant Name, Status, Sub Code,
    Status Date, Landing Page, Document GUID, Org GUID, Project Title,
    Org Page.

    Scoped strictly to table#DocumentList — this naturally excludes the
    navbar's "recent documents" dropdown (ul.nav.navbar-nav li ...), which
    also contains documentGUID anchors but lives outside this table and is
    never selected here.

    ⚠ The Grant Number <td> contains hidden <span> siblings
    (ObjectGUID, TooltipValue, OrgGuid) alongside the visible
    <a class="documentIdentifier">. A naive td.get_text() concatenates the
    grant number with the GUIDs. This reads each hidden span's value FIRST
    (matched by the tail of its `name` attribute), decomposes all of them,
    and only then reads the Grant Number from the anchor's own text.

    Grant Number / Organization are read with `.get_text().strip()` (not
    get_text(strip=True)) so that only the leading/trailing whitespace of
    the whole value is stripped — some grant numbers contain a legitimate
    internal space (e.g. "EDUC-2025-Vergennes -00016-GR1900-1") that must
    never be collapsed.

    Raises ValueError if table#DocumentList cannot be found.
    """
    soup = BeautifulSoup(html, "html.parser")

    table = soup.select_one("table#DocumentList")
    if table is None:
        raise ValueError("parse_register_page: no table#DocumentList found in HTML")
    check_register_headers([" ".join(th.get_text(" ", strip=True).split()) for th in table.find_all("th")])

    rows: list[dict] = []
    for tr in table.find_all("tr"):
        cells = tr.find_all("td", recursive=False)
        if len(cells) < 6:
            continue  # header row / empty-state row / stray row with no data cells

        # Grant Number cell: pull hidden-span values out FIRST (by name
        # suffix), then decompose them so nothing downstream can
        # accidentally concatenate their text with visible cell text.
        grant_td = cells[0]
        hidden_spans = grant_td.select("span[hidden]")
        document_guid = ""
        raw_tooltip = ""
        org_guid = ""
        for span in hidden_spans:
            span_name = span.get("name", "")
            text = span.get_text().strip()
            if span_name.endswith(".ObjectGUID"):
                document_guid = text
            elif span_name.endswith(".TooltipValue"):
                raw_tooltip = text
            elif span_name.endswith(".OrgGuid"):
                org_guid = text
        for span in hidden_spans:
            span.decompose()

        anchor = grant_td.select_one("a.documentIdentifier")
        if anchor is None:
            continue  # defensive: not a real data row if there's no grant-number link
        grant_number = anchor.get_text().strip()
        href = anchor.get("href", "")
        landing_page = f"{BASE_URL}{href}" if href else ""

        # Organization cell is also an anchor.
        org_td = cells[1]
        org_anchor = org_td.select_one("a")
        organization = (org_anchor.get_text().strip() if org_anchor is not None
                         else org_td.get_text().strip())
        org_href = org_anchor.get("href", "") if org_anchor is not None else ""
        org_page = f"{BASE_URL}{org_href}" if org_href else ""

        grant_name = cells[2].get_text().strip()
        status = cells[3].get_text().strip()
        sub_code = cells[4].get_text().strip()
        status_date = cells[5].get_text().strip()

        project_title = re.sub(r"^Project Title:\s*", "", raw_tooltip, flags=re.IGNORECASE)
        project_title = re.sub(r"\s+", " ", project_title).strip()

        rows.append({
            "Grant Number": grant_number,
            "Organization": organization,
            "Grant Name": grant_name,
            "Status": status,
            "Sub Code": sub_code,
            "Status Date": status_date,
            "Landing Page": landing_page,
            "Document GUID": document_guid,
            "Org GUID": org_guid,
            "Project Title": project_title,
            "Org Page": org_page,
        })

    return rows


# ── LIVE SCRAPING (Playwright, async) ──────────────────────────────────────
async def run_register_search(page: Page) -> None:
    """Click the register's own Search button and wait for results to load.

    Same single-button interaction Stage A performs on ReportBuilder pages,
    but this grid is plain HTML (table#DocumentList) — there is no
    span.k-pager-info here, so the wait target is a data row instead.
    """
    search_btn = page.locator("button.btn-primary", has_text="Search").first
    await search_btn.wait_for(state="visible", timeout=PAGE_TIMEOUT)
    await search_btn.click()
    await page.wait_for_selector("table#DocumentList a.documentIdentifier", timeout=PAGE_TIMEOUT)
    await asyncio.sleep(NAV_PAUSE)


async def get_register_first_row_key(page: Page) -> str:
    """Return the Grant Number anchor text of the first data row, or '' if none."""
    try:
        anchor = page.locator("table#DocumentList a.documentIdentifier").first
        if await anchor.count() == 0:
            return ""
        return await anchor.inner_text()
    except Exception:
        return ""


async def get_register_row_count(page: Page) -> int:
    try:
        return await page.locator("table#DocumentList a.documentIdentifier").count()
    except Exception:
        return -1


async def wait_for_register_page_change(
    page: Page, prev_key: str, prev_count: int, timeout_ms: int = PAGE_TIMEOUT
) -> None:
    """Poll until table#DocumentList's data actually changes.

    ⚠ PAGING TRAP (same failure mode as Stage A, confirmed live on this
    grid too): a pagination button gains class="active" BEFORE the AJAX
    row swap lands. Waiting on `.active`, or on networkidle alone, silently
    captures the PREVIOUS page's rows and reports success. The only
    reliable signal is the DATA itself changing, so this polls the actual
    first-row Grant Number text and the row count.
    """
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        cur_count = await get_register_row_count(page)
        cur_key = await get_register_first_row_key(page)
        if (cur_count >= 0 and cur_count != prev_count) or (cur_key and cur_key != prev_key):   # F-08
            return
        await asyncio.sleep(0.25)
    raise TimeoutError(
        f"wait_for_register_page_change: table#DocumentList did not change within "
        f"{timeout_ms}ms (prev_count={prev_count}, prev_key={prev_key!r})"
    )


async def get_register_page_count(page: Page) -> int:
    """Derive total page count from the pagination buttons.

    Do NOT hardcode this — the register's row count (and therefore its
    page count) grows over time as new applications are filed.
    """
    count = await page.locator("div.pagination button[alt^='Page ']").count()
    return count if count > 0 else 1


async def run_stage_b(page: Page) -> list[dict]:
    """Scrape the grant register to completion and write v3/data/grant_register.csv.

    Fixed 50 rows/page, page-number-button pagination (not Kendo). See
    parse_register_page() for row-level parsing and
    wait_for_register_page_change() for why the pager's `.active` class
    cannot be trusted for advancing.
    """
    print(f"[Register] navigating -> {REGISTER_URL}")
    await page.goto(REGISTER_URL, timeout=PAGE_TIMEOUT)
    _ensure_logged_in(page)
    await asyncio.sleep(NAV_PAUSE)

    await run_register_search(page)

    page_count = await get_register_page_count(page)
    print(f"[Register] pagination reports {page_count} page(s)")

    all_rows: list[dict] = []
    html = await page.content()
    page_rows = parse_register_page(html)
    all_rows.extend(page_rows)
    print(f"[Register] page 1/{page_count}: +{len(page_rows)} row(s), running total {len(all_rows)}")

    for page_num in range(2, page_count + 1):
        prev_key = await get_register_first_row_key(page)
        prev_count = await get_register_row_count(page)
        btn = page.locator(f"div.pagination button[alt='Page {page_num}']").first
        if await btn.count() == 0:
            raise RuntimeError(f"[Register] pagination button for page {page_num} not found")
        await btn.click()
        await wait_for_register_page_change(page, prev_key, prev_count, timeout_ms=PAGE_TIMEOUT)
        html = await page.content()
        page_rows = parse_register_page(html)
        all_rows.extend(page_rows)
        print(f"[Register] page {page_num}/{page_count}: +{len(page_rows)} row(s), running total {len(all_rows)}")

    # De-duplicate on Grant Number. If any duplicates are found, that means
    # pages overlapped (the exact paging-trap symptom) -- raise rather than
    # silently dropping rows.
    deduped: dict[str, dict] = {}
    for row in all_rows:
        deduped.setdefault(row["Grant Number"], row)
    unique_rows = list(deduped.values())

    if len(unique_rows) != len(all_rows):
        raise RuntimeError(
            f"[Register] {len(all_rows)} row(s) collected across {page_count} page(s) but only "
            f"{len(unique_rows)} unique Grant Number(s) -- pages likely overlapped. "
            f"Refusing to silently drop duplicates."
        )
    print(f"[Register] {len(unique_rows)} unique row(s) confirmed across {page_count} page(s) (no overlap)")

    with_landing = sum(1 for r in unique_rows if r["Landing Page"])
    with_guid = sum(1 for r in unique_rows if r["Document GUID"])
    print(f"[Register] {with_landing}/{len(unique_rows)} row(s) have a Landing Page, "
          f"{with_guid}/{len(unique_rows)} have a Document GUID")

    out_path = write_csv("grant_register", unique_rows)
    print(f"[Register] wrote {len(unique_rows)} row(s) -> {out_path}")

    return unique_rows


# ═══════════════════════════════════════════════════════════════════════════
# STAGE C — change detection (offline, pure function)
# ═══════════════════════════════════════════════════════════════════════════
AMENDMENT_RE = re.compile(r"-(?:GR|LU|MU)\d+-\d+$", re.IGNORECASE)


def is_amendment(grant_number: str) -> bool:
    """Labelling-only helper: True if `grant_number` LOOKS like an amendment
    (e.g. "...-GR2007-1"). This is NOT how Stage C detects changes -- that
    is done purely by diffing Document GUIDs (see run_stage_c). This exists
    only so callers can label a 'renamed' row as an amendment for reporting.

    Must match LU as well as GR/MU -- there are 15 LU grants in the
    register and matching only GR|MU would silently miss amendments on all
    of them.
    """
    return bool(AMENDMENT_RE.search(grant_number.strip()))


def run_stage_c(new_rows: list[dict], prior_csv_path) -> dict:
    """Diff `new_rows` (this run's register) against the register previously
    written to `prior_csv_path`, keyed on Document GUID -- never on Grant
    Number.

    Why GUID and not Grant Number: a grant's Grant Number mutates twice in
    its life -- on signature (...-00001 -> ...-00001-GR2031) and on
    amendment (...-GR2007 -> ...-GR2007-1). Document GUID stays identical
    across both renames (verified: all 7 FY2026 amendments kept an
    identical Document GUID across the rename, and 0 of 114 GUIDs ever
    disappeared). Diffing on Grant Number would manufacture phantom
    duplicates; diffing on GUID correctly reconciles these as updates.

    Pure function -- does no I/O of its own except reading `prior_csv_path`
    (writing register_changes.json is the caller's job; see
    write_register_changes()).

    Returns a dict with an ISO-8601 UTC `timestamp` and four lists:
        new_grants     -- GUID absent from the prior register
        renamed        -- GUID present, Grant Number changed (this is how
                           an amendment or execution-signature is detected)
        status_changed -- GUID present, Grant Number unchanged, Status changed
        unchanged      -- GUID present, Grant Number and Status unchanged

    If there is no prior register (prior_csv_path does not exist), every
    row in `new_rows` is reported as new_grants, and `prior_register_found`
    is False, rather than raising.
    """
    prior_csv_path = Path(prior_csv_path)
    timestamp = datetime.now(timezone.utc).isoformat()

    if not prior_csv_path.exists():
        return {
            "timestamp": timestamp,
            "prior_register": str(prior_csv_path),
            "prior_register_found": False,
            "note": (
                f"No prior register found at {prior_csv_path}; treating all "
                f"{len(new_rows)} row(s) as new_grants."
            ),
            "new_grants": list(new_rows),
            "renamed": [],
            "status_changed": [],
            "unchanged": [],
        }

    with prior_csv_path.open("r", newline="", encoding="utf-8") as f:
        prior_rows = list(csv.DictReader(f))
    prior_by_guid = {
        row["Document GUID"]: row for row in prior_rows if row.get("Document GUID")
    }

    new_grants: list[dict] = []
    renamed: list[dict] = []
    status_changed: list[dict] = []
    unchanged: list[dict] = []

    for row in new_rows:
        guid = row.get("Document GUID", "")
        if not guid or guid not in prior_by_guid:
            new_grants.append(row)
            continue

        prior_row = prior_by_guid[guid]
        prior_gn = prior_row.get("Grant Number", "").strip()
        new_gn = row.get("Grant Number", "").strip()
        prior_status = prior_row.get("Status", "").strip()
        new_status = row.get("Status", "").strip()

        if prior_gn != new_gn:
            renamed.append({
                "Document GUID": guid,
                "prior_grant_number": prior_gn,
                "new_grant_number": new_gn,
                "prior_status": prior_status,
                "new_status": new_status,
                "is_amendment": is_amendment(new_gn),
            })
        elif prior_status != new_status:
            status_changed.append({
                "Document GUID": guid,
                "Grant Number": new_gn,
                "prior_status": prior_status,
                "new_status": new_status,
            })
        else:
            unchanged.append(row)

    return {
        "timestamp": timestamp,
        "prior_register": str(prior_csv_path),
        "prior_register_found": True,
        "new_grants": new_grants,
        "renamed": renamed,
        "status_changed": status_changed,
        "unchanged": unchanged,
    }


def write_register_changes(result: dict) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUTPUT_DIR / "register_changes.json"
    with out_path.open("w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    return out_path


# ═══════════════════════════════════════════════════════════════════════════
# DOCUMENT KIND — from the Application ID text (used by the cycle and Stage G)
# ═══════════════════════════════════════════════════════════════════════════
# Stages C2 (status-report change feed) and D (landing-page budget refresh) lived
# here until 2026-11-11; removed on JC's decision (docs/AUDIT-2026-11-11.md E10).

def classify_kind(application_id: str) -> str:
    """invoice | qtr | grant, from the Application ID text alone.

    Checked in this order because an invoice ID can itself contain "QTR"-
    adjacent text in some grant name segments -- '-INV-' is the more
    specific/reliable signal and is always checked first.
    """
    upper = (application_id or "").upper()
    if "-INV-" in upper:
        return "invoice"
    if "QTR" in upper:
        return "qtr"
    return "grant"


# ═══════════════════════════════════════════════════════════════════════════
# DOCUMENT PARSERS — pure functions over one document page's HTML
# ═══════════════════════════════════════════════════════════════════════════
# One page per job, verified live 2026-10-28 (API-SPEC D-19..D-23):
#   Modification Summary  -> every saved field of the document, one block per form
#   Status History        -> every status step with time, person, notes
#   Attachment Repository -> COUNT ONLY; file names are never read
#   Organization page     -> name / phone / address (never the Details Report)
#   Insurance page        -> policy amounts and dates; uploaded files never read
# The session-scoped pages carry the open document's number in
# #docAuxNavTopperLink; every parser returns it as "doc" for the name check.

INSURANCE_POLICIES = {   # type -> (amount alias, effective alias, expiration alias)
    "Each_Occurence": ("Amount_Each_Occurence", "PolicyEffective_Each_Occurence", "PolicyExpiration_Each_Occurence"),
    "General_Aggregate": ("Amount_General_Aggregate", "PolicyEffective_General_Aggregate", "PolicyExpiration_General_Aggregate"),
    "Products": ("Amount_Products", "PolicyEffective_Products", "PolicyExpiration_Products"),
    "Personal": ("Amount_Personal", "PolicyEffective_Personal", "PolicyExpiration_Personal"),
    "Auto": ("Amount_Auto", "PolicyEffective_Auto", "PolicyExpiration_Auto"),
    "WC": ("AmountWC", "PolicyEffectiveWC", "PolicyExpiresWC"),
}
ORG_PAGE_FIELDS = {"name": "Org_Name", "phone": "Org_Phone", "address": "Org_Address",
                   "address2": "Org_Address2", "city": "Org_City", "zip": "Org_ZipCode"}


def _doc_number(soup: BeautifulSoup) -> str:
    top = soup.find(id="docAuxNavTopperLink")
    return top.get_text(strip=True) if top else ""


def _int(text: str) -> int:
    text = text.strip()
    return int(text) if text.isdigit() else 0


def parse_mod_summary(html: str) -> dict:
    """{"doc", "blocks": [{"saved", "fields": [{"name","value","f","r","s","p"}]}]}.
    `value` is Version B (the current saved value); `saved` is the block's
    'On: <timestamp>' -- when that form was last saved."""
    soup = BeautifulSoup(html, "html.parser")
    blocks = []
    for panel in soup.select("div.panel"):
        table = panel.find("table")
        if table is None:
            continue
        on = panel.find("span", string=re.compile(r"^\s*On:"))
        saved = on.get_text(strip=True)[3:].strip() if on else ""
        fields = []
        for tr in table.select("tbody tr"):
            cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            if len(cells) < 8:
                continue
            fields.append({"name": cells[0], "value": cells[2],
                           "f": _int(cells[4]), "r": _int(cells[5]), "s": _int(cells[6]), "p": _int(cells[7])})
        blocks.append({"saved": saved, "fields": fields})
    return {"doc": _doc_number(soup), "blocks": blocks}


def fields_to_dict(blocks: list[dict]) -> dict:
    """Flatten blocks to {name: value}. A name that repeats across rows (r > 1)
    becomes a list in row order -- e.g. a QTR's per-measure CurrentTotal."""
    rows: dict[str, list[tuple[int, str]]] = {}
    for block in blocks:
        for fld in block["fields"]:
            rows.setdefault(fld["name"], []).append((fld["r"], fld["value"]))
    out: dict = {}
    for name, vals in rows.items():
        out[name] = vals[0][1] if len(vals) == 1 else [v for _, v in sorted(vals, key=lambda x: x[0])]
    return out


def parse_status_history(html: str) -> dict:
    """{"doc", "steps": [{"seq","status","at","person","notes"}]} from
    table#DocumentProcessStepList (Status | Date/Time | Person | Notes)."""
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", id="DocumentProcessStepList")
    steps = []
    if table is not None:
        for tr in table.select("tbody tr"):
            cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            if len(cells) < 3:
                continue
            steps.append({"seq": len(steps) + 1, "status": cells[0], "at": cells[1],
                          "person": cells[2], "notes": cells[3] if len(cells) > 3 else ""})
    return {"doc": _doc_number(soup), "steps": steps}


def count_attachments(html: str) -> dict:
    """{"doc", "count"} -- data rows only. Names and links are never read."""
    soup = BeautifulSoup(html, "html.parser")
    # an empty table shows one "No records" row spanning every column: not an attachment (F-17)
    count = sum(1 for table in soup.find_all("table") for tr in table.select("tbody tr")
                if tr.find("td") and not (len(tr.find_all("td")) == 1 and tr.find("td").get("colspan")))
    return {"doc": _doc_number(soup), "count": count}


def parse_org_page(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    out = {}
    for key, elem_id in ORG_PAGE_FIELDS.items():
        el = soup.find(id=elem_id)
        out[key] = (el.get("value") or "").strip() if el else ""
    return out


def _alias_value(soup: BeautifulSoup, alias: str) -> str:
    el = soup.find(attrs={"data-igx-alias": alias})
    if el is None:
        return ""
    return (el.get("data-igx-saved") or el.get("value") or "").strip()


def _alias_checked(soup: BeautifulSoup, alias: str) -> Optional[bool]:
    """A checkbox's state from the page HTML (the `checked` attribute); None when the field is absent."""
    el = soup.find(attrs={"data-igx-alias": alias})
    return None if el is None else el.has_attr("checked")


def parse_insurance(html: str) -> dict:
    """{"year", "vlct", "policies": [{"type","amount","effective","expires"}]}. Only the
    fields named in INSURANCE_POLICIES and the Yes_VLCT box are read; the Insurance /
    WCWaiver upload inputs are never touched. `vlct` = the organization checked "insurance
    through the Vermont League of Cities & Towns" (None when the page has no such box)."""
    soup = BeautifulSoup(html, "html.parser")
    policies = []
    for ptype, (amount, effective, expires) in INSURANCE_POLICIES.items():
        policies.append({"type": ptype, "amount": _alias_value(soup, amount),
                         "effective": _alias_value(soup, effective),
                         "expires": _alias_value(soup, expires)})
    return {"year": _alias_value(soup, "Year"), "vlct": _alias_checked(soup, "Yes_VLCT"), "policies": policies}


# ═══════════════════════════════════════════════════════════════════════════
# SENSITIVE FILTER — applied as each page is read, before anything is stored
# ═══════════════════════════════════════════════════════════════════════════
# Operator decision 2026-10-28: never keep the names, titles and hourly rates on
# the application salary forms, nor UEI / EIN / FEIN / DUNS / vendor IDs.
# Category totals stay. Field names seen live: txtUEINumber, GranteeIdentifierUEI,
# EUINumber (invoices), VendorNumber.
# Case-sensitive on purpose: "EIN" must not match words like "Reimbursement".
SENSITIVE_NAME_RE = re.compile(r"UEI|EUI|FEIN|EIN(?![a-z])|DUNS|Duns|[Vv]endor")
# A salary form is recognised by its per-person rate field; in that block only
# totals survive (e.g. FICATotal, Grand Total, lblFedSalaries).
SALARY_BLOCK_MARKER = "HourlyRate"
# 2026-11-11: the EDUC application's personnel table (PersonName / PersonTitle, and
# the EE/DRE variants PersonNameOP, PersonTitleDUI, HourlyRateDRE) sits in a block
# with no bare HourlyRate field, so the marker rule alone let 89 grants publish
# staff names. These names go in every block, at read time and again at publish.
# Aggregates (HourlyRateTotal, PersonnelTotalOP) stay.
SALARY_PERSON_RE = re.compile(r"^Person(Name|Title)|^HourlyRate(?!Total)")


def _keep_salary_field(name: str) -> bool:
    return "Total" in name or name.startswith("lbl")


def _is_sensitive_name(name: str) -> bool:
    return bool(SENSITIVE_NAME_RE.search(name) or SALARY_PERSON_RE.search(name))


def drop_sensitive(blocks: list[dict]) -> list[dict]:
    out = []
    for block in blocks:
        salary_block = any(f["name"] == SALARY_BLOCK_MARKER for f in block["fields"])
        fields = [f for f in block["fields"] if not _is_sensitive_name(f["name"])]
        if salary_block:
            fields = [f for f in fields if _keep_salary_field(f["name"])]
        out.append({**block, "fields": fields})
    return out


# ═══════════════════════════════════════════════════════════════════════════
# DOCUMENT FETCH — open one document and read the pages its pull calls for
# ═══════════════════════════════════════════════════════════════════════════
# >>> ONE DOCUMENT AT A TIME <<<  (D-17)
# Status History, Modification Summary and Attachments carry no documentGUID:
# they render whichever document the session opened last. So: open the
# landing page (sets the session's document), read the pages straight after,
# and keep a page only if #docAuxNavTopperLink names the document we opened.
# A mismatch discards the whole document; it is retried once, then left for
# the next cycle. Replaces SHSO/scripts/_probe/hist_cdp.py and fr_cdp.py.
# The script only reads: the Modification Summary's SaveReview form is never
# submitted.

DOC_SETTLE = 1.5   # seconds after each navigation, as in the live probes
SESSION_PAGES = {
    "history": "/DocumentFramework/DocumentStatusHistory",
    "modsum": "/DocumentFramework/DocumentModificationSummary",
    "attachments": "/DocumentFramework/DocumentAttachments",
}
ORG_PAGE_URL = BASE_URL + "/Organization/Index?keyID={guid}&sym=A0DA938A-3AB2-40A8-93A2-BAFC33FD51F3"
INSURANCE_URL = (BASE_URL + "/DocumentFramework/OrganizationDetails?omnGUID=d5ce192e-6b43-4903-9d80-82161032558e"
                 "&pgeGUID=154011be-4e7b-44cf-935c-dcbb6cdfb168&sym=a0da938a-3ab2-40a8-93a2-bafc33fd51f3&keyID={guid}")


GEARS_ERROR_PATH = "/ErrorHandler"
# live markup: <strong>Error ID: </strong><span id="errID">d1d88a96-…</span>
ERROR_ID_RE = re.compile(r"Error ID:(?:\s|<[^>]*>)*([0-9a-fA-F-]{36})")
BLOCKED_RETRY_DAYS = 0      # D-34 (2026-12-04): every blocked document is retried on every run -- a weekly wait
                            # showed documents GEARS had already cleared as blocked for up to 7 days
BLOCKED_RETRY_PER_CYCLE = None   # D-34 (2026-12-04): every blocked document due this week, no cap


# -- Run log (D-32) ----------------------------------------------------------
# Every run leaves a record in v3/data/runs/ (git-ignored with the rest of data/): who ran it, when, what it
# read in GEARS, what it changed and what it published. No git, tool or session identifier is recorded.
RUNS_DIR = OUTPUT_DIR / "runs"
RUN: dict = {}


def start_run(mode: str) -> dict:
    now = datetime.now(timezone.utc)
    RUN.clear()
    RUN.update({"id": "run-" + now.strftime("%Y%m%dT%H%M%SZ"), "mode": mode, "started": now.isoformat(),
                "operator": os.environ.get("USERNAME") or os.environ.get("USER") or "", "pages": {}})
    return RUN


def count_page(kind: str) -> None:
    if RUN.get("id"):
        pages = RUN.setdefault("pages", {})
        pages[kind] = pages.get(kind, 0) + 1


def _page_kind(url: str) -> str:
    u = url.lower()
    if "organization" in u:
        return "organization"
    if any(x in u for x in ("documentform", "documentstatushistory", "documentmodificationsummary",
                            "documentattachments")):
        return "document detail"
    if "documentframework" in u:
        return "landing page"
    return "other"


def finish_run(result: dict) -> Optional[Path]:
    """Write the run record (also after a failure). Returns its path."""
    if not RUN.get("id"):
        return None
    RUN.update({"ended": datetime.now(timezone.utc).isoformat(), **result})
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    path = RUNS_DIR / f"{RUN['id']}.json"
    path.write_text(json.dumps(RUN, indent=2, default=str), encoding="utf-8")
    with (RUNS_DIR / "runs.log").open("a", encoding="utf-8") as f:
        f.write(f"{RUN['started']}  {RUN['id']}  {RUN['mode']:<12} {RUN.get('state', ''):<16} "
                f"pages={sum(RUN['pages'].values())} pulled={RUN.get('pulled', '')} "
                f"published={RUN.get('published_file', '') or '-'}  operator={RUN['operator']}\n")
    return path


async def _open(page: Page, url: str) -> str:
    count_page(_page_kind(url))
    await page.goto(url, timeout=PAGE_TIMEOUT)
    await asyncio.sleep(DOC_SETTLE)
    _ensure_logged_in(page)
    return await page.content()


SIDE_PANELS = {"invoices": "5000008", "qtrs": "5000009"}   # SHSO Invoice / SHSO Progress Report


def parse_side_panel(html: str) -> dict:
    """The grant landing page's side panel: every invoice and QTR filed under the
    grant (the v2 'middle table'). The authoritative child -> grant link; it does
    not depend on the child's own Modification Summary.
    {"invoices"|"qtrs": [{"number","status","period","url"}]}"""
    soup = BeautifulSoup(html, "html.parser")
    out = {}
    for key, parent_id in SIDE_PANELS.items():
        rows, period = [], ""
        box = soup.find("div", {"class": "auxNavSubWindow", "data-aux-nav-parent-id": parent_id})
        scroll = box.find("div", class_="auxNavScrollable") if box else None
        for child in (scroll.children if scroll else []):
            if not hasattr(child, "get") or "auxNavSubRow" not in " ".join(child.get("class", [])):
                continue
            link = child.find("a")
            if link is None:
                period = child.get_text(strip=True)
                continue
            aria = link.get("aria-label", "")
            num, status = aria.split(": ", 1) if ": " in aria else (aria, "")
            rows.append({"number": document_key(num), "status": status.strip(), "period": period,
                         "url": _absolute_url(link.get("href", ""))})
        out[key] = rows
    return out


# A grant's form pages (Project Details, Indirect Costs, Scoring Sheet, the agreement) have URLs that
# name the FORM, not the grant: GEARS shows whichever document the session last opened (vendor
# defect, see memory "GEARS URL addressability"). They are kept so the dashboard can open the
# grant's landing page first and the form after it. The signed agreement PDF (IGXUtility/GetFile)
# IS addressable on its own. Labels differ by program (e.g. "Indirect Costs DRE", "MOU TRCC Grant
# Agreement"); live-checked on EDUC, EE, DRE and TRCC landing pages 2026-11-30.
# Sidebar labels per program, as v2's grants_full_scrape.py SIDEBAR_LABELS: EE and DRE name the
# project narrative differently, and DRE suffixes its forms with "DRE".
FORM_LINK_RULES = {
    "project_details": re.compile(r"^(Project Details|Applicant Narrative\s*[:-]\s*Local Problem Identification( DRE)?)$", re.I),
    "indirect_costs": re.compile(r"^Indirect Costs\b", re.I),
    "scoring_sheet": re.compile(r"^Scoring Sheet(\s*-\s*DRE)?$", re.I),
}


def parse_form_links(html: str, number: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    anchors = [(" ".join(a.get_text(" ").split()), a.get("href", "")) for a in soup.find_all("a", href=True)]
    absolute = lambda h: h if h.startswith("http") else BASE_URL + h
    out: dict = {}
    # The signed agreement files, by agreement type (operator 2026-12-02), matched by name only -- never
    # "the first file": GR -> "Grant Agreement" (+ "Grant Amendment"), MU -> "MOU" (+ "MOU Amendment").
    # LU agreements are internal: GEARS holds no agreement document for them, and none is looked for.
    files = [(t, h) for t, h in anchors if "GetFile" in h]
    kind = (AGREEMENT_TYPE_RE.search(number) or [None, None])[1]
    out["agreement_expected"] = kind in ("GR", "MU")
    amend = lambda t: re.search(r"amend", t, re.I)
    if kind == "GR":
        base = [(t, h) for t, h in files if re.search(r"grant\s*agreement", t, re.I) and not amend(t)]
        amends = [(t, h) for t, h in files if re.search(r"grant\s*amendment", t, re.I)]   # D-30, review R09
    elif kind == "MU":
        base = [(t, h) for t, h in files if re.search(r"\bmou\b", t, re.I) and not amend(t)]
        amends = [(t, h) for t, h in files if re.search(r"\bmou\b", t, re.I) and amend(t)]
    else:
        base, amends = [], []
    if base:
        out["agreement_pdf"], out["agreement_pdf_name"] = absolute(base[0][1]), base[0][0]
    if amends:
        out["amendment_pdfs"] = [{"name": t, "url": absolute(h)} for t, h in amends]
    forms = [(t, h) for t, h in anchors if "DocumentFramework/DocumentForm?" in h]
    for key, rule in FORM_LINK_RULES.items():
        hit = next((h for t, h in forms if rule.search(t)), None)
        if hit:
            out[key] = absolute(hit)
    # the agreement form: MOU wording for LU/MU agreements, the plain one for GR; never "Signatures"
    mou = bool(re.search(r"-(LU|MU)\d+", number))
    cands = [(t, h) for t, h in forms if re.search(r"Grant Agreement\b", t, re.I) and "signature" not in t.lower()
             and (("mou" in t.lower()) == mou)]
    cands.sort(key=lambda th: (th[0].lower() != "grant agreement", "equipment" in th[0].lower(), len(th[0])))
    if cands:
        out["agreement"] = absolute(cands[0][1])
    return out


def has_links(links: dict) -> bool:
    """True when a landing-page parse found at least one link (not just flags)."""
    return any(isinstance(v, (str, list)) and v for k, v in links.items() if not k.endswith("_name"))


async def _landing(page: Page, number: str, url: str) -> str:
    html = await _open(page, url)
    if classify_kind(number) == "grant" and hasattr(page, "wait_for_selector"):
        try:   # the side panel can render after load (v2 waited for it too)
            await page.wait_for_selector("#auxNavContainer", state="attached", timeout=8_000)
            html = await page.content()
        except PlaywrightTimeout:
            pass
    return html


async def _fetch_once(page: Page, number: str, url: str, parts: set[str]) -> Optional[dict]:
    want = document_key(number)
    landing = await _landing(page, number, url)   # sets the session's current document
    doc: dict = {"number": number, "url": url,
                 "pulled_at": datetime.now(timezone.utc).isoformat()}
    if classify_kind(number) == "grant":
        doc["children"] = parse_side_panel(landing)
        links = parse_form_links(landing, number)
        if has_links(links):   # G-14: an empty parse (side panel not rendered) must not wipe stored links
            doc["links"] = links
    reads = []
    if "full" in parts:
        reads += [("modsum", parse_mod_summary), ("attachments", count_attachments)]
    if "history" in parts:
        reads.append(("history", parse_status_history))
    for key, parser in reads:
        html = await _open(page, BASE_URL + SESSION_PAGES[key])
        if key == "modsum" and GEARS_ERROR_PATH in (getattr(page, "url", "") or ""):
            # GEARS' own server error for this document (vendor issue, see
            # docs/GEARS-MODSUM-ERROR-2026-11-02.md). Keep what IS readable;
            # reopen the landing page so the next pages have the document context.
            m = ERROR_ID_RE.search(html)
            doc["detail_blocked"] = {"reason": "gears_modsum_error", "error_id": m.group(1).lower() if m else "",
                                     "at": datetime.now(timezone.utc).isoformat()}
            print(f"[Fetch] {number}: GEARS Modification Summary error {doc['detail_blocked']['error_id']} -- detail blocked")
            await _open(page, url)
            continue
        parsed = parser(html)
        if document_key(parsed["doc"]) != want:
            print(f"[Fetch] {number}: {key} page shows {parsed['doc']!r} -- context mismatch, discarded")
            return None
        if key == "modsum":
            blocks = drop_sensitive(parsed["blocks"])
            doc["blocks"] = blocks
            doc["fields"] = fields_to_dict(blocks)
        elif key == "attachments":
            doc["attachments"] = parsed["count"]
        else:
            doc["history"] = parsed["steps"]
    return doc


async def fetch_document(page: Page, number: str, url: str, parts: set[str]) -> Optional[dict]:
    """Read the requested parts of one document ("full" = Modification Summary +
    attachment count; "history" = Status History). Returns None when the
    session context could not be confirmed after one retry, or a page timed
    out both times (one hung document must not end a ~7 h deep pass)."""
    for _ in range(2):
        try:
            doc = await _fetch_once(page, number, url, parts)
        except PlaywrightTimeout:
            print(f"[Fetch] {number}: page timed out")
            continue
        if doc is not None:
            return doc
    return None


async def fetch_org(page: Page, org_guid: str) -> dict:
    """Organization name/address and insurance dates. Both URLs are
    self-addressing (keyID), so no session-context check is needed."""
    org = parse_org_page(await _open(page, ORG_PAGE_URL.format(guid=org_guid)))
    insurance = parse_insurance(await _open(page, INSURANCE_URL.format(guid=org_guid)))
    return {"org": org, "insurance": insurance,
            "checked_at": datetime.now(timezone.utc).isoformat()}


# ═══════════════════════════════════════════════════════════════════════════
# DOCUMENT STORE — everything ever pulled, keyed on Document GUID
# ═══════════════════════════════════════════════════════════════════════════
# The grant number mutates on signature and on amendment (F-22, F-23); the GUID
# never does (F-27). One record per GUID, the number's history kept.
# Merge, never replace: a re-fetch overwrites only the parts it pulled, and a
# store file is never written smaller than the one on disk.

DOC_STORE = OUTPUT_DIR / "doc_store.json"
ORG_STORE = OUTPUT_DIR / "org_store.json"
DONE_STATES = {
    "grant": {"Agreement Executed", "Application Denied", "Amendment Request Cancelled"},
    "invoice": {"Payment Processed"},
    "qtr": {"Progress Report Complete"},
}
FETCHED_PARTS = ("fields", "blocks", "attachments", "history", "children", "links")


def guid_from_url(url: str) -> str:
    m_ = re.search(r"documentGUID=([0-9A-Fa-f-]{36})", url or "")
    return m_.group(1).lower() if m_ else ""


def load_store(path: Path) -> dict:
    if not Path(path).exists():
        return {}
    with Path(path).open("r", encoding="utf-8") as f:
        return json.load(f)


def save_store(path: Path, store: dict) -> None:
    path = Path(path)
    on_disk = load_store(path)
    if len(store) < len(on_disk):
        raise ValueError(f"{path.name}: store would shrink from {len(on_disk)} to {len(store)} records")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False)
    os.replace(tmp, path)


def upsert_doc(store: dict, guid: str, kind: str, number: str, status: str,
               fetched: Optional[dict]) -> dict:
    """Create or update one document record. Keys this function does not own
    (e.g. the pull rules' `following`) are left untouched."""
    key = guid.strip().lower()
    rec = store.setdefault(key, {"guid": key, "kind": kind, "number_history": []})
    number = number.strip()
    if not rec["number_history"] or rec["number_history"][-1] != number:
        rec["number_history"].append(number)
    rec["number"] = number
    status = status.strip()
    if rec.get("status") != status:
        rec["status_seen_at"] = datetime.now(timezone.utc).isoformat()
    rec["status"] = status
    if fetched:
        for part in FETCHED_PARTS:
            if part in fetched:
                # an empty side panel (rendered late) must not wipe the invoice/QTR links stored before (R03)
                if part == "children" and not any((fetched[part] or {}).values()) and any((rec.get(part) or {}).values()):
                    continue
                rec[part] = fetched[part]
        if "fields" in fetched:
            rec["has_full"] = True
            rec["full_pulled_at"] = fetched.get("pulled_at")
        if "history" in fetched:
            rec["has_history"] = True
            rec["history_pulled_at"] = fetched.get("pulled_at")
        if fetched.get("url"):
            rec["url"] = fetched["url"]
        if "fields" in fetched:
            rec.pop("detail_blocked", None)
        elif fetched.get("detail_blocked"):
            rec["detail_blocked"] = fetched["detail_blocked"]
    rec.setdefault("has_full", False)
    rec.setdefault("has_history", False)
    # Grants never freeze: an executed grant can still be amended.
    # A detail-blocked document is never frozen: it must be read again once GEARS is fixed.
    rec["frozen"] = (kind != "grant" and status in DONE_STATES[kind] and rec["has_history"]
                     and not rec.get("detail_blocked"))
    return rec


# ═══════════════════════════════════════════════════════════════════════════
# PULL RULES — when a document is opened again (operator rules, 2026-10-28)
# ═══════════════════════════════════════════════════════════════════════════
# Invoice / QTR:
#   with the grantee (rank 0)  -> nothing to read yet
#   reaches us (0 -> 1+)       -> open it once: numbers, comments, attachments
#   PC -> PA -> AP             -> status only; PC -> PA is the "final" signal
#   any step backwards         -> open again and keep following until done
#   done (paid / complete)     -> one Status History pull, then frozen
# Grant: any status change -> Status History; new, executed or renamed
# (amendment) -> Status History + the whole document.
# In the Application Status Report "Invoice Submitted" lasts about a second;
# invoices usually appear already at PC review, so any rise out of rank 0
# counts as "submitted to us".

STATUS_RANK = {
    "invoice": {
        "invoice in process": 0,
        "invoice modifications required": 0,
        "invoice submitted": 1,
        "invoice modifications submitted": 1,
        "program coordinator in review": 2,
        "program administrator in review": 3,
        "accounts payable processing": 4,
        "payment processed": 5,
    },
    "qtr": {
        "progress report in process": 0,
        "progress report modifications required": 0,
        "progress report submitted": 1,
        "progress report modifications submitted": 1,
        "progress report in review": 2,
        "progress report complete": 3,
    },
}


def _rank(kind: str, status: str) -> int:
    try:
        return STATUS_RANK[kind][status.strip().lower()]
    except KeyError:
        raise ValueError(f"unknown {kind} status {status!r} -- add it to STATUS_RANK") from None


def _is_done(kind: str, status: str) -> bool:
    return status.strip().lower() in {s.lower() for s in DONE_STATES[kind]}


def decide_pull(kind: str, prior: Optional[dict], status: str, renamed: bool = False) -> set[str]:
    """Which parts to fetch for one document whose report row is new or changed:
    a subset of {"full", "history"}."""
    if kind == "grant":
        if prior is None or renamed:
            return {"history", "full"}
        if prior.get("status", "").strip().lower() == status.strip().lower():
            return set()
        return {"history", "full"} if status.strip() == "Agreement Executed" else {"history"}

    rank = _rank(kind, status)
    both = {"full", "history"}   # history with every full read: held / waiting days need it
    if prior is None:
        return both if rank >= 1 else set()
    if prior.get("frozen"):
        return set()
    prior_status = prior.get("status", "")
    if prior_status.strip().lower() == status.strip().lower():
        return set()
    prior_rank = _rank(kind, prior_status)
    if _is_done(kind, status):
        return {"history"} if prior.get("has_full") else both
    if rank < prior_rank or prior.get("following"):
        return both
    if prior_rank == 0 and rank >= 1:
        return both
    return set()


def mark_following(record: dict, kind: str, status: str) -> None:
    """Call before the record's status is updated: a step backwards starts
    following the document; reaching its done state stops it."""
    if kind == "grant":
        return
    if _is_done(kind, status):
        record["following"] = False
    elif record.get("status") and _rank(kind, status) < _rank(kind, record["status"]):
        record["following"] = True


# ═══════════════════════════════════════════════════════════════════════════
# CHANGE LOG — append-only record of every field that moved, with its window
# ═══════════════════════════════════════════════════════════════════════════
# The portal gives no change timestamps. Each change is dated by the cycle that
# saw it: "changed between <last successful cycle> and <this cycle>", so to
# within 30 minutes. The dashboard's "what changed" reads this file; GGM keeps
# no other state about it (it is a mirror of GEARS, not a workflow tool).

CHANGE_LOG = OUTPUT_DIR / "change_log.jsonl"
CYCLE_STATUS = OUTPUT_DIR / "cycle_status.json"
IGNORED_CHANGE_COLUMNS = {"Days In Current Status", "Days in Status", "Document URL"}


def _keyed(rows: list[dict], key: str) -> dict[str, dict]:
    """Key rows on `key`; an id that repeats (Status Report steps, multi-row
    financial lines) gets '#<n>' from its second occurrence, by position."""
    seen: dict[str, int] = {}
    out = {}
    for r in rows:
        base = document_key(str(r.get(key, "")))
        if not base:
            continue
        seen[base] = seen.get(base, 0) + 1
        out[base if seen[base] == 1 else f"{base}#{seen[base]}"] = r
    return out


def change_events(source: str, current_rows: list[dict], prior_rows: list[dict],
                  key: str, window: tuple[str, str]) -> list[dict]:
    cur, old = _keyed(current_rows, key), _keyed(prior_rows, key)
    frm, to = window

    def event(doc_id, field, before, after):
        return {"source": source, "id": doc_id, "kind": classify_kind(doc_id.split("#")[0]),
                "field": field, "old": before, "new": after, "from": frm, "to": to}

    events = []
    for doc_id, r in cur.items():
        p = old.get(doc_id)
        if p is None:
            events.append(event(doc_id, "__new__", "", ""))
            continue
        for field in [k for k in r if k not in IGNORED_CHANGE_COLUMNS]:
            a, b = str(p.get(field, "")).strip(), str(r.get(field, "")).strip()
            if a != b:
                events.append(event(doc_id, field, a, b))
    events += [event(doc_id, "__removed__", "", "") for doc_id in old if doc_id not in cur]
    return events


RENAME_SUFFIX_RE = re.compile(r"^-(?:(?:GR|LU|MU)\d+(?:-\d+)?|\d+)$")


def pair_renames(events: list[dict]) -> list[dict]:
    """A grant number grows on signature ('…-00023' -> '…-00023-GR2182') and on
    amendment ('…-GR2007' -> '…-GR2007-1'). The reports carry no GUID, so the
    diff sees a removed row and a new row. Pair each removed id with the single
    new id that extends it by such a suffix, as one '__renamed__' event."""
    removed = [e for e in events if e["field"] == "__removed__"]
    new = [e for e in events if e["field"] == "__new__"]
    paired: set[int] = set()
    renames = []
    for r in removed:
        hits = [n for n in new if id(n) not in paired
                and n["id"].startswith(r["id"]) and RENAME_SUFFIX_RE.match(n["id"][len(r["id"]):])]
        if len(hits) == 1:
            n = hits[0]
            paired |= {id(r), id(n)}
            renames.append({**n, "field": "__renamed__", "old": r["id"], "new": n["id"]})
    return [e for e in events if id(e) not in paired] + renames


def append_events(events: list[dict]) -> int:
    if not events:
        return 0
    CHANGE_LOG.parent.mkdir(parents=True, exist_ok=True)
    with CHANGE_LOG.open("a", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    return len(events)


def last_cycle_at() -> Optional[str]:
    if not CYCLE_STATUS.exists():
        return None
    with CYCLE_STATUS.open("r", encoding="utf-8") as f:
        return json.load(f).get("last_success")


# ═══════════════════════════════════════════════════════════════════════════
# CYCLE — the 30-minute run (07:00-17:00, Monday-Friday)
# ═══════════════════════════════════════════════════════════════════════════
#   session check -> cycle reports + Application Search -> diff vs snapshots
#   -> pull rules per changed document -> AOT URL lookup only if needed
#   -> fetch those documents, one at a time -> new organizations + one
#   insurance refresh -> publish (gated) -> snapshots advance, events appended
# A failure or expired session publishes nothing and advances nothing; the
# next cycle sees the same differences and does the same work again.

SNAPSHOT_DIR = OUTPUT_DIR / "snapshots"
CYCLE_KEYS = {   # report -> the column that identifies a row
    "Application Status Report SHSO": "Application ID",
    "Status Report": "Application ID",
    "SHSO Financial Report": "Document Name",
    "Supervisors Report": "Document Name",
    "grant_register": "Grant Number",
}
URL_KEYS = {"AOT RequisitionClaimsInvoices 2025": "Invoice Number",
            "AOT MonitoringReporting 2025": "Report Number"}
RUN_DAYS = range(0, 5)            # Monday..Friday
RUN_START, RUN_END = (7, 0), (17, 0)
INSURANCE_ALL_DAYS = 30      # D-33: every organization re-read once a month


def in_run_window(now: datetime) -> bool:
    return now.weekday() in RUN_DAYS and RUN_START <= (now.hour, now.minute) <= RUN_END


def write_cycle_status(**fields) -> dict:
    status = {}
    if CYCLE_STATUS.exists():
        try:
            with CYCLE_STATUS.open("r", encoding="utf-8") as f:
                status = json.load(f)
        except ValueError:   # an empty or corrupt status file is replaced, not fatal (review F-11)
            status = {}
    status.update(fields)
    # Also mirrored into the published API folder: the dashboard shows "updated
    # at" and stale / session-expired notices even when a quiet cycle publishes
    # no new dataset. Holds no grant data.
    for path in (CYCLE_STATUS, API_DIR / "cycle_status.json"):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(".cycle_status.json.tmp")
        tmp.write_text(json.dumps(status, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    return status


def _read_snapshot(name: str) -> Optional[list[dict]]:
    path = SNAPSHOT_DIR / f"{name}.csv"
    return read_csv_rows(path) if path.exists() else None


def _write_snapshots(reports: dict[str, list[dict]]) -> None:
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    for name, rows in reports.items():
        headers = list(rows[0].keys()) if rows else []
        tmp = SNAPSHOT_DIR / f".{name}.csv.tmp"
        with tmp.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=headers)
            w.writeheader()
            w.writerows(rows)
        os.replace(tmp, SNAPSHOT_DIR / f"{name}.csv")


async def check_session(page: Page) -> None:
    await _open(page, BASE_URL + "/Dashboard?InMobile=False")


async def _scrape_with_retry(page: Page, guid: str, name: str) -> list[dict]:
    """GEARS is sometimes slow to render a report (the SHSO Financial Report has
    taken ~24 s against a 25 s wait). Retry once; a session loss or a changed
    report (SessionExpired / ValueError) is never retried."""
    count_page("report")
    try:
        return await scrape_report(page, guid, name)
    except (SessionExpired, ValueError):
        raise
    except Exception as exc:
        print(f"[{name}] slow or failed ({type(exc).__name__}) -- retrying once")
        return await scrape_report(page, guid, name)


async def _cycle_reports(page: Page) -> dict[str, list[dict]]:
    reports = {}
    for guid, name in CYCLE_REPORTS:
        rows = await _scrape_with_retry(page, guid, name)
        write_csv(name, rows)
        reports[name] = rows
    reports["grant_register"] = await run_stage_b(page)
    return reports


def plan_pulls(status_rows: list[dict], changed_ids: set[str], renamed: dict[str, str],
               store: dict, register: list[dict], pending: list[dict]) -> list[dict]:
    """Work items {id, kind, status, parts, guid, url} for the changed rows of the
    Application Status Report, plus last cycle's pending items."""
    by_number = {document_key(r.get("number", "")): g for g, r in store.items()}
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
        prior = store.get(guid) if guid else None
        try:
            parts = decide_pull(kind, prior, status, renamed=num in renamed)
        except ValueError as exc:
            print(f"[Cycle] WARNING: {exc} -- reading {num} in full")
            parts = {"full", "history"}
        if prior is not None:
            try:
                mark_following(prior, kind, status)
            except ValueError as exc:   # a status GEARS added: logged, the run goes on (review F-11)
                print(f"[Cycle] WARNING: {exc}")
            if not parts:
                upsert_doc(store, guid, kind, num, status, None)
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
            url = store[guid].get("url", "")
        work.append({**item, "guid": guid, "url": url,
                     "status": status_by_id.get(item["id"], item.get("status", ""))})
    return work


async def _resolve_urls(page: Page, work: list[dict]) -> None:
    needs = {k for k in ("invoice", "qtr") if any(w["kind"] == k and not w["url"] for w in work)}
    urls = {}
    for guid, name in URL_REPORTS:
        kind = "invoice" if "Requisition" in name else "qtr"
        if kind in needs:
            for r in await _scrape_with_retry(page, guid, name):
                urls[document_key(r.get(URL_KEYS[name], ""))] = r.get("Document URL", "")
    for w in work:
        if not w["url"]:
            w["url"] = urls.get(w["id"], "")


def org_needs_no_refresh(rec: dict, statuses: list[str]) -> bool:
    """Operator 2026-11-30: an organization insured through VLCT, or one whose every
    application was denied, is not re-read. A new, non-denied application makes a
    denied-only organization eligible again on its own (its register statuses change)."""
    if (rec.get("insurance") or {}).get("vlct"):
        return True
    return bool(statuses) and all(s.strip() == "Application Denied" for s in statuses)


async def _refresh_orgs(page: Page, register: list[dict], orgs: dict, now: datetime) -> int:
    fetched = 0
    statuses: dict[str, list[str]] = {}
    for r in register:
        g = r.get("Org GUID", "").strip().lower()
        if g:
            statuses.setdefault(g, []).append(r.get("Status", ""))
        if g and g not in orgs:
            orgs[g] = await fetch_org(page, g)   # every organization is read once
            fetched += 1
    eligible = [g for g in orgs if not org_needs_no_refresh(orgs[g], statuses.get(g, []))]
    # one-time catch-up: organizations read before the VLCT box was captured (2026-11-30)
    for g in [g for g in eligible if "vlct" not in (orgs[g].get("insurance") or {})]:
        orgs[g] = await fetch_org(page, g)
        fetched += 1
    for g in orgs_due(orgs, statuses, now):
        orgs[g] = await fetch_org(page, g)
        fetched += 1
    return fetched


def _checked_at(rec: dict) -> Optional[datetime]:
    try:
        t = datetime.fromisoformat(rec.get("checked_at", ""))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def orgs_due(orgs: dict, statuses: dict, now: datetime) -> list[str]:
    """D-33: an organization with a policy expiring within the notice window (45 days) or expired is re-read
    once a day; every organization is re-read once a month. Denied-only organizations are not re-read
    (operator 2026-11-30); VLCT organizations get the monthly check only (they receive no notices)."""
    now_utc, today, window = now.astimezone(timezone.utc), now.astimezone().date(), max(INSURANCE_TIERS)
    due = []
    for g, rec in orgs.items():
        st = statuses.get(g, [])
        if st and all(x.strip() == "Application Denied" for x in st):
            continue
        checked = _checked_at(rec)
        if checked is None or (now_utc - checked).days >= INSURANCE_ALL_DAYS:
            due.append(g)
            continue
        if (rec.get("insurance") or {}).get("vlct"):
            continue
        near = False
        for pol in (rec.get("insurance") or {}).get("policies", []):
            exp = parse_portal_date(pol.get("expires", ""))
            if exp and (exp - today).days <= window:
                near = True
        if near and checked.astimezone().date() != today:
            due.append(g)
    return due


async def run_cycle(page: Page, now: datetime) -> dict:
    stamp = now.astimezone(timezone.utc).isoformat()
    prior_status = write_cycle_status(last_attempt=stamp)
    window = (last_cycle_at() or "unknown", stamp)
    try:
        if _read_snapshot("Application Status Report SHSO") is None:
            raise RuntimeError("no snapshot yet -- run the first deep pass (--deep) before cycles")
        await check_session(page)
        reports = await _cycle_reports(page)
        events = []
        for name, rows in reports.items():
            events += pair_renames(change_events(name, rows, _read_snapshot(name) or [], CYCLE_KEYS[name], window))
        status_events = [e for e in events if e["source"] == "Application Status Report SHSO"]
        changed = {e["id"].split("#")[0] for e in status_events if e["field"] != "__removed__"}
        renamed = {e["new"]: e["old"] for e in status_events if e["field"] == "__renamed__"}

        store, orgs = load_store(DOC_STORE), load_store(ORG_STORE)
        work = plan_pulls(reports["Application Status Report SHSO"], changed, renamed, store,
                          reports["grant_register"], prior_status.get("pending", []))
        queued = {w["id"] for w in work}
        work += [b for b in blocked_due(store, now.astimezone(timezone.utc)) if b["id"] not in queued and b["url"]]
        if work:
            await _resolve_urls(page, work)
        pending, pulled = [], 0
        try:
            for n, w in enumerate(work, 1):
                doc = await fetch_document(page, w["id"], w["url"], set(w["parts"])) if w["url"] else None
                if doc is None:
                    pending.append({k: w[k] for k in ("id", "kind", "parts")})
                    continue
                upsert_doc(store, w["guid"] or guid_from_url(w["url"]), w["kind"], w["id"], w["status"], doc)
                pulled += 1
                if n % DEEP_SAVE_EVERY == 0:   # keep progress if the browser or session goes away mid-run
                    save_store(DOC_STORE, store)
        finally:
            save_store(DOC_STORE, store)
        # every report GEARS links to no grant yet, new or old: re-read its candidate grants' side panels
        # (D-27; review R11 -- an orphan is re-checked on every run until GEARS links it)
        orphans = unlinked_reports(store)
        relinked = (await refresh_parent_panels(page, store, orphans))["linked"] if orphans else 0
        org_fetches = await _refresh_orgs(page, reports["grant_register"], orgs, now)
        save_store(DOC_STORE, store)
        save_store(ORG_STORE, orgs)
        # snapshots and the change log first, so the published dataset carries this run's changes (F-12)
        _write_snapshots(reports)
        append_events(events)
        state = "ok" if (events or pulled or relinked) else "quiet"
        # the status the dataset embeds is this run's (R02); a run with documents still pending does not
        # advance the dashboard -- they are retried next run (R02 / P5)
        status = write_cycle_status(state=state, last_success=stamp, pulled=pulled, pending=pending,
                                    events=len(events), message="", run_id=RUN.get("id", ""))
        if RUN.get("id"):
            RUN.update({"state": state, "pulled": pulled, "pending": [x["id"] for x in pending],
                        "events": len(events), "relinked": relinked, "org_fetches": org_fetches,
                        "orphans_checked": len(orphans)})
        if events or pulled or org_fetches or relinked:
            res = run_stage_g({"cycle": True, "no_pending": not pending})
            if RUN.get("id"):
                RUN.update({"published_file": res.get("file") if res.get("published") else "",
                            "built_file": res.get("file"), "failed_stages": res.get("failed_stages", [])})
        return status
    except SessionExpired as exc:
        return write_cycle_status(state="session_expired", message=f"{exc} -- log in again", run_id=RUN.get("id", ""))
    except Exception as exc:
        if "IGXLogin" in (getattr(page, "url", "") or ""):
            return write_cycle_status(state="session_expired", message="redirected to login -- log in again", run_id=RUN.get("id", ""))
        write_cycle_status(state="failed", message=f"{type(exc).__name__}: {exc}", run_id=RUN.get("id", ""))
        raise


# ═══════════════════════════════════════════════════════════════════════════
# DEEP PASS — every document once (about 7 hours), resumable
# ═══════════════════════════════════════════════════════════════════════════
# Every grant (register), invoice and QTR (AOT reports, which carry the URLs)
# is read in full with its Status History; every organization once; the
# annual reports once. Anything already stored with both parts is skipped, so
# an interrupted run resumes where it stopped. The store is saved every
# DEEP_SAVE_EVERY documents and before a session loss is re-raised.
# Snapshots (the cycle's baseline) are written ONLY when the pass completes
# with nothing outstanding -- until then the cycle refuses to run.

DEEP_SAVE_EVERY = 25
AOT_COLUMNS = {   # report -> (number column, kind)
    "AOT RequisitionClaimsInvoices 2025": ("Invoice Number", "invoice"),
    "AOT MonitoringReporting 2025": ("Report Number", "qtr"),
}


async def run_links(page: Page) -> dict:
    """Read only each grant's landing page to record its form links (read-only, ~3 s a grant).
    Re-reads every grant, so a change to the link rules reaches all of them."""
    await check_session(page)
    store = load_store(DOC_STORE)
    todo = [r for r in store.values() if r.get("kind") == "grant" and r.get("url")
            and r.get("status", "").strip() != "Application Denied"]
    print(f"[Links] {len(todo)} grant landing page(s) to read")
    done, empty = 0, []
    for i, rec in enumerate(todo, 1):
        try:
            html = await _landing(page, rec["number"], rec["url"])
            links = parse_form_links(html, rec["number"])
            if not has_links(links):   # G-14: page not fully rendered -- keep what was recorded before
                empty.append(rec["number"])
                print(f"[Links] {rec['number']}: no links found -- kept the stored ones")
                continue
            rec["links"] = links
            done += 1
        except Exception as exc:   # one slow page must not stop the pass
            print(f"[Links] {rec['number']}: {type(exc).__name__} -- skipped")
        if i % 25 == 0:
            save_store(DOC_STORE, store)
    save_store(DOC_STORE, store)
    print(f"[Links] recorded {done} of {len(todo)}; {len(empty)} page(s) showed no links (stored links kept)")
    return run_stage_g({"links": True})


# ── Parent links (operator 2026-12-02) ────────────────────────────────────────
# A report's grant comes only from GEARS: the grant's side panel, or the report's own grant-number
# field (QTR5 has none). A grant's side panel is read when the grant is read, so a report created
# later (e.g. a final report) is missing from it until the panel is read again. These re-read the
# side panel of each grant the report could belong to (same program-org-FY; TRCC files EDUC-INV);
# what GEARS shows there is the link. Read-only, ~3 s a grant.

def unlinked_reports(store: dict) -> list[str]:
    """Invoice/QTR numbers in the store with no grant link from GEARS."""
    in_panels = {document_key(c["number"]) for r in store.values() if r.get("kind") == "grant"
                 for lst in (r.get("children") or {}).values() for c in lst}
    out = []
    for r in store.values():
        if r.get("kind") not in ("invoice", "qtr") or r.get("status", "").strip() == "Application Denied":
            continue
        num = document_key(r.get("number", ""))
        f = r.get("fields") or {}
        if num and num not in in_panels and not _text(f.get("GrantNumber") or f.get("lblGrantNumber")).strip():
            out.append(num)
    return out


def parent_candidates(store: dict, number: str) -> list[dict]:
    k = _doc_grant_key(number)
    if not k:
        return []
    keys = [k] + ([("TRCC",) + k[1:]] if k[0] == "EDUC" else [])
    out = []
    for r in store.values():
        p = r.get("number", "").split("-")
        if r.get("kind") == "grant" and r.get("url") and len(p) >= 3 and _grant_key(p[0], p[2], p[1]) in keys \
                and r.get("status", "").strip() != "Application Denied":
            out.append(r)
    return out


async def refresh_parent_panels(page: Page, store: dict, numbers: list[str]) -> dict:
    """Re-read the side panel of every candidate grant of these reports. Returns
    {"read": grants read, "linked": reports now linked, "still_unlinked": [...]}."""
    grants = {}
    for n in numbers:
        for g in parent_candidates(store, n):
            grants[g["guid"]] = g
    for g in grants.values():
        try:
            html = await _landing(page, g["number"], g["url"])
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
    still = set(unlinked_reports(store))
    left = [n for n in numbers if n in still]
    print(f"[Parents] read {len(grants)} grant side panel(s); {len(numbers) - len(left)} of {len(numbers)} "
          f"report(s) now linked; {len(left)} still without a parent in GEARS")
    return {"read": len(grants), "linked": len(numbers) - len(left), "still_unlinked": left}


async def run_link_parents(page: Page) -> dict:
    """One-time pass: link every report that has no parent in GEARS yet (read-only)."""
    await check_session(page)
    store = load_store(DOC_STORE)
    todo = unlinked_reports(store)
    print(f"[Parents] {len(todo)} report(s) without a parent link")
    result = await refresh_parent_panels(page, store, todo) if todo else {"read": 0, "linked": 0, "still_unlinked": []}
    save_store(DOC_STORE, store)
    run_stage_g({"link_parents": True})
    return result


async def run_annual_reports(page: Page) -> list[str]:
    done = []
    for guid, name in ANNUAL_REPORTS:
        write_csv(name, await scrape_report(page, guid, name))
        done.append(name)
    return done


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


def _blocked_retry_due(rec: dict, now: datetime) -> bool:
    try:
        at = datetime.fromisoformat(rec["detail_blocked"].get("at", ""))
    except (ValueError, TypeError, KeyError, AttributeError):
        return True
    return (now - at).days >= BLOCKED_RETRY_DAYS


def deep_todo(docs: list[dict], store: dict, now: Optional[datetime] = None) -> list[dict]:
    """Documents still to read: never fully read, or read before their status
    moved (a resumed pass must not keep yesterday's state). A detail-blocked
    document with its history and an unchanged status waits BLOCKED_RETRY_DAYS (0: retried every run)."""
    now = now or datetime.now(timezone.utc)

    def stale(d):
        rec = store.get(d["guid"], {})
        if rec.get("status", "").strip().lower() != d["status"].strip().lower():
            return True
        if d["kind"] == "grant" and "children" not in rec:
            return True    # side panel (invoice/QTR -> grant links) not read yet
        if rec.get("detail_blocked") and rec.get("has_history"):
            return _blocked_retry_due(rec, now)
        return not (rec.get("has_full") and rec.get("has_history"))
    return [d for d in docs if stale(d)]


def blocked_due(store: dict, now: datetime, limit: int = BLOCKED_RETRY_PER_CYCLE) -> list[dict]:
    """The run's retry of detail-blocked documents (every run, D-34), oldest first."""
    due = [(r["detail_blocked"].get("at", ""), g, r) for g, r in store.items()
           if r.get("detail_blocked") and _blocked_retry_due(r, now)
           and r.get("status", "").strip() != "Application Denied"]   # denied: never retried (operator 2026-11-30)
    return [{"id": r.get("number", ""), "kind": r.get("kind", ""), "status": r.get("status", ""),
             "parts": ["full", "history"], "guid": g, "url": r.get("url", "")}
            for _, g, r in sorted(due, key=lambda t: t[0])[:limit]]


async def run_deep(page: Page, limit: Optional[int] = None) -> dict:
    stamp = datetime.now(timezone.utc).isoformat()
    await check_session(page)
    reports = await _cycle_reports(page)
    aot = {}
    for guid, name in URL_REPORTS:
        aot[name] = await _scrape_with_retry(page, guid, name)
        write_csv(name, aot[name])
    docs = deep_documents(reports["grant_register"], aot)

    store, orgs = load_store(DOC_STORE), load_store(ORG_STORE)
    todo = deep_todo(docs, store)
    print(f"[Deep] {len(docs)} documents, {len(docs) - len(todo)} already stored, {len(todo)} to read")
    attempted, failed, blocked = 0, [], []
    try:
        for d in todo:
            if limit is not None and attempted >= limit:
                break
            attempted += 1
            doc = await fetch_document(page, d["id"], d["url"], {"full", "history"})
            if doc is None:
                failed.append(d["id"])
                continue
            upsert_doc(store, d["guid"], d["kind"], d["id"], d["status"], doc)
            if doc.get("detail_blocked"):
                blocked.append(d["id"])
            if attempted % DEEP_SAVE_EVERY == 0:
                save_store(DOC_STORE, store)
                print(f"[Deep] {attempted}/{len(todo)} read, {len(failed)} failed")
    finally:
        save_store(DOC_STORE, store)

    if limit is None:   # a --limit trial skips the ~70 organizations and annual reports
        for r in reports["grant_register"]:
            g = r.get("Org GUID", "").strip().lower()
            if g and g not in orgs:
                orgs[g] = await fetch_org(page, g)
        save_store(ORG_STORE, orgs)
        await run_annual_reports(page)

    complete = attempted == len(todo) and not failed
    # a --limit trial or a pass with failed documents is not a complete base: its dataset is written for
    # inspection but never becomes current (review F-04 / P4)
    run_stage_g({"deep": complete and limit is None})
    if complete:
        _write_snapshots(reports)
        write_cycle_status(state="ok", last_success=stamp, last_attempt=stamp, pulled=attempted,
                           pending=[], events=0, message="deep pass complete")
    print(f"[Deep] read {attempted - len(failed)} ({len(blocked)} detail-blocked by GEARS), "
          f"failed {len(failed)}, complete={complete}")
    return {"read": attempted - len(failed), "failed": failed, "blocked": blocked, "complete": complete}


# ═══════════════════════════════════════════════════════════════════════════
# BUSINESS RULES — due dates, holds, insurance, cycle time (operator, 2026-10-28)
# ═══════════════════════════════════════════════════════════════════════════
# Invoices: due the 7th of the month after the period. QTRs: the 7th of the
# month after the quarter. Nothing is due before the agreement is executed;
# periods that ended before execution are due 30 days after it. An amendment
# freezes everything from 'Amendment Request In Process' to its execution, and
# anything that fell due inside it is due on the first 7th after (no grace).
# A document sent back for modification is due the next day; the days the
# grantee holds it are counted. GGM only reports these -- it changes nothing.

MONTHS = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], start=1)}
QUARTER_END_MONTH = {1: 12, 2: 3, 3: 6, 4: 9, 5: 9}   # federal FY; Q5 = final, treated as Q4
INSURANCE_TIERS = (7, 15, 30, 45)                      # operator: these four only
PORTAL_DATE_FORMATS = ("%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y", "%m/%d/%y", "%b %d %Y %I:%M%p")
CATCH_UP_DAYS = 30


def parse_portal_date(text: str) -> Optional[date]:
    text = " ".join((text or "").split())
    for fmt in PORTAL_DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _month_end(year: int, month: int) -> date:
    first_next = date(year + month // 12, month % 12 + 1, 1)
    return first_next - timedelta(days=1)


def _seventh_after(d: date) -> date:
    """The 7th of the month following d."""
    return date(d.year + d.month // 12, d.month % 12 + 1, 7)


def _next_seventh_on_or_after(d: date) -> date:
    return d.replace(day=7) if d.day <= 7 else _seventh_after(d)


def period_end(number: str) -> Optional[date]:
    """Last day of the period a document reports on, from its number:
    '...-INV-Jul-2026-...' -> 2026-07-31; '...-INV-Oct-2026-...' -> 2025-10-31;
    '...-QTR1-2026-...' -> 2025-12-31. The year in both is the FISCAL year (Oct-Sep), so
    Oct-Dec fall in the previous calendar year (292 of 298 Oct-Dec invoices' periods agree)."""
    number = document_key(number)
    inv = re.search(r"-INV-([A-Z][a-z]{2})-(\d{4})-", number)
    if inv and inv.group(1) in MONTHS:
        fy, month = int(inv.group(2)), MONTHS[inv.group(1)]
        return _month_end(fy - 1 if month >= 10 else fy, month)
    qtr = re.search(r"-QTR(\d)-(\d{4})-", number)
    if qtr:
        q, fy = int(qtr.group(1)), int(qtr.group(2))
        month = QUARTER_END_MONTH.get(q)
        if month:
            return _month_end(fy - 1 if month == 12 else fy, month)
    return None


def _due(period_close: date, executed_at: Optional[date], freezes: list) -> Optional[date]:
    if executed_at is None:
        return None
    due = executed_at + timedelta(days=CATCH_UP_DAYS) if period_close < executed_at \
        else _seventh_after(period_close)
    for start, end in freezes:
        if start <= due and (end is None or due <= end):
            if end is None:
                return None
            due = _next_seventh_on_or_after(end)
    return due


def invoice_due(period_end_: date, executed_at: Optional[date], freezes: list) -> Optional[date]:
    return _due(period_end_, executed_at, freezes)


def qtr_due(quarter_end: date, executed_at: Optional[date], freezes: list) -> Optional[date]:
    return _due(quarter_end, executed_at, freezes)


def _step_date(step: dict) -> Optional[date]:
    return parse_portal_date(step.get("at", ""))


def freezes_from_history(steps: list[dict]) -> list[tuple]:
    freezes, start = [], None
    for step in steps:
        if step["status"] == "Amendment Request In Process" and start is None:
            start = _step_date(step)
        elif step["status"] == "Agreement Executed" and start is not None:
            freezes.append((start, _step_date(step)))
            start = None
    if start is not None:
        freezes.append((start, None))
    return freezes


def first_execution(steps: list[dict]) -> Optional[date]:
    return next((_step_date(s) for s in steps if s["status"] == "Agreement Executed"), None)


def cycle_times(steps: list[dict]) -> dict:
    def first(status):
        return next((_step_date(s) for s in steps if s["status"] == status), None)
    started, submitted = first("Application in Process"), first("Application Submitted")
    executed = first("Agreement Executed")
    return {"started": started.isoformat() if started else None,
            "submitted": submitted.isoformat() if submitted else None,
            "executed": executed.isoformat() if executed else None,
            "days_submit_to_execute": (executed - submitted).days if executed and submitted else None}


def held_days(steps: list[dict], today: date) -> int:
    """Days since the last 'Modifications Required' with no resubmission after it."""
    sent = None
    for step in steps:
        if "Modifications Required" in step["status"]:
            sent = _step_date(step)
        elif "Submitted" in step["status"]:
            sent = None
    return (today - sent).days if sent else 0


def insurance_tier(expires: date, today: date) -> Optional[str]:
    days = (expires - today).days
    if days < 0:
        return "expired"
    return next((str(t) for t in INSURANCE_TIERS if days <= t), None)


def is_awaiting_payment(status: str) -> bool:
    """D-18: the number is final at Program Administrator In Review; paid at
    Payment Processed. Supersedes the old 'has a PC signature' rule."""
    try:
        return 3 <= _rank("invoice", status) < 5
    except ValueError:
        return False


def _grant_key(program: str, org_token: str, fy: str) -> tuple:
    return (program, org_token.strip().lower(), fy)


def _doc_grant_key(number: str) -> Optional[tuple]:
    parts = document_key(number).split("-")
    if len(parts) >= 5 and parts[1] == "INV" and (parts[2] in MONTHS or parts[2] == "Ext"):
        return _grant_key(parts[0], parts[4], parts[3])   # the year is the fiscal year (see period_end)
    if len(parts) >= 4 and parts[1].startswith("QTR"):
        return _grant_key(parts[0], parts[3], parts[2])
    return None


def _item_fy(number: str) -> Optional[str]:
    """The fiscal year a compliance item belongs to, from its document or grant number."""
    parts = document_key(number).split("-")
    for p in parts[1:4]:
        if p.isdigit() and len(p) == 4:
            return p
    return None


def build_compliance(grants: list[dict], invoices: list[dict], qtrs: list[dict], orgs: list[dict],
                     today: date) -> dict:
    """Annotates documents in place (due, awaiting_payment, held_days, cycle)
    and returns the Compliance Center lists."""
    # every number a grant has had (signature and amendments change it) resolves to that grant
    by_num = {}
    for g in grants:
        for n in [*g.get("number_history", []), g["number"]]:
            by_num[document_key(n)] = g
        g["cycle"] = cycle_times(g.get("history", []))
    out = {"late": [], "sent_back": [], "waiting_shso": [], "delinquent": [], "insurance": [], "parent_unknown": []}
    covered = set()   # (grant number, "Feb" | "QTR3") that have a document in GEARS, whatever its status
    # Documents GEARS links to no grant (operator 2026-12-02: never guessed). Each is listed for review with
    # the grants it could belong to; those grants' matching period is "needs review", not late.
    unresolved: set = set()   # (grant number, token)
    key_grants: dict = {}
    for g in grants:
        if len(g["number"].split("-")) >= 3:
            p_ = g["number"].split("-")
            key_grants.setdefault(_grant_key(p_[0], p_[2], p_[1]), []).append(g)

    def item(kind, doc, reason, since, due=None, days=None, **extra):
        # `key` identifies the item across builds (dashboard acknowledgements); `fy` = its fiscal year
        return {"kind": kind, "guid": doc.get("guid", ""), "number": doc["number"],
                "org": doc.get("organization", ""), "reason": reason,
                "since": since.isoformat() if since else None,
                "due": due.isoformat() if due else None, "days": days,
                "key": extra.pop("key", None) or f"{kind}|{doc.get('guid', '') or doc['number']}",
                "fy": extra.pop("fy", None) or _item_fy(doc["number"]), **extra}

    for kind, docs, due_fn, review_ranks in (("invoice", invoices, invoice_due, range(1, 5)),
                                             ("qtr", qtrs, qtr_due, range(1, 3))):
        for d in docs:
            # the grant GEARS links this document to (side panel or the document's own grant number); no guess
            grant = by_num.get(document_key((d.get("parent_grant") or "").split("|")[0]))
            history = grant.get("history", []) if grant else []
            token = (document_key(d["number"]).split("-") + ["", ""])[1 if kind == "qtr" else 2]   # F-11
            if grant is not None:
                covered.add((grant["number"], token))
            else:
                k = _doc_grant_key(d["number"])
                cands = (key_grants.get(k, []) + (key_grants.get(("TRCC",) + k[1:], []) if k[0] == "EDUC" else [])) if k else []
                for c in cands:
                    unresolved.add((c["number"], token))
                out["parent_unknown"].append(item(kind, d, "no parent grant in GEARS", None,
                                                  candidates=[c["number"] for c in cands]))
            close = period_end(d["number"])
            due = due_fn(close, first_execution(history), freezes_from_history(history)) if close else None
            d["due"] = due.isoformat() if due else None
            last = d.get("history") or []
            since = _step_date(last[-1]) if last else parse_portal_date(d.get("status_date", ""))
            try:
                rank = _rank(kind, d["status"])
            except ValueError:
                continue
            if kind == "invoice":
                d["awaiting_payment"] = is_awaiting_payment(d["status"])
            if "Modifications Required" in d["status"]:
                sent = since or today
                days = held_days(last, today) if last else (today - sent).days
                d["held_days"] = days
                out["sent_back"].append(item(kind, d, d["status"], sent, sent + timedelta(days=1), days))
            elif rank == 0 and due and today > due:
                out["late"].append(item(kind, d, "not submitted", since, due, (today - due).days))
            elif rank in review_ranks:
                out["waiting_shso"].append(item(kind, d, d["status"], since, None,
                                                (today - since).days if since else None))
    # Required documents never created in GEARS (no invoice for a month, no report for a quarter) are
    # late too once their due date has passed (operator 2026-11-30). Ext invoices are optional: never.
    for g in grants:
        if g.get("status") == "Application Denied":
            continue
        history = g.get("history", [])
        executed, freezes = first_execution(history), freezes_from_history(history)
        parts = g["number"].split("-")
        if executed is None or len(parts) < 3 or not parts[1].isdigit():
            continue
        fy = int(parts[1])
        periods = [(m, _month_end(fy - 1 if MONTHS[m] >= 10 else fy, MONTHS[m]), invoice_due, "invoice", f"{m} invoice")
                   for m in ("Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep")]
        periods += [(f"QTR{q}", _month_end(fy - 1 if QUARTER_END_MONTH[q] == 12 else fy, QUARTER_END_MONTH[q]), qtr_due, "qtr",
                     "final report (QTR5)" if q == 5 else f"QTR{q} report") for q in (1, 2, 3, 4, 5)]
        for token, close, due_fn, kind, label in periods:
            if (g["number"], token) in covered or (g["number"], token) in unresolved:
                continue   # unresolved: an unlinked document may be this one -- it is listed under parent_unknown
            due = due_fn(close, executed, freezes)
            if due and today > due:
                out["late"].append(item(kind, {"guid": "", "number": f"{g['number']} · {label}",
                                               "organization": g.get("organization", "")},
                                        "not in GEARS", None, due, (today - due).days,
                                        key=f"missing|{g.get('guid') or g['number']}|{token}", fy=str(fy),
                                        grant=g["number"], period=token))
    for g in grants:
        if g.get("status") == "Delinquent":
            out["delinquent"].append(item("grant", g, "Delinquent", parse_portal_date(g.get("status_date", "")),
                                          contacts=g.get("contacts", {})))
    for o in orgs:
        if (o.get("insurance") or {}).get("vlct"):   # insured through VLCT: no policy notices (operator, 2026-11-30)
            continue
        for p in (o.get("insurance") or {}).get("policies", []):
            expires = parse_portal_date(p.get("expires", ""))
            tier = insurance_tier(expires, today) if expires else None
            if tier:
                days = (expires - today).days
                reason = (f"{p['type']} expired {-days} days ago" if tier == "expired"
                          else f"{p['type']} expires in {days} days ({tier}-day notice)")
                out["insurance"].append({"kind": "org", "guid": o.get("guid", ""), "number": "",
                                         "org": o.get("name", ""), "reason": reason, "tier": tier,
                                         "since": None, "due": expires.isoformat(), "days": days,
                                         "key": f"insurance|{o.get('guid', '')}|{p['type']}|{expires.isoformat()}",
                                         "fy": None})
    return out


# ═══════════════════════════════════════════════════════════════════════════
# STAGE G — build the dataset from the stores + reports, publish (OFFLINE)
# ═══════════════════════════════════════════════════════════════════════════
# The published file IS the API: its shape is documented in
# v3/docs/DATASET-CONTRACT.md and the dashboard reads nothing else. Stage G
# opens files only under V3_ROOT. Output goes to v3/api/ (schema 2); the old
# v3/grants_data_*.json + data-manifest.json are no longer written, so the
# previous dashboard keeps its last file until the new dashboard replaces it.

API_DIR = V3_ROOT / "api"
SCHEMA_VERSION = 2
DATED_FILE_RE = re.compile(r"^ggm_data_(\d{4}-\d{2}-\d{2})(_\d{6}(-\d+)?)?\.json$")
KEEP_DATED_FILES = 5
CHANGES_WINDOW_DAYS = 90
SCORE_REPORTS = {"DRE Score Sheet Report": "DRE", "EE Score Sheet Report": "EE",
                 "TRCC-Education Score Sheet Report": "EDUC/TRCC"}
COUNTY_LOOKUP_NAME = "county_lookup.csv"   # static, committed; city -> county
# State agencies serve the whole state; the map shows them apart (operator, Q8).
STATEWIDE_RE = re.compile(r"^(Vermont |State of Vermont|Agency of |Department of )|"
                          r"(Department of|Agency of|State Police|Sheriffs' Association)", re.I)
# EDUC/EE/TRCC forms name their cells BgtSalaries, CPESalariesDUI, ...; the DRE form
# prefixes them (lblBgtSalariesDRE, monAdjBgtSalariesDRE, monCPESalariesDRE,
# lblCPEFedShare). Checked 2026-11-11: the prefixed names occur only on DRE
# invoices (4,522 fields), never beside a bare twin, so one pattern serves all.
BUCKET_RE = re.compile(r"^(?:lbl|mon)?(AdjBgt|Bgt|CPE|PE|Bal)([A-Z].*)$")
BUCKET_KEYS = {"Bgt": "bgt", "AdjBgt": "adj", "PE": "prior", "CPE": "current", "Bal": "balance"}
AGREEMENT_TYPE_RE = re.compile(r"-(GR|LU|MU)\d+")
CONTACT_COLUMNS = ("Project Director", "PD Phone", "PD Email", "Financial Officer", "FO Phone", "FO Email",
                   "Authorizing Official", "AO Phone", "AO Email")

FIN_MONTHS = ["October", "November", "December", "January", "February", "March",
              "April", "May", "June", "July", "August", "September"]
# The SHSO Financial Report's numeric, display-formatted columns (scraped off
# the rendered grid as strings like "1,398.84"). Every other column is an
# identifier/label and is left untouched.
FIN_NUMERIC_COLUMNS = (
    [f"Monthly {m}" for m in FIN_MONTHS]
    + [f"Monthly {m} Match" for m in FIN_MONTHS]
    + ["Monthly Extra", "Monthly Extra Match", "Total Monthly", "Total Monthly Match"]
)


def document_key(s: str) -> str:
    """Canonicalise a portal document number before ANY comparison or join. The
    vendor emits DRE quarterly numbers without the dash in some reports
    ("DREQTR1-2026-X-00003" vs "DRE-QTR1-2026-X-00003"). Apply to BOTH sides.
    A no-op unless the string starts with "DREQTR<digit>"."""
    s = (s or "").strip()
    return re.sub(r"^DREQTR(\d)", r"DRE-QTR\1", s, flags=re.I)


def normalise_number(value):
    """'$1,234.50' -> 1234.5, '($200.00)' -> -200.0, blank -> 0.0. A value that is
    not numeric is returned UNCHANGED. Only apply to known-numeric fields --
    never to identifiers (ZIP, grant numbers), which would lose leading zeros."""
    if value is None:
        return value
    s = str(value).strip()
    if s == "":
        return 0.0
    negative = s.startswith("(") and s.endswith(")")
    cleaned = s.strip("()").replace("$", "").replace(",", "").strip()
    if cleaned in ("", "-", "—"):
        return 0.0
    try:
        n = float(cleaned)
    except ValueError:
        return value
    return -n if negative else n


def normalise_financial_row(row: dict) -> dict:
    out = dict(row)
    for col in FIN_NUMERIC_COLUMNS:
        if col in out:
            out[col] = normalise_number(out[col])
    return out


def read_csv_rows(path) -> list[dict]:
    """CSV -> list of dicts (BOM-tolerant). A missing file is 0 rows, reported."""
    path = Path(path)
    if not path.exists():
        print(f"[Stage G] WARNING: {path} not found -- treating as 0 rows")
        return []
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def load_county_lookup() -> dict[str, str]:
    return {r["city"].strip().lower(): r["county"].strip()
            for r in read_csv_rows(OUTPUT_DIR / COUNTY_LOOKUP_NAME)}


def county_for(org: dict, lookup: dict[str, str]) -> str:
    if STATEWIDE_RE.search(org.get("name", "")):
        return "Statewide"
    return lookup.get(org.get("city", "").strip().lower(), "Unknown")


def invoice_buckets(fields: dict) -> dict:
    """FR budget buckets: {category: {bgt, adj, prior, current, balance}}.
    EE categories carry their OP/DUI/DD suffix (e.g. 'SalariesDUI')."""
    buckets: dict = {}
    for name, value in fields.items():
        m_ = BUCKET_RE.match(name)
        if not m_ or isinstance(value, list) or str(value).strip() == "":
            continue   # a blank cell is no value, not $0 (review F-06)
        number = normalise_number(value)
        if isinstance(number, float):
            buckets.setdefault(m_.group(2), {})[BUCKET_KEYS[m_.group(1)]] = number
    return buckets


# ── Grant money (operator 2026-12-02) ─────────────────────────────────────────
# Every figure comes from the grant's own GEARS records, never estimated:
#   award           agreement cumulative total (latest version), else the program's approved
#                   federal total on the agreement, else the FAIN report's funding lines
#   match_committed the approved match on the agreement (EE lblOPDUIMatch, EDUC/TRCC lblApvMatchTotal;
#                   DRE has no match)
#   total_project   approved federal + match on the agreement (EE lblApvProgramTotalMatch,
#                   EDUC/TRCC lblApvProgramTotal)
#   claimed         federal share on the grant's SUBMITTED invoices (linked to it by GEARS)
#   match_provided  match the grantee reported on those invoices: EE Cash + In-kind,
#                   EDUC/TRCC Hard + Soft (= the Financial Report's match column)
#   match_required  the match the invoices say is due (EE MatchAmt, EDUC/TRCC ReqMatch)
# The SHSO Financial Report is a cross-check only: it double-counts some funding lines
# (GR2030: one 402 line listed under two account codes, each at twice the real amount).
# When the sources disagree the grant carries a flag and both figures; nothing is picked.
MONEY_FIELDS = {   # program -> (approved federal total, approved match, total project)
    "EE": ("lblApvProgramTotal", "lblOPDUIMatch", "lblApvProgramTotalMatch"),
    "EDUC": ("lblApvTotal", "lblApvMatchTotal", "lblApvProgramTotal"),
    "TRCC": ("lblApvTotal", "lblApvMatchTotal", "lblApvProgramTotal"),
    "DRE": ("lblDREApvTotal", None, None),
}
MATCH_PROVIDED = {"EE": ("CashMatch", "InKindMatch"), "EDUC": ("HardMatch", "SoftMatch"),
                  "TRCC": ("HardMatch", "SoftMatch")}
MATCH_REQUIRED = {"EE": "MatchAmt", "EDUC": "ReqMatch", "TRCC": "ReqMatch"}
NOT_SUBMITTED_RE = re.compile(r"in process|modifications required", re.I)
INV_MONTHS = ["Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Ext"]
MONEY_TOLERANCE = 1.00   # dollars: rounding between GEARS screens


def amount(value) -> Optional[float]:
    """One parser for every amount: the latest version of a field, '$1,234.50' -> 1234.5.
    None when blank or not a number -- never 0 by guess."""
    if isinstance(value, list):
        value = value[-1] if value else None
    if value is None or str(value).strip() == "":
        return None
    n = normalise_number(value)
    return n if isinstance(n, float) else None


def _bucket_current(buckets: dict, *names: str) -> Optional[float]:
    vals = [(buckets.get(n) or {}).get("current") for n in names]
    vals = [v for v in vals if v is not None]
    return sum(vals) if vals else None


def _claim(buckets: dict) -> Optional[float]:
    """The federal share an invoice claims (D-28). Only FedShare: a total can include match, so an invoice
    without a federal-share figure is unreadable, never estimated from its total (review R05)."""
    return (buckets.get("FedShare") or {}).get("current")


def _fr_duplicates(rows: list[dict]) -> list[list[str]]:
    """Financial Report rows of one grant whose monthly figures are identical (non-zero)."""
    seen: dict = {}
    for r in rows:
        sig = tuple(round(amount(r.get(f"Monthly {m}")) or 0, 2) for m in FIN_MONTHS + ["Extra"])
        if any(sig):
            seen.setdefault(sig, []).append(str(r.get("EA", "")).strip())
    return [eas for eas in seen.values() if len(eas) > 1]


def grant_money(g: dict, invoices: list[dict], fr_rows: list[dict], fain_rows: list[dict]) -> dict:
    f, prog = g.get("fields") or {}, g.get("program", "")
    fed_f, match_f, total_f = MONEY_FIELDS.get(prog, (None, None, None))
    fed_field = amount(f.get(fed_f)) if fed_f else None
    cum = amount(f.get("AllFundsTotalCumulative"))
    fain = sum(amount(r.get(f"Amount {n}")) or 0 for r in fain_rows for n in "1234")
    if cum and cum > 0:
        award, award_source = cum, "agreement (cumulative total)"
    elif fed_field and fed_field > 0:
        award, award_source = fed_field, "agreement (approved federal total)"
    elif fain > 0:
        award, award_source = fain, "FAIN report"
    else:
        award, award_source = None, ""
    match_committed = amount(f.get(match_f)) if match_f else None
    total_project = amount(f.get(total_f)) if total_f else None

    submitted = [i for i in invoices if not NOT_SUBMITTED_RE.search(i.get("status", ""))]
    unreadable = [i["number"] for i in submitted if _claim(i.get("buckets") or {}) is None]
    by_month = {m: 0.0 for m in INV_MONTHS}
    claimed = provided = required = 0.0
    for i in submitted:
        b = i.get("buckets") or {}
        c = _claim(b)
        if c is None:
            continue
        claimed += c
        mon = (document_key(i["number"]).split("-") + ["", ""])[2]
        if mon in by_month:
            by_month[mon] += c
        provided += _bucket_current(b, *MATCH_PROVIDED.get(prog, ())) or 0
        required += _bucket_current(b, MATCH_REQUIRED.get(prog, "")) or 0
    fr_spent = sum(amount(r.get("Total Monthly")) or 0 for r in fr_rows) if fr_rows else None
    fr_match = sum(amount(r.get("Total Monthly Match")) or 0 for r in fr_rows) if fr_rows else None

    flags = []
    if unreadable:
        flags.append({"code": "invoices_unreadable", "text": f"{len(unreadable)} submitted invoice(s) unreadable "
                      f"(GEARS error or no federal-share figure): the readable {len(submitted) - len(unreadable)} "
                      f"claim ${claimed:,.2f}; the full claimed amount is not known from invoices",
                      "numbers": unreadable, "known_invoices": round(claimed, 2)})
    if submitted and not unreadable and fr_spent is not None and abs(claimed - fr_spent) > MONEY_TOLERANCE:
        flags.append({"code": "fr_mismatch", "text": f"Financial Report ${fr_spent:,.2f} vs invoices ${claimed:,.2f}",
                      "fr": round(fr_spent, 2), "invoices": round(claimed, 2)})
    if not submitted and fr_spent:
        flags.append({"code": "fr_without_invoices", "text": f"Financial Report shows ${fr_spent:,.2f} but no "
                      f"submitted invoice is linked to this grant", "fr": round(fr_spent, 2)})
    for eas in _fr_duplicates(fr_rows):
        flags.append({"code": "fr_duplicate_rows", "text": f"Financial Report lists identical amounts under "
                      f"{' and '.join(eas)}", "eas": eas})
    if prog in MATCH_PROVIDED and submitted and not unreadable and fr_match is not None \
            and abs(provided - fr_match) > MONEY_TOLERANCE:
        flags.append({"code": "match_fr_mismatch", "text": f"Match: Financial Report ${fr_match:,.2f} vs "
                      f"invoices ${provided:,.2f}", "fr": round(fr_match, 2), "invoices": round(provided, 2)})
    if None not in (fed_field, match_committed, total_project) \
            and abs(fed_field + match_committed - total_project) > MONEY_TOLERANCE:
        flags.append({"code": "fields_inconsistent", "text": f"Agreement: federal ${fed_field:,.2f} + match "
                      f"${match_committed:,.2f} is not the total project ${total_project:,.2f}"})

    # D-26/D-28: invoices when they can all be read (none submitted = nothing claimed); the Financial Report
    # only when GEARS blocks some of them; unknown (None) when blocked and the report has no row -- never 0
    if not unreadable:
        claimed_v, source, provided_v = claimed, "invoices", provided
    elif fr_rows:
        claimed_v, source, provided_v = fr_spent, "financial report", fr_match
    else:
        claimed_v, source, provided_v = None, "", None
    from_invoices = not unreadable
    r2 = lambda v: round(v, 2) if v is not None else None
    return {
        "award": r2(award), "award_source": award_source,
        "match_committed": r2(match_committed), "total_project": r2(total_project),
        "claimed": r2(claimed_v), "claimed_source": source,
        "claimed_by_month": {m: round(v, 2) for m, v in by_month.items()} if from_invoices else None,
        "match_provided": r2(provided_v) if prog in MATCH_PROVIDED else None,
        "match_required": r2(required) if prog in MATCH_REQUIRED and from_invoices else None,
        "invoices_submitted": len(submitted),
        # what the readable invoices claim, kept even when some are blocked (review R07)
        "claimed_known_invoices": round(claimed, 2), "invoices_unreadable": len(unreadable),
        "financial_report": {"spent": r2(fr_spent), "match": r2(fr_match)} if fr_rows else None,
        "flags": flags,
    }


def qtr_measures(fields: dict) -> list[dict]:
    """EDUC-style per-measure rows (goal / previous / this quarter / current
    total / type). Other programs keep their raw fields only."""
    cols = {"goal": "numDREGrantFundEvals", "previous": "Previous", "this_quarter": "ThisQuarter",
            "current_total": "CurrentTotal", "type": "Type"}
    lists = {k: fields.get(v) for k, v in cols.items()}
    if not isinstance(lists["current_total"], list):
        return []
    n = len(lists["current_total"])
    return [{k: (v[i] if isinstance(v, list) and i < len(v) else "") for k, v in lists.items()}
            for i in range(n)]


def _first_step_person(history: list[dict], *statuses: str) -> str:
    for step in history or []:
        if step["status"] in statuses:
            return step["person"]
    return ""


def _text(value) -> str:
    return " | ".join(value) if isinstance(value, list) else (value or "")


def _last_text(value) -> str:
    """A field repeated across a document's versions: its latest non-empty value (review F-07: a joined
    "A | A | A" grant number was not a grant number)."""
    vals = [str(v).strip() for v in (value if isinstance(value, list) else [value]) if str(v or "").strip()]
    return vals[-1] if vals else ""


def _doc_common(row: dict, rec: dict) -> dict:
    number = document_key(row.get("Application ID", ""))
    return {"number": number, "guid": rec.get("guid", ""), "program": number.split("-")[0],
            "organization": row.get("Grantee", "").strip(), "status": row.get("Status", "").strip(),
            "status_date": row.get("Status Date", "").strip(), "url": rec.get("url", ""),
            "history": rec.get("history", []), "attachments": rec.get("attachments"),
            "pulled_at": rec.get("full_pulled_at"), "fields": rec.get("fields", {}),
            "detail_blocked": rec.get("detail_blocked")}


def _verified_links(links: dict) -> dict:
    """An agreement file recorded before the by-type rule (2026-12-02) has no file name: it may be
    'the first file on the page', so it is not published until --links re-reads the grant."""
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
            doc.update(parent_grant=pg, parent_source=src,
                       measures=qtr_measures(fields),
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
            "detail_blocked": rec.get("detail_blocked"), "links": _verified_links(rec.get("links") or {}),
        })

    # money per grant, from its own linked invoices; the Financial Report and FAIN only as cross-checks
    financial = [normalise_financial_row(r) for r in reports.get("SHSO Financial Report", [])]
    fain_rows = drop_report_columns("FAIN Report", reports.get("FAIN Report", []))
    inv_by_parent: dict = {}
    for i in invoices:
        inv_by_parent.setdefault(document_key((i.get("parent_grant") or "").split("|")[0]), []).append(i)
    for g in grants:
        names = {document_key(n) for n in [g["number"], *g["number_history"]]}
        names |= {re.sub(r"(-(?:GR|LU|MU)\d+)-\d+$", r"\1", n) for n in names}   # amendment -1 (INV-11)
        # INV-11: the Financial Report may carry the amendment number ("...-GR1997-1") while the grant is
        # still on its base number, or the reverse -- exact match on any number, or number + "-<n>"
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
    # figures that disagree between GEARS sources: shown with both values, for SHSO to review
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


def _recent_changes(now: datetime) -> list[dict]:
    if not CHANGE_LOG.exists():
        return []
    cutoff = (now - timedelta(days=CHANGES_WINDOW_DAYS)).isoformat()
    out = []
    with CHANGE_LOG.open("r", encoding="utf-8") as f:
        for line in f:   # a blank or half-written line is skipped, not fatal (review F-11)
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and e.get("to", "") >= cutoff:
                out.append(e)
    return out


def scrub_sensitive(obj):
    """Drop every key matching SENSITIVE_NAME_RE, at any depth. The last line of
    defence before publishing: the legacy FY19-24 file, for one, carries
    'Federal UEI Number' on every grant."""
    if isinstance(obj, dict):
        return {k: scrub_sensitive(v) for k, v in obj.items() if not _is_sensitive_name(str(k))}
    if isinstance(obj, list):
        return [scrub_sensitive(v) for v in obj]
    return obj


def publish_dataset(dataset: dict, stage_results: dict) -> dict:
    """Write this run's own file atomically (always); point manifest.json at it
    only if every stage that ran succeeded -- a stale manifest is how a failed
    run shows. Each run gets a new file name (date + time), so a failed run can
    never overwrite the file the manifest names (review P1). Keeps the newest
    KEEP_DATED_FILES files plus, always, the manifest's current file."""
    dataset = scrub_sensitive(dataset)
    API_DIR.mkdir(parents=True, exist_ok=True)
    stem = f"ggm_data_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}"
    name, n = f"{stem}.json", 1
    while True:   # reserve the name atomically: two runs can never write the same file (review R08)
        try:
            with open(API_DIR / name, "x", encoding="utf-8"):
                break
        except FileExistsError:
            name, n = f"{stem}-{n}.json", n + 1
    tmp = API_DIR / f".{name}.{os.getpid()}.tmp"
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(dataset, f, ensure_ascii=False, default=str)
    os.replace(tmp, API_DIR / name)
    failed = [k for k, ok in stage_results.items() if not ok]
    if not failed:
        manifest = {"current": name, "generated": dataset.get("generated"), "schema": dataset.get("schema"),
                    "records": {k: len(v) for k, v in dataset.items() if isinstance(v, list)}}
        mtmp = API_DIR / f".manifest.json.{os.getpid()}.tmp"
        mtmp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        os.replace(mtmp, API_DIR / "manifest.json")
    else:
        print(f"[Publish] WARNING: stage(s) {failed} failed -- manifest NOT updated")
    current = None
    try:
        current = json.loads((API_DIR / "manifest.json").read_text(encoding="utf-8")).get("current")
    except (OSError, ValueError):
        pass
    dated = sorted((p for p in API_DIR.iterdir() if DATED_FILE_RE.match(p.name)), key=lambda p: p.stat().st_mtime)
    for old in dated[:-KEEP_DATED_FILES]:
        if old.name != current:
            old.unlink()
    return {"file": name, "published": not failed, "failed_stages": failed}


def run_stage_g(stage_results: dict) -> dict:
    print("\n" + "=" * 70 + "\nSTAGE G -- build dataset -> publish (offline)\n" + "=" * 70)
    report_names = ([n for _, n in CYCLE_REPORTS] + [n for _, n in ANNUAL_REPORTS])
    reports = {n: read_csv_rows(OUTPUT_DIR / f"{n}.csv") for n in report_names}
    # the core inputs must exist and hold rows, or the build would publish empty sections (review F-04 / P10)
    stage_results = dict(stage_results)
    for core in ("Application Status Report SHSO", "SHSO Financial Report"):
        if not reports.get(core):
            print(f"[Stage G] ERROR: {core}.csv is missing or empty -- this build will not become current")
            stage_results[f"input:{core}"] = False
    if not (OUTPUT_DIR / "grant_register.csv").exists():
        print("[Stage G] ERROR: grant_register.csv is missing -- this build will not become current")
        stage_results["input:grant_register"] = False
    legacy = {}
    if LEGACY_JSON.exists():
        with LEGACY_JSON.open("r", encoding="utf-8") as f:
            legacy = json.load(f)
    cycle = {}
    if CYCLE_STATUS.exists():
        with CYCLE_STATUS.open("r", encoding="utf-8") as f:
            cycle = json.load(f)
    dataset = build_dataset(
        status_rows=reports["Application Status Report SHSO"],
        register=read_csv_rows(OUTPUT_DIR / "grant_register.csv"),
        store=load_store(DOC_STORE), orgs=load_store(ORG_STORE), reports=reports,
        legacy=legacy, changes=_recent_changes(datetime.now(timezone.utc)), cycle=cycle)
    dataset["run_id"] = RUN.get("id", "")
    result = publish_dataset(dataset, stage_results)
    if RUN.get("id"):   # inconsistencies found by this build (D-32)
        RUN["inconsistencies"] = {k: len(v) for k, v in dataset.get("compliance", {}).items()
                                  if k in ("parent_unknown", "review")}
    result["counts"] = {k: len(v) for k, v in dataset.items() if isinstance(v, list)}
    print(f"[Stage G] {result}")
    return result


# ═══════════════════════════════════════════════════════════════════════════
# PIPELINE WIRING — Stage A, then B, then C
# ═══════════════════════════════════════════════════════════════════════════
async def run_pipeline(
    page: Page,
    stages: str,
    prior_register_override: Optional[str],
) -> None:
    """Run the requested stages, in order: A, then B, then C, then G.

    Stage C needs a "prior" register to diff against. If Stage B runs in
    this same pass, this preserves whatever grant_register.csv already
    exists on disk as that prior snapshot BEFORE Stage B overwrites it
    (unless the caller explicitly overrides the prior path via
    --prior-register). If Stage B does NOT run this pass, Stage C reads
    the existing grant_register.csv as this run's "new" register.
    """
    register_csv_path = OUTPUT_DIR / "grant_register.csv"
    prior_backup_path = OUTPUT_DIR / "grant_register.prior.csv"
    register_rows: Optional[list[dict]] = None
    # Records whether each OTHER stage that ran this pass succeeded, for
    # Stage G's publish gate (see run_stage_g / publish). Left empty if
    # neither a nor b run this pass -- Stage G's gate then passes vacuously.
    stage_ok: dict[str, bool] = {}

    if "a" in stages:
        a_reports = CYCLE_REPORTS + URL_REPORTS
        a_results = await run_stage_a(page, a_reports)
        stage_ok["a"] = all(name in a_results for _, name in a_reports)

    if "b" in stages:
        if prior_register_override is None and register_csv_path.exists():
            shutil.copy2(register_csv_path, prior_backup_path)
            print(f"[Register] preserved pre-run register as prior snapshot -> {prior_backup_path}")
        register_rows = await run_stage_b(page)
        stage_ok["b"] = True

    if "c" in stages:
        if register_rows is None:
            if not register_csv_path.exists():
                print("[Change Detection] no grant_register.csv found and Stage B did not run "
                      "this pass -- skipping Stage C")
                return
            with register_csv_path.open("r", newline="", encoding="utf-8") as f:
                register_rows = list(csv.DictReader(f))
            print(f"[Change Detection] Stage B not run this pass; using existing "
                  f"{register_csv_path} ({len(register_rows)} row(s)) as the 'new' register")

        if prior_register_override is not None:
            prior_path = Path(prior_register_override)
        elif prior_backup_path.exists():
            prior_path = prior_backup_path
        else:
            prior_path = register_csv_path  # only reachable if 'b' didn't run and there's no backup

        result = run_stage_c(register_rows, prior_path)
        out_path = write_register_changes(result)
        print(f"[Change Detection] prior_register={prior_path}  found={result['prior_register_found']}")
        print(f"[Change Detection] new={len(result['new_grants'])} renamed={len(result['renamed'])} "
              f"status_changed={len(result['status_changed'])} unchanged={len(result['unchanged'])}")
        print(f"[Change Detection] wrote -> {out_path}")

    if "g" in stages:
        run_stage_g(stage_ok)


async def main_async(job) -> None:
    """Attach to the operator's logged-in browser over CDP and run `job(page)`."""
    async with async_playwright() as playwright:
        try:
            browser = await playwright.chromium.connect_over_cdp(CDP_URL)
        except Exception as exc:
            print(f"ERROR: could not attach to CDP at {CDP_URL}: {exc}")
            print("Is the logged-in debug browser running? Start it, log in by hand, then re-run.")
            print("STOPPING per task constraints: no browser will be launched and no login will be attempted.")
            sys.exit(1)

        if not browser.contexts:
            print("ERROR: connected to CDP but the browser has no open contexts/pages to attach to.")
            sys.exit(1)
        context = browser.contexts[0]
        page = context.pages[0] if context.pages else await context.new_page()
        print(f"Attached via CDP to existing browser. Starting page: {page.url}")

        await job(page)


def run_cycle_cli(force: bool) -> int:
    """Exit codes for the scheduler: 0 ok/quiet/outside hours, 2 session expired
    or browser not running, 1 any other failure."""
    now = datetime.now()
    if not force and not in_run_window(now):
        write_cycle_status(state="outside_hours", last_attempt=now.astimezone(timezone.utc).isoformat())
        return 0
    result: dict = {}

    async def job(page):
        result.update(await run_cycle(page, now))
    try:
        asyncio.run(main_async(job))
    except SystemExit:   # main_async exits when the CDP browser is not running
        write_cycle_status(state="session_expired", last_attempt=now.astimezone(timezone.utc).isoformat(),
                           message="browser not running -- start it and log in", run_id=RUN.get("id", ""))
        return 2
    except Exception as exc:
        print(f"[Cycle] FAILED: {type(exc).__name__}: {exc}")
        return 1
    print(f"[Cycle] {result.get('state')}: pulled={result.get('pulled')} events={result.get('events')} "
          f"pending={len(result.get('pending', []))} {result.get('message', '')}")
    return 2 if result.get("state") == "session_expired" else 0


async def probe_doc(page: Page, url: str) -> None:
    """Debug: read one document fully and print counts only (no values)."""
    s = BeautifulSoup(await _open(page, url), "html.parser")
    number = s.find(id="docAuxNavTopperLink").get_text(strip=True)
    doc = await fetch_document(page, number, url, {"full", "history"})
    if doc is None:
        print(f"[Probe] {number}: context mismatch after retry")
        return
    print(f"[Probe] {number}: blocks={len(doc['blocks'])} fields={len(doc['fields'])} "
          f"history={len(doc['history'])} attachments={doc['attachments']} "
          f"salary-people-dropped={'HourlyRate' not in doc['fields']}")


def _tracked(mode: str, job) -> int:
    """Run one mode with a run record (D-32): the record is written even when the run fails."""
    start_run(mode)
    code, error = 1, ""
    try:
        r = job()
        code = r if isinstance(r, int) else 0
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    except Exception as exc:   # recorded, then reported
        error = f"{type(exc).__name__}: {exc}"
        print(f"[Run] FAILED: {error}")
    finally:
        status = {}
        if CYCLE_STATUS.exists():
            try:
                status = json.loads(CYCLE_STATUS.read_text(encoding="utf-8"))
            except ValueError:
                pass
        RUN.setdefault("state", "failed" if (error or code == 1) else
                       (status.get("state", "") if status.get("run_id") == RUN.get("id") else "done"))
        path = finish_run({"exit_code": code, "error": error})
        if path:
            print(f"[Run] record: {path}")
    return code


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    no_options = len(sys.argv) == 1

    parser = argparse.ArgumentParser(
        description="v3 pipeline: Stage A (ReportBuilder reports), Stage B (grant register), "
                     "Stage C (change detection), Stage G (normalise/merge/publish, offline)"
    )
    parser.add_argument(
        "--cdp",
        action="store_true",
        help=f"Attach to an already-logged-in browser over CDP at {CDP_URL}. Required for any "
             f"stage combination that includes a or b; ignored (not required) for c/g-only "
             f"runs, which never touch a browser.",
    )
    parser.add_argument(
        "--stages",
        default="abc",
        help="Which stages to run this pass, any combination of a/b/c/g, e.g. 'ab', 'c' or 'g' "
             "(default: abc). A stage combination made up of only c/g is fully offline and does "
             "not require --cdp.",
    )
    parser.add_argument(
        "--prior-register",
        default=None,
        help="Path to a prior grant_register.csv for Stage C to diff against. Default: an "
             "auto-preserved pre-run snapshot of grant_register.csv, or the existing "
             "grant_register.csv itself if Stage B did not run this pass.",
    )
    parser.add_argument("--probe-doc", default=None, metavar="URL",
                        help="Debug: read one document (landing-page URL) and print counts. Needs --cdp.")
    parser.add_argument("--cycle", action="store_true",
                        help="Run one 30-minute change-driven cycle (needs --cdp). Outside 07:00-17:00 "
                             "Mon-Fri it records 'outside_hours' and exits without touching the browser.")
    parser.add_argument("--force", action="store_true", help="With --cycle: ignore the run window.")
    parser.add_argument("--deep", action="store_true",
                        help="First deep pass: read every document once (~7 h). Resumable. Needs --cdp.")
    parser.add_argument("--limit", type=int, default=None, help="With --deep: read at most N documents (trial).")
    parser.add_argument("--annual", action="store_true",
                        help="Re-run only the Score Sheet and FAIN reports (fiscal-year review). Needs --cdp.")
    parser.add_argument("--links", action="store_true",
                        help="Read each grant's landing page once to record its form links (read-only). Needs the GEARS browser.")
    parser.add_argument("--link-parents", action="store_true",
                        help="Re-read the side panel of the grants that reports without a parent link could belong to "
                             "(read-only, one time). Needs the GEARS browser.")
    args = parser.parse_args()

    # D-31: one script, run on demand. With no options it does the whole job: the first full pass when
    # there is no base yet, otherwise the update run (every change in GEARS + every inconsistency check).
    # Every mode leaves a run record (D-32).
    if no_options:
        if _read_snapshot("Application Status Report SHSO") is None:
            sys.exit(_tracked("first run", lambda: asyncio.run(main_async(lambda page: run_deep(page, None)))))
        sys.exit(_tracked("update", lambda: run_cycle_cli(True)))
    if args.deep:
        sys.exit(_tracked("deep", lambda: asyncio.run(main_async(lambda page: run_deep(page, args.limit)))))
    if args.annual:
        sys.exit(_tracked("annual", lambda: asyncio.run(main_async(run_annual_reports))))
    if args.links:
        sys.exit(_tracked("links", lambda: asyncio.run(main_async(run_links))))
    if args.link_parents:
        sys.exit(_tracked("link parents", lambda: asyncio.run(main_async(run_link_parents))))

    if args.cycle:
        sys.exit(_tracked("update", lambda: run_cycle_cli(args.force)))

    if args.probe_doc:
        asyncio.run(main_async(lambda page: probe_doc(page, args.probe_doc)))
        return

    stages = args.stages.strip().lower()
    if not stages or set(stages) - {"a", "b", "c", "g"}:
        print(f"ERROR: --stages must be a combination of a/b/c/g only (got {args.stages!r})")
        sys.exit(1)

    needs_browser = bool(set(stages) & {"a", "b"})

    if not needs_browser:
        # c/g only -- purely offline stages. No browser, no CDP, ever (this is a
        # hard requirement for Stage G specifically: a portal scrape may be
        # running concurrently in the production folder and must not be
        # disturbed by this script also attaching to a browser).
        run_offline_stages(stages, args.prior_register)
        return

    if not args.cdp:
        print("This script only supports --cdp mode (attach to an existing, already-logged-in browser).")
        print("Run: py master_scrape_v3.py --cdp")
        sys.exit(1)

    asyncio.run(main_async(lambda page: run_pipeline(page, stages, args.prior_register)))


def run_offline_stages(stages: str, prior_register_override: Optional[str]) -> None:
    """Run any combination of the purely-offline stages (c, g) with NO
    browser and NO CDP connection at all. Stage C here is the same offline
    diff the async pipeline's 'c' block runs (reads the existing
    grant_register.csv, writes register_changes.json) -- duplicated in
    miniature here rather than reusing run_pipeline() so this path never
    touches asyncio/Playwright.
    """
    stage_ok: dict[str, bool] = {}
    register_csv_path = OUTPUT_DIR / "grant_register.csv"
    prior_backup_path = OUTPUT_DIR / "grant_register.prior.csv"

    if "c" in stages:
        if not register_csv_path.exists():
            print("[Change Detection] no grant_register.csv found -- skipping Stage C")
        else:
            with register_csv_path.open("r", newline="", encoding="utf-8") as f:
                register_rows = list(csv.DictReader(f))
            if prior_register_override is not None:
                prior_path = Path(prior_register_override)
            elif prior_backup_path.exists():
                prior_path = prior_backup_path
            else:
                prior_path = register_csv_path
            result = run_stage_c(register_rows, prior_path)
            out_path = write_register_changes(result)
            print(f"[Change Detection] prior_register={prior_path}  found={result['prior_register_found']}")
            print(f"[Change Detection] new={len(result['new_grants'])} renamed={len(result['renamed'])} "
                  f"status_changed={len(result['status_changed'])} unchanged={len(result['unchanged'])}")
            print(f"[Change Detection] wrote -> {out_path}")

    if "g" in stages:
        run_stage_g(stage_ok)


if __name__ == "__main__":
    main()
