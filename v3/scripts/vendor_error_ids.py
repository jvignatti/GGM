"""Collect a fresh GEARS Error ID for every document in the vendor CSV.
Read-only: per document it opens ONLY the landing page and the Modification
Summary (never a DocumentForm page - those record a save). Waits for a manual
login first; never touches the login form.

Use it to re-check whether the vendor fixed the error, or to get fresh IDs:
  py session_launch.py            (log in by hand)
  py vendor_error_ids.py ../docs/GEARS-MODSUM-ERROR-REQUESTS.csv out.csv
A row whose Result is "Modification Summary loaded (no error)" is fixed."""
import asyncio, csv, re, sys, time
from datetime import datetime
from zoneinfo import ZoneInfo
from playwright.async_api import async_playwright

CSV_IN = sys.argv[1]
OUT = sys.argv[2]
BASE = "https://grants.vermont.gov"
MODSUM = BASE + "/DocumentFramework/DocumentModificationSummary"
ET = ZoneInfo("America/New_York")
ID_RE = re.compile(r"Error ID:\s*([0-9a-fA-F-]{36})")
norm = lambda s: re.sub(r"\s+", " ", s or "").strip().lower()


async def main():
    rows = list(csv.DictReader(open(CSV_IN, encoding="utf-8-sig")))
    async with async_playwright() as p:
        br = await p.chromium.connect_over_cdp("http://127.0.0.1:9222")
        ctx = br.contexts[0]
        page = ctx.pages[0]
        # wait (passively) for the human to finish logging in
        t0 = time.time()
        while True:
            u = page.url
            if "grants.vermont.gov" in u and "IGXLogin" not in u and "Login" not in u and time.time() - t0 > 3:
                try:
                    if await page.locator("text=Log Out, text=Logout, a[href*='Logout']").count():
                        break
                except Exception:
                    pass
                if "/Dashboard" in u or "/Home" in u or "DocumentFramework" in u:
                    break
            if time.time() - t0 > 1800:
                print("gave up waiting for login"); return
            await asyncio.sleep(5)
        print("logged in, starting", len(rows), "documents", flush=True)
        out = []
        for i, r in enumerate(rows, 1):
            num, url = r["Document Number"], r["Landing Page URL"]
            res = {"Document Number": num, "Document GUID": r["Document Identifier (Document GUID)"],
                   "Context OK": "", "Result": "", "Error ID": "", "Time ET": "", "Final URL": ""}
            try:
                await page.goto(url, timeout=30000); await asyncio.sleep(1.5)
                if "Login" in page.url:
                    print("SESSION LOST at", num); break
                top = ""
                if await page.locator("#docAuxNavTopperLink").count():
                    top = await page.locator("#docAuxNavTopperLink").first.inner_text()
                res["Context OK"] = "yes" if norm(num) in norm(top) else f"no ({top.strip()[:60]})"
                await page.goto(MODSUM, timeout=30000); await asyncio.sleep(1.5)
                res["Time ET"] = datetime.now(ET).strftime("%Y-%m-%d %H:%M:%S")
                res["Final URL"] = page.url
                body = await page.inner_text("body")
                m = ID_RE.search(body)
                if m:
                    res["Result"], res["Error ID"] = "Error Processing Request", m.group(1).lower()
                elif "ErrorHandler" in page.url:
                    res["Result"] = "Error page, no ID shown"
                else:
                    res["Result"] = "Modification Summary loaded (no error)"
            except Exception as e:
                res["Result"] = f"script error: {type(e).__name__}"
            out.append(res)
            print(f"{i:3}/{len(rows)} {num:45} {res['Context OK'][:4]:4} {res['Error ID'] or res['Result']}", flush=True)
        with open(OUT, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
        print("saved", len(out), "->", OUT)

asyncio.run(main())
