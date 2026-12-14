"""Headless functional check of the GGM dashboard and its server.

Starts ggm/server.py on 127.0.0.1:<port> in this process, drives the dashboard in headless Chromium
(local pages only, never GEARS) and checks the server's guards. Needs a dataset in api/.
Usage: py tests/dashboard_check.py [port] [out_dir]
Writes <out_dir>/results.json and screenshots, prints PASS/FAIL lines, exits 1 on any failure."""
import json, os, sys, tempfile, threading, time, re
import urllib.error, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

V4 = Path(__file__).resolve().parents[1]
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8766
BASE = f"http://127.0.0.1:{PORT}/"
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(tempfile.gettempdir()) / "ggm_dashboard_check"
OUT.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(V4))
from ggm import server as srv  # noqa: E402
httpd = srv.Server(("127.0.0.1", PORT), srv.Handler)
httpd.RequestHandlerClass.log_message = lambda *a: None
threading.Thread(target=httpd.serve_forever, daemon=True).start()

# two synthetic run records (newest: a sign-in failure) for the Data updates card; real files are set aside
RUNS_LOG, LOCK = srv.RUNS / "runs.jsonl", srv.LOCK
FAKE_RUNS = [
    {"id": "test-1", "mode": "update", "trigger": "dashboard", "user": "127.0.0.1", "host": "test", "started": "2026-12-01T08:00:00",
     "ended": "2026-12-01T08:04:00", "state": "ok", "pulled": {"invoice": 3, "qtr": 1}, "changes": 4, "published": "ggm_data_test.json"},
    {"id": "test-2", "mode": "update", "trigger": "dashboard", "user": "127.0.0.1", "host": "test", "started": "2026-12-02T08:00:00",
     "ended": "2026-12-02T08:01:00", "state": "login_needed", "pulled": 0, "changes": 0, "published": None, "error": "sign-in page shown twice"},
]
set_aside = {}
for p in (RUNS_LOG, LOCK):
    if p.exists():
        set_aside[p] = p.with_name(p.name + ".dashboard_check")
        p.replace(set_aside[p])
RUNS_LOG.parent.mkdir(parents=True, exist_ok=True)
RUNS_LOG.write_text("".join(json.dumps(r) + "\n" for r in FAKE_RUNS), encoding="utf-8")

def http(method, path, body=None, headers=None):
    req = urllib.request.Request(BASE + path.lstrip("/"), data=None if body is None else json.dumps(body).encode(), method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r: return r.status, r.read()
    except urllib.error.HTTPError as e: return e.code, e.read()
JSON_H = {"Content-Type": "application/json", "X-GGM-Request": "1"}
SECTIONS = ["summary", "attention", "directory", "grants", "ginv", "orgs", "money", "workflow", "enforce", "holds", "coverage", "blocked"]
FILE = {"summary": "overview", "attention": "quality", "directory": "directory", "grants": "overview", "ginv": "quality",
        "orgs": "overview", "money": "overview", "workflow": "overview", "enforce": "overview", "holds": "quality",
        "coverage": "quality", "blocked": "quality", "settings": "settings"}
LABEL = {"summary": "Summary", "attention": "Needs attention", "directory": "Grant Directory", "grants": "Grants (awards)",
         "ginv": "Grants & invoices", "orgs": "Organizations", "money": "Money flow", "workflow": "Workflows",
         "enforce": "Enforcement", "holds": "What GGM holds", "coverage": "Data collected", "blocked": "Blocked invoices"}

results, errors, failed, dialogs = [], [], [], []

def rec(name, ok, note=""):
    results.append({"check": name, "ok": bool(ok), "note": str(note)[:400]})
    print(("PASS " if ok else "FAIL ") + name + ((" -- " + str(note)[:220]) if note else ""), flush=True)

def attempt(name, fn):
    try:
        r = fn()
        if isinstance(r, tuple): rec(name, r[0], r[1])
        else: rec(name, True, r if r is not None else "")
    except Exception as e:
        rec(name, False, f"{type(e).__name__}: {e}")

with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
    page = ctx.new_page()
    page.on("console", lambda m: errors.append(("console", m.type, m.text, m.location.get("url", "") if m.location else "")) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(("pageerror", "", str(e), "")))
    page.on("response", lambda r: failed.append((r.status, r.url)) if r.status >= 400 else None)
    page.on("requestfailed", lambda r: failed.append(("failed", r.url, str(r.failure))))
    page.on("dialog", lambda dlg: (dialogs.append(dlg.message), dlg.dismiss()))

    def fr(file):
        for f in page.frames:
            if f.url.endswith(f"views/{file}.html"): return f
        return None

    def wait_view(file):
        page.wait_for_function(
            "(f) => { const el=[...document.querySelectorAll('iframe')].find(x=>x.title===f); return !!(el && !el.hidden && el.contentWindow && el.contentWindow.ggm); }",
            arg=file, timeout=40000)
        f = fr(file)
        if file == "directory":
            f.wait_for_function("document.querySelectorAll('#tbody tr').length > 0 || document.querySelector('#st-error').style.display==='flex'", timeout=40000)
        else:
            f.wait_for_function("document.querySelector('#main') && document.querySelector('#main').innerText.length > 150 && !/^Loading/.test(document.querySelector('#main').innerText.trim())", timeout=40000)
        return f

    def go(sid):
        page.click(f".it[data-s='{sid}']")
        return wait_view(FILE[sid])

    def text(f, sel="#main"):
        return f.inner_text(sel) if f.query_selector(sel) else f.inner_text("body")

    def bad_tokens(t):
        hits = [w for w in ("NaN", "undefined", "[object Object]", "Could not load", "Infinity") if w in t]
        return hits

    # ── load ──────────────────────────────────────────────────────────────
    t0 = time.time()
    page.goto(BASE + "#summary", wait_until="domcontentloaded")
    page.wait_for_function("/data as of/i.test(document.querySelector('#stamp').textContent) || document.querySelector('#stamp').textContent.includes('not loaded')", timeout=40000)
    stamp = page.inner_text("#stamp")
    rec("shell: data stamp loaded", re.search("data as of", stamp, re.I) is not None, f"{stamp} | class={page.get_attribute('#stamp', 'class')} | title={page.get_attribute('#stamp', 'title')!r}")
    rec("shell: sidebar shows 14 sections", page.locator(".it").count() == 14, page.locator(".it").count())
    rec("shell: footer shows current data file", "ggm_data_" in page.inner_text("#sbfoot"), page.inner_text("#sbfoot"))
    f = wait_view("overview")
    rec("shell: first paint time (s)", (time.time() - t0) < 15, f"{time.time() - t0:.1f}")
    fy_opts = page.locator("#fy option").all_inner_texts()
    rec("shell: fiscal-year options", fy_opts == ["2027", "2026", "2025"] and page.input_value("#fy") == "2026", fy_opts)

    # ── every section renders (light) ─────────────────────────────────────
    for sid in SECTIONS:
        try:
            f = go(sid)
            ttl = page.inner_text("#ttl")
            t = text(f, "#app" if FILE[sid] == "directory" else "#main")
            bt = bad_tokens(t)
            rec(f"section {sid}: renders", len(t) > 150 and ttl == LABEL[sid] and not bt, f"title={ttl!r} chars={len(t)} hash={page.evaluate('location.hash')} bad={bt}")
            page.screenshot(path=str(OUT / f"{sid}.png"))
        except Exception as e:
            rec(f"section {sid}: renders", False, f"{type(e).__name__}: {e}")
            page.screenshot(path=str(OUT / f"{sid}-FAIL.png"))

    # ── GEARS link safety: no shared form URL (it opens whatever grant the session holds) and no
    #    OrganizationDetails; a form link with the grant's own opgGUID is safe (D-38) ─
    unsafe_href = lambda h: bool(re.search(r"OrganizationDetails", h) or (re.search(r"DocumentForm", h) and not re.search(r"[?&]opgGUID=", h, re.I)))
    def link_audit():
        bad, total, own = [], 0, 0
        for f in page.frames:
            for href in f.evaluate("[...document.querySelectorAll('a[href]')].map(a=>a.href)"):
                total += 1
                own += bool(re.search(r"[?&]opgGUID=", href, re.I))
                if unsafe_href(href): bad.append(href)
        return (not bad, f"{total} links scanned, {own} own form addresses, {len(bad)} unsafe {bad[:3]}")
    attempt("links: no shared form URL or OrganizationDetails link in any view", link_audit)

    # ── overview controls ─────────────────────────────────────────────────
    f = go("summary")
    def summary_tiles():
        tiles = f.locator(".tile").all_inner_texts()
        vals = [t.split("\n")[1] if "\n" in t else "" for t in tiles]
        return (len(tiles) == 8 and all(v and v != "—" for v in vals[:4]), " | ".join(x.replace("\n", " · ") for x in tiles))
    attempt("summary: 8 tiles (incl. match provided) with values (FY2026)", summary_tiles)
    def fy_switch():
        page.select_option("#fy", "2025"); page.wait_for_timeout(300)
        h = f.inner_text("h2"); tiles25 = f.locator(".tile").all_inner_texts()
        page.select_option("#fy", "2027"); page.wait_for_timeout(300)
        h27 = f.inner_text("h2"); tiles27 = f.locator(".tile").all_inner_texts()
        page.select_option("#fy", "2026"); page.wait_for_timeout(300)
        return ("FY2025" in h and "FY2027" in h27 and tiles25 != tiles27, f"{h} / {h27} / FY2027 awarded tile: {tiles27[0].replace(chr(10), ' · ')}")
    attempt("summary: shell FY selector drives the view (2025/2027/back)", fy_switch)
    attempt("summary: spending chart has bars", lambda: (f.locator("svg rect").count() > 5, f.locator("svg rect").count()))
    attempt("summary: needs-attention bars present", lambda: (f.locator("text=Late (past due, with grantee)").count() >= 1, ""))
    attempt("summary: 'Show as table' toggles", lambda: (f.click("summary:has-text('Show as table')") or f.locator("#t-month table").is_visible(), ""))

    f = go("grants")
    def grants_controls():
        n0 = f.locator("tbody tr").count()
        f.fill("#gq", "Chittenden"); f.wait_for_timeout(250); n1 = f.locator("tbody tr").count()
        f.select_option("#gprog", "EE"); f.wait_for_timeout(250); n2 = f.locator("tbody tr").count()
        f.fill("#gq", ""); f.select_option("#gprog", ""); f.wait_for_timeout(250)
        f.click("th[data-gs='organization']"); f.wait_for_timeout(200); first = f.inner_text("tbody tr:first-child td:nth-child(2)")
        f.click("th[data-gs='award']"); f.wait_for_timeout(200)
        return (n0 > 50 and 0 < n1 < n0 and n2 <= n1, f"all={n0} search={n1} search+EE={n2} first-after-org-sort={first[:30]!r}")
    attempt("grants (awards): search, program filter, sort", grants_controls)
    attempt("grants (awards): amended awards shown ('was $')", lambda: (f.locator("text=/was \\$/").count() >= 5, f.locator("text=/was \\$/").count()))
    def grants_status_filter():
        opts = f.locator("#gstat option").all_inner_texts()
        f.select_option("#gstat", "Agreement Executed"); f.wait_for_timeout(250); n = f.locator("tbody tr").count()
        f.select_option("#gstat", ""); f.wait_for_timeout(200)
        return (n > 0, f"statuses={opts} executed rows={n}")
    attempt("grants (awards): status filter", grants_status_filter)

    f = go("orgs")
    def orgs_controls():
        rows = f.locator(".scroll table tbody tr").first.inner_text()
        f.click("th[data-os='ontime']"); f.wait_for_timeout(200); r2 = f.locator(".scroll table tbody tr").first.inner_text()
        # one program filter drives the table and both grids
        heats = lambda: [f.locator(".heat").nth(k).locator("tbody tr").count() for k in (0, 1)]
        org_n = lambda: f.locator(".card:not(.heat) .scroll table tbody tr").count()
        all_t, all_h = org_n(), heats()
        f.click("button[data-op='EE']"); f.wait_for_timeout(250); ee_t, ee_h = org_n(), heats()
        grid_names = f.locator(".heat").nth(0).locator("td.org .mono").all_inner_texts()
        f.click("button[data-op='']"); f.wait_for_timeout(250)
        blockedpills = f.locator(".pill.none:has-text('✕')").count()
        ok = (rows != r2 and f.locator("button[data-hp]").count() == 0 and 0 < ee_t <= all_t
              and ee_h[0] == ee_h[1] and 0 < ee_h[0] <= all_h[0] and all(n.startswith("EE-") for n in grid_names))
        return (ok, f"table EE={ee_t}/{all_t} grids EE={ee_h} all={all_h} blocked-pills={blockedpills}")
    attempt("organizations: sort by on-time, one program filter for table + both grids, blocked pills", orgs_controls)
    attempt("organizations: insurance column has tiers", lambda: (f.locator("td .pill:has-text('expired')").count() + f.locator("td .pill:has-text('30d')").count() > 0, f"expired={f.locator('td .pill:has-text(\"expired\")').count()} 30d={f.locator('td .pill:has-text(\"30d\")').count()}"))

    f = go("workflow")
    def wf():
        h0 = f.inner_text("h3"); f.click("button[data-wf='qtr']"); f.wait_for_timeout(300); h1 = f.inner_text("h3")
        f.click("button[data-wf='grant']"); f.wait_for_timeout(300); h2 = f.inner_text("h3"); f.click("button[data-wf='invoice']"); f.wait_for_timeout(200)
        return (h0 != h1 != h2 and f.locator("svg path.lnk").count() > 3, f"{h0} / {h1} / {h2}")
    attempt("workflows: invoice/QTR/grant toggles redraw", wf)
    f = go("money")
    attempt("money flow: sankey drawn", lambda: (f.locator("svg path.lnk").count() > 20, f"bands={f.locator('svg path.lnk').count()}"))
    f = go("enforce")
    attempt("enforcement: tiles and agency table", lambda: (f.locator(".tile").count() == 6 and f.locator(".scroll tbody tr").count() > 5, f"tiles={f.locator('.tile').count()} agencies={f.locator('.scroll tbody tr').count()}"))

    # ── quality controls ──────────────────────────────────────────────────
    f = go("attention")
    def tabs():
        out = []
        for btn in f.locator("#cmptabs button").all():
            label = btn.inner_text(); btn.click(); f.wait_for_timeout(200)
            n = int(re.search(r"· (\d+)", label).group(1)); rows = f.locator("tbody tr").count()
            empty = f.locator("tbody tr td.muted").count()
            shown = 0 if empty else rows
            out.append(f"{label}={shown}")
            if shown != n: return (False, " ".join(out) + f" (expected {n})")
        f.click("#cmptabs button:first-child")
        return (True, " ".join(out))
    attempt("needs attention: each tab shows its count", tabs)
    f = go("ginv")
    def ginv():
        n = f.locator("#glist .it").count()
        f.fill("#gq", "Chittenden"); f.select_option("#gfy", "2026"); f.wait_for_timeout(300)
        f.locator("#glist .it").first.click(); f.wait_for_timeout(300)
        head = f.inner_text("#gdetail .card .mono")
        rows = f.locator("#gdetail tr.row").count()
        inv_detail = False
        if rows:
            f.locator("#gdetail tr.row").first.click(); f.wait_for_timeout(300); inv_detail = f.locator("#invdetail").count() == 1
        f.fill("#gq", "VDH"); f.select_option("#gfy", ""); f.wait_for_timeout(250); n2 = f.locator("#glist .it").count()
        f.fill("#gq", ""); f.select_option("#gfy", "2026"); f.wait_for_timeout(250); n3 = f.locator("#glist .it").count(); f.select_option("#gfy", "")
        return (n > 100 and head and rows > 5 and inv_detail and 0 < n2 < n and 0 < n3 < n, f"grants={n} picked={head} invoices={rows} detail={inv_detail} search VDH={n2} FY2026={n3}")
    attempt("grants & invoices: list, detail, invoice detail, search, FY filter", ginv)
    def ginv_nav():
        # Prev / Next buttons and arrow keys walk the filtered list in order
        f.select_option("#gpr", "EE"); f.wait_for_timeout(250)
        names = f.locator("#glist .it .t").all_inner_texts()
        f.locator("#glist .it").first.click(); f.wait_for_timeout(250)
        cur = lambda: f.inner_text("#gdetail .card .mono").strip()
        first, prev_dis = cur(), f.locator("button[data-gnav='-1']").is_disabled()
        f.click("button[data-gnav='1']"); f.wait_for_timeout(250); second = cur()
        f.locator("body").press("ArrowRight"); f.wait_for_timeout(250); third = cur()
        f.locator("body").press("ArrowLeft"); f.wait_for_timeout(250); back = cur()
        pos = f.inner_text(".gnav .muted")
        f.select_option("#gpr", ""); f.wait_for_timeout(200)
        want = [x.split()[0] for x in names[:3]]
        ok = prev_dis and [first, second, third] == want and back == second and pos.startswith("2 of ")
        return (ok, f"order={[first, second, third]} want={want} back={back} pos={pos!r}")
    attempt("grants & invoices: Prev/Next and arrow keys walk the list", ginv_nav)
    def ginv_blocked():
        # Milton FY2025 invoices were blocked by the GEARS error until 2026-12-09; with none blocked, amounts must show
        blocked = f.evaluate("missing.size")
        f.fill("#gq", "Milton"); f.select_option("#gfy", "2025"); f.wait_for_timeout(250)
        f.locator("#glist .it").first.click(); f.wait_for_timeout(300)
        na = f.locator("#gdetail .pill.bad:has-text('n/a')").count()
        f.locator("#gdetail tr.row").first.click(); f.wait_for_timeout(300)
        hist = f.locator("#invdetail .tl li").count()
        f.fill("#gq", ""); f.select_option("#gfy", ""); f.wait_for_timeout(200)
        return ((na > 0 if blocked else na == 0) and hist > 0, f"dataset blocked={blocked} n/a rows={na} history steps in detail={hist}")
    attempt("grants & invoices: blocked invoice (Milton) shows n/a amount but status history", ginv_blocked)
    def ginv_dre():
        f.fill("#gq", "DRE-2026"); f.wait_for_timeout(250)
        f.locator("#glist .it").first.click(); f.wait_for_timeout(300)
        head = f.inner_text("#gdetail .card .mono"); amounts = f.locator("#gdetail tr.row td:nth-child(4)").all_inner_texts()
        cat = f.locator("#gdetail h4:has-text('Budget by category')").count()
        f.fill("#gq", ""); f.wait_for_timeout(200)
        return (any(a.strip() not in ("—", "") for a in amounts) and cat == 1, f"{head} amounts={amounts[:6]} category-table={cat}")
    attempt("grants & invoices: DRE grant shows invoice amounts and category table", ginv_dre)
    f = go("holds")
    def holds_nav():
        f.click(".tile[data-go='grants']"); page.wait_for_timeout(400)
        t1, h1 = page.inner_text("#ttl"), page.evaluate("location.hash")
        f.click("a[data-go='coverage']") if f.locator("a[data-go='coverage']").count() else None
        page.wait_for_timeout(300); t2 = page.inner_text("#ttl")
        page.click(".it[data-s='holds']"); page.wait_for_timeout(300)
        return (t1 == "Grants & invoices" and h1 == "#ginv", f"tile→{t1} {h1}; link→{t2}")
    attempt("what GGM holds: in-view tiles move the shell (sidebar/title/hash)", holds_nav)
    # expected counts come from the dataset the page loaded, not a fixed snapshot
    exp = f.evaluate("[D.grants.length, D.invoices.length, D.qtrs.length, D.orgs.length].map(n => n.toLocaleString('en-US'))")
    attempt("what GGM holds: counts match the dataset", lambda: (all(s in f.inner_text("#main") for s in exp), f"expected {exp} · " + f.inner_text(".tiles")[:160].replace("\n", " · ")))
    f = go("coverage")
    attempt("data collected: coverage bars by organization", lambda: (f.locator(".cov .name").count() > 20, f.locator(".cov .name").count()))
    f = go("blocked")
    def blocked_controls():
        want = f.evaluate("BLK.filter(b => b.kind === 'invoice').length")
        if not want:   # GEARS cleared every blocked document (2026-12-09): the page must still render, empty
            text = f.inner_text("#main")
            return ("Blocked" in text and not bad_tokens(text), "dataset has no blocked invoices; page renders empty")
        n = f.locator("table:has(th:has-text('Your note')) tbody tr").count()
        f.select_option("#bforg", index=1); f.wait_for_timeout(250); n1 = f.locator("table:has(th:has-text('Your note')) tbody tr").count()
        f.click(".tile[data-bf='fr:money']"); f.wait_for_timeout(250); n2 = f.locator("table:has(th:has-text('Your note')) tbody tr").count()
        f.click(".tile[data-bf='fr:']"); f.wait_for_timeout(250)
        cb = f.locator("input[data-chk]").first; cb.check(); f.wait_for_timeout(150)
        saved = f.evaluate("Object.values(JSON.parse(localStorage.getItem('ggm_proto_blocked_notes')||'{}')).filter(x=>x.checked).length")
        cb.uncheck(); f.wait_for_timeout(150)
        with page.expect_download(timeout=10000) as dl:
            f.click("#bfexport")
        name = dl.value.suggested_filename
        return (n == want and 0 < n1 < n and 0 < n2 < n and saved >= 1 and name.endswith(".csv"), f"all={n} (dataset {want}) org-filter={n1} money={n2} saved={saved} csv={name}")
    attempt("blocked invoices: one row per blocked invoice, filters, sampling checkbox persists, CSV export", blocked_controls)

    # ── directory controls ────────────────────────────────────────────────
    f = go("directory")
    def dir_list():
        tot = lambda: int(re.search(r"of (\d+)", f.inner_text("#res-info")).group(1))
        n = tot(); rows = f.locator("#tbody tr").count(); stat = f.inner_text("#stat-grants")
        f.fill("#q", "Sheriff"); f.dispatch_event("#q", "input"); f.wait_for_timeout(300); n1 = tot()
        f.select_option("#f-type", "EE"); f.wait_for_timeout(300); n2 = tot()
        f.click("#btn-reset"); f.wait_for_timeout(300); n3 = tot()
        return (n > 50 and rows == 100 and 0 < n1 < n and n2 <= n1 and n3 == n, f"total={n} page-rows={rows} stat={stat} sheriff={n1} +EE={n2} reset={n3}")
    attempt("directory: list, search, type filter, reset", dir_list)
    def dir_legacy():
        before = f.inner_text("#res-info"); page.click("#legacy"); f.wait_for_timeout(400); after = f.inner_text("#res-info"); lab = page.inner_text("#legacy")
        page.click("#legacy"); f.wait_for_timeout(400); back = f.inner_text("#res-info")
        return (before != after and back == before and lab == "Legacy: OFF", f"{before!r} → {after!r} ({lab}) → {back!r}")
    attempt("directory: shell Legacy toggle changes the row count and label", dir_legacy)
    def dir_detail():
        f.locator("#tbody tr:first-child td:first-child").click(); f.wait_for_timeout(500)
        vis = f.is_visible("#view-detail"); g1 = f.inner_text("#bc-text")
        dt = f.inner_text("#view-detail").lower()
        secs = [s for s in ("Contacts", "Budget & Expenditure", "Quarterly Reports", "Invoice Activity") if s.lower() in dt]
        f.click("#nav-next"); f.wait_for_timeout(400); g2 = f.inner_text("#bc-text")
        f.click("#nav-prev"); f.wait_for_timeout(400); g3 = f.inner_text("#bc-text")
        return (vis and g1 != g2 and g3 == g1 and len(secs) == 4, f"{g1} → {g2} → {g3}; sections={secs}")
    attempt("directory: grant detail opens, Next/Prev navigate", dir_detail)
    def dir_apostrophe():
        f.evaluate("goList()"); f.fill("#q", "Sheriff's"); f.dispatch_event("#q", "input"); f.wait_for_timeout(300)
        f.locator("#tbody tr:first-child td:first-child").click(); f.wait_for_timeout(500)
        n_err = len(errors)
        f.click("#view-detail button:has-text('Organization View')"); f.wait_for_timeout(500)
        bc = f.inner_text("#bc-text")
        chips = f.locator("#view-detail button:has-text('FY20')"); nchips = chips.count()
        if nchips: chips.first.click(); f.wait_for_timeout(300)
        save = f.locator("#view-detail button:has-text('Save')").count()
        f.evaluate("goList()"); f.click("#btn-reset"); f.wait_for_timeout(200)
        return ("Grantee Intelligence" in bc and len(errors) == n_err and save >= 1, f"{bc!r} chips={nchips} save-buttons={save} new-errors={len(errors) - n_err}")
    attempt("directory: apostrophe org → Organization View, FY chip, Save button (no JS error)", dir_apostrophe)
    def dir_orglink():
        f.locator("#tbody tr").first.locator("a[data-org]").click(); f.wait_for_timeout(500)
        bc = f.inner_text("#bc-text"); rows = f.locator("#view-detail table tbody tr").count()
        f.evaluate("goList()")
        return ("Grantee Intelligence" in bc and rows > 0, f"{bc!r} grant rows={rows}")
    attempt("directory: organization link in the list opens the org view", dir_orglink)
    def dir_report():
        f.click("#btn-report"); f.wait_for_timeout(400); vis = f.is_visible("#rp")
        f.wait_for_function("!document.querySelector('#rp-go').disabled", timeout=5000)
        est = f.inner_text("#rp-est")
        with page.expect_download(timeout=90000) as dl:
            f.click("#rp-go")
        name = dl.value.suggested_filename; path = dl.value.path(); size = Path(path).stat().st_size if path else 0
        f.click("#btn-report")
        return (vis and name.endswith(".docx") and size > 5000, f"est={est!r} file={name} bytes={size}")
    attempt("directory: Word report panel + download", dir_report)
    def dir_pdf():
        f.locator("#tbody tr:first-child td:first-child").click(); f.wait_for_timeout(500)
        with page.expect_download(timeout=120000) as dl:
            f.click(".print-btn")
        name = dl.value.suggested_filename; path = dl.value.path(); size = Path(path).stat().st_size if path else 0
        f.evaluate("goList()")
        return (name.endswith(".pdf") and size > 20000, f"file={name} bytes={size} dialogs={dialogs}")
    attempt("directory: Export PDF downloads", dir_pdf)
    def dir_greyed():
        f.locator("#tbody tr:first-child td:first-child").click(); f.wait_for_timeout(400)
        t = f.inner_text("#view-detail .hero-links")
        hrefs = f.evaluate("[...document.querySelectorAll('#view-detail .hero-links a[href]')].map(a=>a.href)")
        f.evaluate("goList()")
        return (not any(unsafe_href(h) for h in hrefs), f"links={len(hrefs)} text={t[:80]!r}")
    attempt("directory: hero links contain no shared form URL", dir_greyed)
    def dir_dre_fr():
        f.fill("#q", "DRE-2026-Chittenden"); f.dispatch_event("#q", "input"); f.wait_for_timeout(300)
        f.locator("#tbody tr:first-child td:first-child").click(); f.wait_for_timeout(500)
        gn = f.inner_text("#bc-text"); toggles = f.locator("#view-detail .fr-toggle").count()
        if toggles: f.locator("#view-detail .fr-toggle").first.click(); f.wait_for_timeout(300)
        chips = f.locator("#view-detail .fr-drill .fr-chip-val").all_inner_texts()
        items = f.locator("#view-detail .fr-drill .fr-cat-table tbody tr").count()
        f.evaluate("goList()"); f.click("#btn-reset"); f.wait_for_timeout(200)
        return (toggles > 0 and any(c.strip() not in ("—", "") for c in chips) and items > 0, f"{gn} FR toggles={toggles} chips={chips} item rows={items}")
    attempt("directory: DRE invoice FR drilldown has amounts and line items", dir_dre_fr)
    def summary_attention_link():
        go("summary"); f2 = fr("overview")
        f2.click("a:has-text('Needs attention')"); page.wait_for_timeout(500)
        return (page.inner_text("#ttl") == "Needs attention" and page.evaluate("location.hash") == "#attention", f"title={page.inner_text('#ttl')} hash={page.evaluate('location.hash')}")
    attempt("summary: 'Needs attention' link moves the shell without a reload", summary_attention_link)

    # ── theme ─────────────────────────────────────────────────────────────
    def theme():
        page.click("#theme"); page.wait_for_timeout(400)
        shell = page.evaluate("document.documentElement.dataset.theme")
        frames = {f.url.split('/')[-1]: f.evaluate("document.documentElement.dataset.theme") for f in page.frames if 'views/' in f.url}
        stored = page.evaluate("localStorage.getItem('shso_theme')")
        go("summary"); page.screenshot(path=str(OUT / "summary-dark.png"))
        go("directory"); page.screenshot(path=str(OUT / "directory-dark.png"))
        go("orgs"); page.screenshot(path=str(OUT / "orgs-dark.png"))
        go("blocked"); page.screenshot(path=str(OUT / "blocked-dark.png"))
        bg = page.evaluate("getComputedStyle(document.body).backgroundColor")
        page.click("#theme"); page.wait_for_timeout(300)
        return (shell == "dark" and all(v == "dark" for v in frames.values()) and stored == "dark", f"shell={shell} frames={frames} stored={stored} bg={bg}")
    attempt("theme: dark applies to shell and every loaded view, persists", theme)

    # ── per-person settings (views/settings.js + views/settings.html) ────
    def settings_flow():
        notes = []
        f = go("settings"); f.wait_for_selector("#preview table", timeout=40000)
        ok = page.is_hidden("#custom"); notes.append(f"default-marker-hidden={ok}")
        f.fill("[id='signal.invWeight']", "45"); f.dispatch_event("[id='signal.invWeight']", "input")
        bad_sum = f.is_disabled("#save"); notes.append(f"invalid-sum-blocks-save={bad_sum}")
        f.fill("[id='signal.invWeight']", "40"); f.dispatch_event("[id='signal.invWeight']", "change")
        f.fill("[id='due.day']", "20"); f.dispatch_event("[id='due.day']", "input"); page.wait_for_timeout(1500)
        pv = f.inner_text("#preview"); moved = "due date(s) move" in pv; notes.append(f"preview-moves={moved}")
        f.click("#save"); page.wait_for_timeout(300)
        marker = page.is_visible("#custom") and "1" in page.inner_text("#custom"); notes.append(f"marker={page.inner_text('#custom')!r}")
        q = go("attention")
        dues = q.evaluate("D.invoices.map(i => i.due).filter(Boolean)")
        day20 = any(d.endswith("-20") for d in dues)
        notes.append(f"attention-uses-day20={day20}")
        d = go("directory"); dir_day = d.evaluate("S.due.day"); notes.append(f"directory-day={dir_day}")
        f = go("settings")
        with page.expect_download(timeout=10000) as dl: f.click("#export")
        path = dl.value.path(); exported = json.loads(open(path, encoding="utf-8").read())
        exp_ok = exported.get("settings", {}).get("due", {}).get("day") == 20; notes.append(f"export={exp_ok}")
        f.click("#resetAll"); f.click("#resetAll"); page.wait_for_timeout(300)
        reset_ok = page.is_hidden("#custom") and f.evaluate("GGM.settings.get().due.day") == 7; notes.append(f"reset={reset_ok}")
        f.set_input_files("#importFile", path); page.wait_for_timeout(500)
        imp_ok = f.evaluate("GGM.settings.get().due.day") == 20 and page.is_visible("#custom"); notes.append(f"import={imp_ok}")
        page.screenshot(path=str(OUT / "settings.png"))
        f.click("#resetAll"); f.click("#resetAll"); page.wait_for_timeout(300)
        clean = f.evaluate("localStorage.getItem(GGM.settings.KEY)") is None; notes.append(f"cleaned={clean}")
        return (all([ok, bad_sum, moved, marker, day20, dir_day == 20, exp_ok, reset_ok, imp_ok, clean]), " ".join(notes))
    attempt("settings: edit → preview → save → marker → views follow → export → reset → import", settings_flow)

    # ── per-grant timeliness, enforcement by grant, denied excluded, QTR5 ──
    def timeliness_by_grant():
        f = go("orgs")
        rows = f.locator(".heat tbody tr").count(); first = f.locator(".heat tbody tr td.org .mono").first.inner_text()
        tip = f.locator(".heat td.has-q").first.get_attribute("data-tip") or ""
        return (rows > 20 and re.match(r"^[A-Z]+-\d{4}-", first) is not None and "<br>" in tip, f"rows={rows} first={first!r} tip={tip[:80]!r}")
    attempt("organizations: invoice timeliness is one row per grant, ? cells explain why", timeliness_by_grant)

    def enforce_by_grant():
        f = go("enforce"); n_org = f.locator("tr.row[data-eo]").count()
        f.click("[data-eb='grant']"); page.wait_for_timeout(300); n_grant = f.locator("tr.row[data-eo]").count()
        f.locator("tr.row[data-eo]").first.click(); page.wait_for_timeout(300)
        det = f.locator("tr.enf-detail table.mini tbody tr").count(); hdr = f.locator("tr.enf-detail thead").inner_text()
        f.click("[data-ep='DRE']"); page.wait_for_timeout(300); n_dre = f.locator("tr.row[data-eo]").count()
        f.click("[data-ep='EE']"); page.wait_for_timeout(300); n_ee = f.locator("tr.row[data-eo]").count()
        f.click("[data-ep='']"); f.click("[data-eb='org']"); page.wait_for_timeout(300)
        return (n_org > 0 and n_grant >= n_org and det >= 9 and "YTD" in hdr and "Trend" in hdr and 0 < n_dre < n_grant and 0 < n_ee < n_grant and n_ee + n_dre >= n_grant,
                f"orgs={n_org} grants={n_grant} detail-rows={det} dre={n_dre} ee={n_ee}")
    attempt("enforcement: organization / grant switch, EE / DRE filter, monthly detail with YTD and trend", enforce_by_grant)
    def enforce_export():
        import csv as _csv, io
        f = go("enforce"); f.click("[data-ep='']"); f.click("[data-eb='grant']"); page.wait_for_timeout(300)
        with page.expect_download(timeout=10000) as dl:
            f.click("[data-ex='csv']")
        rows = list(_csv.reader(io.StringIO(open(dl.value.path(), encoding="utf-8-sig").read())))
        head, body = rows[0], rows[1:]
        progs = sorted({r[1] for r in body})
        # every non-ratio row: the months add up to YTD (within rounding)
        bad = [r[2] + "/" + r[4] for r in body if "/" not in r[4]
               and abs(sum(float(v) for v in r[5:-1] if v) - float(r[-1] or 0)) > 0.02]
        with page.expect_download(timeout=120000) as dl2:
            f.click("[data-ex='pdf']")
        pdf = dl2.value.suggested_filename; size = os.path.getsize(dl2.value.path())
        f.click("[data-eb='org']"); page.wait_for_timeout(300)
        ok = (head[:5] == ["Fiscal year", "Program", "Grant", "Organization", "Metric"] and len(head) == 19 and progs == ["DRE", "EE"]
              and not bad and pdf.endswith(".pdf") and size > 20000)
        return (ok, f"csv rows={len(body)} programs={progs} month-sum mismatches={bad[:3]} pdf={pdf} {size} bytes")
    attempt("enforcement: CSV + PDF export by grant, EE and DRE sections, months sum to YTD", enforce_export)
    def closeout_flow():
        import shutil, zipfile
        cdir = V4 / "data" / "closeout"
        keep = {p: p.read_bytes() for p in cdir.glob("FY2026*")} if cdir.is_dir() else {}
        try:
            for p in keep:   # start from an empty FY: amounts already saved here would change every count (restored below)
                p.unlink()
            f = go("money")
            box = f.locator("button[data-close]").count()
            f.click("button[data-close='2026']"); page.wait_for_timeout(800)
            for p in ("EE", "DRE"):
                f.click(f"[data-cprog='{p}']"); page.wait_for_timeout(200)
            progs = sorted({k.split("-")[0] for k in f.eval_on_selector_all("tr[data-ck]", "els => els.map(e => e.dataset.ck)")})
            multi = f.locator("tr.csub").first.get_attribute("data-cgt")
            single = f.evaluate("""() => { const n = {}; document.querySelectorAll('tr[data-ck]').forEach(r => n[r.dataset.cg] = (n[r.dataset.cg] || 0) + 1);
                return Object.keys(n).find(g => n[g] === 1); }""")
            gears = lambda r, col: r.locator(f"td:nth-child({col})").inner_text().replace(",", "")
            def fill(row, minus=0.0):
                row.locator("input[data-cf='fed']").fill(f"{float(gears(row, 5)) - minus:.2f}"); row.locator("input[data-cf='match']").fill(gears(row, 8))
            fill(f.locator(f"tr[data-cg='{single}']").first)
            mrows = f.locator(f"tr[data-cg='{multi}']")
            n_multi = mrows.count()
            for i in range(n_multi):
                fill(mrows.nth(i), 1.0 if i == 0 else 0.0)
            single_status = f.locator(f"tr[data-cg='{single}'] [data-cs]").inner_text()
            sub_status = f.locator(f"tr.csub[data-cgt='{multi}']").inner_text()
            counts = f.inner_text("#clcounts")
            f.fill("#clname", "Test Signer"); f.fill("#cltitle", "Test Title")
            f.click("[data-clsave]"); page.wait_for_timeout(800)
            saved = f.evaluate("fetch('../closeout/2026').then(r => r.json()).then(j => Object.keys(j.stars).length)")
            with page.expect_download(timeout=60000) as dl:
                f.click("[data-clletters]")
            z = zipfile.ZipFile(dl.value.path())
            docs = sorted(x for x in z.namelist() if x.endswith(".docx"))
            msg = f.inner_text("#clmsg")
            f.click("[data-close='']"); page.wait_for_timeout(300)
            back = f.locator("button[data-close]").count() == box
            ok = (box >= 1 and progs == ["EDUC", "TRCC"] and "matches" in single_status and "differs" in sub_status and "one letter" in sub_status
                  and "1 match" in counts and "1 differ" in counts and saved == 1 + n_multi and len(docs) == 2
                  and any(multi in d for d in docs) and "2 letters" in msg and back)
            return (ok, f"box={box} programs={progs} single={single} {single_status!r} multi={multi} ({n_multi} sources) total={sub_status[-12:]!r} "
                        f"counts={counts!r} saved={saved} letters={docs} msg={msg[:60]!r} back={back}")
        finally:
            for p in cdir.glob("FY2026*") if cdir.is_dir() else []:
                p.unlink()
            for p, data in keep.items():
                p.write_bytes(data)
            if cdir.is_dir() and not any(cdir.iterdir()):
                shutil.rmtree(cdir)
    attempt("money flow: close out FY2026 (EDUC + TRCC), one letter per grant, multi-source total flags a difference, save persists", closeout_flow)
    def closeout_upload():
        import csv as _csv, tempfile
        f = go("money"); f.click("button[data-close='2026']"); page.wait_for_timeout(800)
        rows = f.locator("tr[data-ck]")
        picked = [(rows.nth(i).get_attribute("data-ck"), rows.nth(i).locator("td:nth-child(5)").inner_text().replace(",", ""),
                   rows.nth(i).locator("td:nth-child(8)").inner_text().replace(",", "")) for i in range(2)]
        path = Path(tempfile.mkdtemp()) / "stars.csv"
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = _csv.writer(fh); w.writerow(["Document Name", "EA", "STARS Fed Total", "STARS Match"])
            for key, fed, match in picked:
                w.writerow(key.split("|") + [fed, match])
            w.writerow(["EDUC-2025-OLD-00001-GR0001", "NH25402-001", "1", "0"])     # another year: skipped
        f.set_input_files("#clfile", str(path)); page.wait_for_timeout(1500)
        msg = f.inner_text("#clfilemsg")
        statuses = [f.locator(f"tr[data-ck='{k}'] [data-cs]").inner_text() for k, _, _ in picked]
        unsaved = "Unsaved" in f.inner_text("#clmsg")
        f.click("[data-close='']"); page.wait_for_timeout(200); f.click("[data-close='']"); page.wait_for_timeout(300)   # discard
        ok = "2 funding lines filled" in msg and "1 rows skipped" in msg and all("matches" in x for x in statuses) and unsaved
        return (ok, f"msg={msg[:120]!r} statuses={statuses} unsaved={unsaved}")
    attempt("money flow: closeout STARS file upload fills the table as unsaved changes, skips other years", closeout_upload)
    def closeout_sort_filter_report():
        import zipfile
        f = go("money"); f.click("button[data-close='2026']"); page.wait_for_timeout(800)
        ids = f.eval_on_selector_all("tr[data-ck] td:first-child", "els => els.map(e => e.innerText.trim())")
        # each grant's first value of a column, in table order; ordered(sign) checks them sorted that way
        firsts = lambda col: f.evaluate(f"""() => {{ const seen = new Set(), out = [];
            document.querySelectorAll('tr[data-ck]').forEach(r => {{ if (seen.has(r.dataset.cg)) return; seen.add(r.dataset.cg);
                out.push(r.querySelector('td:nth-child({col})').innerText.trim()); }}); return out; }}""")
        ordered = lambda v, sign: f.evaluate("([v, s]) => v.every((x, i) => !i || s * v[i - 1].localeCompare(x) <= 0)", [v, sign])
        f.click("th[data-csort='org']"); page.wait_for_timeout(200); up = ordered(firsts(3), 1)
        f.click("th[data-csort='org']"); page.wait_for_timeout(200); down = ordered(firsts(3), -1)
        f.click("th[data-csort='fed']"); page.wait_for_timeout(200)
        totals = f.evaluate("""() => { const t = new Map(); document.querySelectorAll('tr[data-ck]').forEach(r => t.set(r.dataset.cg,
            (t.get(r.dataset.cg) || 0) + parseFloat(r.querySelector('td:nth-child(5)').innerText.replace(/,/g, '')))); return [...t.values()]; }""")
        money_desc = all(a >= b - 0.005 for a, b in zip(totals, totals[1:]))
        pick = next(i for i in ids if re.fullmatch(r"(GR|LU|MU)\d+", i))
        f.fill("#clq", pick); page.wait_for_timeout(200)
        found = f.eval_on_selector_all("tr[data-ck] td:first-child", "els => els.map(e => e.innerText.trim())")
        shown = f.inner_text("#clshown"); focus = f.evaluate("document.activeElement.id")
        with page.expect_download(timeout=30000) as dl:
            f.click("[data-clreport]")
        z = zipfile.ZipFile(dl.value.path()); xml = z.read("word/document.xml").decode("utf-8")
        name = dl.value.suggested_filename
        f.fill("#clq", ""); f.select_option("#clst", "missing"); page.wait_for_timeout(200)
        # the status filter picks whole grants: each grant shown has at least one funding line without STARS
        miss = f.evaluate("""() => { const g = {}; document.querySelectorAll('tr[data-ck]').forEach(r =>
            (g[r.dataset.cg] ||= []).push(r.querySelector('[data-cs]').innerText.trim()));
            return Object.values(g).map(s => s.includes('enter STARS') ? 'has missing' : 'none missing'); }""")
        miss = set(miss) if miss else {"has missing"}
        f.select_option("#clst", ""); page.wait_for_timeout(200)
        f.click("[data-close='']"); page.wait_for_timeout(300)
        ok = (re.fullmatch(r"(GR|LU|MU)\d+", ids[0] or "") is not None and up and down and money_desc and len(totals) > 3
              and found and set(found) == {pick} and "showing 1 of" in shown and focus == "clq"
              and name.startswith("FY2026 closeout inconsistencies") and name.endswith(".docx") and 'w:orient="landscape"' in xml
              and "1. GEARS and STARS differ" in xml and "2. Missing STARS amounts" in xml and f'find &quot;{pick}&quot;' in xml.replace('"', "&quot;")
              and miss == {"has missing"})
        return (ok, f"first id={ids[0]!r} org up={up} down={down} fed desc={money_desc} ({len(totals)} grants) find {pick}: rows={found} "
                    f"{shown!r} focus={focus} report={name} grants under the missing filter={sorted(miss)}")
    attempt("money flow: closeout table shows the short ID, sorts by column (grants kept whole), filters, inconsistencies report (.docx)", closeout_sort_filter_report)
    def closeout_sources():
        f = go("money"); f.click("button[data-close='2026']"); page.wait_for_timeout(800)
        labels = f.eval_on_selector_all("[data-csrc]:not([data-csrc='all'])", "els => els.map(e => e.innerText.trim())")
        plain = f.eval_on_selector_all("[data-csrc],[data-cprog]", "els => els.every(e => !/\\(\\d+\\)/.test(e.innerText))")   # no counters such as (34)
        eas = lambda: f.eval_on_selector_all("tr[data-ck] td:nth-child(4)", "els => els.map(e => e.innerText.trim())")
        n_all, sub_all = len(eas()), f.locator("tr.csub").count()
        f.click("[data-csrc='402']"); page.wait_for_timeout(300)
        no402 = eas(); sub_no402 = f.locator("tr.csub").count()
        # a grant total row shows only when every line of that grant is on screen
        partial_sub = f.evaluate("""() => [...document.querySelectorAll('tr.csub')].filter(s => document.querySelectorAll(`tr[data-cg="${s.dataset.cgt}"]`).length
            !== closeLines().filter(x => x.grant === s.dataset.cgt).length).length""")
        shown = f.inner_text("#clshown")
        f.click("[data-csrc='164']"); page.wait_for_timeout(200)
        f.click("[data-csrc='all']"); page.wait_for_timeout(300)   # All: every source back on in one click
        back = len(eas()); src_all_on = "on" in (f.get_attribute("[data-csrc='all']", "class") or "")
        unknown = f.locator("[data-csrc='?']").count()
        progs_before = f.eval_on_selector_all("[data-cprog].on:not([data-cprog='all'])", "els => els.length")
        f.click("[data-cprog='all']"); page.wait_for_timeout(300)
        progs_after = f.eval_on_selector_all("[data-cprog].on:not([data-cprog='all'])", "els => els.length")
        f.click("[data-close='']"); page.wait_for_timeout(300)
        ok = (labels[:9] == ["402", "164", "405(b)", "405(c)", "405(d)", "405(e)", "405(f)", "405(g)", "405(h)"] and plain
              and 0 < len(no402) < n_all and not any(re.match(r"^NH\d\d402-", e) for e in no402) and partial_sub == 0
              and sub_no402 <= sub_all and "funding lines" in shown and back == n_all and src_all_on and progs_after == 4)
        return (ok, f"buttons={labels} no counters={plain} lines all={n_all} without 402={len(no402)} totals {sub_all}->{sub_no402} "
                    f"partial totals={partial_sub} {shown!r} source All -> {back} lines (on={src_all_on}) programs All {progs_before}->{progs_after} "
                    f"ea-not-recognized button={unknown}")
    attempt("money flow: closeout funding-source buttons (402, 164, 405(b)-(h)) filter lines, All buttons, no counters; grant totals only when whole", closeout_sources)
    def gears_form_opener():
        # a fake GEARS on another origin: a landing page answers after 3.5 s (longer than the old fixed 3 s wait)
        # and selects the session's document; a form shows whichever document the session holds
        import http.server, threading
        class Fake(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                if self.path.startswith("/landing"):
                    time.sleep(3.5); doc = self.path.split("doc=")[1]
                    body, cookie = f"<p>landing {doc}</p>", f"gsess={doc}; Path=/"
                else:
                    cookie = None; body = "<p id=form>FORM " + (self.headers.get("Cookie") or "gsess=none").split("gsess=")[-1].split(";")[0] + "</p>"
                self.send_response(200); self.send_header("Content-Type", "text/html")
                if cookie: self.send_header("Set-Cookie", cookie)
                self.end_headers(); self.wfile.write(body.encode())
        fake = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake); fport = fake.server_address[1]
        threading.Thread(target=fake.serve_forever, daemon=True).start()
        try:
            f = go("directory")
            link = lambda doc: f.evaluate("""([port, doc]) => { const a = document.createElement('a'); a.href = '#';
                a.dataset.form = `http://127.0.0.1:${port}/form`; a.dataset.landing = `http://127.0.0.1:${port}/landing?doc=${doc}`;
                a.textContent = 'opener test ' + doc; document.body.appendChild(a); a.click(); a.remove(); }""", [fport, doc])
            with page.context.expect_page(timeout=10000) as popup:
                link("A")
            w = popup.value
            w.wait_for_selector("#form", timeout=20000); first = w.inner_text("#form")
            link("B")   # the session holds A; B's landing answers after 3.5 s
            page.wait_for_timeout(1000); w.wait_for_selector("#form", timeout=20000); second = w.inner_text("#form")
            w.close()
            return (first == "FORM A" and second == "FORM B", f"first={first!r} second={second!r}")
        finally:
            fake.shutdown(); fake.server_close()
    attempt("directory: GEARS form links open the form only after GEARS answers the grant's landing page (slow GEARS)", gears_form_opener)

    def denied_and_qtr5():
        f = go("grants"); hidden = f.evaluate("D.grants.filter(g => g.status === 'Application Denied').length")
        d = go("directory"); qreq = d.evaluate("QTR_REQ.length")
        s = go("settings"); s.check("[id='scope.includeDenied']"); s.dispatch_event("[id='scope.includeDenied']", "input"); s.click("#save"); page.wait_for_timeout(300)
        f = go("grants"); shown = f.evaluate("D.grants.filter(g => g.status === 'Application Denied').length")
        s = go("settings"); s.click("#resetAll"); s.click("#resetAll"); page.wait_for_timeout(300)
        return (hidden == 0 and shown > 0 and qreq == 5, f"denied hidden={hidden} with-setting={shown} required-QTRs={qreq}")
    attempt("denied applications hidden by default, Settings brings them back; QTR5 required", denied_and_qtr5)

    # ── acknowledge / disregard, completed FY, shortcuts, form links ──
    def attention_actions():
        f = go("attention"); f.click("[data-c='late']"); page.wait_for_timeout(200)
        n0 = f.evaluate("GGM.attention.active(D.compliance).late.length")
        f.locator("[data-ack][data-st='disregard']").first.click(); page.wait_for_timeout(200)
        f.click("[data-ack-save]"); page.wait_for_timeout(200)
        blocked = f.evaluate("GGM.attention.active(D.compliance).late.length") == n0      # no reason: refused
        f.fill("#ackReason", "prior year, already scored"); f.click("[data-ack-save]"); page.wait_for_timeout(300)
        n1 = f.evaluate("GGM.attention.active(D.compliance).late.length")
        f.click("[data-c='handled']"); page.wait_for_timeout(200)
        note = "prior year, already scored" in f.inner_text("#main")
        f.locator("[data-unmark]").first.click(); page.wait_for_timeout(200)
        n2 = f.evaluate("GGM.attention.active(D.compliance).late.length")
        fy = f.evaluate("[...new Set(D.compliance.late.map(x => x.fy).filter(Boolean))].sort()[0]")
        f.click(f"[data-fy='{fy}']"); page.wait_for_timeout(300)
        closed = f.evaluate(f"GGM.attention.active(D.compliance).late.filter(x => x.fy === '{fy}').length")
        f.click(f"[data-fy='{fy}']"); page.wait_for_timeout(200)
        return (blocked and n1 == n0 - 1 and note and n2 == n0 and closed == 0,
                f"open={n0} reason-required={blocked} after-disregard={n1} note-shown={note} after-undo={n2} FY{fy}-closed-open={closed}")
    attempt("needs attention: disregard needs a reason, undo restores, a completed FY sets its items aside", attention_actions)

    def dir_keys():
        d = go("directory"); d.click("#res-info"); page.keyboard.press("Escape")
        page.keyboard.press("ArrowDown"); page.keyboard.press("ArrowDown"); sel = d.locator("#tbody tr.kb-sel").count()
        gn = d.evaluate("document.querySelector('#tbody tr.kb-sel').dataset.gn")
        page.keyboard.press("Enter"); page.wait_for_timeout(400)
        opened = d.evaluate("navList[navIdx]") == gn
        page.keyboard.press("ArrowRight"); page.wait_for_timeout(300); moved = d.evaluate("navList[navIdx]") != gn
        page.keyboard.press("Escape"); page.wait_for_timeout(300); back = d.evaluate("document.getElementById('view-list').style.display") != "none"
        return (sel == 1 and opened and moved and back, f"selected={sel} opened={opened} next={moved} back={back}")
    attempt("directory: keyboard ↓ selects, Enter opens, → next grant, Esc back", dir_keys)

    def q_marker():
        f = go("orgs"); box = f.evaluate("""(() => { const q = document.querySelector('.heat td.has-q sup.q'); if (!q) return null;
            const c = q.parentElement.getBoundingClientRect(), r = q.getBoundingClientRect();
            return {cellW: c.width, cellH: c.height, dx: c.right - r.right, dy: r.top - c.top}; })()""")
        return (box and box["cellW"] <= 42 and box["cellH"] <= 22 and box["dx"] <= 4 and box["dy"] <= 4, f"{box}")
    attempt("organizations: ? dot sits in the cell's top-right, cells ~40% smaller", q_marker)

    def form_links():
        d = go("directory"); d.evaluate("showDetail(grants.find(g => !g.legacy && g['Project Details URL'])?.['Grant Number'] || grants[0]['Grant Number'])")
        page.wait_for_timeout(400)
        # a form link is either the grant's own address (opgGUID, D-38: opens that grant from any session) or the
        # landing-page-first opener (data-form); never the shared sidebar URL as a plain link
        bad = d.evaluate("[...document.querySelectorAll('.hero-links a')].filter(a => /DocumentForm/.test(a.getAttribute('href')) && !/opgGUID=/i.test(a.getAttribute('href'))).length")
        own = d.evaluate("[...document.querySelectorAll('.hero-links a')].filter(a => /opgGUID=/i.test(a.getAttribute('href'))).length")
        via = d.evaluate("[...document.querySelectorAll('.hero-links a[data-form]')].length")
        return (bad == 0 and own + via >= 1, f"shared-form-URL-in-href={bad} own-address={own} via-landing={via}")
    attempt("directory: form links use the grant's own address or open the landing page first, never the shared form URL", form_links)

    # ── funding map, QTR timeliness, project titles ──
    FILE["map"] = "overview"
    def funding_map():
        f = go("map"); counties = f.locator("svg.vtmap path").count(); pins = f.locator("svg.vtmap circle.pin").count()
        tip = f.locator("svg.vtmap circle.pin").first.get_attribute("data-tip") or ""
        f.locator("svg.vtmap circle.pin").first.click(); page.wait_for_timeout(300)
        rows = f.locator(".mapgrid .card").first.locator("xpath=..").locator("table").count()
        f.click("[data-mp='EE']"); page.wait_for_timeout(300); ee = f.locator("svg.vtmap circle.pin").count()
        f.click("[data-mp='']"); page.wait_for_timeout(200)
        return (counties == 14 and pins > 10 and "Awarded" in tip and 0 < ee <= pins, f"counties={counties} pins={pins} ee-pins={ee} tip={tip[:60]!r}")
    attempt("funding map: 14 counties, organizations placed, tooltips, program filter", funding_map)

    def qtr_grid():
        f = go("orgs"); n = f.locator(".card.heat").count()
        hdr = f.locator(".card.heat").nth(1).locator("thead").inner_text()
        rows = f.locator(".card.heat").nth(1).locator("tbody tr").count()
        return (n == 2 and "Q1" in hdr and "Final" in hdr and rows > 20, f"grids={n} header={hdr.split()} rows={rows}")
    attempt("organizations: QTR timeliness by quarter under the invoice grid (Q1–Q4 + Final)", qtr_grid)

    def titles():
        d = go("directory"); empty = d.evaluate("grants.filter(g => !g.legacy && !String(g['Project Title'] || '').trim()).length")
        t = d.evaluate("(grants.find(g => g['Grant Number'] === 'DRE-2026-VTDLC-00005-MU0453') || {})['Project Title'] || ''")
        return (empty == 0 and t != "", f"current grants without a project title={empty} VTDLC={t!r}")
    attempt("directory: every current grant shows a project title (agreement title fallback)", titles)

    # ── deep link + hash follow ───────────────────────────────────────────
    def deeplink():
        page.goto(BASE + "#orgs", wait_until="domcontentloaded"); wait_view("overview"); t1 = page.inner_text("#ttl")
        page.evaluate("location.hash='#blocked'"); page.wait_for_timeout(600); wait_view("quality"); t2 = page.inner_text("#ttl")
        page.evaluate("location.hash='#nonsense'"); page.wait_for_timeout(600); t3 = page.inner_text("#ttl")
        return (t1 == "Organizations" and t2 == "Blocked invoices" and t3 == "Summary", f"{t1} / {t2} / unknown→{t3}")
    attempt("shell: deep links and hash changes select the section", deeplink)

    # ── burger / mini / mobile ────────────────────────────────────────────
    def burger():
        page.click("#burger"); page.wait_for_timeout(200); mini = page.evaluate("document.body.classList.contains('mini')")
        w = page.evaluate("getComputedStyle(document.querySelector('.sb')).width")
        page.click("#burger"); page.wait_for_timeout(200)
        return (mini and w == "72px", f"mini={mini} width={w}")
    attempt("shell: burger collapses the sidebar to icons", burger)
    def mobile():
        page.set_viewport_size({"width": 400, "height": 800}); page.wait_for_timeout(300)
        w0 = page.evaluate("getComputedStyle(document.querySelector('.sb')).width")
        page.click("#burger"); page.wait_for_timeout(300); opened = page.evaluate("document.body.classList.contains('open')")
        page.screenshot(path=str(OUT / "mobile-menu.png"))
        page.click(".it[data-s='attention']"); page.wait_for_timeout(500); closed = not page.evaluate("document.body.classList.contains('open')")
        sx = page.evaluate("document.documentElement.scrollWidth"); page.screenshot(path=str(OUT / "mobile-attention.png"))
        page.set_viewport_size({"width": 1440, "height": 900})
        return (w0 == "0px" and opened and closed and sx <= 400, f"hidden={w0} opened={opened} closed-after-pick={closed} scrollWidth={sx}")
    attempt("shell: 400px mobile — sidebar hidden, burger opens, picking closes, no horizontal scroll", mobile)

    # ── cycle status chip ─────────────────────────────────────────────────
    attempt("shell: stamp tooltip carries last update run", lambda: (("Last update run" in (page.get_attribute("#stamp", "title") or "")), page.get_attribute("#stamp", "title")))

    # ── Settings: Data updates card (GGM server /run/*) ───────────────────
    def updates_card():
        f = go("settings"); f.evaluate("loadRuns()")
        f.wait_for_selector("#upRuns tbody tr", timeout=10000)
        rows = f.locator("#upRuns tbody tr").count()
        body = f.inner_text("#upBody")
        login = "GEARS sign-in needed: the service account could not sign in" in body and "sign-in page shown twice" in body
        btns = f.locator("button[data-up='update']").count() == 1 and f.locator("button[data-up='deep']").count() == 1
        first = f.locator("#upRuns tbody tr").first.inner_text()
        page.screenshot(path=str(OUT / "settings-updates.png"))
        return (rows == 2 and login and btns and "login_needed" in first, f"rows={rows} login-notice={login} buttons={btns} newest={first[:60]!r}")
    attempt("settings: Data updates card shows the last run, the D-36 sign-in notice and the run history", updates_card)
    def updates_confirm():
        f = fr("settings")
        hidden0 = f.locator("#upAsk").count() == 0
        f.click("button[data-up='deep']"); f.wait_for_timeout(150)
        shown = f.locator("#upAsk").is_visible() and "hours" in f.inner_text("#upAsk") and f.locator("#upAsk button:has-text('Yes, start')").count() == 1
        f.click("#upAsk button:has-text('Cancel')"); f.wait_for_timeout(150)
        gone = f.locator("#upAsk").count() == 0
        f.click("button[data-up='update']"); f.wait_for_timeout(150)
        upd = "minutes" in f.inner_text("#upAsk"); f.click("#upAsk button:has-text('Cancel')")
        return (hidden0 and shown and gone and upd and not dialogs, f"before={hidden0} asked={shown} cancelled={gone} update-text={upd} dialogs={dialogs}")
    attempt("settings: a run asks for confirmation inline, Cancel hides it (no dialogs)", updates_confirm)
    def updates_static():
        f = fr("settings"); n_err = len(errors)
        page.route("**/run/status", lambda r: r.fulfill(status=404, body="not found"))
        f.evaluate("loadRuns()"); f.wait_for_timeout(500)
        msg = "Updates are not available here: this page is served without the GGM server." in f.inner_text("#upBody")
        nobtn = f.locator("button[data-up]").count() == 0
        page.unroute("**/run/status"); f.evaluate("loadRuns()"); f.wait_for_selector("button[data-up='update']", timeout=10000)
        # the deliberate 404 above is expected, not a page error
        errors[n_err:] = [e for e in errors[n_err:] if "/run/status" not in e[3]]
        failed[:] = [x for x in failed if not str(x[1]).endswith("/run/status")]
        return (msg and nobtn, f"message={msg} buttons-hidden={nobtn}")
    attempt("settings: without the GGM server the card says updates are not available and hides the buttons", updates_static)

    b.close()

# ── server guards (no run is ever started: GEARS is never contacted) ──────────
def status_shape():
    code, body = http("GET", "/run/status"); s = json.loads(body)
    return (code == 200 and s["running"] is None and len(s["runs"]) == 2 and s["runs"][0]["id"] == "test-2" and s["staged"] is None, f"{code} runs={[r['id'] for r in s['runs']]}")
attempt("server: GET /run/status returns running, newest-first runs and staged", status_shape)
def private_paths():
    paths = ["/data/", "/data/runs/runs.jsonl", "/ggm/", "/ggm/server.py", "/tests/dashboard_check.py", "/api/", "/views/",
             "/%2e%2e/ggm/server.py", "/api/%2e%2e/ggm/server.py", "/..%5cggm%5cserver.py", "/serve.bat"]
    got = {p: http("GET", p)[0] for p in paths}
    return (all(c == 404 for c in got.values()), got)
attempt("server: data/, ggm/, tests/, traversal and directory listings are 404", private_paths)
def public_paths():
    got = {p: http("GET", p)[0] for p in ["/", "/views/settings.html", "/api/manifest.json"]}
    with urllib.request.urlopen(BASE + "api/manifest.json", timeout=10) as r: cc = r.headers.get("Cache-Control")
    return (all(c == 200 for c in got.values()) and cc == "no-cache", f"{got} cache-control={cc}")
attempt("server: dashboard and api served with Cache-Control: no-cache", public_paths)
def csrf():
    no_hdr = http("POST", "/run/start", {"mode": "update"}, {"Content-Type": "application/json"})[0]
    form = http("POST", "/run/start", {"mode": "update"}, {"Content-Type": "text/plain", "X-GGM-Request": "1"})[0]
    origin = http("POST", "/run/start", {"mode": "update"}, {**JSON_H, "Origin": "http://evil.example"})[0]
    get = http("GET", "/run/start")[0]
    return (no_hdr == 403 and form == 415 and origin == 403 and get == 405, f"no-header={no_hdr} text/plain={form} foreign-origin={origin} GET={get}")
attempt("server: state changes need POST, JSON, X-GGM-Request and a same-host Origin", csrf)
def bogus():
    a = http("POST", "/run/start", {"mode": "nuke"}, JSON_H)[0]
    b2 = http("POST", "/run/start", {"mode": "apply"}, JSON_H)[0]
    c = http("POST", "/run/other", {}, JSON_H)[0]
    return (a == 400 and b2 == 400 and c == 404, f"bogus={a} apply-via-start={b2} unknown-endpoint={c}")
attempt("server: unknown mode is 400, unknown endpoint 404", bogus)
def busy():
    LOCK.write_text(json.dumps({"pid": os.getpid(), "mode": "update", "run_id": "test-lock", "started": "2026-12-06T09:00:00"}), encoding="utf-8")
    try:
        start = http("POST", "/run/start", {"mode": "update"}, JSON_H)[0]
        apply = http("POST", "/run/apply", {}, JSON_H)[0]
        running = json.loads(http("GET", "/run/status")[1])["running"]
    finally:
        LOCK.unlink()
    return (start == 409 and apply == 409 and running and running["run_id"] == "test-lock", f"start={start} apply={apply} running={running}")
attempt("server: a live data/run.lock makes start and apply 409", busy)

httpd.shutdown()
RUNS_LOG.unlink()
for p, bak in set_aside.items(): bak.replace(p)
for d in (srv.RUNS, srv.DATA):
    try: d.rmdir()   # only when this check created it and left it empty
    except OSError: pass

# ── report ───────────────────────────────────────────────────────────────
uniq_err = []
for e in errors:
    if e not in uniq_err: uniq_err.append(e)
uniq_fail = []
for x in failed:
    if x not in uniq_fail: uniq_fail.append(x)
summary = {"base": BASE, "pass": sum(r["ok"] for r in results), "fail": sum(not r["ok"] for r in results),
           "results": results, "js_errors": uniq_err, "failed_requests": uniq_fail, "dialogs": dialogs}
(OUT / "results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
print(f"\n== {summary['pass']} pass, {summary['fail']} fail, {len(uniq_err)} JS errors, {len(uniq_fail)} failed requests, {len(dialogs)} dialogs")
for e in uniq_err: print("JS:", e)
for x in uniq_fail: print("REQ:", x)
sys.exit(1 if summary["fail"] or uniq_err or dialogs else 0)
