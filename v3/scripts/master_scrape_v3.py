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

Stages D through H (invoices, QTR reports, Financial Reimbursement
forms, merge, publish) are OUT OF SCOPE for this file. See the
"STAGE D..H — not implemented yet" block near the bottom.
"""

import argparse
import asyncio
import csv
import json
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

OUTPUT_DIR = Path(r"C:\Users\JC\Desktop\SOV\SHSO\GGM\GGM\v3\data")

PAGE_TIMEOUT = 25_000   # ms — Playwright wait/locator timeout
NAV_PAUSE = 3.0          # seconds — settle time after navigation / Search
CONCURRENCY = 5          # reserved for later stages (B..G) — NOT used in Stage A.
                         # Stage A MUST run strictly sequentially, one report /
                         # one page at a time. The vendor's ReportBuilder pages
                         # misbehave when multiple report forms are driven at
                         # once. This is a hard requirement — do not parallelize
                         # Stage A regardless of CONCURRENCY's value.

# The 7 ReportBuilder (Kendo grid) reports this stage scrapes.
REPORTS = [
    ("e127fabb-2968-4ba7-8f08-2c1836922b92", "AOT MonitoringReporting 2025"),
    ("e2cc3bec-e30d-46fb-a3ef-8f9dc254c6f5", "AOT RequisitionClaimsInvoices 2025"),
    ("fd3132e6-4488-4dd1-959f-8a007e4d06d6", "SHSO Financial Report"),
    ("dad180e9-a932-440d-904b-88e342ae3eb3", "Application Status Report SHSO"),
    ("1f31100c-6611-4c5f-a611-1f90f7a2f734", "Status Report"),
    ("cfc9c1b0-1ee6-4759-9a8d-d023f60146f7", "Organization Details Report"),
    ("8f93cd85-22c7-485a-979f-07ecec53762d", "Supervisors Report"),
]


# ── PURE PARSER (no I/O — testable offline against saved HTML dumps) ──────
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
        if len(values) != len(headers):
            raise ValueError(
                f"parse_kendo_grid: row has {len(values)} cells but there are "
                f"{len(headers)} headers — refusing to misalign data "
                f"(headers={headers!r}, row={values!r})"
            )
        rows.append(dict(zip(headers, values)))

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


async def scrape_report(page: Page, guid: str, name: str) -> list[dict]:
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


async def run_stage_a(page: Page) -> dict[str, list[dict]]:
    """Scrape all 7 ReportBuilder reports, STRICTLY SEQUENTIALLY, one page at a time.

    Failures are collected (not raised inline) and ALL failed reports are
    retried once at the very end, per spec.
    """
    results: dict[str, list[dict]] = {}
    failed: list[tuple[str, str]] = []

    for guid, name in REPORTS:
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
# PIPELINE WIRING — Stage A, then B, then C
# ═══════════════════════════════════════════════════════════════════════════
async def run_pipeline(page: Page, stages: str, prior_register_override: Optional[str]) -> None:
    """Run the requested stages, in order: A, then B, then C.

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

    if "a" in stages:
        await run_stage_a(page)

    if "b" in stages:
        if prior_register_override is None and register_csv_path.exists():
            shutil.copy2(register_csv_path, prior_backup_path)
            print(f"[Register] preserved pre-run register as prior snapshot -> {prior_backup_path}")
        register_rows = await run_stage_b(page)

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


async def main_async(stages: str, prior_register_override: Optional[str]) -> None:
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

        await run_pipeline(page, stages, prior_register_override)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        description="v3 pipeline: Stage A (ReportBuilder reports), Stage B (grant register), "
                     "Stage C (change detection)"
    )
    parser.add_argument(
        "--cdp",
        action="store_true",
        help=f"Attach to an already-logged-in browser over CDP at {CDP_URL}. The ONLY supported mode.",
    )
    parser.add_argument(
        "--stages",
        default="abc",
        help="Which stages to run this pass, any combination of a/b/c, e.g. 'ab' or 'c' (default: abc).",
    )
    parser.add_argument(
        "--prior-register",
        default=None,
        help="Path to a prior grant_register.csv for Stage C to diff against. Default: an "
             "auto-preserved pre-run snapshot of grant_register.csv, or the existing "
             "grant_register.csv itself if Stage B did not run this pass.",
    )
    args = parser.parse_args()

    if not args.cdp:
        print("This script only supports --cdp mode (attach to an existing, already-logged-in browser).")
        print("Run: py master_scrape_v3.py --cdp")
        sys.exit(1)

    stages = args.stages.strip().lower()
    if not stages or set(stages) - {"a", "b", "c"}:
        print(f"ERROR: --stages must be a combination of a/b/c only (got {args.stages!r})")
        sys.exit(1)

    asyncio.run(main_async(stages, args.prior_register))


# ═══════════════════════════════════════════════════════════════════════════
# STAGE D..H — not implemented yet
# ═══════════════════════════════════════════════════════════════════════════
# Stage D: Invoices scrape.
# Stage E: QTR reports scrape.
# Stage F: Financial Reimbursement (FR) form scrape.
# Stage G: Merge Stage A..F outputs into grants_data.json.
# Stage H: Publish merged data to the dashboard / deploy directory.
#
# def scrape_invoices(page) -> list[dict]:
#     raise NotImplementedError("STAGE D — not implemented yet")
#
# def scrape_qtr_reports(page) -> list[dict]:
#     raise NotImplementedError("STAGE E — not implemented yet")
#
# def scrape_fr_forms(page) -> list[dict]:
#     raise NotImplementedError("STAGE F — not implemented yet")
#
# def merge_all_stages(*stage_outputs) -> dict:
#     raise NotImplementedError("STAGE G — not implemented yet")
#
# def publish(merged: dict) -> None:
#     raise NotImplementedError("STAGE H — not implemented yet")


if __name__ == "__main__":
    main()
