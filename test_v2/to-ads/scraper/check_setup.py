r"""
check_setup.py — verify this folder can actually run, before anyone tries.

Every check answers one question: "would the scrape or the dashboard fail here?"
It reads nothing from the network and changes nothing. Run it any time:

    py scraper\check_setup.py

Exit code 0 = ready. 1 = something listed as FAIL must be fixed first.
"""

import json
import shutil
import sys
from pathlib import Path

SCRAPER_DIR = Path(__file__).resolve().parent
DEPLOY_DIR = SCRAPER_DIR.parent

# Windows defaults stdout to cp1252, which turns the em-dashes below into "?" and
# can crash the run outright when output is redirected to a log. Same guard as
# master_scrape_v2.main().
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

# Static inputs the scraper cannot regenerate. "Grant Summary" and "Indirect Cost"
# are exported from the portal by hand once or twice a year; the two Grants_*.csv
# files hold the FY25 rows that a LIST-mode run carries forward instead of
# re-scraping. Losing any of them silently shrinks the dataset — INV/merge rules.
REQUIRED_INPUTS = [
    "list_to_work.xlsx",
    "list_to_work_allhistoric.xlsx",
    "Grant Summary.csv",
    "Indirect Cost.csv",
    "Grants_Invoices.csv",
    "Grants_QTR.csv",
    "old_gears_data.json",
]

REQUIRED_PACKAGES = [
    ("playwright", "playwright"),
    ("pandas", "pandas"),
    ("openpyxl", "openpyxl"),
    ("bs4", "beautifulsoup4"),
    ("keyring", "keyring"),
]

failures = []


def report(ok, label, detail=""):
    print(f"  {'OK  ' if ok else 'FAIL'}  {label}{'  — ' + detail if detail else ''}")
    if not ok:
        failures.append(label)


print("\n" + "=" * 62)
print("  GGM deployment check")
print(f"  folder: {DEPLOY_DIR}")
print("=" * 62)

print("\nPython")
report(sys.version_info >= (3, 9), f"Python {sys.version.split()[0]}",
       "" if sys.version_info >= (3, 9) else "3.9 or newer required")

print("\nPackages  (1-SETUP.bat installs these)")
for module, package in REQUIRED_PACKAGES:
    try:
        __import__(module)
        report(True, package)
    except ImportError:
        report(False, package, f"run 1-SETUP.bat, or: py -m pip install {package}")

print("\nBrowser")
try:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        exe = Path(p.chromium.executable_path)
    report(exe.exists(), "Chromium",
           "" if exe.exists() else "run: py -m playwright install chromium")
except Exception as e:
    report(False, "Chromium", f"{e.__class__.__name__}: run: py -m playwright install chromium")

print("\nCredentials  (Windows Credential Manager, not this folder)")
try:
    import keyring
    user = keyring.get_password("grants.vermont.gov", "username")
    pwd = keyring.get_password("grants.vermont.gov", "password")
    report(bool(user and pwd), "grants.vermont.gov login",
           f"stored for '{user}'" if user and pwd else "run set-password.bat")
except Exception as e:
    report(False, "grants.vermont.gov login", str(e))

print("\nScraper inputs")
for name in REQUIRED_INPUTS:
    p = SCRAPER_DIR / name
    report(p.exists(), name, "" if p.exists() else "missing — copy it back from the source folder")

print("\nDashboard files")
for name in ("index.html", "data-manifest.json"):
    report((DEPLOY_DIR / name).exists(), name)
report((DEPLOY_DIR / "vendor" / "fonts.css").exists(), "vendor/  (fonts + export libraries)")

manifest_path = DEPLOY_DIR / "data-manifest.json"
if manifest_path.exists():
    try:
        m = json.loads(manifest_path.read_text(encoding="utf-8"))
        current = m.get("current", "")
        data_file = DEPLOY_DIR / current
        report(data_file.exists(), f"dataset {current}",
               f"{m.get('records', '?')} records, generated {m.get('generated', '?')[:10]}"
               if data_file.exists() else "named by the manifest but not present")
    except Exception as e:
        report(False, "data-manifest.json is readable", str(e))

print("\nDeploy target  (where the scraper publishes)")
# The scraper resolves this from its own file location, so it is correct no matter
# where the folder was copied or what the machine is called. If this line ever
# shows a path outside the folder, DEPLOY_DIR in master_scrape_v2.py was edited.
report(DEPLOY_DIR.is_dir() and (DEPLOY_DIR / "index.html").exists(),
       f"publishes beside index.html  ->  {DEPLOY_DIR}")

print("\n" + "=" * 62)
if failures:
    print(f"  NOT READY — {len(failures)} problem(s): {', '.join(failures)}")
else:
    print("  READY — 2-OPEN-DASHBOARD.bat and 3-UPDATE-DATA.bat will both work.")
print("=" * 62 + "\n")

sys.exit(1 if failures else 0)
