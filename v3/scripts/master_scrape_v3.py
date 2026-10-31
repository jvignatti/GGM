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
  Stage C2: offline change-feed detector — full-row diff of the
           Application Status Report SHSO.csv against a prior snapshot,
           keyed on Application ID, into v3/data/change_plan.json. This
           is what lets the pipeline (run 3-4x/day) skip re-scraping all
           ~1700 documents on a run where nothing changed. See the big
           block below Stage C for why this MUST be a full-row diff and
           not a status-only diff.
  Stage D: budget + indirect cost refresh — live scrape of every grant's
           own landing page (from v3/data/grant_register.csv), harvesting
           EVERY data-igx-alias/data-igx-saved pair plus the budget
           section's own rendered row/column structure, then deriving
           canonical budget fields (approved federal total, requested
           federal total, match, program total, per-category
           approved/requested amounts including indirect costs) through
           an explicit, fully-commented per-grant-type table — never a
           blind alias guess. See the big block above run_stage_d for the
           three verified vendor schemas (EDUC/TRCC, EE, DRE) and the
           three real incidents this exists to stop from recurring.
  Stage G: offline normalise -> merge -> publish. Reads the Stage A/B
           CSVs plus the production pipeline's CSVs (read-only) and
           old_gears_data.json, nests Financial Reimbursement detail
           onto invoices, attaches per-grant contacts and register
           enrichment onto grants, merges in legacy GEARS records, and
           publishes a dated grants_data_<date>.json + gated
           data-manifest.json for the dashboard. 100% offline — no
           browser, no CDP, no network, no login.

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
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from bs4 import BeautifulSoup
from playwright.async_api import Page, async_playwright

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
# Inputs still produced by the v2 pipeline until Stage G builds from the document
# store. Copied once by hand; git-ignored. Removed when Stage G stops reading them.
V2_INPUTS = OUTPUT_DIR / "v2_inputs"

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


def drop_report_columns(name: str, rows: list[dict]) -> list[dict]:
    """Remove sensitive columns (REPORT_DROP_COLUMNS) before a report leaves memory."""
    drop = REPORT_DROP_COLUMNS.get(name, set())
    return [{k: v for k, v in r.items() if k not in drop} for r in rows] if drop else rows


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
        if cur_count != prev_count or (cur_text and cur_text != prev_text):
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
    rows = await _scrape_report_raw(page, guid, name)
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
    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)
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
        if cur_count != prev_count or (cur_key and cur_key != prev_key):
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
# STAGE C2 — change-feed detector (offline, pure function)
# ═══════════════════════════════════════════════════════════════════════════
# The pipeline runs 3-4x/day on weekdays and must behave like an API.
# Re-scraping all ~1700 documents' individual forms every run is untenable.
# The design: run the Application Status Report first (Stage A already
# does), diff it against the previous run's snapshot, and only scrape what
# changed. This report is uniquely suited to that because it covers ALL
# 1703 documents in one fetch -- 177 grants, 1127 invoices, 399 quarterly
# reports -- each with a Status, plus 9 contact fields on the grant rows.
#
# ⚠⚠ THIS MUST BE A FULL-ROW DIFF, NOT A STATUS DIFF. A Project Director
# change updates this report WITHOUT triggering any Status change.
# Observed live: between a 09:51 export and a 13:16 scrape,
# EE-2027-Washington-00007's Authorizing Official changed (Bret Meyer ->
# Marc Poulin) and EDUC-2027-WindhamCSD-00013's Project Director changed
# (Christopher Norton -> Kaylie Cadorette), while Status and Status Date
# stayed byte-identical on both rows. A status-only detector would never
# see these, and the dashboard would show a stale point of contact
# indefinitely. So every column is hashed/compared, not just Status.

STATUS_REPORT_CSV = OUTPUT_DIR / "Application Status Report SHSO.csv"
STATUS_SNAPSHOT_CSV = OUTPUT_DIR / "status_snapshot.csv"
CHANGE_PLAN_JSON = OUTPUT_DIR / "change_plan.json"

# ⚠ MUST be excluded from the row hash/diff. It increments every single
# day, so including it would mark all ~1700 documents "changed" on every
# morning's run -- the optimisation would appear implemented while
# delivering nothing, because every run would still trigger a full
# re-scrape of everything. It is also a column the operator has confirmed
# is broken, and one Stage G's own merge already drops from output.
DAYS_IN_STATUS_COL = "Days In Current Status"
APPLICATION_ID_COL = "Application ID"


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


def _row_signature(row: dict) -> tuple:
    """Canonical, hashable signature of `row` over every column EXCEPT
    Application ID (the join key) and Days In Current Status (excluded --
    see DAYS_IN_STATUS_COL above). Values are stringified and .strip()ed
    on both sides so a portal trailing-space quirk (see INV-6 in
    architecture.md) can't manufacture a phantom change.

    Two rows with this same signature are considered identical for change
    detection purposes; a difference here is what triggers 'changed'.
    """
    return tuple(sorted(
        (k, str(v).strip())
        for k, v in row.items()
        if k not in (None, APPLICATION_ID_COL, DAYS_IN_STATUS_COL)
    ))


def _diff_fields(current_row: dict, prior_row: dict) -> list[str]:
    """Names of every column (excluding Application ID / Days In Current
    Status) whose stripped value differs between the two rows. Union of
    both rows' keys, so a column appearing/disappearing between exports
    is also caught rather than silently ignored."""
    keys = (set(current_row.keys()) | set(prior_row.keys())) - {
        None, APPLICATION_ID_COL, DAYS_IN_STATUS_COL,
    }
    changed = [
        k for k in keys
        if str(current_row.get(k, "")).strip() != str(prior_row.get(k, "")).strip()
    ]
    return sorted(changed)


def compute_change_plan(current_rows: list[dict], prior_rows) -> dict:
    """PURE function -- full-row diff of `current_rows` (this run's
    Application Status Report) against `prior_rows` (the prior snapshot,
    or None if no snapshot exists yet).

    Keyed on Application ID (.strip()ed). Every row is hashed over every
    column EXCEPT Days In Current Status (see the warning above) to
    decide new/changed/unchanged; changed rows also get a `fields` list
    naming exactly which columns moved, via _diff_fields().

    `prior_rows=None` means "no prior snapshot found" -- every row in
    `current_rows` is classified 'new', and `prior_snapshot_found` is
    False in the output, rather than raising.

    Returns the change_plan.json structure documented in the task brief:
    {generated, prior_snapshot_found, totals, grants, invoices, qtrs, work}.
    """
    generated = datetime.now(timezone.utc).isoformat()
    prior_snapshot_found = prior_rows is not None

    prior_by_id: dict[str, dict] = {}
    if prior_snapshot_found:
        for row in prior_rows:
            key = str(row.get(APPLICATION_ID_COL, "")).strip()
            if key:
                prior_by_id[key] = row

    totals = {"new": 0, "changed": 0, "unchanged": 0}
    by_kind: dict[str, list[dict]] = {"grant": [], "invoice": [], "qtr": []}

    for row in current_rows:
        app_id = str(row.get(APPLICATION_ID_COL, "")).strip()
        if not app_id:
            continue  # defensive: skip any stray row with no key at all

        prior_row = prior_by_id.get(app_id) if prior_snapshot_found else None

        if prior_row is None:
            reason = "new"
            fields: list[str] = []
        elif _row_signature(row) == _row_signature(prior_row):
            totals["unchanged"] += 1
            continue
        else:
            reason = "changed"
            fields = _diff_fields(row, prior_row)

        totals[reason] += 1
        kind = classify_kind(app_id)
        by_kind[kind].append({"id": app_id, "reason": reason, "fields": fields})

    work = {
        "scrape_grants": len(by_kind["grant"]),
        "scrape_invoices": len(by_kind["invoice"]),
        "scrape_qtrs": len(by_kind["qtr"]),
    }
    work["any"] = bool(by_kind["grant"] or by_kind["invoice"] or by_kind["qtr"])

    return {
        "generated": generated,
        "prior_snapshot_found": prior_snapshot_found,
        "totals": totals,
        "grants": by_kind["grant"],
        "invoices": by_kind["invoice"],
        "qtrs": by_kind["qtr"],
        "work": work,
    }


def write_change_plan(plan: dict) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = OUTPUT_DIR / ".change_plan.json.tmp"
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(plan, f, indent=2)
    os.replace(tmp_path, CHANGE_PLAN_JSON)
    return CHANGE_PLAN_JSON


def run_stage_c2(commit_snapshot: bool = False) -> dict:
    """Offline change-feed detector. Reads STATUS_REPORT_CSV (required --
    this is Stage A's own output, so a missing file is a hard failure, not
    a silent 'no changes'), diffs it against STATUS_SNAPSHOT_CSV (optional
    -- first run has none), writes change_plan.json, and returns the plan.

    `commit_snapshot`: only when True does this stage copy the just-read
    STATUS_REPORT_CSV over STATUS_SNAPSHOT_CSV, advancing the snapshot.
    Default False -- the snapshot must not advance until the run that
    consumed this plan has actually succeeded, otherwise a failed run
    silently swallows the changes it never processed. The caller (the
    pipeline's --stages wiring) is responsible for passing True only at
    the end of a successful run.
    """
    print("\n" + "=" * 70)
    print("STAGE C2 -- change-feed detector (offline)")
    print("=" * 70)

    if not STATUS_REPORT_CSV.exists():
        raise FileNotFoundError(
            f"run_stage_c2: required input not found: {STATUS_REPORT_CSV} "
            f"(this is Stage A's own output -- run Stage A first)"
        )
    with STATUS_REPORT_CSV.open("r", newline="", encoding="utf-8-sig") as f:
        current_rows = list(csv.DictReader(f))

    prior_rows = None
    if STATUS_SNAPSHOT_CSV.exists():
        with STATUS_SNAPSHOT_CSV.open("r", newline="", encoding="utf-8-sig") as f:
            prior_rows = list(csv.DictReader(f))
    else:
        print(f"[Change Feed] no prior snapshot found at {STATUS_SNAPSHOT_CSV} -- "
              f"treating all {len(current_rows)} row(s) as new")

    plan = compute_change_plan(current_rows, prior_rows)

    out_path = write_change_plan(plan)
    print(f"[Change Feed] prior_snapshot_found={plan['prior_snapshot_found']}  "
          f"totals={plan['totals']}")
    print(f"[Change Feed] work -> scrape_grants={plan['work']['scrape_grants']} "
          f"scrape_invoices={plan['work']['scrape_invoices']} "
          f"scrape_qtrs={plan['work']['scrape_qtrs']} any={plan['work']['any']}")
    print(f"[Change Feed] wrote -> {out_path}")

    if commit_snapshot:
        shutil.copy2(STATUS_REPORT_CSV, STATUS_SNAPSHOT_CSV)
        print(f"[Change Feed] snapshot committed -> {STATUS_SNAPSHOT_CSV}")
    else:
        print("[Change Feed] commit_snapshot=False -- snapshot NOT advanced "
              "(caller must commit only after a successful downstream run)")

    return plan


# ═══════════════════════════════════════════════════════════════════════════
# STAGE D — budget + indirect cost refresh (live scrape of grant landing pages)
# ═══════════════════════════════════════════════════════════════════════════
# WHY THIS STAGE EXISTS, IN ONE SENTENCE: reading a vendor alias without
# type-awareness never errors — it silently returns nothing or the wrong
# number — and that has produced confidently-wrong financial figures THREE
# separate times:
#   1. All 48 EE grants returned an empty approved-federal-total because the
#      budget block was hard-coded to EDUC/TRCC alias names (EE has no
#      lblApvTotal at all).
#   2. Reading lblFedTotal on a DRE grant gives the REQUESTED figure, not the
#      approved one (lblFedTotalApr) -- "Apr" means Approved, NOT April.
#   3. Reading GrantPayment on a DRE grant invented discrepancies where the
#      vendor actually renders lblGrantPayment.
# The fix is: never hardcode a single alias table across grant types, always
# resolve through an explicit PER-TYPE table (built from real, live-verified
# pages, see below), cross-check the value's own row label from the page's
# rendered text wherever possible, and RAISE rather than substitute a
# different figure when something expected is missing.
#
# VERIFIED FACTS (checked live over CDP, 2026-08-25, against these real
# grants -- do NOT re-derive by re-scraping and diffing):
#   - EDUC-2025-Milton-00001-GR1924 (EDUC) and TRCC-2025-VTRANS-00021-LU0239
#     (TRCC) share one schema: a single budget section with column headers
#     "Budget Category | Federal Requested Amount | Estimated Approved
#     Amount". Approved federal total = lblApvTotal (row label "Total").
#     Match-inclusive approved total = lblApvProgramTotal (row label
#     "Total Program") -- note this is a DIFFERENT row from EE's
#     same-named alias below; see the EE note.
#   - EE-2025-Winhall-00002-GR1931 (EE): budgets are split into three
#     program-area sections (OP/DUI/DD) plus Equipment, each rendered as
#     its OWN <section> with NO repeated column header -- only one header
#     row exists on the whole page ("Budget Category | Requested Amount |
#     Estimated Approval Amount*") and it applies to every section that
#     follows it in document order. EE has NO lblApvTotal alias at all.
#     The federal-only approved total is lblApvProgramTotal (row label
#     "Total (OP, DUI, DD & Equipment)"); the match-INCLUSIVE approved
#     total is the differently-named lblApvProgramTotalMatch (row label
#     "Total (OP, DUI, DD, Equipment & Match)"). Reading the wrong one of
#     this pair is exactly incident #1 above.
#   - DRE-2025-Chittenden-00002-GR1907 (DRE): only ~18 aliases, completely
#     different names (lblFedSalaries/lblFedSalariesApr,
#     lblFedSupplies/lblFedSuppliesApr, lblFedTravel_Training/
#     lblFedTravelTicketing [sic, no relation to "ticketing" -- vendor
#     name], lblFedEquipment/lblFedEquipmentApr,
#     lblFedIndirectCosts/lblFedIndirectCostsApr, lblFedTotal/
#     lblFedTotalApr). DRE DOES have a labelled budget section rendered
#     with the exact same div-based row/column structure as EDUC/TRCC/EE
#     (row label "Total" for lblFedTotal/lblFedTotalApr) -- an earlier
#     "crude DOM walk" reportedly found no labelled section on this page,
#     which is almost certainly because it searched for an HTML <table>
#     element; NONE of the three grant types render their budget block as
#     an actual <table> -- all three use Infragistics'
#     div.repeatableBoxSeparator > div.form-element row/column layout
#     (verified structurally identical across all three types today).
#   - Only four grant-number prefixes exist in v3/data/grant_register.csv
#     (177 rows, checked 2026-08-25): EDUC (80), EE (70), DRE (16), TRCC
#     (11). Zero of any other prefix.
#   - New tabs opened via `context.new_page()` on this portal's CDP session
#     were observed to hang indefinitely on navigation (root-caused during
#     this stage's development to a stuck prior tab poisoning Playwright's
#     own connect_over_cdp() target auto-attach, not a portal issue per
#     se) -- Stage D therefore reuses the SAME existing page Stage A/B
#     already navigate in place, exactly like those stages already do,
#     rather than opening a new tab per grant.
#
# THE VENDOR'S OWN RENDERED STRUCTURE (verified live, all three types):
#   Each budget "row" is a <div class="col-sm-12 no-pad text-left"> whose
#   child <div class="repeatableBoxSeparator"> contains one
#   <div class="form-element"> per column, in document order:
#     - a HEADER row: 2+ cells, all plain text (no data-igx-alias inside
#       any cell) -- these are the column header strings.
#     - a CATEGORY-LABEL row: exactly 1 non-empty cell, no aliases (e.g.
#       "Personal Services" / "OP") -- pure visual grouping, carries no
#       value.
#     - a DATA row: cell[0] is the row's plain-text label (e.g. "Total",
#       "Salaries and Benefits"); cells[1:] each wrap one aliased
#       <input data-igx-alias=... data-igx-saved=...>, positionally
#       aligned to the same-index column header.
#   harvest_landing() walks every such row in document order, keeping a
#   running "current column headers" state that updates on every header
#   row and is applied to every data row until the next header row is
#   seen -- this is what correctly threads EE's single header across its
#   five following sections (OP/DUI/DD/Equipment/Totals) without needing
#   per-<section> scoping.


class BudgetFieldMissing(ValueError):
    """Raised by derive_budget() when a required alias or label-matrix
    entry is absent, blank, or under an unexpected row label. This is a
    HARD, INTENTIONAL failure -- see the module-level incident list above.
    Nothing in this file ever catches this to substitute a different
    figure; callers (run_stage_d) catch it only to record a per-grant
    failure and move on to the next grant."""


def harvest_landing(html: str) -> dict:
    """PURE function (no I/O) -- testable offline against a saved landing-
    page HTML dump. Captures, for one grant landing page:

      aliases: EVERY data-igx-alias -> data-igx-saved pair on the whole
          page, raw and complete. Discard nothing -- this is the audit
          trail that makes a vendor change visible rather than silent.
          (A handful of aliases, e.g. checkbox controls like "chkMatch",
          have data-igx-saved=None; that is preserved as-is.)

      label_matrix: a list of {row_label, column_header, alias, value}
          dicts, one per aliased cell found inside a budget-style row (see
          the module docstring for the row/column structure). Built by
          walking every div.repeatableBoxSeparator on the page in document
          order and threading a running "current column headers" state
          across header/category/data rows exactly as the vendor renders
          them (see above) -- i.e. "walk up from an aliased element to the
          enclosing row, read its column header and row label" from the
          vendor's own text, not from alias names.

      columns: the raw column header strings of the FIRST header row found
          on the page (e.g. ["Budget Category", "Federal Requested
          Amount", "Estimated Approved Amount"]). All three verified grant
          types render exactly one header row per landing page (EE's
          single header applies to five sections that follow it), so this
          flat list is the representative header set for the whole page;
          label_matrix entries reflect the *actual* running header at each
          row regardless, so a page with more than one header row (should
          one ever appear) is still handled correctly there even though
          `columns` only surfaces the first.

    Never raises on a page with no budget section at all (label_matrix and
    columns then come back empty) -- derive_budget() is what turns a
    missing/blank required field into a loud failure, so this parsing step
    stays a pure, always-succeeding capture of whatever is actually there.
    """
    soup = BeautifulSoup(html, "html.parser")

    aliases: dict[str, Optional[str]] = {}
    for el in soup.select("[data-igx-alias]"):
        alias = el.get("data-igx-alias")
        if alias:
            aliases[alias] = el.get("data-igx-saved")

    label_matrix: list[dict] = []
    columns: list[str] = []
    current_columns: list[str] = []

    for row in soup.select("div.repeatableBoxSeparator"):
        cells = row.find_all("div", class_="form-element", recursive=False)
        if len(cells) < 2:
            continue  # not a multi-column row -- nothing to align (e.g. a footnote)

        cell_aliases: list[Optional[str]] = []
        cell_alias_elems = []
        cell_texts: list[str] = []
        for c in cells:
            alias_el = c.select_one("[data-igx-alias]")
            cell_aliases.append(alias_el.get("data-igx-alias") if alias_el is not None else None)
            cell_alias_elems.append(alias_el)
            cell_texts.append(c.get_text(" ", strip=True))

        has_alias = any(cell_aliases)
        non_empty_texts = sum(1 for t in cell_texts if t)

        if not has_alias and non_empty_texts >= 2:
            # HEADER row: every cell is plain text, more than one populated.
            current_columns = cell_texts
            if not columns:
                columns = cell_texts
            continue

        if not has_alias:
            continue  # CATEGORY-LABEL row (e.g. "Personal Services") -- no value to record

        row_label = cell_texts[0]
        for i in range(1, len(cells)):
            alias = cell_aliases[i]
            if not alias:
                continue
            column_header = current_columns[i] if i < len(current_columns) else f"column_{i}"
            label_matrix.append({
                "row_label": row_label,
                "column_header": column_header,
                "alias": alias,
                "value": cell_alias_elems[i].get("data-igx-saved"),
            })

    return {"aliases": aliases, "label_matrix": label_matrix, "columns": columns}


def _resolve_total_field(harvest: dict, alias: str, expected_row_label: str,
                          canonical_field: str, grant_type: str) -> tuple[float, str]:
    """Resolve one canonical TOTAL field, preferring the label matrix (the
    vendor's own rendered text) over the alias name alone.

    Raises BudgetFieldMissing (never falls back to a different figure) if:
      - the alias is entirely absent, or its saved value is blank, or
      - the alias has no label_matrix entry at all (the page's row/column
        structure didn't produce one -- the layout may have changed), or
      - the label_matrix entry's row_label doesn't match `expected_row_label`
        exactly (this is the direct fix for incident #1/#2 above: EE's
        lblApvProgramTotal and lblApvProgramTotalMatch are easy to confuse,
        and this check catches exactly that kind of drift).

    Returns (numeric_value, provenance_string) where provenance is
    "label:<column header text>" when the label-matrix cross-check passed.
    """
    aliases = harvest["aliases"]
    if alias not in aliases or aliases[alias] in (None, ""):
        raise BudgetFieldMissing(
            f"[{grant_type}] {canonical_field}: alias {alias!r} is absent or blank on this "
            f"landing page -- refusing to substitute a different figure (see the Stage D "
            f"module docstring's incident list)."
        )
    raw_value = aliases[alias]

    matches = [e for e in harvest["label_matrix"] if e["alias"] == alias]
    if not matches:
        raise BudgetFieldMissing(
            f"[{grant_type}] {canonical_field}: alias {alias!r} has a value ({raw_value!r}) but "
            f"no label-matrix entry was found for it -- the vendor's row/column layout for this "
            f"grant type may have changed; refusing to trust the alias alone."
        )
    actual_label = matches[0]["row_label"].strip()
    if actual_label != expected_row_label:
        raise BudgetFieldMissing(
            f"[{grant_type}] {canonical_field}: alias {alias!r} sits under row label "
            f"{actual_label!r}, expected {expected_row_label!r} -- refusing to trust this figure. "
            f"(Reading the right alias under the wrong row is exactly how a prior reconciliation "
            f"check invented false discrepancies.)"
        )
    return normalise_number(raw_value), f"label:{matches[0]['column_header'].strip()}"


# ── PER-GRANT-TYPE FIELD TABLES ────────────────────────────────────────────
# One place, fully commented, each entry traceable to a real verified page
# (see the module docstring above). canonical_field -> (alias, expected row
# label) for totals; category_name -> (requested_alias, approved_alias) for
# budget-line breakdowns (including indirect costs).

EDUC_TRCC_TOTALS = {
    "requested_federal_total": ("lblFedTotal", "Total"),
    "approved_federal_total":  ("lblApvTotal", "Total"),
    "requested_match_total":   ("lblMatchTotal", "Match"),
    "match_total":             ("lblApvMatchTotal", "Match"),
    "requested_program_total": ("lblProgramTotal", "Total Program"),
    "approved_program_total":  ("lblApvProgramTotal", "Total Program"),
}
EDUC_TRCC_CATEGORIES = {
    "salaries_and_benefits": ("lblFedSalaries", "monApvSalaries"),
    "contract_services":     ("lblFedContract", "monApvContract"),
    "supplies":              ("lblFedSupplies", "monApvFedSupplies1"),
    "mileage_travel":        ("lblFedMileageTravel", "monApvFedMileageTravel"),
    "equipment":             ("lblFedEquipment", "monApvEquipment"),
    "other_operating":       ("lblFedOperatingExpense", "monApvOperatingExpense"),
    "indirect_costs":        ("lblIndirectCostsTotal", "monApvIndirectCostsTotal"),
}

EE_AREAS = ["OP", "DUI", "DD"]


def _build_ee_categories() -> dict:
    fields = {}
    for area in EE_AREAS:
        low = area.lower()
        fields[f"{low}_salaries_and_benefits"] = (f"lbl{area}Salaries", f"monApv{area}Salaries")
        fields[f"{low}_mileage"] = (f"lbl{area}Mileage", f"monApv{area}Mileage")
        fields[f"{low}_travel"] = (f"lbl{area}Travel", f"monApv{area}Travel")
        fields[f"{low}_indirect_costs"] = (f"lblIndirectCostsTotal{area}", f"monApv{area}Indirect")
    fields["equipment"] = ("lblEquipmentFinalTotal", "monApvEquipmentFinal")
    return fields


EE_CATEGORIES = _build_ee_categories()
# ⚠ EE has NO lblApvTotal alias (incident #1). approved_federal_total MUST
# come from lblApvProgramTotal, cross-checked against row label "Total (OP,
# DUI, DD & Equipment)" -- NOT lblApvProgramTotalMatch (row label "Total
# (OP, DUI, DD, Equipment & Match)"), which is match-inclusive.
EE_TOTALS = {
    "requested_federal_total": ("lblProgramTotal", "Total (OP, DUI, DD & Equipment)"),
    "approved_federal_total":  ("lblApvProgramTotal", "Total (OP, DUI, DD & Equipment)"),
    "match_total":             ("lblOPDUIMatch", "Match"),
    "approved_program_total":  ("lblApvProgramTotalMatch", "Total (OP, DUI, DD, Equipment & Match)"),
}

# ⚠ "Apr" suffix = Approved, NOT April (incident #2). lblFedTotal is
# REQUESTED; lblFedTotalApr is APPROVED.
DRE_TOTALS = {
    "requested_federal_total": ("lblFedTotal", "Total"),
    "approved_federal_total":  ("lblFedTotalApr", "Total"),
}
DRE_CATEGORIES = {
    "salaries_benefits_mileage": ("lblFedSalaries", "lblFedSalariesApr"),
    "supplies":                  ("lblFedSupplies", "lblFedSuppliesApr"),
    "travel_training":           ("lblFedTravel_Training", "lblFedTravelTraining"),
    "equipment":                 ("lblFedEquipment", "lblFedEquipmentApr"),
    "indirect_costs":            ("lblFedIndirectCosts", "lblFedIndirectCostsApr"),
}
# DRE has no match/program-total concept in its ~18 aliases (verified live)
# -- DRE_TOTALS intentionally has no match_total/approved_program_total key;
# derive_budget() simply never populates those fields for a DRE grant,
# rather than fabricating a zero.

GRANT_TYPE_TABLES = {
    "EDUC": (EDUC_TRCC_TOTALS, EDUC_TRCC_CATEGORIES),
    "TRCC": (EDUC_TRCC_TOTALS, EDUC_TRCC_CATEGORIES),
    "EE":   (EE_TOTALS, EE_CATEGORIES),
    "DRE":  (DRE_TOTALS, DRE_CATEGORIES),
}

GRANT_TYPE_RE = re.compile(r"^([A-Za-z]+)-")


def classify_grant_type(grant_number: str) -> str:
    """EDUC | TRCC | EE | DRE | UNKNOWN, from the Grant Number's prefix
    alone (text before the first '-'). These are the only four prefixes
    ever seen in v3/data/grant_register.csv (verified 2026-08-25: EDUC 80,
    EE 70, DRE 16, TRCC 11, 177 total -- zero of any other prefix). A new,
    unrecognized prefix returns "UNKNOWN" rather than guessing a table --
    callers must treat that as a per-grant failure, not a silent skip."""
    m = GRANT_TYPE_RE.match((grant_number or "").strip())
    prefix = m.group(1).upper() if m else ""
    return prefix if prefix in GRANT_TYPE_TABLES else "UNKNOWN"


def derive_budget(harvest: dict, grant_type: str) -> dict:
    """Produce canonical budget fields from one harvest_landing() result.

    Returns a dict with whichever of requested_federal_total,
    approved_federal_total, requested_match_total, match_total,
    requested_program_total, approved_program_total this grant TYPE
    actually exposes (see the per-type tables above -- DRE has neither
    match field), a `categories` dict of {requested, approved} per budget
    line (including indirect_costs), and a `source` dict recording exactly
    where every field came from ("label:<column header>" for label-matrix-
    verified totals, "alias:<name>" for category lines), so provenance is
    inspectable rather than assumed.

    Raises BudgetFieldMissing (never substitutes a different figure) if:
      - `grant_type` isn't one of EDUC/TRCC/EE/DRE,
      - any of this type's TOTAL fields fails _resolve_total_field's
        alias/label/row-label checks, or
      - a category alias is entirely ABSENT from `harvest["aliases"]`
        (a genuine schema change). A category alias that IS present but
        blank (DRE's Equipment/Travel & Training lines are legitimately
        blank on grants with $0 in that category, verified live) is
        treated as 0.0 via normalise_number, same as Stage G's financial
        normalisation -- that is a real zero, not a missing field.
    """
    if grant_type not in GRANT_TYPE_TABLES:
        raise BudgetFieldMissing(f"derive_budget: unrecognized grant_type {grant_type!r}")
    totals_map, categories_map = GRANT_TYPE_TABLES[grant_type]

    result: dict = {}
    source: dict = {}

    for field, (alias, expected_label) in totals_map.items():
        value, prov = _resolve_total_field(harvest, alias, expected_label, field, grant_type)
        result[field] = value
        source[field] = prov

    aliases = harvest["aliases"]
    categories: dict = {}
    cat_source: dict = {}
    for cat_name, (req_alias, apv_alias) in categories_map.items():
        entry = {}
        entry_source = {}
        for kind, alias in (("requested", req_alias), ("approved", apv_alias)):
            if alias not in aliases:
                raise BudgetFieldMissing(
                    f"[{grant_type}] category {cat_name!r} ({kind}): alias {alias!r} is not "
                    f"present at all on this landing page -- this grant type's schema may have "
                    f"changed; refusing to silently omit it."
                )
            entry[kind] = normalise_number(aliases[alias])
            entry_source[kind] = f"alias:{alias}"
        categories[cat_name] = entry
        cat_source[cat_name] = entry_source

    result["categories"] = categories
    source["categories"] = cat_source
    result["source"] = source
    return result


async def run_stage_d(page: Page, grant_rows: list[dict]) -> list[dict]:
    """For each grant in `grant_rows` (v3/data/grant_register.csv rows),
    navigate its Landing Page, harvest, derive canonical budget fields, and
    collect one record per grant. Writes v3/data/grant_budgets.csv (flat)
    and v3/data/grant_budgets_raw.json (full harvest incl. all aliases).

    Uses page.goto(...) + a short settle (NAV_PAUSE) -- explicitly NOT
    page.wait_for_load_state("networkidle"): DocumentForm-family pages
    (which landing pages are part of) hold background connections open and
    never reach networkidle (a 30s timeout was hit doing exactly this
    during development). The default goto() wait_until="load" plus a
    settle sleep is what Stage A/B already rely on and is what this stage
    uses too.

    Reuses the SAME existing page Stage A/B already navigate in place
    (passed in as `page`) rather than opening a new tab -- see the module
    docstring's note on new tabs hanging on this portal's CDP session.

    One grant's failure (BudgetFieldMissing, an unrecognized grant-number
    prefix, a missing Landing Page, or a navigation error) is recorded and
    the run continues with the next grant -- a single vendor-layout
    surprise on one grant must not block refreshing the other ~176.
    """
    results: list[dict] = []
    failures: list[dict] = []

    for row in grant_rows:
        grant_number = row.get("Grant Number", "").strip()
        landing_page = row.get("Landing Page", "").strip()
        doc_guid = row.get("Document GUID", "").strip()

        if not landing_page:
            print(f"[Stage D] {grant_number}: SKIPPED -- no Landing Page in grant_register.csv")
            failures.append({"Grant Number": grant_number, "Document GUID": doc_guid,
                              "error": "no Landing Page in grant_register.csv"})
            continue

        grant_type = classify_grant_type(grant_number)
        if grant_type == "UNKNOWN":
            print(f"[Stage D] {grant_number}: SKIPPED -- unrecognized grant-number prefix")
            failures.append({"Grant Number": grant_number, "Document GUID": doc_guid,
                              "error": "unrecognized grant-number prefix (not EDUC/TRCC/EE/DRE)"})
            continue

        try:
            print(f"[Stage D] {grant_number} ({grant_type}) -> {landing_page}")
            await page.goto(landing_page, timeout=PAGE_TIMEOUT)
            await asyncio.sleep(NAV_PAUSE)
            html = await page.content()
            harvest = harvest_landing(html)
            derived = derive_budget(harvest, grant_type)
        except Exception as exc:
            print(f"[Stage D] {grant_number} FAILED: {exc}")
            failures.append({"Grant Number": grant_number, "Document GUID": doc_guid, "error": str(exc)})
            continue

        results.append({
            "Grant Number": grant_number,
            "Document GUID": doc_guid,
            "grant_type": grant_type,
            "derived": derived,
            "harvest": harvest,
        })

    print(f"[Stage D] {len(results)}/{len(grant_rows)} grant(s) refreshed, {len(failures)} failure(s)")
    if failures:
        print(f"[Stage D] failures: {failures}")

    write_stage_d_outputs(results, failures)
    return results


def write_stage_d_outputs(results: list[dict], failures: list[dict]) -> tuple[Path, Path]:
    """Write v3/data/grant_budgets.csv (flat, one row per grant: canonical
    total fields as columns, `categories` and `source` JSON-encoded since
    the per-category breakdown's shape varies by grant type and can't be
    flattened into fixed CSV columns without inventing a mostly-blank
    superset schema) and v3/data/grant_budgets_raw.json (full harvest,
    including every raw alias, plus the failures list, for audit)."""
    flat_rows: list[dict] = []
    for r in results:
        flat = {
            "Grant Number": r["Grant Number"],
            "Document GUID": r["Document GUID"],
            "grant_type": r["grant_type"],
        }
        for k, v in r["derived"].items():
            if k in ("categories", "source"):
                continue
            flat[k] = v
        flat["categories"] = json.dumps(r["derived"].get("categories", {}))
        flat["source"] = json.dumps(r["derived"].get("source", {}))
        flat_rows.append(flat)

    csv_path = write_csv("grant_budgets", flat_rows)
    print(f"[Stage D] wrote {len(flat_rows)} row(s) -> {csv_path}")

    raw_path = OUTPUT_DIR / "grant_budgets_raw.json"
    raw_payload = {
        "generated": datetime.now(timezone.utc).isoformat(),
        "grants": [
            {
                "Grant Number": r["Grant Number"],
                "Document GUID": r["Document GUID"],
                "grant_type": r["grant_type"],
                "derived": r["derived"],
                "harvest": r["harvest"],
            }
            for r in results
        ],
        "failures": failures,
    }
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with raw_path.open("w", encoding="utf-8") as f:
        json.dump(raw_payload, f, indent=2, default=str)
    print(f"[Stage D] wrote raw harvest -> {raw_path}")

    return csv_path, raw_path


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
    count = sum(1 for table in soup.find_all("table")
                for tr in table.select("tbody tr") if tr.find("td"))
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


def parse_insurance(html: str) -> dict:
    """{"year", "policies": [{"type","amount","effective","expires"}]}. Only the
    fields named in INSURANCE_POLICIES are read; the Insurance / WCWaiver upload
    inputs are never touched."""
    soup = BeautifulSoup(html, "html.parser")
    policies = []
    for ptype, (amount, effective, expires) in INSURANCE_POLICIES.items():
        policies.append({"type": ptype, "amount": _alias_value(soup, amount),
                         "effective": _alias_value(soup, effective),
                         "expires": _alias_value(soup, expires)})
    return {"year": _alias_value(soup, "Year"), "policies": policies}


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


def _keep_salary_field(name: str) -> bool:
    return "Total" in name or name.startswith("lbl")


def drop_sensitive(blocks: list[dict]) -> list[dict]:
    out = []
    for block in blocks:
        fields = [f for f in block["fields"] if not SENSITIVE_NAME_RE.search(f["name"])]
        if any(f["name"] == SALARY_BLOCK_MARKER for f in fields):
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


class SessionExpired(Exception):
    """The portal redirected to its login page: the operator's session is gone."""


async def _open(page: Page, url: str) -> str:
    await page.goto(url, timeout=PAGE_TIMEOUT)
    await asyncio.sleep(DOC_SETTLE)
    if "IGXLogin" in page.url:
        raise SessionExpired(f"redirected to login while opening {url}")
    return await page.content()


async def _fetch_once(page: Page, number: str, url: str, parts: set[str]) -> Optional[dict]:
    want = document_key(number)
    await _open(page, url)   # sets the session's current document
    doc: dict = {"number": number, "url": url,
                 "pulled_at": datetime.now(timezone.utc).isoformat()}
    reads = []
    if "full" in parts:
        reads += [("modsum", parse_mod_summary), ("attachments", count_attachments)]
    if "history" in parts:
        reads.append(("history", parse_status_history))
    for key, parser in reads:
        parsed = parser(await _open(page, BASE_URL + SESSION_PAGES[key]))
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
    session context could not be confirmed after one retry."""
    for _ in range(2):
        doc = await _fetch_once(page, number, url, parts)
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
FETCHED_PARTS = ("fields", "blocks", "attachments", "history")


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
                rec[part] = fetched[part]
        if "fields" in fetched:
            rec["has_full"] = True
            rec["full_pulled_at"] = fetched.get("pulled_at")
        if "history" in fetched:
            rec["has_history"] = True
            rec["history_pulled_at"] = fetched.get("pulled_at")
        if fetched.get("url"):
            rec["url"] = fetched["url"]
    rec.setdefault("has_full", False)
    rec.setdefault("has_history", False)
    # Grants never freeze: an executed grant can still be amended.
    rec["frozen"] = (kind != "grant" and status in DONE_STATES[kind] and rec["has_history"])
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
    if prior is None:
        if _is_done(kind, status):
            return {"full", "history"}
        return {"full"} if rank >= 1 else set()
    if prior.get("frozen"):
        return set()
    prior_status = prior.get("status", "")
    if prior_status.strip().lower() == status.strip().lower():
        return set()
    prior_rank = _rank(kind, prior_status)
    if _is_done(kind, status):
        return {"history"} if prior.get("has_full") else {"full", "history"}
    if rank < prior_rank or prior.get("following"):
        return {"full"}
    if prior_rank == 0 and rank >= 1:
        return {"full"}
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
INSURANCE_REFRESH_DAYS = 7


def in_run_window(now: datetime) -> bool:
    return now.weekday() in RUN_DAYS and RUN_START <= (now.hour, now.minute) <= RUN_END


def write_cycle_status(**fields) -> dict:
    status = {}
    if CYCLE_STATUS.exists():
        with CYCLE_STATUS.open("r", encoding="utf-8") as f:
            status = json.load(f)
    status.update(fields)
    CYCLE_STATUS.parent.mkdir(parents=True, exist_ok=True)
    tmp = CYCLE_STATUS.with_name(".cycle_status.json.tmp")
    tmp.write_text(json.dumps(status, indent=2), encoding="utf-8")
    os.replace(tmp, CYCLE_STATUS)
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


async def _cycle_reports(page: Page) -> dict[str, list[dict]]:
    reports = {}
    for guid, name in CYCLE_REPORTS:
        rows = await scrape_report(page, guid, name)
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
            mark_following(prior, kind, status)
            if not parts:
                upsert_doc(store, guid, kind, num, status, None)
        if parts:
            work.append({"id": num, "kind": kind, "status": status, "parts": sorted(parts),
                         "guid": guid, "url": url or (prior or {}).get("url", "")})
            seen.add(num)
    status_by_id = {document_key(r.get("Application ID", "")): r.get("Status", "").strip() for r in status_rows}
    for item in pending:
        if item["id"] not in seen:
            work.append({"guid": "", "url": "", **item,
                         "status": status_by_id.get(item["id"], item.get("status", ""))})
    return work


async def _resolve_urls(page: Page, work: list[dict]) -> None:
    needs = {k for k in ("invoice", "qtr") if any(w["kind"] == k and not w["url"] for w in work)}
    urls = {}
    for guid, name in URL_REPORTS:
        kind = "invoice" if "Requisition" in name else "qtr"
        if kind in needs:
            for r in await scrape_report(page, guid, name):
                urls[document_key(r.get(URL_KEYS[name], ""))] = r.get("Document URL", "")
    for w in work:
        if not w["url"]:
            w["url"] = urls.get(w["id"], "")


async def _refresh_orgs(page: Page, register: list[dict], orgs: dict, now: datetime) -> int:
    fetched = 0
    for r in register:
        g = r.get("Org GUID", "").strip().lower()
        if g and g not in orgs:
            orgs[g] = await fetch_org(page, g)
            fetched += 1
    if orgs:
        oldest = min(orgs, key=lambda g: orgs[g].get("checked_at", ""))
        checked = orgs[oldest].get("checked_at", "")
        if not checked or (now.astimezone(timezone.utc) - datetime.fromisoformat(checked)).days >= INSURANCE_REFRESH_DAYS:
            orgs[oldest] = await fetch_org(page, oldest)
            fetched += 1
    return fetched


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
        if work:
            await _resolve_urls(page, work)
        pending, pulled = [], 0
        for w in work:
            doc = await fetch_document(page, w["id"], w["url"], set(w["parts"])) if w["url"] else None
            if doc is None:
                pending.append({k: w[k] for k in ("id", "kind", "parts")})
                continue
            upsert_doc(store, w["guid"] or guid_from_url(w["url"]), w["kind"], w["id"], w["status"], doc)
            pulled += 1
        org_fetches = await _refresh_orgs(page, reports["grant_register"], orgs, now)
        save_store(DOC_STORE, store)
        save_store(ORG_STORE, orgs)

        if events or pulled or org_fetches:
            run_stage_g({"cycle": True})
        _write_snapshots(reports)
        append_events(events)
        state = "ok" if (events or pulled) else "quiet"
        return write_cycle_status(state=state, last_success=stamp, pulled=pulled, pending=pending,
                                  events=len(events), message="")
    except SessionExpired as exc:
        return write_cycle_status(state="session_expired", message=f"{exc} -- log in again")
    except Exception as exc:
        write_cycle_status(state="failed", message=f"{type(exc).__name__}: {exc}")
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


async def run_deep(page: Page, limit: Optional[int] = None) -> dict:
    stamp = datetime.now(timezone.utc).isoformat()
    await check_session(page)
    reports = await _cycle_reports(page)
    aot = {}
    for guid, name in URL_REPORTS:
        aot[name] = await scrape_report(page, guid, name)
        write_csv(name, aot[name])
    docs = deep_documents(reports["grant_register"], aot)

    store, orgs = load_store(DOC_STORE), load_store(ORG_STORE)
    todo = [d for d in docs if not (store.get(d["guid"], {}).get("has_full")
                                    and store.get(d["guid"], {}).get("has_history"))]
    print(f"[Deep] {len(docs)} documents, {len(docs) - len(todo)} already stored, {len(todo)} to read")
    attempted, failed = 0, []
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
    run_stage_g({"deep": True})
    if complete:
        _write_snapshots(reports)
        write_cycle_status(state="ok", last_success=stamp, last_attempt=stamp, pulled=attempted,
                           pending=[], events=0, message="deep pass complete")
    print(f"[Deep] read {attempted - len(failed)}, failed {len(failed)}, complete={complete}")
    return {"read": attempted - len(failed), "failed": failed, "complete": complete}


# ═══════════════════════════════════════════════════════════════════════════
# STAGE G — normalise -> merge -> publish (100% OFFLINE, no browser/CDP)
# ═══════════════════════════════════════════════════════════════════════════
# Stage G reads only under V3_ROOT. Inputs the v2 pipeline still produces are
# read from V2_INPUTS (a one-time copy) until Stage G builds from the stores.

# Financial_Reimbursement_Detail.csv is being actively rewritten by the
# concurrent production scrape. Read it defensively; fall back to a known-good
# dated baseline snapshot if it's missing, unreadable, or looks mid-rewrite
# (suspiciously short compared to the baseline's 377 rows).
FR_DETAIL_PRIMARY = V2_INPUTS / "Financial_Reimbursement_Detail.csv"
FR_DETAIL_BASELINE = V2_INPUTS / "_fr_baseline" / "Financial_Reimbursement_Detail_2026-06-26.csv"
FR_DETAIL_MIN_ROWS = 200  # baseline has 377; anything much shorter looks truncated mid-write

FIN_MONTHS = ["October", "November", "December", "January", "February", "March",
              "April", "May", "June", "July", "August", "September"]
# The SHSO Financial Report's numeric, display-formatted columns (Stage A scrapes
# these off the rendered Kendo grid, so they arrive as strings like "1,398.84" or
# "$51,750.00"). Every other column (Document Name, Grant Number, Project Title,
# Organization, EA) is an identifier/label and is left untouched.
FIN_NUMERIC_COLUMNS = (
    [f"Monthly {m}" for m in FIN_MONTHS]
    + [f"Monthly {m} Match" for m in FIN_MONTHS]
    + ["Monthly Extra", "Monthly Extra Match", "Total Monthly", "Total Monthly Match"]
)

# Fields pulled from the grant register onto each grants[] row. `Status` and
# `Project Title` also exist as (dead/stale) Grant Summary columns -- the
# register's values win, since Grant Summary's own Status/Your Role/Due Date
# are empty in 114/114 rows.
REGISTER_ENRICH_FIELDS = [
    "Document GUID", "Landing Page", "Status", "Status Date", "Project Title", "Org GUID",
]

DATED_FILE_RE = re.compile(r"^grants_data_(\d{4}-\d{2}-\d{2})\.json$")


def document_key(s: str) -> str:
    """Canonicalise a portal document number (grant/invoice/QTR) before ANY
    comparison or join. The vendor emits DRE quarterly numbers without the
    dash in some reports ("DREQTR1-2026-Chittenden-00003" instead of
    "DRE-QTR1-2026-Chittenden-00003" -- see the "QTR Number Vendor Bug" note
    in architecture.md). Apply this to BOTH sides of every comparison, or
    those QTRs read as "new"/mismatched on every single run, forever.
    Safe to call on grant numbers and every other identifier too -- it is a
    no-op unless the string starts with the exact "DREQTR<digit>" pattern.
    """
    s = (s or "").strip()
    return re.sub(r"^DREQTR(\d)", r"DRE-QTR\1", s, flags=re.I)


def normalise_number(value):
    """Strip '$' and thousands-separator commas from a display-formatted number
    string and return a float. Blank/placeholder values become 0.0. A value
    that doesn't look like a plain number (after stripping $/commas) is
    returned UNCHANGED -- this function is only ever applied to columns that
    are known in advance to be numeric (see FIN_NUMERIC_COLUMNS); it must
    never be applied blindly to identifier columns (ZIP, FEIN, DUNS, vendor
    IDs, grant numbers, ...), which would silently destroy leading zeros.
    """
    if value is None:
        return value
    s = str(value).strip()
    if s == "":
        return 0.0
    negative = s.startswith("(") and s.endswith(")")
    cleaned = s.strip("()").replace("$", "").replace(",", "").strip()
    if cleaned in ("", "-", "\u2014"):
        return 0.0
    try:
        n = float(cleaned)
    except ValueError:
        return value  # not numeric -- leave untouched rather than guess
    return -n if negative else n


def normalise_financial_row(row: dict) -> dict:
    """Apply normalise_number to the known-numeric columns of one SHSO
    Financial Report row; every other column (identifiers/labels) is left
    exactly as scraped."""
    out = dict(row)
    for col in FIN_NUMERIC_COLUMNS:
        if col in out:
            out[col] = normalise_number(out[col])
    return out


def read_csv_rows(path) -> list[dict]:
    """Read a CSV into a list of dicts. utf-8-sig transparently strips a BOM
    when present (several production CSVs, e.g. Grant Summary.csv, are
    BOM-prefixed) and behaves like plain utf-8 otherwise. Missing files
    return an empty list (reported by the caller) rather than raising, so one
    absent optional input can't take down the whole merge."""
    path = Path(path)
    if not path.exists():
        print(f"[Stage G] WARNING: {path} not found -- treating as 0 rows")
        return []
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def load_fr_detail() -> tuple[list[dict], str, bool]:
    """Load Financial_Reimbursement_Detail.csv defensively: the production
    scrape may be rewriting it concurrently. Returns (rows, source_path,
    used_fallback). Never raises -- any read failure or suspiciously-short
    read falls back to the known-good dated baseline snapshot, and that
    fallback is loudly reported (never silent)."""
    try:
        if FR_DETAIL_PRIMARY.exists():
            with FR_DETAIL_PRIMARY.open("r", newline="", encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            if len(rows) >= FR_DETAIL_MIN_ROWS:
                return rows, str(FR_DETAIL_PRIMARY), False
            print(f"[Stage G] WARNING: {FR_DETAIL_PRIMARY} has only {len(rows)} row(s) "
                  f"(expected >= {FR_DETAIL_MIN_ROWS}) -- looks mid-rewrite by the concurrent "
                  f"scrape; falling back to the dated baseline")
        else:
            print(f"[Stage G] WARNING: {FR_DETAIL_PRIMARY} not found -- falling back to the dated baseline")
    except Exception as exc:
        print(f"[Stage G] WARNING: failed to read {FR_DETAIL_PRIMARY} ({exc}) -- falling back to the dated baseline")

    with FR_DETAIL_BASELINE.open("r", newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    print(f"[Stage G] using FR baseline fallback -> {FR_DETAIL_BASELINE} ({len(rows)} row(s))")
    return rows, str(FR_DETAIL_BASELINE), True


def attach_reimbursements(invoices: list[dict], fr_rows: list[dict]) -> dict:
    """Nest each Financial Reimbursement form row onto its matching invoice
    object under invoices[i]['reimbursement']. Join key: 'Invoice Number',
    exact match after .strip() on both sides (the GEARS trim invariant).

    Field names are preserved EXACTLY as they appear in the FR CSV --
    Norm_Budget, Norm_AdjBudget, Norm_PriorExp, Norm_CurrentExp, Norm_Balance,
    Norm_Payment, Norm_Comments, the EE per-category
    {Bgt|AdjBgt|PE|CPE|Bal}Total{OP|DUI|DD|Equip} columns, etc. -- nothing is
    renamed or reformatted, matching what test_v2/index.html's frDrilldown()
    already reads. Only populated (non-blank) fields are kept per FR row, to
    keep the sparse ~280-column union small per invoice; the dashboard's own
    num()/str() helpers already tolerate the raw "$1,234.56"-style strings.

    Invoices with no matching FR row simply have no 'reimbursement' key.
    """
    fr_by_invoice: dict[str, dict] = {}
    for row in fr_rows:
        key = str(row.get("Invoice Number", "")).strip()
        if not key:
            continue
        fr_by_invoice[key] = {k: v for k, v in row.items() if str(v).strip() != ""}

    attached = 0
    for inv in invoices:
        key = str(inv.get("Invoice Number", "")).strip()
        if key in fr_by_invoice:
            inv["reimbursement"] = fr_by_invoice[key]
            attached += 1

    return {
        "fr_rows": len(fr_rows),
        "unique_invoice_numbers_in_fr": len(fr_by_invoice),
        "invoices_matched": attached,
        "fr_rows_unmatched": len(fr_by_invoice) - attached,
    }


def find_register_row(grant_number: str, register_by_gn: dict):
    """Look up `grant_number` in the register, first directly, then (if that
    fails) by finding a register Grant Number that starts with
    `grant_number + '-'` -- this recovers the ~7 grants whose number changed
    on amendment (e.g. Grant Summary's "...-GR1997" vs the register's
    "...-GR1997-1"). Returns (register_grant_number, register_row,
    recovered: bool) or (None, None, False) if nothing matches either way.

    Both sides are run through document_key() before comparison -- see that
    function's docstring; a document-number join must never compare a
    DREQTR-mangled value against a normalised one.
    """
    grant_number = document_key(grant_number)
    if grant_number in register_by_gn:
        return grant_number, register_by_gn[grant_number], False
    prefix = grant_number + "-"
    for reg_gn, row in register_by_gn.items():
        if reg_gn.startswith(prefix):
            return reg_gn, row, True
    return None, None, False


def attach_contacts(grants: list[dict], app_status_rows: list[dict], register_rows: list[dict]) -> dict:
    """Attach a per-grant 'contacts' object (projectDirector / financialOfficer
    / authorizingOfficial, each {name, phone, email}) onto every grants[] row.

    Source: Application Status Report SHSO.csv, filtered to grant-level rows
    only -- Application ID must NOT contain '-INV-' and must NOT contain
    'QTR' (case-insensitive); that leaves exactly the 177 grant-level rows
    (the other 1526 are invoice/QTR rows with guaranteed-blank contacts).
    'Days In Current Status' is never read from this report at all, so it
    cannot appear anywhere in the output.

    Joined on Application ID == Grant Number (both .strip()ed) -- NEVER on
    organization (27 orgs run multiple grants with different contacts).
    Grant Summary.csv predates the 7 amendment renames, so a direct join
    misses those 7; find_register_row() recovers them via the register.
    """
    def is_grant_level(app_id: str) -> bool:
        upper = (app_id or "").upper()
        return "-INV-" not in upper and "QTR" not in upper

    contacts_by_app_id: dict[str, dict] = {}
    for row in app_status_rows:
        app_id = str(row.get("Application ID", "")).strip()
        if not app_id or not is_grant_level(app_id):
            continue
        contacts_by_app_id[app_id] = {
            "projectDirector": {
                "name": str(row.get("Project Director", "")).strip(),
                "phone": str(row.get("PD Phone", "")).strip(),
                "email": str(row.get("PD Email", "")).strip(),
            },
            "financialOfficer": {
                "name": str(row.get("Financial Officer", "")).strip(),
                "phone": str(row.get("FO Phone", "")).strip(),
                "email": str(row.get("FO Email", "")).strip(),
            },
            "authorizingOfficial": {
                "name": str(row.get("Authorizing Official", "")).strip(),
                "phone": str(row.get("AO Phone", "")).strip(),
                "email": str(row.get("AO Email", "")).strip(),
            },
        }

    register_by_gn = {
        document_key(str(r.get("Grant Number", ""))): r
        for r in register_rows if str(r.get("Grant Number", "")).strip()
    }

    direct = recovered = failed = 0
    for g in grants:
        gn = str(g.get("Grant Number", "")).strip()
        if gn in contacts_by_app_id:
            g["contacts"] = contacts_by_app_id[gn]
            direct += 1
            continue
        reg_gn, _reg_row, was_recovered = find_register_row(gn, register_by_gn)
        if reg_gn is not None and reg_gn in contacts_by_app_id:
            g["contacts"] = contacts_by_app_id[reg_gn]
            recovered += 1
        else:
            failed += 1

    return {
        "grant_level_contact_rows": len(contacts_by_app_id),
        "grants_total": len(grants),
        "matched_direct": direct,
        "matched_via_register": recovered,
        "failed": failed,
    }


def enrich_grants_from_register(grants: list[dict], register_rows: list[dict]) -> dict:
    """Attach Document GUID / Landing Page / Status / Status Date /
    Project Title / Org GUID from the register onto each grants[] row, using
    the same direct-then-recovered-via-register join as attach_contacts()."""
    register_by_gn = {
        document_key(str(r.get("Grant Number", ""))): r
        for r in register_rows if str(r.get("Grant Number", "")).strip()
    }

    direct = recovered = failed = 0
    for g in grants:
        gn = str(g.get("Grant Number", "")).strip()
        reg_gn, reg_row, was_recovered = find_register_row(gn, register_by_gn)
        if reg_row is None:
            failed += 1
            continue
        for field in REGISTER_ENRICH_FIELDS:
            g[field] = reg_row.get(field, "")

        # The grant number MUTATES on amendment (GR1997 -> GR1997-1), and
        # Grant Summary.csv predates the FY26 amendments, so those seven grants
        # sit here under their PRE-amendment name and no suffix-based amendment
        # test can see them. Record the register's current name instead of
        # rewriting Grant Number -- invoices and QTRs join on the old
        # Parent Grant Number, so rewriting it would silently empty those panels.
        reg_name = str(reg_row.get("Grant Number", "")).strip()
        if reg_name and reg_name != gn and AMENDMENT_RE.search(reg_name):
            g["amended_number"] = reg_name

        if was_recovered:
            recovered += 1
        else:
            direct += 1

    return {"grants_total": len(grants), "matched_direct": direct,
            "matched_via_register": recovered, "failed": failed}


# ── grant.lifecycle / lifecycle_stats (from Status Report.csv) ────────────
# Status Report.csv has NO explicit sequence column -- row order within a
# grant IS the lifecycle sequence, so callers must group with
# csv.DictReader's own row order preserved (Python dict/list insertion order
# does this for free; never re-sort by any column).
TERMINAL_STATUSES = {"Agreement Executed", "Application Denied", "Amendment Request Cancelled"}


def compute_lifecycle(status_rows: list[dict]) -> dict[str, dict]:
    """Group Status Report.csv rows by Application ID (== Grant Number),
    preserving row order, into one lifecycle dict per grant:
        stages: [{"status", "days"}, ...] in file order (every row, incl.
                terminal statuses -- they really happened).
        total_days: sum of `days` EXCLUDING rows whose status is in
                TERMINAL_STATUSES (see module note -- a terminal status is
                the grant's CURRENT status, so its day count is "time since",
                not "time waiting", and including it inflates every metric).
        current_status: the LAST row's status.
        stage_count: len(stages).

    Pure function -- does no I/O.
    """
    by_grant: dict[str, list[dict]] = {}
    for row in status_rows:
        gid = str(row.get("Application ID", "")).strip()
        if not gid:
            continue
        by_grant.setdefault(gid, []).append(row)

    lifecycle: dict[str, dict] = {}
    for gid, rows in by_grant.items():
        stages = []
        total_days = 0
        for row in rows:
            status = str(row.get("Status", "")).strip()
            days_raw = str(row.get("Days in Status", "")).strip()
            try:
                days = int(float(days_raw)) if days_raw else 0
            except ValueError:
                days = 0
            stages.append({"status": status, "days": days})
            if status not in TERMINAL_STATUSES:
                total_days += days
        lifecycle[gid] = {
            "stages": stages,
            "total_days": total_days,
            "current_status": stages[-1]["status"] if stages else "",
            "stage_count": len(stages),
        }
    return lifecycle


def attach_lifecycle(grants: list[dict], lifecycle: dict[str, dict]) -> dict:
    """Attach grants[i]['lifecycle'] by Grant Number == Application ID
    (.strip()ed on both sides -- see INV-6). Application IDs in Status
    Report.csv were confirmed (2026-08-26, 177 unique IDs across 2302 rows)
    to be grant-level only (zero '-INV-'/'QTR' rows), matching Grant Number
    directly with no amendment-suffix recovery needed."""
    matched = 0
    for g in grants:
        gn = str(g.get("Grant Number", "")).strip()
        if gn in lifecycle:
            g["lifecycle"] = lifecycle[gn]
            matched += 1
    return {"grants_total": len(grants), "matched": matched, "unmatched": len(grants) - matched}


def compute_lifecycle_stats(lifecycle: dict[str, dict]) -> dict:
    """Top-level bottleneck aggregate across every grant's lifecycle:
    total_waiting_days, grants (count), median_days_to_execution (median of
    each grant's total_days across ALL grants), by_status (per-status
    total/avg/max/n, terminal statuses excluded, only n>=10, sorted by total
    descending), and groups (review/signatures/risk_assessment/other, per
    the module brief's exact group definitions).

    Pure function -- does no I/O.
    """
    totals_per_grant = [lc["total_days"] for lc in lifecycle.values()]
    total_waiting_days = sum(totals_per_grant)

    totals_per_grant_sorted = sorted(totals_per_grant)
    n = len(totals_per_grant_sorted)
    if n == 0:
        median_days = 0
    elif n % 2 == 1:
        median_days = totals_per_grant_sorted[n // 2]
    else:
        median_days = (totals_per_grant_sorted[n // 2 - 1] + totals_per_grant_sorted[n // 2]) / 2

    by_status_total: dict[str, float] = {}
    by_status_n: dict[str, int] = {}
    by_status_max: dict[str, float] = {}
    groups = {"review": 0.0, "signatures": 0.0, "risk_assessment": 0.0, "other": 0.0}

    for lc in lifecycle.values():
        for stage in lc["stages"]:
            status = stage["status"]
            if status in TERMINAL_STATUSES:
                continue
            days = stage["days"]
            by_status_total[status] = by_status_total.get(status, 0) + days
            by_status_n[status] = by_status_n.get(status, 0) + 1
            by_status_max[status] = max(by_status_max.get(status, 0), days)

            if status in ("Application In Review", "Review Complete"):
                groups["review"] += days
            elif "Signature" in status:
                groups["signatures"] += days
            elif "Risk Assessment" in status:
                groups["risk_assessment"] += days
            else:
                groups["other"] += days

    by_status = [
        {
            "status": status,
            "total": total,
            "avg": total / by_status_n[status],
            "max": by_status_max[status],
            "n": by_status_n[status],
        }
        for status, total in by_status_total.items()
        if by_status_n[status] >= 10
    ]
    by_status.sort(key=lambda r: r["total"], reverse=True)

    return {
        "total_waiting_days": total_waiting_days,
        "grants": len(lifecycle),
        "median_days_to_execution": median_days,
        "by_status": by_status,
        "groups": groups,
    }


# ── grant.submitters / grant.submitter_mismatch (from FR extract) ────────
def _parse_submit_date(raw: str):
    """Lenient MM/DD/YYYY parse (values carry trailing spaces). Returns a
    datetime.date, or None if blank/unparseable -- never raises."""
    s = (raw or "").strip()
    if not s:
        return None
    try:
        return datetime.strptime(s, "%m/%d/%Y").date()
    except ValueError:
        return None


def compute_submitters(fr_rows: list[dict]) -> dict[str, list[dict]]:
    """Group Financial Reimbursement rows by Parent Grant Number, then by
    SubrecipientAO, into a per-grant list of {name, first, last, count}
    sorted by `first` ascending. Blank names are skipped. SubmitDate is
    parsed leniently (trailing spaces, MM/DD/YYYY); a row with an
    unparseable/blank SubmitDate still counts toward `count` but cannot
    move `first`/`last`.

    Pure function -- does no I/O.
    """
    by_grant: dict[str, dict[str, dict]] = {}
    for row in fr_rows:
        grant_number = str(row.get("Parent Grant Number", "")).strip()
        name = str(row.get("SubrecipientAO", "")).strip()
        if not grant_number or not name:
            continue
        date = _parse_submit_date(row.get("SubmitDate", ""))

        people = by_grant.setdefault(grant_number, {})
        entry = people.setdefault(name, {"name": name, "first": None, "last": None, "count": 0})
        entry["count"] += 1
        if date is not None:
            if entry["first"] is None or date < entry["first"]:
                entry["first"] = date
            if entry["last"] is None or date > entry["last"]:
                entry["last"] = date

    submitters: dict[str, list[dict]] = {}
    for grant_number, people in by_grant.items():
        rows = []
        for entry in people.values():
            rows.append({
                "name": entry["name"],
                "first": entry["first"].isoformat() if entry["first"] else None,
                "last": entry["last"].isoformat() if entry["last"] else None,
                "count": entry["count"],
            })
        rows.sort(key=lambda r: (r["first"] is None, r["first"]))
        submitters[grant_number] = rows

    return submitters


def attach_submitters(grants: list[dict], submitters: dict[str, list[dict]]) -> dict:
    """Attach grants[i]['submitters'] (join: Grant Number, .strip()ed, exact
    match -- Parent Grant Number stays on the base grant number even for
    amended grants, same as the invoices/qtrs join documented in
    architecture.md's Data Join Keys table, so no amendment-suffix recovery
    is needed here).

    Also sets grants[i]['submitter_mismatch'] = True when the most recent
    submitter (the entry whose `last` date is the max across the grant's
    submitters) differs, case-insensitively and .strip()ed, from
    contacts.financialOfficer.name -- this surfaces "the FO of record is not
    the person doing the work". Only set (never set False) when there is
    both a most-recent submitter AND a financial officer name to compare
    against; grants with neither are left without the key entirely.
    """
    matched = 0
    mismatches = 0
    for g in grants:
        gn = str(g.get("Grant Number", "")).strip()
        rows = submitters.get(gn)
        if not rows:
            continue
        g["submitters"] = rows
        matched += 1

        dated = [r for r in rows if r["last"]]
        if not dated:
            continue
        most_recent = max(dated, key=lambda r: r["last"])
        fo_name = str(g.get("contacts", {}).get("financialOfficer", {}).get("name", "")).strip()
        if fo_name and most_recent["name"].strip().lower() != fo_name.lower():
            g["submitter_mismatch"] = True
            mismatches += 1

    return {"grants_total": len(grants), "matched": matched, "submitter_mismatch": mismatches}


# ── grant.awaiting_payment (from invoices + attached reimbursement) ──────
# Fields are type-mapped -- reading the wrong one silently returns zero and
# has already produced fabricated financial discrepancies three times in
# this project (see the Stage D module docstring's incident list). EE/EDUC/
# TRCC use the plain alias names; DRE uses the "lbl"-prefixed pair.
PAYMENT_FIELD_BY_TYPE = {
    "EDUC": "GrantPayment", "TRCC": "GrantPayment", "EE": "GrantPayment",
    "DRE": "lblGrantPayment",
}
PC_SIG_FIELD_BY_TYPE = {
    "EDUC": "PCSigDate", "TRCC": "PCSigDate", "EE": "PCSigDate",
    "DRE": "lblPCSigDate",
}


def compute_awaiting_payment(invoices: list[dict]) -> dict[str, dict]:
    """Sum the type-mapped payment field over each grant's invoices whose
    Invoice Status is NOT 'Payment Processed' and which HAVE a PC signature
    date (from the invoice's nested ['reimbursement'], attached by
    attach_reimbursements() -- this MUST run first).

    Grant type is read from the reimbursement row's own 'Grant Type' column
    (falling back to the invoice's own 'Grant Type') to select the correct
    alias pair -- never a single hardcoded alias across types.

    An invoice with no 'reimbursement' (no matching FR row) or an
    unrecognized grant type is skipped, not defaulted to zero -- there is no
    basis to know whether it has a PC signature at all.

    Pure function -- does no I/O. Returns {grant_number: {"amount", "invoice_count"}}
    for grants with at least one qualifying invoice only (grants with none
    are simply absent -- see attach_awaiting_payment).
    """
    by_grant: dict[str, dict] = {}
    for inv in invoices:
        status = str(inv.get("Invoice Status", "")).strip()
        if status == "Payment Processed":
            continue

        reimb = inv.get("reimbursement")
        if not reimb:
            continue

        grant_type = str(reimb.get("Grant Type") or inv.get("Grant Type") or "").strip().upper()
        sig_field = PC_SIG_FIELD_BY_TYPE.get(grant_type)
        payment_field = PAYMENT_FIELD_BY_TYPE.get(grant_type)
        if not sig_field or not payment_field:
            continue

        sig_date = str(reimb.get(sig_field, "")).strip()
        if not sig_date:
            continue  # no PC signature yet -- not "past signature"

        grant_number = str(inv.get("Parent Grant Number", "")).strip()
        if not grant_number:
            continue

        amount = normalise_number(reimb.get(payment_field, ""))
        if not isinstance(amount, (int, float)):
            amount = 0.0

        entry = by_grant.setdefault(grant_number, {"amount": 0.0, "invoice_count": 0})
        entry["amount"] += amount
        entry["invoice_count"] += 1

    return by_grant


def attach_awaiting_payment(grants: list[dict], awaiting: dict[str, dict]) -> dict:
    """Attach grants[i]['awaiting_payment'] (join: Grant Number == Parent
    Grant Number, .strip()ed). Omitted entirely for grants with no
    qualifying invoice (see compute_awaiting_payment) -- never a fabricated
    zero-valued entry."""
    matched = 0
    total_amount = 0.0
    for g in grants:
        gn = str(g.get("Grant Number", "")).strip()
        entry = awaiting.get(gn)
        if not entry:
            continue
        g["awaiting_payment"] = {
            "amount": round(entry["amount"], 2),
            "invoice_count": entry["invoice_count"],
        }
        matched += 1
        total_amount += entry["amount"]

    return {"grants_total": len(grants), "matched": matched,
            "total_amount": round(total_amount, 2)}


def merge_legacy(merged: dict) -> dict:
    """Append old-GEARS legacy records whose key is absent from the new data.
    New data always wins on conflict (a matching key is left untouched, only
    counted). Mirrors the production reference (merge_json_v2.py) exactly:
    same five sections, same join keys."""
    old_json_path = LEGACY_JSON
    if not old_json_path.exists():
        print(f"[Stage G] WARNING: {old_json_path} not found -- skipping legacy merge")
        return {"found": False}

    with old_json_path.open("r", encoding="utf-8") as f:
        old = json.load(f)

    conflicts = 0

    def merge_section(new_records: list, old_records: list, key: str) -> int:
        nonlocal conflicts
        new_keys = {str(r.get(key, "")).strip() for r in new_records}
        appended = 0
        for r in old_records:
            k = str(r.get(key, "")).strip()
            if not k:
                continue
            if k in new_keys:
                conflicts += 1
            else:
                new_records.append(r)
                appended += 1
        return appended

    appended_counts = {
        "grants": merge_section(merged["grants"], old.get("grants", []), "Grant Number"),
        "invoices": merge_section(merged["invoices"], old.get("invoices", []), "Invoice Number"),
        "qtrs": merge_section(merged["qtrs"], old.get("qtrs", []), "QTR Number"),
        "financial": merge_section(merged["financial"], old.get("financial", []), "Grant Number"),
        "indirect": merge_section(merged["indirect"], old.get("indirect", []), "Grant Number"),
        "supervisors": merge_section(merged["supervisors"], old.get("supervisors", []), "Grant Number"),
    }

    return {"found": True, "appended": appended_counts, "conflicts": conflicts}


def publish(merged: dict, stage_results: dict) -> dict:
    """Write the dated data file unconditionally (staged to a temp name, then
    os.replace()'d in -- atomic, so a partial multi-MB write can never be
    served). Update data-manifest.json ONLY if every stage recorded in
    `stage_results` succeeded (all(stage_results.values()) -- vacuously True
    if stage_results is empty, i.e. Stage G ran standalone with no upstream
    stage this pass). On any failure, the manifest is left completely
    untouched and a loud warning names the failed stage(s): the dashboard
    header shows manifest['generated'] as "Data as of ...", so an
    un-updated manifest IS how the operator sees a failed run.

    Also prunes dated data files down to the newest 5 (strict filename regex
    so nothing else can match and get deleted).
    """
    V3_ROOT.mkdir(parents=True, exist_ok=True)

    today = datetime.now().strftime("%Y-%m-%d")
    final_name = f"grants_data_{today}.json"
    final_path = V3_ROOT / final_name
    tmp_path = V3_ROOT / f".{final_name}.tmp"

    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, default=str)
    os.replace(tmp_path, final_path)
    print(f"[Publish] wrote dated data file -> {final_path}")

    dated: list[tuple[str, Path]] = []
    for p in V3_ROOT.glob("grants_data_*.json"):
        m = DATED_FILE_RE.match(p.name)
        if m:
            dated.append((m.group(1), p))
    dated.sort(key=lambda t: t[0], reverse=True)
    kept, pruned = dated[:5], dated[5:]
    for _, p in pruned:
        p.unlink()
        print(f"[Publish] pruned old dated file (keeping newest 5) -> {p}")

    manifest_path = V3_ROOT / "data-manifest.json"
    prior_manifest = None
    if manifest_path.exists():
        try:
            prior_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            prior_manifest = None

    all_ok = all(stage_results.values())  # vacuously True for an empty dict
    failed_stages = [k for k, v in stage_results.items() if not v]

    if all_ok:
        manifest = {
            "current": final_name,
            "generated": merged["generated"],
            "records": sum(len(v) for v in merged.values() if isinstance(v, list)),
        }
        manifest_tmp = V3_ROOT / ".data-manifest.json.tmp"
        with manifest_tmp.open("w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)
        os.replace(manifest_tmp, manifest_path)
        print(f"[Publish] ALL STAGES OK -- manifest updated -> {manifest_path} (current={final_name})")
    else:
        print("!" * 70)
        print(f"[Publish] WARNING: stage(s) FAILED this run: {failed_stages}")
        print("[Publish] data-manifest.json left UNTOUCHED -- the dashboard will keep serving "
              "the previous dataset (manifest['generated'] will still show the last GOOD run).")
        if prior_manifest:
            print(f"[Publish] manifest still points at: {prior_manifest.get('current')} "
                  f"(generated {prior_manifest.get('generated')})")
        print("!" * 70)

    return {
        "data_file": str(final_path),
        "manifest_updated": all_ok,
        "failed_stages": failed_stages,
        "kept_dated_files": [p.name for _, p in kept],
        "pruned_dated_files": [p.name for _, p in pruned],
        "manifest_generated_before": prior_manifest.get("generated") if prior_manifest else None,
        "manifest_generated_after": merged["generated"] if all_ok else (
            prior_manifest.get("generated") if prior_manifest else None
        ),
    }


def run_stage_g(stage_results: dict) -> dict:
    """Normalise -> merge -> publish, offline. `stage_results` records which
    OTHER stages ran this pass and whether each succeeded (e.g. {"a": True,
    "b": False}); pass {} for a standalone `--stages g` run, in which case
    the publish gate passes vacuously (nothing upstream failed because
    nothing upstream ran). See publish() for the actual gating logic.

    Returns a report dict; raises on any I/O/parse failure it cannot itself
    recover from (missing required files etc.) -- the caller decides what
    that means for the pipeline as a whole.
    """
    print("\n" + "=" * 70)
    print("STAGE G -- normalise -> merge -> publish (offline)")
    print("=" * 70)


    financial_raw = read_csv_rows(OUTPUT_DIR / "SHSO Financial Report.csv")
    financial = [normalise_financial_row(r) for r in financial_raw]
    supervisors = read_csv_rows(OUTPUT_DIR / "Supervisors Report.csv")
    app_status_rows = read_csv_rows(OUTPUT_DIR / "Application Status Report SHSO.csv")
    register_rows = read_csv_rows(OUTPUT_DIR / "grant_register.csv")
    status_report_rows = read_csv_rows(OUTPUT_DIR / "Status Report.csv")

    grants = read_csv_rows(V2_INPUTS / "Grant Summary.csv")
    indirect = read_csv_rows(V2_INPUTS / "Indirect Cost.csv")
    invoices = read_csv_rows(V2_INPUTS / "Grants_Invoices.csv")
    qtrs = read_csv_rows(V2_INPUTS / "Grants_QTR.csv")
    # QTR Number is this row's own document-number key -- normalise it here,
    # at the source, so the vendor's dash-dropping bug doesn't make these
    # rows read as "new"/mismatched forever (see document_key()).
    for q in qtrs:
        if "QTR Number" in q:
            q["QTR Number"] = document_key(q["QTR Number"])

    fr_rows, fr_source, fr_fallback = load_fr_detail()

    print(f"[Stage G] loaded -- financial:{len(financial)} supervisors:{len(supervisors)} "
          f"app_status(raw):{len(app_status_rows)} register:{len(register_rows)} "
          f"status_report:{len(status_report_rows)} "
          f"grants:{len(grants)} indirect:{len(indirect)} invoices:{len(invoices)} qtrs:{len(qtrs)} "
          f"fr_detail:{len(fr_rows)} (source={fr_source}, fallback_used={fr_fallback})")

    fr_report = attach_reimbursements(invoices, fr_rows)
    print(f"[Stage G] FR nesting -> {fr_report}")

    contacts_report = attach_contacts(grants, app_status_rows, register_rows)
    print(f"[Stage G] contacts join -> {contacts_report}")

    register_report = enrich_grants_from_register(grants, register_rows)
    print(f"[Stage G] register enrichment -> {register_report}")

    lifecycle = compute_lifecycle(status_report_rows)
    lifecycle_report = attach_lifecycle(grants, lifecycle)
    print(f"[Stage G] lifecycle attach -> {lifecycle_report}")
    lifecycle_stats = compute_lifecycle_stats(lifecycle)
    print(f"[Stage G] lifecycle_stats -> total_waiting_days={lifecycle_stats['total_waiting_days']} "
          f"grants={lifecycle_stats['grants']} "
          f"median_days_to_execution={lifecycle_stats['median_days_to_execution']} "
          f"groups={lifecycle_stats['groups']}")

    submitters = compute_submitters(fr_rows)
    submitters_report = attach_submitters(grants, submitters)
    print(f"[Stage G] submitters attach -> {submitters_report}")

    awaiting = compute_awaiting_payment(invoices)
    awaiting_report = attach_awaiting_payment(grants, awaiting)
    print(f"[Stage G] awaiting_payment attach -> {awaiting_report}")

    merged = {
        "grants": grants,
        "indirect": indirect,
        "invoices": invoices,
        "qtrs": qtrs,
        "financial": financial,
        "supervisors": supervisors,
    }
    legacy_report = merge_legacy(merged)
    print(f"[Stage G] legacy merge -> {legacy_report}")

    merged["generated"] = datetime.now(timezone.utc).isoformat()
    merged["lifecycle_stats"] = lifecycle_stats

    publish_report = publish(merged, stage_results)
    print(f"[Stage G] publish -> {publish_report}")

    counts = {k: len(v) for k, v in merged.items() if isinstance(v, list)}
    print(f"[Stage G] final record counts -> {counts}")

    return {
        "counts": counts,
        "fr": fr_report,
        "fr_source": fr_source,
        "fr_fallback_used": fr_fallback,
        "contacts": contacts_report,
        "register_enrichment": register_report,
        "lifecycle": lifecycle_report,
        "lifecycle_stats": lifecycle_stats,
        "submitters": submitters_report,
        "awaiting_payment": awaiting_report,
        "legacy": legacy_report,
        "publish": publish_report,
    }


# ═══════════════════════════════════════════════════════════════════════════
# PIPELINE WIRING — Stage A, then B, then C
# ═══════════════════════════════════════════════════════════════════════════
async def run_pipeline(
    page: Page,
    stages: str,
    prior_register_override: Optional[str],
    commit_snapshot: bool = False,
) -> None:
    """Run the requested stages, in order: A, then B, then C, then C2 (2),
    then D, then G.

    Stage C needs a "prior" register to diff against. If Stage B runs in
    this same pass, this preserves whatever grant_register.csv already
    exists on disk as that prior snapshot BEFORE Stage B overwrites it
    (unless the caller explicitly overrides the prior path via
    --prior-register). If Stage B does NOT run this pass, Stage C reads
    the existing grant_register.csv as this run's "new" register.

    Stage D needs the grant list (Grant Number / Landing Page / Document
    GUID per row). It reuses `register_rows` if Stage B ran this same
    pass; otherwise it reads the existing grant_register.csv from disk,
    same fallback pattern as Stage C.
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

    if "2" in stages:
        run_stage_c2(commit_snapshot=commit_snapshot)

    if "d" in stages:
        if register_rows is None:
            if not register_csv_path.exists():
                print("[Stage D] no grant_register.csv found and Stage B did not run "
                      "this pass -- skipping Stage D")
            else:
                with register_csv_path.open("r", newline="", encoding="utf-8") as f:
                    register_rows = list(csv.DictReader(f))
                print(f"[Stage D] Stage B not run this pass; using existing "
                      f"{register_csv_path} ({len(register_rows)} row(s)) as the grant list")

        if register_rows is not None:
            d_results = await run_stage_d(page, register_rows)
            expected = sum(1 for r in register_rows if r.get("Landing Page", "").strip())
            stage_ok["d"] = len(d_results) == expected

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
                           message="browser not running -- start it and log in")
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


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        description="v3 pipeline: Stage A (ReportBuilder reports), Stage B (grant register), "
                     "Stage C (change detection), Stage C2 (change-feed detector), Stage D "
                     "(budget + indirect cost refresh), Stage G (normalise/merge/publish, offline)"
    )
    parser.add_argument(
        "--cdp",
        action="store_true",
        help=f"Attach to an already-logged-in browser over CDP at {CDP_URL}. Required for any "
             f"stage combination that includes a, b, or d; ignored (not required) for c/2/g-only "
             f"runs, which never touch a browser.",
    )
    parser.add_argument(
        "--stages",
        default="abc",
        help="Which stages to run this pass, any combination of a/b/c/2/d/g, e.g. 'ab', 'c', '2', "
             "'d', or 'g' (default: abc). '2' is the Stage C2 change-feed detector; 'd' is the "
             "Stage D budget/indirect-cost refresh. A stage combination made up of only c/2/g is "
             "fully offline and does not require --cdp.",
    )
    parser.add_argument(
        "--prior-register",
        default=None,
        help="Path to a prior grant_register.csv for Stage C to diff against. Default: an "
             "auto-preserved pre-run snapshot of grant_register.csv, or the existing "
             "grant_register.csv itself if Stage B did not run this pass.",
    )
    parser.add_argument(
        "--commit-snapshot",
        action="store_true",
        help="Only relevant when '2' is in --stages. Advances v3/data/status_snapshot.csv to the "
             "just-read Application Status Report after Stage C2 writes change_plan.json. Default "
             "False: the snapshot must not advance until the run that consumed the plan has "
             "actually succeeded, so pass this only at the end of a successful run.",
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
    args = parser.parse_args()

    if args.deep:
        asyncio.run(main_async(lambda page: run_deep(page, args.limit)))
        return
    if args.annual:
        asyncio.run(main_async(run_annual_reports))
        return

    if args.cycle:
        sys.exit(run_cycle_cli(args.force))

    if args.probe_doc:
        asyncio.run(main_async(lambda page: probe_doc(page, args.probe_doc)))
        return

    stages = args.stages.strip().lower()
    if not stages or set(stages) - {"a", "b", "c", "2", "d", "g"}:
        print(f"ERROR: --stages must be a combination of a/b/c/2/d/g only (got {args.stages!r})")
        sys.exit(1)

    needs_browser = bool(set(stages) & {"a", "b", "d"})

    if not needs_browser:
        # c/2/g only -- purely offline stages. No browser, no CDP, ever (this is a
        # hard requirement for Stage G specifically: a portal scrape may be
        # running concurrently in the production folder and must not be
        # disturbed by this script also attaching to a browser).
        run_offline_stages(stages, args.prior_register, args.commit_snapshot)
        return

    if not args.cdp:
        print("This script only supports --cdp mode (attach to an existing, already-logged-in browser).")
        print("Run: py master_scrape_v3.py --cdp")
        sys.exit(1)

    asyncio.run(main_async(lambda page: run_pipeline(page, stages, args.prior_register, args.commit_snapshot)))


def run_offline_stages(
    stages: str, prior_register_override: Optional[str], commit_snapshot: bool = False
) -> None:
    """Run any combination of the purely-offline stages (c, 2, g) with NO
    browser and NO CDP connection at all. Stage C here is the same offline
    diff the async pipeline's 'c' block runs (reads the existing
    grant_register.csv, writes register_changes.json) -- duplicated in
    miniature here rather than reusing run_pipeline() so this path never
    touches asyncio/Playwright. Stage C2 (run_stage_c2) is inherently
    offline already and is called directly, unduplicated.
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

    if "2" in stages:
        run_stage_c2(commit_snapshot=commit_snapshot)

    if "g" in stages:
        run_stage_g(stage_ok)


# ═══════════════════════════════════════════════════════════════════════════
# NOT IMPLEMENTED YET — invoices / QTR / Financial Reimbursement scrapes
# ═══════════════════════════════════════════════════════════════════════════
# Stage D is now IMPLEMENTED above (budget + indirect cost refresh, live
# scrape of each grant's own landing page). These three remain out of scope
# and have NOT been assigned a stage letter yet:
#   - Invoices scrape (portal live-scrape of individual invoice forms; today
#     Grants_Invoices.csv is produced by the separate production pipeline
#     and read by Stage G as-is).
#   - QTR reports scrape (same story, for Grants_QTR.csv).
#   - Financial Reimbursement (FR) form scrape (same story, for
#     Financial_Reimbursement_Detail.csv -- Stage G already nests whatever
#     is on disk today via attach_reimbursements()).
#
# Stage G (merge) and its publish step are IMPLEMENTED above
# (run_stage_g / publish) — they consume the CSVs these future stages would
# produce from wherever those CSVs already live on disk (v3/data, or the
# production pipeline's read-only output), so merge/enrichment/gating
# didn't have to wait on them being built.
#
# def scrape_invoices(page) -> list[dict]:
#     raise NotImplementedError("not implemented yet")
#
# def scrape_qtr_reports(page) -> list[dict]:
#     raise NotImplementedError("not implemented yet")
#
# def scrape_fr_forms(page) -> list[dict]:
#     raise NotImplementedError("not implemented yet")


if __name__ == "__main__":
    main()
