"""
v3/scripts/session_launch.py - browser launcher, MANUAL LOGIN ONLY.
(Moved from SHSO/scripts/_probe/session_manual.py, 2026-10-31; profile now beside this file.)

The user logs in themselves with their own account, which has an extra
verification step the service account does not have. That step must never be
scripted or recorded: this file pre-fills the username and password from keyring
as a convenience, but it NEVER clicks the login button and NEVER handles the extra
verification step. The human does both.

It opens a headed Chromium with CDP exposed and idles. Everything else attaches
over CDP at http://localhost:9222 and reads only.

Profile dir is separate from the service-account profile so the two sessions
never mix.
"""
import sys, time, keyring
from pathlib import Path
from playwright.sync_api import sync_playwright

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE     = "https://grants.vermont.gov"
SERVICE  = "grants.vermont.gov"
PROFILE  = Path(__file__).parent / "_profile_user"
CDP_PORT = 9222

PROFILE.mkdir(exist_ok=True)

with sync_playwright() as pw:
    ctx = pw.chromium.launch_persistent_context(
        user_data_dir=str(PROFILE),
        headless=False,
        args=[f"--remote-debugging-port={CDP_PORT}"],
        viewport={"width": 1600, "height": 950},
        accept_downloads=False,
    )
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto(BASE)

    # Pre-fill from keyring so the operator does not retype credentials, then STOP.
    # This script never clicks the login button and never handles the extra
    # verification step -- the human does both. Filling is a convenience only.
    try:
        u = keyring.get_password(SERVICE, "username")
        pw_ = keyring.get_password(SERVICE, "password")
        page.wait_for_selector("#UserName", timeout=15000)
        if u:
            page.fill("#UserName", u)
        if pw_:
            page.fill("#Password", pw_)
        print("[fill ] credentials pre-filled from keyring - click login yourself")
    except Exception as exc:
        print(f"[fill ] could not pre-fill ({str(exc)[:70]}) - type them by hand")

    print(f"[cdp ] http://localhost:{CDP_PORT}")
    print("[----] MANUAL LOGIN. No credential is read or typed by this script.")
    print("[----] Log in at your own pace, including the extra step.")
    sys.stdout.flush()

    # Passive URL watch only - no page content is read or written to disk here,
    # so nothing from the login screens can be captured.
    last, logged_in = None, False
    deadline = time.time() + 12 * 60 * 60
    while time.time() < deadline:
        try:
            if not ctx.pages:
                print("[----] all pages closed - exiting"); break
            u = ctx.pages[-1].url
            if u != last:
                last = u
                print(f"[url ] {u.split('?')[0]}")
                sys.stdout.flush()
            if not logged_in and "/Dashboard" in u:
                logged_in = True
                print("[----] Dashboard reached - session is ready when you say so.")
                sys.stdout.flush()
            time.sleep(2)
        except Exception:
            time.sleep(2)
    try:
        ctx.close()          # already gone if the user closed the window
    except Exception:
        pass
