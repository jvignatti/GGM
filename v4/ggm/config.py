"""Paths, GEARS URLs and constants. Every path resolves from this file, never from a machine layout."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]          # v4/
PACKAGE_DIR = Path(__file__).resolve().parent
COUNTY_LOOKUP = PACKAGE_DIR / "county_lookup.csv"   # static, committed; city -> county

LIVE_DATA = ROOT / "data"
LIVE_API = ROOT / "api"
RUNS_DIR = LIVE_DATA / "runs"
LOCK_FILE = LIVE_DATA / "run.lock"
STAGING = LIVE_DATA / "staging"
BACKUP_DIR = LIVE_DATA / "backup"
PROFILE_DIR = LIVE_DATA / "browser-profile"


def set_dirs(data: Path, api: Path) -> None:
    """Point the stores and the publish folder at `data` / `api` (live, or the deep run's staging copy)."""
    global DATA_DIR, API_DIR, DOC_STORE, ORG_STORE, CHANGE_LOG, CYCLE_STATUS, SNAPSHOT_DIR, LEGACY_JSON
    DATA_DIR, API_DIR = Path(data), Path(api)
    DOC_STORE = DATA_DIR / "doc_store.json"
    ORG_STORE = DATA_DIR / "org_store.json"
    CHANGE_LOG = DATA_DIR / "change_log.jsonl"
    CYCLE_STATUS = DATA_DIR / "cycle_status.json"
    SNAPSHOT_DIR = DATA_DIR / "snapshots"
    LEGACY_JSON = DATA_DIR / "legacy" / "old_gears_data.json"   # FY19-FY24, read-only


set_dirs(LIVE_DATA, LIVE_API)

# ── GEARS ────────────────────────────────────────────────────────────────────
BASE_URL = "https://grants.vermont.gov"
LOGIN_URL = BASE_URL + "/IGXLogin/Index"
DASHBOARD_URL = BASE_URL + "/Dashboard?InMobile=False"
CDP_ENV = "GGM_CDP_URL"                  # developer testing: attach to an already signed-in browser
KEYRING_SERVICE = "ggm-gears"

PAGE_TIMEOUT = 25_000   # ms
NAV_PAUSE = 3.0         # s after navigation / Search
NET_WAIT = 30.0         # s between tries while this PC's internet connection is down
NET_WAIT_TRIES = 10     # then the run ends (and resumes from its saved progress next time)
DOC_SETTLE = 1.5        # s after each document page
DEEP_SAVE_EVERY = 25    # documents between store saves

# ReportBuilder (Kendo grid) reports. The Organization Details Report is deliberately absent:
# it carries FEIN, DUNS and vendor IDs.
CYCLE_REPORTS = [   # every update run: the change signal
    ("dad180e9-a932-440d-904b-88e342ae3eb3", "Application Status Report SHSO"),
    ("1f31100c-6611-4c5f-a611-1f90f7a2f734", "Status Report"),
    ("fd3132e6-4488-4dd1-959f-8a007e4d06d6", "SHSO Financial Report"),
    ("8f93cd85-22c7-485a-979f-07ecec53762d", "Supervisors Report"),
]
URL_REPORTS = [     # the only source of invoice / QTR URLs: their rows carry a documentGUID link
    ("e2cc3bec-e30d-46fb-a3ef-8f9dc254c6f5", "AOT RequisitionClaimsInvoices 2025"),
    ("e127fabb-2968-4ba7-8f08-2c1836922b92", "AOT MonitoringReporting 2025"),
]
ANNUAL_REPORTS = [  # read by the deep run
    ("ae3c2a8d-7ede-4053-b7c6-19dc6159ba0f", "DRE Score Sheet Report"),
    ("3c101543-3a80-46c2-9356-e3cc1653f219", "EE Score Sheet Report"),
    ("3ee2f11d-5181-4dd8-9657-6e90405b33ae", "TRCC-Education Score Sheet Report"),
    ("4fed20d1-7f88-456e-b49c-4375cb89c9da", "FAIN Report"),
]
REGISTER_NAME = "grant_register"
REGISTER_URL = BASE_URL + "/CustomSearch?searchID=b484ec9e-ea0c-4acc-a6b6-b34955603b4e"

SESSION_PAGES = {   # render whichever document the session opened last
    "history": "/DocumentFramework/DocumentStatusHistory",
    "modsum": "/DocumentFramework/DocumentModificationSummary",
    "attachments": "/DocumentFramework/DocumentAttachments",
}
ORG_PAGE_URL = BASE_URL + "/Organization/Index?keyID={guid}&sym=A0DA938A-3AB2-40A8-93A2-BAFC33FD51F3"
INSURANCE_URL = (BASE_URL + "/DocumentFramework/OrganizationDetails?omnGUID=d5ce192e-6b43-4903-9d80-82161032558e"
                 "&pgeGUID=154011be-4e7b-44cf-935c-dcbb6cdfb168&sym=a0da938a-3ab2-40a8-93a2-bafc33fd51f3&keyID={guid}")


def report_names() -> list[str]:
    return [n for _, n in CYCLE_REPORTS + URL_REPORTS + ANNUAL_REPORTS] + [REGISTER_NAME]
