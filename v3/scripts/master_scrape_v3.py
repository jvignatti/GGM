"""
master_scrape_v3.py — Vermont Grants Portal · v3 pipeline (Stage A)
=====================================================================
The v3 pipeline replaces Excel-export scraping with direct in-browser
scraping of the portal's own report grids. This file implements ONLY
Stage A: scraping the 7 "ReportBuilder" (Kendo grid) reports.

Stage A is READ-ONLY against the portal. The only two interactions it
performs are:
    1. Clicking the report's own "Search" button (button.btn-primary).
    2. Changing the grid's page-size dropdown (.k-pager-sizes), so all
       rows can be read without manual per-page clicking.
No forms are submitted, nothing is saved, nothing is downloaded, nothing
is edited.

This script NEVER logs in and NEVER imports `keyring`. A human is
assumed to already be logged into a real Chrome window (MFA/step-up
auth is out of scope for automation). The ONLY supported way to run
this script is to attach to that already-logged-in browser over the
Chrome DevTools Protocol:

    py master_scrape_v3.py --cdp

If a CDP endpoint is not reachable at http://127.0.0.1:9222, the script
stops immediately and reports the failure. It never launches its own
browser and never attempts a login flow.

Stages B through G (grant register, invoices, QTR reports, Financial
Reimbursement forms, merge, publish) are OUT OF SCOPE for this file.
See the "STAGE B..G — not implemented yet" block near the bottom.
"""

import argparse
import asyncio
import csv
import re
import sys
import time
from pathlib import Path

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


async def main_async() -> None:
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

        await run_stage_a(page)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="v3 Stage A: ReportBuilder (Kendo grid) report scraper")
    parser.add_argument(
        "--cdp",
        action="store_true",
        help=f"Attach to an already-logged-in browser over CDP at {CDP_URL}. The ONLY supported mode.",
    )
    args = parser.parse_args()

    if not args.cdp:
        print("This script only supports --cdp mode (attach to an existing, already-logged-in browser).")
        print("Run: py master_scrape_v3.py --cdp")
        sys.exit(1)

    asyncio.run(main_async())


# ═══════════════════════════════════════════════════════════════════════════
# STAGE B..G — not implemented yet
# ═══════════════════════════════════════════════════════════════════════════
# Stage B: Grant register — CustomSearch grid (plain HTML table, not Kendo).
#          URL: /CustomSearch?searchID=b484ec9e-ea0c-4acc-a6b6-b34955603b4e
#          table#DocumentList, fixed 50 rows/page (needs its own pager loop —
#          different markup entirely from the Kendo grids handled above).
# Stage C: Invoices scrape.
# Stage D: QTR reports scrape.
# Stage E: Financial Reimbursement (FR) form scrape.
# Stage F: Merge Stage A..E outputs into grants_data.json.
# Stage G: Publish merged data to the dashboard / deploy directory.
#
# def scrape_custom_search(page, search_id: str) -> list[dict]:
#     raise NotImplementedError("STAGE B — not implemented yet")
#
# def scrape_invoices(page) -> list[dict]:
#     raise NotImplementedError("STAGE C — not implemented yet")
#
# def scrape_qtr_reports(page) -> list[dict]:
#     raise NotImplementedError("STAGE D — not implemented yet")
#
# def scrape_fr_forms(page) -> list[dict]:
#     raise NotImplementedError("STAGE E — not implemented yet")
#
# def merge_all_stages(*stage_outputs) -> dict:
#     raise NotImplementedError("STAGE F — not implemented yet")
#
# def publish(merged: dict) -> None:
#     raise NotImplementedError("STAGE G — not implemented yet")


if __name__ == "__main__":
    main()
