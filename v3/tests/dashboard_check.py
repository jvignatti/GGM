"""Headless functional check of the GGM v3 dashboard (shell + 3 views).
Usage: py dash_check.py http://127.0.0.1:8766/ <out_dir>
Writes <out_dir>/results.json, screenshots, and prints PASS/FAIL lines."""
import json, sys, time, re, traceback
from pathlib import Path
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8766/"
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("dash_out")
OUT.mkdir(parents=True, exist_ok=True)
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

    # ── GEARS link safety: no DocumentForm / OrganizationDetails anywhere ─
    def link_audit():
        bad, total = [], 0
        for f in page.frames:
            for href in f.evaluate("[...document.querySelectorAll('a[href]')].map(a=>a.href)"):
                total += 1
                if re.search(r"DocumentForm|OrganizationDetails", href): bad.append(href)
        return (not bad, f"{total} links scanned, {len(bad)} unsafe {bad[:3]}")
    attempt("links: no DocumentForm/OrganizationDetails links in any view", link_audit)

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
        # one program filter drives the table and both grids (operator 2026-12-04)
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
        # Prev / Next buttons and arrow keys walk the filtered list in order (operator 2026-12-04)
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
        # Milton FY2025: its FY2026 invoices became readable on 2026-12-04; FY2025 ones are still blocked
        f.fill("#gq", "Milton"); f.select_option("#gfy", "2025"); f.wait_for_timeout(250)
        f.locator("#glist .it").first.click(); f.wait_for_timeout(300)
        na = f.locator("#gdetail .pill.bad:has-text('n/a')").count()
        f.locator("#gdetail tr.row").first.click(); f.wait_for_timeout(300)
        hist = f.locator("#invdetail .tl li").count()
        f.fill("#gq", ""); f.select_option("#gfy", ""); f.wait_for_timeout(200)
        return (na > 0 and hist > 0, f"blocked rows={na} history steps in detail={hist}")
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
        want = f.evaluate("BLK.filter(b => b.kind === 'invoice').length")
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
        return (all("DocumentForm" not in h for h in hrefs), f"links={len(hrefs)} text={t[:80]!r}")
    attempt("directory: hero links contain no DocumentForm pages", dir_greyed)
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

    # ── 2026-11-30 additions: per-grant timeliness, enforcement by grant, denied excluded, QTR5 ──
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
        f.click("[data-ep='']"); f.click("[data-eb='org']"); page.wait_for_timeout(300)
        return (n_org > 0 and n_grant >= n_org and det >= 9 and "YTD" in hdr and "Trend" in hdr and 0 < n_dre < n_grant,
                f"orgs={n_org} grants={n_grant} detail-rows={det} dre={n_dre}")
    attempt("enforcement: organization / grant switch, EE / DRE filter, monthly detail with YTD and trend", enforce_by_grant)

    def denied_and_qtr5():
        f = go("grants"); hidden = f.evaluate("D.grants.filter(g => g.status === 'Application Denied').length")
        d = go("directory"); qreq = d.evaluate("QTR_REQ.length")
        s = go("settings"); s.check("[id='scope.includeDenied']"); s.dispatch_event("[id='scope.includeDenied']", "input"); s.click("#save"); page.wait_for_timeout(300)
        f = go("grants"); shown = f.evaluate("D.grants.filter(g => g.status === 'Application Denied').length")
        s = go("settings"); s.click("#resetAll"); s.click("#resetAll"); page.wait_for_timeout(300)
        return (hidden == 0 and shown > 0 and qreq == 5, f"denied hidden={hidden} with-setting={shown} required-QTRs={qreq}")
    attempt("denied applications hidden by default, Settings brings them back; QTR5 required", denied_and_qtr5)

    # ── round 4: acknowledge / disregard, completed FY, shortcuts, form links ──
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
        bad = d.evaluate("[...document.querySelectorAll('.hero-links a')].filter(a => /DocumentForm/.test(a.getAttribute('href'))).length")
        via = d.evaluate("[...document.querySelectorAll('.hero-links a[data-form]')].length")
        return (bad == 0 and via >= 1, f"DocumentForm-in-href={bad} via-landing={via}")
    attempt("directory: form links open the grant's landing page first (data-form), never a bare form URL", form_links)

    # ── round 5: funding map, QTR timeliness, project titles ──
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

    b.close()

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
