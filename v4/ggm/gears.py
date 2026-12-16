"""Everything that touches GEARS: browser launch / attach, sign-in, report and register scraping,
document and organization reads. READ-ONLY: the only controls used are the sign-in form, a report's own
Search button, its page-size control and pagination. No other form is submitted; nothing is saved,
downloaded or edited."""
import asyncio
import os
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional

import keyring
from playwright.async_api import Page, async_playwright
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from . import config, parse, runs, store

GEARS_ERROR_PATH = "/ErrorHandler"
# live markup: <strong>Error ID: </strong><span id="errID">d1d88a96-…</span>
ERROR_ID_RE = re.compile(r"Error ID:(?:\s|<[^>]*>)*([0-9a-fA-F-]{36})")
VERIFICATION_FIELDS = ("input[autocomplete='one-time-code'], input[name*='code' i], input[id*='code' i], "
                       "input[name*='verif' i], input[id*='verif' i], input[name*='token' i]")


class SessionExpired(Exception):
    """GEARS sent the browser to its sign-in page."""


class LoginNeeded(SessionExpired):
    """Sign-in impossible without the operator: no credentials, wrong credentials, or extra verification."""


# The open session's sign-in, used once if GEARS logs the session out mid-run (None when attached over CDP).
_relogin = {"sign_in": None, "used": False}


def _on_login_page(page) -> bool:
    return "IGXLogin" in (getattr(page, "url", "") or "")


def _ensure_logged_in(page) -> None:
    if _on_login_page(page):
        raise SessionExpired(f"redirected to login ({page.url.split('?')[0]})")


NET_DOWN_RE = re.compile(r"net::ERR_(INTERNET_DISCONNECTED|NETWORK_CHANGED|NETWORK_IO_SUSPENDED|"
                         r"CONNECTION_RESET|CONNECTION_CLOSED|NAME_NOT_RESOLVED|ADDRESS_UNREACHABLE)")


async def _load(page, url: str) -> None:
    """page.goto that rides out two live failures (2026-12-15, each ended a deep run): a page that timed out
    earlier finishing late and interrupting this load (opened again once), and this PC's internet connection
    dropping (waited out, NET_WAIT_TRIES x NET_WAIT, then raised). Callers still check which document shows."""
    interrupted, net_tries = False, 0
    while True:
        try:
            await page.goto(url, timeout=config.PAGE_TIMEOUT)
            return
        except PlaywrightTimeout:
            raise
        except PlaywrightError as exc:
            if "interrupted by another navigation" in str(exc) and not interrupted:
                interrupted = True
                print("[GEARS] a late page interrupted this load -- opening it again")
                await asyncio.sleep(config.NAV_PAUSE)
            elif NET_DOWN_RE.search(str(exc)) and net_tries < config.NET_WAIT_TRIES:
                net_tries += 1
                print(f"[GEARS] internet connection down -- waiting ({net_tries}/{config.NET_WAIT_TRIES})")
                await asyncio.sleep(config.NET_WAIT)
            else:
                raise


async def goto(page, url: str, settle: float) -> None:
    """Navigate, settle, and sign in again once if GEARS dropped the session."""
    await _load(page, url)
    await asyncio.sleep(settle)
    if _on_login_page(page) and _relogin["sign_in"] and not _relogin["used"]:
        _relogin["used"] = True
        print("[GEARS] signed out mid-run -- signing in again")
        await _relogin["sign_in"](page)
        await _load(page, url)
        await asyncio.sleep(settle)
    _ensure_logged_in(page)


# ── Sign-in and session ──────────────────────────────────────────────────────
async def sign_in(page) -> None:
    """Sign in with the GEARS service account from the OS keyring (its extra verification step is waived).
    Raises LoginNeeded with a plain message when the operator must act."""
    user = keyring.get_password(config.KEYRING_SERVICE, "username")
    password = keyring.get_password(config.KEYRING_SERVICE, "password")
    if not user or not password:
        raise LoginNeeded(f"no GEARS credentials in the OS keyring (service '{config.KEYRING_SERVICE}')")
    await page.goto(config.LOGIN_URL, timeout=config.PAGE_TIMEOUT)
    await asyncio.sleep(config.NAV_PAUSE)
    if not _on_login_page(page):
        return   # the profile's session is still valid
    await page.fill("#UserName", user)
    await page.fill("#Password", password)
    await page.click("#btnLogin")   # an <input type="button">, not a submit (checked live 2026-12-09)
    try:   # let the redirect settle: a goto issued straight after can be swallowed by it
        await page.wait_for_load_state("networkidle", timeout=config.PAGE_TIMEOUT)
    except PlaywrightTimeout:
        pass
    await asyncio.sleep(config.NAV_PAUSE)
    if "/Dashboard" in page.url:
        return
    if await page.locator(VERIFICATION_FIELDS).count():
        raise LoginNeeded("GEARS asked for an extra verification step -- the operator must sign in")
    if _on_login_page(page):
        said = await _login_message(page)
        raise LoginNeeded("GEARS refused the sign-in -- check the service account credentials"
                          + (f" (GEARS says: {said})" if said else " (GEARS showed no message)"))
    raise LoginNeeded("GEARS asked for an extra verification step -- the operator must sign in")


async def _login_message(page) -> str:
    """GEARS' own words on the login page after a refused sign-in (expired password, locked account,
    maintenance...), so the operator knows what to fix. Page text only: field values never appear in it."""
    try:
        text = await page.evaluate("() => document.body ? document.body.innerText : ''")
    except Exception:
        return ""
    lines = [ln.strip() for ln in (text or "").splitlines()
             if re.search(r"invalid|incorrect|lock|expire|attempt|disabled|maintenance|unavailable|error|fail|denied|reset",
                          ln, re.I)]
    return " | ".join(lines)[:300]


async def check_session(page) -> None:
    await _open(page, config.DASHBOARD_URL)


@asynccontextmanager
async def open_session():
    """Yield a signed-in page. Default: launch headless Chromium with the persistent profile and sign in.
    With GGM_CDP_URL set (developer testing): attach to that signed-in browser and use its existing
    grants.vermont.gov tab -- never open a new tab there."""
    cdp = os.environ.get(config.CDP_ENV)
    async with async_playwright() as pw:
        if cdp:
            try:
                browser = await pw.chromium.connect_over_cdp(cdp)
            except Exception as exc:
                raise LoginNeeded(f"no browser to attach to at {config.CDP_ENV} ({type(exc).__name__})") from None
            pages = [p for c in browser.contexts for p in c.pages]
            page = next((p for p in pages if "grants.vermont.gov" in p.url), pages[0] if pages else None)
            if page is None:
                raise LoginNeeded("the attached browser has no open tab -- open GEARS and sign in")
            yield page
            return
        config.PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        ctx = await pw.chromium.launch_persistent_context(str(config.PROFILE_DIR), headless=True,
                                                           accept_downloads=False)
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            await page.goto(config.DASHBOARD_URL, timeout=config.PAGE_TIMEOUT)
            await asyncio.sleep(config.NAV_PAUSE)
            if _on_login_page(page):
                await sign_in(page)
            _relogin.update(sign_in=sign_in, used=False)
            yield page
        finally:
            _relogin.update(sign_in=None, used=False)
            await ctx.close()


# ── ReportBuilder (Kendo grid) reports ───────────────────────────────────────
async def get_first_row_text(page: Page) -> str:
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


async def wait_for_grid_change(page: Page, prev_text: str, prev_count: int,
                               timeout_ms: int = config.PAGE_TIMEOUT) -> None:
    """Poll until the grid's DATA changes (row count or first-row text). Kendo flips the pager's active
    class before the rows swap, so waiting on that (or networkidle) reads stale rows."""
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        cur_count = await get_row_count(page)
        cur_text = await get_first_row_text(page)
        # -1 = the count could not be read (grid detached mid-redraw): not a change
        if (cur_count >= 0 and cur_count != prev_count) or (cur_text and cur_text != prev_text):
            return
        await asyncio.sleep(0.25)
    raise TimeoutError(f"wait_for_grid_change: grid did not change within {timeout_ms}ms (prev_count={prev_count})")


async def run_search(page: Page) -> None:
    """Click the report's own Search button; the grid and its pager only exist after it."""
    search_btn = page.locator("button.btn-primary", has_text="Search").first
    await search_btn.wait_for(state="visible", timeout=config.PAGE_TIMEOUT)
    await search_btn.click()
    await page.wait_for_selector("span.k-pager-info", timeout=config.PAGE_TIMEOUT)
    await asyncio.sleep(config.NAV_PAUSE)


async def set_page_size(page: Page, size) -> int:
    """Set the grid's page size (int, or "all") through the grid's own dataSource.pageSize() -- the call the
    page-size dropdown makes. Clicking its virtualised popup is flaky (recycled DOM nodes)."""
    grid_id = await page.evaluate("() => document.querySelector('div.k-grid').id")
    return await page.evaluate(
        """([gridId, size]) => {
            const g = window.jQuery('#' + gridId).data('kendoGrid');
            const target = (size === 'all') ? g.dataSource.total() : size;
            g.dataSource.pageSize(target);
            return g.dataSource.pageSize();
        }""",
        [grid_id, size],
    )


async def click_next_page(page: Page) -> bool:
    next_btn = page.locator("button[title='Go to the next page']").first
    if await next_btn.count() == 0:
        return False
    if await next_btn.get_attribute("aria-disabled") == "true":
        return False
    await next_btn.click()
    return True


def _assert_total(name: str, rows: list[dict], total: int) -> None:
    if len(rows) != total:
        raise RuntimeError(f"[{name}] FINAL ROW-COUNT MISMATCH: parsed {len(rows)} rows but pager total says {total}")


async def _scrape_report_raw(page: Page, guid: str, name: str) -> list[dict]:
    """One report to completion, verified against the pager total. Strictly sequential: the vendor's
    report pages misbehave when driven in parallel."""
    url = f"{config.BASE_URL}/ReportBuilder/Report?stringGUID={guid}"
    print(f"[{name}] reading")
    await goto(page, url, config.NAV_PAUSE)
    await run_search(page)
    headers, rows, total = parse.parse_kendo_grid(await page.content())
    if len(rows) >= total:
        _assert_total(name, rows, total)
        return rows

    prev_first, prev_count = await get_first_row_text(page), await get_row_count(page)
    try:
        await set_page_size(page, "all")
        await wait_for_grid_change(page, prev_first, prev_count)
        headers, rows, total = parse.parse_kendo_grid(await page.content())
    except Exception as exc:
        print(f"[{name}] page-size=All did not work cleanly ({type(exc).__name__}); paging by 100")
        rows = []
    if len(rows) == total:
        _assert_total(name, rows, total)
        return rows

    prev_first, prev_count = await get_first_row_text(page), await get_row_count(page)
    await set_page_size(page, 100)
    await wait_for_grid_change(page, prev_first, prev_count)
    all_rows: list[dict] = []
    while True:
        headers, page_rows, total = parse.parse_kendo_grid(await page.content())
        all_rows.extend(page_rows)
        if len(all_rows) >= total:
            break
        prev_first, prev_count = await get_first_row_text(page), await get_row_count(page)
        if not await click_next_page(page):
            raise RuntimeError(f"[{name}] next-page button disabled/missing at {len(all_rows)}/{total} rows")
        await wait_for_grid_change(page, prev_first, prev_count)
    _assert_total(name, all_rows, total)
    return all_rows


async def scrape_report(page: Page, guid: str, name: str) -> list[dict]:
    """One report, guarded: vendor header fix, required columns, AOT alignment, sensitive columns dropped."""
    rows = parse.correct_vendor_headers(name, await _scrape_report_raw(page, guid, name))
    parse.check_required_columns(name, list(rows[0]) if rows else [], rows)
    if name in {n for _, n in config.URL_REPORTS}:
        parse.check_aot_alignment(name, rows)
    return parse.drop_report_columns(name, rows)


async def scrape_with_retry(page: Page, guid: str, name: str) -> list[dict]:
    """GEARS is sometimes slow to render a report (~24 s against a 25 s wait): retry once. A session loss
    or a changed report (SessionExpired / ValueError) is never retried."""
    runs.count_page("report")
    try:
        return await scrape_report(page, guid, name)
    except (SessionExpired, ValueError):
        raise
    except Exception as exc:
        print(f"[{name}] slow or failed ({type(exc).__name__}) -- retrying once")
        return await scrape_report(page, guid, name)


# ── Grant register (CustomSearch table#DocumentList: plain HTML, 50 rows a page) ──
async def run_register_search(page: Page) -> None:
    search_btn = page.locator("button.btn-primary", has_text="Search").first
    await search_btn.wait_for(state="visible", timeout=config.PAGE_TIMEOUT)
    await search_btn.click()
    await page.wait_for_selector("table#DocumentList a.documentIdentifier", timeout=config.PAGE_TIMEOUT)
    await asyncio.sleep(config.NAV_PAUSE)


async def get_register_first_row_key(page: Page) -> str:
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


async def wait_for_register_page_change(page: Page, prev_key: str, prev_count: int,
                                        timeout_ms: int = config.PAGE_TIMEOUT) -> None:
    """Same paging trap as the Kendo grids: poll the data itself, never the pager's active class."""
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        cur_count = await get_register_row_count(page)
        cur_key = await get_register_first_row_key(page)
        if (cur_count >= 0 and cur_count != prev_count) or (cur_key and cur_key != prev_key):
            return
        await asyncio.sleep(0.25)
    raise TimeoutError(f"wait_for_register_page_change: table#DocumentList did not change within {timeout_ms}ms")


async def get_register_page_count(page: Page) -> int:
    """From the pagination buttons: the register grows, so the page count is never hardcoded."""
    count = await page.locator("div.pagination button[alt^='Page ']").count()
    return count if count > 0 else 1


async def read_register(page: Page) -> list[dict]:
    """The grant register to completion, written to grant_register.csv. Overlapping pages (the paging-trap
    symptom) raise rather than silently dropping rows."""
    print("[Register] reading")
    await goto(page, config.REGISTER_URL, config.NAV_PAUSE)
    await run_register_search(page)
    page_count = await get_register_page_count(page)
    all_rows = parse.parse_register_page(await page.content())
    for page_num in range(2, page_count + 1):
        prev_key, prev_count = await get_register_first_row_key(page), await get_register_row_count(page)
        btn = page.locator(f"div.pagination button[alt='Page {page_num}']").first
        if await btn.count() == 0:
            raise RuntimeError(f"[Register] pagination button for page {page_num} not found")
        await btn.click()
        await wait_for_register_page_change(page, prev_key, prev_count)
        all_rows.extend(parse.parse_register_page(await page.content()))
    deduped: dict[str, dict] = {}
    for row in all_rows:
        deduped.setdefault(row["Grant Number"], row)
    if len(deduped) != len(all_rows):
        raise RuntimeError(f"[Register] {len(all_rows)} row(s) across {page_count} page(s) but only {len(deduped)} "
                           f"unique Grant Number(s) -- pages likely overlapped. Refusing to drop duplicates.")
    rows = list(deduped.values())
    store.write_csv(config.REGISTER_NAME, rows)
    print(f"[Register] {len(rows)} row(s) across {page_count} page(s)")
    return rows


async def read_cycle_reports(page: Page) -> dict[str, list[dict]]:
    reports = {}
    for guid, name in config.CYCLE_REPORTS:
        rows = await scrape_with_retry(page, guid, name)
        store.write_csv(name, rows)
        reports[name] = rows
    reports[config.REGISTER_NAME] = await read_register(page)
    return reports


# ── Documents: ONE AT A TIME ─────────────────────────────────────────────────
# Status History, Modification Summary and Attachments carry no documentGUID: they render whichever
# document the session opened last. Open the landing page, read the pages straight after, and keep a page
# only if #docAuxNavTopperLink names the document opened. A mismatch discards the whole document; it is
# retried once, then left for the next run. The Modification Summary's review form is never submitted.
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


async def _open(page: Page, url: str) -> str:
    runs.count_page(_page_kind(url))
    await goto(page, url, config.DOC_SETTLE)
    return await page.content()


async def landing(page: Page, number: str, url: str) -> str:
    html = await _open(page, url)
    if parse.classify_kind(number) == "grant" and hasattr(page, "wait_for_selector"):
        try:   # the side panel can render after load
            await page.wait_for_selector("#auxNavContainer", state="attached", timeout=8_000)
            html = await page.content()
        except PlaywrightTimeout:
            pass
    return html


FORM_KEYS = ("project_details", "indirect_costs", "scoring_sheet")


async def capture_form_urls(page: Page, number: str, url: str, links: dict) -> dict:
    """This grant's own address for each form, as GEARS shows it after a click on the sidebar link (D-38).
    The sidebar URL is the same for every grant and opens whatever the session holds; the opgGUID GEARS adds
    names this grant's copy of the form, never changes, and opens it from any session. Opening a form can
    stamp 'Last saved' in GEARS (vendor defect): called once per grant, from the deep run only."""
    want, out = parse.document_key(number), {}
    for key in FORM_KEYS:
        pge = re.search(r"pgeGUID=([0-9a-fA-F-]{36})", links.get(key) or "")
        if not pge:
            continue
        try:   # a slow GEARS page skips this form; the next deep run tries again
            await landing(page, number, url)   # this grant's sidebar
            await page.click(f'a[href*="pgeGUID={pge.group(1)}"]', timeout=config.PAGE_TIMEOUT)
            await page.wait_for_load_state("load", timeout=config.PAGE_TIMEOUT)
        except PlaywrightTimeout:
            continue
        runs.count_page("form")
        shown = await page.evaluate("() => (document.querySelector('#docAuxNavTopperLink') || {}).innerText || ''")
        if parse.document_key(shown) == want and "opgGUID=" in page.url:
            out[key] = page.url
    return out


async def _fetch_once(page: Page, number: str, url: str, parts: set[str]) -> Optional[dict]:
    want = parse.document_key(number)
    landing_html = await landing(page, number, url)   # sets the session's current document
    doc: dict = {"number": number, "url": url, "pulled_at": datetime.now(timezone.utc).isoformat()}
    if parse.classify_kind(number) == "grant":
        doc["children"] = parse.parse_side_panel(landing_html)
        links = parse.parse_form_links(landing_html, number)
        if parse.has_links(links):   # an empty parse (panel not rendered) must not wipe stored links
            doc["links"] = links
    reads = []
    if "full" in parts:
        reads += [("modsum", parse.parse_mod_summary), ("attachments", parse.count_attachments)]
    if "history" in parts:
        reads.append(("history", parse.parse_status_history))
    for key, parser in reads:
        html = await _open(page, config.BASE_URL + config.SESSION_PAGES[key])
        if key == "modsum" and GEARS_ERROR_PATH in (getattr(page, "url", "") or ""):
            # GEARS' own server error for this document (vendor issue): keep what IS readable and reopen
            # the landing page so the next pages have the document context.
            m = ERROR_ID_RE.search(html)
            doc["detail_blocked"] = {"reason": "gears_modsum_error", "error_id": m.group(1).lower() if m else "",
                                     "at": datetime.now(timezone.utc).isoformat()}
            print(f"[Fetch] {number}: GEARS Modification Summary error {doc['detail_blocked']['error_id']} -- detail blocked")
            await _open(page, url)
            continue
        parsed = parser(html)
        if parse.document_key(parsed["doc"]) != want:
            print(f"[Fetch] {number}: {key} page shows another document -- context mismatch, discarded")
            return None
        if key == "modsum":
            blocks = parse.drop_sensitive(parsed["blocks"])
            doc["blocks"] = blocks
            doc["fields"] = parse.fields_to_dict(blocks)
        elif key == "attachments":
            doc["attachments"] = parsed["count"]
        else:
            doc["history"] = parsed["steps"]
    return doc


async def fetch_document(page: Page, number: str, url: str, parts: set[str]) -> Optional[dict]:
    """Read the requested parts of one document ("full" = Modification Summary + attachment count;
    "history" = Status History). None when the context could not be confirmed after one retry or a page
    timed out both times: one hung document must not end a long run."""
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
    """Organization name/address and insurance. Both URLs carry keyID: no context check needed."""
    org = parse.parse_org_page(await _open(page, config.ORG_PAGE_URL.format(guid=org_guid)))
    insurance = parse.parse_insurance(await _open(page, config.INSURANCE_URL.format(guid=org_guid)))
    return {"org": org, "insurance": insurance, "checked_at": datetime.now(timezone.utc).isoformat()}
