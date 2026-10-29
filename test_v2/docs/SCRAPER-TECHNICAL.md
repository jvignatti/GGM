# Scraper Technical Reference — `master_scrape_v2.py`

Source files read to produce this document:

- `C:\Users\JC\Desktop\SOV\SHSO\scripts\master_scrape_v2.py` (568 lines, current version)
- `C:\Users\JC\Desktop\SOV\SHSO\scripts\master_scrape.py` (534 lines, production version)
- `C:\Users\JC\Desktop\SOV\SHSO\GGM\GGM\context\architecture.md`

All line numbers below refer to `master_scrape_v2.py` unless stated otherwise.

---

## 1. Purpose and scope

`master_scrape_v2.py` is a Python automation script that logs into
`grants.vermont.gov` — the vendor-hosted GEARS grant management portal used by the
Vermont Highway Safety Office (SHSO) — and produces `grants_data.json`, the single
data file consumed by the GGM dashboard (`index.html`).

Pipeline position:

```
grants.vermont.gov (vendor portal, logged-in session)
        │  Playwright (sync + async)
        ▼
Step 1: Excel report exports (8 files)         }
Step 2: Per-grant scrape → 2 CSV files          }  master_scrape_v2.py
Step 3: Merge everything → grants_data.json     }
        │
        ▼
grants_data.json  (single JSON file, ~6-8 MB)
        │
        ▼
index.html (GGM dashboard — reads the JSON directly, no server)
```

The script performs three sequential steps in one run, invoked from `main()`
(line 539): `run_exports()` (Step 1), `run_scrape()` (Step 2), `merge_json()`
(Step 3). There is no scheduler, service, or CI job wired to this script as of
this writing — it is run manually (`py master_scrape_v2.py`).

---

## 2. Runtime requirements

| Requirement | Detail |
|---|---|
| Python | 3.9+ (file uses `dict[str, list[dict]]` built-in generic type hints, e.g. line 208, which require 3.9+; verified interpreter on this machine is 3.14.3) |
| `playwright` | Imports **both** the sync and async APIs in the same file (lines 33-34). See below. |
| `beautifulsoup4` (`bs4`) | HTML parsing of the portal's invoice/QTR sidebar (line 35). |
| `keyring` | Reads portal credentials from the OS credential store (line 28). |
| `pandas` | Reads `.xlsx` grant lists and report exports. **Not imported at module level** — imported locally inside `run_scrape_async()` (line 327) and inside `merge_json()` (line 430). |
| `openpyxl` (implicit) | Required by `pandas.read_excel()` for `.xlsx` files; not imported directly but must be installed for Step 1/Step 3 Excel reads to succeed. No `requirements.txt` was found in the scripts directory — dependencies are not pinned or declared anywhere in the repo. |
| stdlib | `csv`, `os`, `shutil`, `time`, `asyncio`, `pathlib.Path`, `datetime.datetime`, `collections.defaultdict`, `json` (imported locally inside `merge_json`, line 429) |

**Why both Playwright APIs are imported:** Step 1 (`run_exports`, line 165) uses
`playwright.sync_api.sync_playwright` — a straightforward, sequential
browser-automation script that clicks through 8 report pages one at a time. Step 2
(`run_scrape_async`, line 326) uses `playwright.async_api.async_playwright` because
it scrapes many grants concurrently (see Section 7). The two steps run as two
separate browser processes with two separate logins; there is no code sharing
between them.

**Playwright browser install step.** Playwright's Python package does not ship
browser binaries. After `pip install playwright`, the Chromium binary must be
installed separately:

```
py -m playwright install chromium
```

If this step is skipped, both `sync_playwright().chromium.launch(...)` (line 175)
and `async_playwright()` → `pw.chromium.launch(...)` (line 338) will fail at
runtime with an executable-not-found error. This is a common first-run failure on
a new machine.

**`HEADLESS = False` (line 70).** Both Step 1 and Step 2 launch Chromium with
`headless=HEADLESS`, i.e., a visible browser window. Operationally this means:

- The script cannot run on a headless server, in a Windows service with no
  desktop session, or inside most CI runners without additional configuration
  (a virtual display such as `Xvfb` on Linux, or `headless=True` on Windows —
  neither is configured here).
- It must be run interactively, at a desktop, by a logged-in Windows user, with
  the window visible (or at minimum not minimized to the point Chromium
  considers it unrenderable — behavior can vary).
- Two Chromium windows will appear in sequence during a full run: one for Step 1
  (sync, closes after 8 exports) and one for Step 2 (async, stays open with up
  to `CONCURRENCY` tabs at once).

Changing `HEADLESS = True` is the only code change required to run unattended,
but this has not been tested against this portal — some vendor sites detect and
behave differently under headless Chromium (different fonts, viewport, or bot
detection). Treat this as an open risk, not a one-line fix that is guaranteed to
work.

---

## 3. Configuration reference

All module-level constants, in file order:

| Constant | Line | Value | Meaning |
|---|---|---|---|
| `BASE_URL` | 38 | `"https://grants.vermont.gov"` | Portal root; Step 1 login navigates here directly. |
| `LOGIN_URL` | 39 | `f"{BASE_URL}/Account/Login"` | Explicit login route; Step 2 login navigates here. |
| `SERVICE_NAME` | 40 | `"grants.vermont.gov"` | Keyring service name credentials are stored under. |
| `SCRIPTS_DIR` | 41 | `Path(__file__).parent` | Directory containing the script; anchors all file I/O. |
| `OUTPUT_FOLDER` | 42 | `SCRIPTS_DIR` | Alias for `SCRIPTS_DIR`. Carries the comment `# hard time on this. wrapper` — see Section 10 discussion below. |
| `RUN_MODE` | 53 | `"LIST"` (hardcoded) | Selects which grant list drives Step 2. `"FULL"` or `"LIST"`. See Section 4. |
| `LIST_FILES` | 55-58 | `{"FULL": .../list_to_work_allhistoric.xlsx, "LIST": .../list_to_work.xlsx}` | Maps each mode to its input xlsx. |
| `GRANT_LIST` | 61 | `LIST_FILES[RUN_MODE]` | The xlsx actually used this run, resolved from `RUN_MODE`. |
| `INV_FILE` | 64 | `SCRIPTS_DIR / "Grants_Invoices.csv"` | Step 2 invoice output / Step 3 input. |
| `QTR_FILE` | 65 | `SCRIPTS_DIR / "Grants_QTR.csv"` | Step 2 QTR output / Step 3 input. |
| `PAGE_TIMEOUT` | 67 | `45_000` (ms) | Playwright navigation/selector timeout, Step 2. |
| `NAV_PAUSE` | 68 | `3.0` (sec) | Fixed sleep after each grant page loads, before parsing HTML (line 297). |
| `CONCURRENCY` | 69 | `4` | Max simultaneous browser tabs/pages during Step 2. |
| `HEADLESS` | 70 | `False` | See runtime requirements above. |
| `INV_PARENT_ID` | 72 | `"5000008"` | `data-aux-nav-parent-id` for the invoices sidebar container. |
| `QTR_PARENT_ID` | 73 | `"5000009"` | `data-aux-nav-parent-id` for the QTR sidebar container. |
| `INV_HEADERS` | 75-76 | 7 columns | CSV header for `Grants_Invoices.csv`. |
| `QTR_HEADERS` | 77-78 | 7 columns | CSV header for `Grants_QTR.csv`. |
| `INV_COMPARE` | 80 | 4 fields | Fields compared to detect a changed invoice row (used only for console logging, not for write decisions). |
| `QTR_COMPARE` | 81 | 4 fields | Same, for QTR rows. |

`REPORTS` (lines 83-132) is a list of 8 `(url, search_selector, export_selector,
filename)` tuples — documented fully in Section 6.

---

## 4. RUN_MODE: FULL vs LIST

This is the headline difference between `master_scrape_v2.py` and the production
`master_scrape.py`. `RUN_MODE` (line 53) is a hardcoded string constant — there is
no CLI flag or environment variable; changing modes requires editing the source
and re-running.

| Mode | Input file | Grant count (per docstring) | Behavior |
|---|---|---|---|
| `FULL` | `list_to_work_allhistoric.xlsx` | ~114 (FY25 + FY26) | Scrapes every grant on the combined list directly from the portal. Rebuilds `Grants_Invoices.csv` and `Grants_QTR.csv` from live data for both fiscal years. Slow, complete, "insurance" run. |
| `LIST` | `list_to_work.xlsx` | ~58 (FY26 only) | Scrapes only the current-year grants. FY25-and-earlier rows are **not** re-scraped; they are carried forward unchanged from whatever is already in `Grants_Invoices.csv` / `Grants_QTR.csv`. Fast run. |

**Carry-forward mechanism (`run_scrape_async`, lines 326-407):**

1. `known_inv` / `known_qtr` (lines 334-335) load the *existing* CSV files into
   memory before any scraping happens, keyed by `Parent Grant Number`.
2. `active` (line 379) is the set of grant numbers in the *current* `GRANT_LIST`
   (58 grants in LIST mode, 114 in FULL mode).
3. After scraping, for every grant in `active`: if the scrape produced a fresh
   result, that result is used; if it failed (see Section 7), the previous CSV
   row for that grant is used as a fallback (lines 386-395).
4. **Any grant present in the old CSVs but not in `active`** — i.e., not on the
   current `GRANT_LIST` at all — is appended to the output unchanged, verbatim
   from the old CSV (lines 397-399, the "Non-active grants" block).

Step (4) is the mechanism that makes LIST mode work: because `list_to_work.xlsx`
only contains ~58 FY26 grants, every FY25-and-earlier grant number is, by
definition, "non-active" relative to that list, so step (4) preserves it as-is
without a portal round trip. The same code path exists unmodified in
`master_scrape.py` — production has always had this "preserve unknown grants in
the CSV" behavior; what `RUN_MODE` adds in v2 is the *choice* of which list
counts as "active," which is what turns that general mechanism into an
intentional fast/full toggle.

**Documented hazard (from the module docstring, lines 51-52, and the `RUN MODE`
block comment, lines 49-52):** LIST mode's FY25 carry-forward depends entirely on
FY25 rows already existing in `Grants_Invoices.csv` / `Grants_QTR.csv` from a
prior FULL run. If those CSVs are empty, missing, or were deleted, running in
LIST mode will silently produce output with **no FY25 data at all** — there is no
error, warning, or count check comparing against an expected historical minimum.
The only mitigation documented is procedural: run `FULL` first to (re)populate
the CSVs, then switch back to `LIST` for subsequent fast runs. This is a real
operational trap for a new developer who edits `RUN_MODE` to `"LIST"` on a fresh
checkout with empty CSVs.

---

## 5. Authentication

Credentials are retrieved via the `keyring` library, which on Windows reads from
the Windows Credential Manager:

```python
username = keyring.get_password(SERVICE_NAME, "username")   # line 540
password = keyring.get_password(SERVICE_NAME, "password")   # line 541
```

`SERVICE_NAME = "grants.vermont.gov"` (line 40). If either lookup returns `None`,
`main()` raises `ValueError("Credentials not found. Run keyring setup first.")`
(lines 542-543). There is no in-script setup path — credentials must be seeded
into Windows Credential Manager separately (e.g., via a one-off `keyring.set_password`
call or the Credential Manager UI), which is not part of this file.

**Two separate logins per run.** Step 1 and Step 2 each open their own browser
context and log in independently, using different selector strategies:

| | Step 1 login (`run_exports`, lines 179-186) | Step 2 login (`run_scrape_async`, lines 341-349) |
|---|---|---|
| Entry URL | `BASE_URL` (portal root) | `LOGIN_URL` (`/Account/Login`) |
| Username field | `input[name='username'], input[type='text']` (first match) | `#UserName` |
| Password field | `input[name='pass'], input[type='password']` (first match) | `#Password` |
| Submit | `#btnLogin` | `#btnLogin` |

Both eventually target the same `#btnLogin` element, but the field selectors
differ (generic/fallback in Step 1, ID-specific in Step 2). This means a vendor
markup change to the login form could break one login path without breaking the
other, and any fix likely needs to be applied in two places.

**Security posture — state plainly:**

- Credentials are read from the OS credential store at the moment they are
  needed and are **never written to disk** by this script. They are not logged,
  not placed in the CSV/JSON outputs, and not persisted anywhere by
  `master_scrape_v2.py` itself.
- However, this is a materially different security model from the Chrome
  extension design described in `architecture.md` (INV-7: "The extension never
  stores or transmits credentials... relies on the browser's existing
  authenticated session cookies"). This script *does* handle credentials
  directly — it retrieves the plaintext username and password into process
  memory and fills them into login form fields on every run.
- Anyone with access to the logged-in Windows user account that owns this
  credential-store entry can retrieve the same credentials via `keyring.get_password("grants.vermont.gov", "username"/"password")` from any Python
  process running as that user — Windows Credential Manager entries are scoped
  to the OS user account, not to this specific script. This is a real
  consideration for machine-sharing or shared-service-account scenarios.

---

## 6. Step 1 — Excel report exports

`REPORTS` (lines 83-132) defines 8 export jobs, each run sequentially inside a
single sync Playwright browser session (`run_exports`, line 165). Note: the
module docstring (line 16) says "Export 7 Excel reports" but the `REPORTS` list
actually contains 8 tuples — this is a stale comment, not a functional issue,
but worth flagging as documentation drift a new developer should not trust
literally.

| # | Filename | Target URL | Search selector | Export selector |
|---|---|---|---|---|
| 1 | `DocumentList.xlsx` | `.../CustomSearch?searchID=b484ec9e-ea0c-4acc-a6b6-b34955603b4e` | `button.btn-primary:has-text('Search'), input[value='Search']` | `a.exportOption:has-text('Export to Excel')` |
| 2 | `AOT MonitoringReporting 2025.xlsx` | `.../ReportBuilder/Report?stringGUID=e127fabb-2968-4ba7-8f08-2c1836922b92` | `button.btn-primary:has-text('Search')` | `span.k-button-text:has-text('Export to Excel')` |
| 3 | `AOT RequisitionClaimsInvoices 2025.xlsx` | `.../ReportBuilder/Report?stringGUID=e2cc3bec-e30d-46fb-a3ef-8f9dc254c6f5` | same as #2 | same as #2 |
| 4 | `SHSO Financial Report.xlsx` | `.../ReportBuilder/Report?stringGUID=fd3132e6-4488-4dd1-959f-8a007e4d06d6` | same as #2 | same as #2 |
| 5 | `Application Status Report SHSO.xlsx` | `.../ReportBuilder/Report?stringGUID=dad180e9-a932-440d-904b-88e342ae3eb3` | same as #2 | same as #2 |
| 6 | `Status Report.xlsx` | `.../ReportBuilder/Report?stringGUID=1f31100c-6611-4c5f-a611-1f90f7a2f734` | same as #2 | same as #2 |
| 7 | `Organization Details Report.xlsx` | `.../ReportBuilder/Report?stringGUID=cfc9c1b0-1ee6-4759-9a8d-d023f60146f7` | same as #2 | same as #2 |
| 8 | `Supervisors Report.xlsx` | `.../ReportBuilder/Report?stringGUID=8f93cd85-22c7-485a-979f-07ecec53762d` | same as #2 | same as #2 |

All output filenames land directly in `OUTPUT_FOLDER` (= `SCRIPTS_DIR`), i.e.
next to the script itself, not in a dedicated output directory.

**Download interception (`export_report`, lines 139-162):** Playwright's
`page.expect_download()` context manager (line 159) intercepts the browser's
native download event triggered by clicking the export link/button. The
resulting `Download` object's `save_as(...)` (line 161) is what actually writes
the file to `OUTPUT_FOLDER`, using the target filename from the `REPORTS` tuple
rather than whatever name the browser/vendor would have used. Report #1 has an
extra step (lines 149-157): its export selector is an `<a class="exportOption">`
reached only after first clicking a separate export *icon* (`icon.click()`, line
156), because that report's UI nests the actual export link inside a dropdown
triggered by an icon — the other 7 reports expose their Kendo UI "Export to
Excel" button directly.

**`_temp` directory (lines 170-171, 197):** Before the browser launches,
`run_exports` creates `OUTPUT_FOLDER/_temp` and passes it as
`downloads_path=temp_dir` to `chromium.launch()` (line 175). This is Chromium's
internal scratch directory for in-flight downloads before `save_as()` relocates
each finished file to its real destination; it is deleted with
`shutil.rmtree(temp_dir, ignore_errors=True)` (line 197) after all 8 exports
complete (success or failure), so partially-downloaded temp artifacts do not
accumulate between runs.

**Why the report URLs are opaque GUIDs, and what breaks if they rotate:** Each
`ReportBuilder/Report?stringGUID=...` URL identifies one saved report
definition inside the vendor's report-builder tool — the GUID is generated and
owned by the vendor platform, not by SHSO or this script. If a report is
deleted and recreated in the portal (rather than edited in place), the vendor
issues a new GUID, and the old URL will 404 or redirect to a report-not-found
page. There is no name-based or search-based lookup fallback in this script —
each of the 6 GUID-based URLs (`#2`-`#8`... actually `#2`-`#7` share the GUID
pattern, `#8` also) is a hardcoded literal string. If a GUID rotates, that one
export silently fails with whatever exception Playwright raises navigating to a
dead/changed page; `run_exports` catches this per-report (lines 189-193) and
continues to the next report, logging the filename to `failed` and printing a
summary count (lines 198-201) — it does not halt the whole run, but the
downstream JSON will be missing or stale for that section (see Section 10).

---

## 7. Step 2 — Per-grant portal scrape

This is the core of the script: for every grant on `GRANT_LIST`, load its
landing page and scrape the invoice and QTR sidebar.

**Input grant list.** `run_scrape_async` (line 329) reads `GRANT_LIST` (the xlsx
resolved by `RUN_MODE`, Section 4) via `pandas.read_excel`, and expects two
columns: `Grant Number` and `Landing Page` (line 330). `Landing Page` is a full
URL to that grant's page on the portal.

**Async architecture.** This is a semaphore-gated `asyncio.gather`, not a
queue-based worker pool with continuous task replenishment:

- `sem = asyncio.Semaphore(CONCURRENCY)` (line 352), `CONCURRENCY = 4`.
- `asyncio.gather(*[scrape_grant(sem, context, gn, url, ...) for gn, url in grants])`
  (lines 357-360) schedules **one coroutine per grant immediately**, for the
  entire list (58 or 114 grants) at once.
- Inside `scrape_grant` (lines 284-323), the very first line of the function body
  is `async with sem:` (line 286) — each coroutine blocks there until fewer than
  `CONCURRENCY` others are inside the block. Net effect: at most 4 grant pages
  are open and being scraped concurrently at any instant, regardless of total
  list size, but all coroutines exist in memory and are "waiting" from the
  start rather than being pulled from a queue on demand. For 58-114 grants this
  distinction has no practical performance effect, but it is not the same
  pattern as a bounded `asyncio.Queue` + fixed worker count.
- A single shared `context` (one browser context, many tabs/pages) is reused
  across all grants — each `scrape_grant` call opens its own `page` (line 288)
  and closes it in a `finally` block (line 323), but they share cookies/session
  state via the one `context` created once in `run_scrape_async` (line 339).
- `lock = asyncio.Lock()` (line 353) serializes only the console `print()`
  calls (lines 316, 320) so concurrent workers don't interleave log lines.

**How invoices and QTRs are read.** Both are parsed from the same page HTML
(`await page.content()`, line 299) via BeautifulSoup, using the sidebar
structure documented in `architecture.md` under "Portal HTML Structure":

- Invoices live in `<div class="auxNavSubWindow" data-aux-nav-parent-id="5000008">`
  (`INV_PARENT_ID`, line 72), located via `soup.find(...)` in `parse_invoices`
  (lines 234-235).
- QTRs live in the same structure under `data-aux-nav-parent-id="5000009"`
  (`QTR_PARENT_ID`, line 73), in `parse_qtrs` (lines 259-260).
- Inside each container, `auxNavScrollable` holds a flat sequence of
  `auxNavSubRow` div children (lines 237-238, 262-263). A row with no `<a>` tag
  is a **period-label row** — its text becomes `current_period`, applied to all
  subsequent rows until the next label row (lines 244, 269: "if link is None:
  current_period = ..."). A row with an `<a>` tag is an actual invoice/QTR
  entry.
- Each entry link's `aria-label` attribute follows the convention
  `"Number: Status"` — split once on `": "` (lines 249, 274:
  `aria.split(": ", 1) if ": " in aria else (aria, "")`) into the
  number and status. This matches `architecture.md`'s documented pattern
  `a[aria-label="InvoiceNumber: Status"]` / `a[aria-label="QTRNumber: Status"]`.

**QTR vendor-bug normalization.** The portal emits malformed QTR numbers like
`DREQTR1-2026-...` (missing the dash after `DRE`) for some DRE grants. This is
fixed at scrape/write time in `parse_qtrs` (lines 275-276):

```python
if qtr_num.startswith("DRE") and not qtr_num.startswith("DRE-"):
    qtr_num = "DRE-" + qtr_num[3:]
```

This must happen here, at write time into `Grants_QTR.csv`, because the CSV is
the single source of truth Step 3 reads from — if the malformed value were
written to disk, every downstream consumer (including the dashboard, per
`architecture.md`'s note that "the dashboard also re-applies it defensively on
read") would need to repeat the same fix. `master_scrape.py` (production)
contains the identical fix at the identical relative location — this behavior
is unchanged between versions.

**Retry and carry-forward logic — critical correctness behavior.** A grant
whose scrape throws any exception (page timeout, selector not found beyond the
try/except at lines 292-296, network error, etc.) is caught at lines 318-321:

```python
except Exception as e:
    ...
    results[grant_num] = None   # sentinel — distinct from genuine empty result
```

The comment on line 321 is explicit about intent: `None` is a **sentinel for
"we don't know,"** deliberately distinct from `{"inv": [], "qtr": []}`, which
would mean "we successfully scraped this grant and it genuinely has zero
invoices/QTRs." After the first pass, `run_scrape_async` retries any grant still
`None`, up to `MAX_RETRIES = 2` additional times (lines 355, 363-374). Grants
still `None` after all retries are logged (lines 380-384), and the final
merge step falls back to the previously scraped CSV rows for that grant
specifically (lines 386-395):

```python
result = results.get(gn)
if result is not None:
    inv_rows.extend(result["inv"]); qtr_rows.extend(result["qtr"])
else:
    inv_rows.extend(known_inv.get(gn, [])); qtr_rows.extend(known_qtr.get(gn, []))
```

If this fallback were removed and a failed grant were written as `[]`, that
grant's invoices/QTRs would silently disappear from the CSV — and therefore
from `grants_data.json` — on every run where the portal happened to be slow or
briefly unreachable for that one grant, with no error surfaced to the
dashboard. This is exactly the failure mode `architecture.md` INV-3 describes
("Timed-out grants carry forward their previous data... Writing an empty array
is silent data loss"), and this code is where that invariant is actually
enforced on the scraper side.

**Outputs.** Both CSVs are written at lines 401-407, iterating
`[(INV_FILE, INV_HEADERS, inv_rows), (QTR_FILE, QTR_HEADERS, qtr_rows)]`:

| File | Header (in order) |
|---|---|
| `Grants_Invoices.csv` | `Parent Grant Number, Grant Type, Invoice Number, Invoice Status, Invoice Period, Invoice URL, Scrape Timestamp` |
| `Grants_QTR.csv` | `Parent Grant Number, Grant Type, QTR Number, QTR Status, QTR Period, QTR URL, Scrape Timestamp` |

`Grant Type` is derived by `get_grant_type` (lines 223-229): prefix-matches
`EDUC`, `EE-`/`EE ` → `EE`, `DRE` → `DRE`, `TRCC` → `TRCC`, and **defaults to
`EDUC`** for anything that matches none of those prefixes (e.g. a `VDH-...`
grant number would silently be classified as `EDUC` type — there is no explicit
"unknown" bucket).

---

## 8. Step 3 — Merge into grants_data.json

Implemented in `merge_json()` (lines 422-533), called from `main()` after Steps
1 and 2 complete.

**Files read (lines 448-464):**

| Section | Source file | Read as |
|---|---|---|
| `grants` | `Grant Summary.csv` | CSV, static, exported manually 1-2x/year |
| `indirect` | `Indirect Cost.csv` | CSV, static |
| `financial` | `SHSO Financial Report.xlsx`, sheet 0 | xlsx (from Step 1's export) |
| `invoices` | `Grants_Invoices.csv` | CSV, dynamic (Step 2 output) |
| `qtrs` | `Grants_QTR.csv` | CSV, dynamic (Step 2 output) |
| `supervisors` | `Supervisors Report.csv` if present, else `Supervisors Report.xlsx` | CSV or xlsx |

Any missing file is logged with a `⚠` warning and that section is written as an
empty list (lines 438, 443-445, 464) — the run does not fail on a missing input
file.

**Output JSON structure.** Top-level keys, all initialized at lines 433-434:

```json
{
  "generated":   "<ISO 8601 timestamp>",
  "grants":      [ ... ],
  "indirect":    [ ... ],
  "invoices":    [ ... ],
  "qtrs":        [ ... ],
  "financial":   [ ... ],
  "supervisors": [ ... ]
}
```

Each list is an array of flat records (`pandas.DataFrame.fillna("").to_dict(orient="records")`) — i.e., each row of the source CSV/xlsx becomes one JSON
object using the original column names as keys, with `NaN` values coerced to
empty string.

**Legacy merge (Step 3b, lines 475-533).** `old_gears_data.json` (at
`Path(__file__).parent / "old_gears_data.json"`, line 479 — same directory as
the script, a 4.3 MB file per the directory listing) holds FY19-FY24 legacy
GEARS data. It is opened read-only (`open(..., "r")`, line 485) and is never
written to by this script — the merge only reads from it. If it does not exist,
the legacy merge step is skipped entirely with a warning (lines 480-482) and
the function returns, leaving `grants_data.json` as the Step-3a output only.

If present, the merge logic (`merge_section`, lines 496-509) is a
key-based append-if-absent per section:

- For each of `grants` (key: `Grant Number`), `invoices` (key: `Invoice Number`),
  `qtrs` (key: `QTR Number`), `financial` (key: `Grant Number`) — plus `indirect`
  and `supervisors`, keyed the same way even though old GEARS has no data for
  those sections — every legacy record whose key does **not** already appear
  among the new-GEARS records for that section is appended.
- Any legacy record whose key **does** collide with a new-GEARS record is
  **not** appended; new GEARS silently wins, and the collision is recorded in a
  `conflicts` list (line 505) that is printed as a warning at the end
  (lines 528-533) but does not block the write. The code comment at line 478
  calls a same-key collision "a logic error" in intent (a grant/invoice/QTR
  number should not exist in both the old and new GEARS systems), so any
  printed conflicts are worth investigating, not ignoring.
- One dead-code note: `SECTIONS = [...]` (line 488) is assigned but never
  referenced again in the function — harmless, but a maintenance trap if a
  future developer assumes it drives the merge loop; it does not.

**Final write (lines 519-522):** `merged["generated"]` is reset to the current
timestamp, and the same `json_path` (`grants_data.json` in `OUTPUT_FOLDER`) is
overwritten with the fully merged content — this is a second write to the same
file within one `merge_json()` call (the first write is lines 466-468, before
the legacy merge; the second is lines 521-522, after).

---

## 9. Output contract — target state (not yet implemented)

**As of this reading of the code, `merge_json()` writes a single fixed
filename, `grants_data.json`, into `OUTPUT_FOLDER` (= `SCRIPTS_DIR`), with no
date in the name and no manifest file.** The following describes the intended
target contract for Step 3's output, which is being changed but is not present
in `master_scrape_v2.py` as read for this document:

- The script will write a **dated** data file, e.g. `grants_data_2026-07-29.json`,
  instead of overwriting a fixed `grants_data.json`.
- It will also write a `data-manifest.json` containing:
  ```json
  { "current": "grants_data_2026-07-29.json", "generated": "<ISO timestamp>", "records": <int> }
  ```
- Both files will be written into a single deploy folder defined by one new
  `DEPLOY_DIR` constant, so that no person manually copies or renames a file
  between the scraper's working directory and the dashboard's serving location.

**Rationale:**

- A dated filename produces a distinct URL on every refresh. Browsers and any
  intermediary caching layer (CDN, proxy, even local disk cache) key on the
  URL/filename; overwriting the same `grants_data.json` filename in place is
  exactly the pattern that leads to a client silently serving a stale cached
  copy of financial data after a refresh, with no cache-busting signal.
- Keeping the manifest separate from `index.html` means the current data
  filename can change (new scrape) independently of the dashboard's own code
  (new feature/bugfix) — `index.html` reads `data-manifest.json` to discover
  which dated file is current, rather than hardcoding a filename, so the two
  can be deployed independently without coordinating a code change every time
  new data is scraped.

A developer implementing this should treat Section 8's current behavior (fixed
filename, in-place overwrite, no manifest) as the starting point to replace,
not as a working reference for the target design.

---

## 10. Failure modes and operational runbook

| Symptom | Likely cause | Action |
|---|---|---|
| `ValueError: Credentials not found. Run keyring setup first.` at startup | No entry under `SERVICE_NAME = "grants.vermont.gov"` in Windows Credential Manager for the current Windows user | Seed credentials via `keyring.set_password("grants.vermont.gov", "username", ...)` / `..."password"...` from a one-off Python shell, or the Credential Manager UI, as the same Windows user who will run the script |
| Playwright raises an executable-not-found / browser-launch error immediately | Chromium binary for Playwright not installed | Run `py -m playwright install chromium` |
| Script hangs or the Chromium window never becomes visible, then times out | Running in a session with no interactive desktop (e.g., over some remote/service contexts), since `HEADLESS = False` (line 70) | Run interactively at a desktop, or set `HEADLESS = True` (untested against this portal — verify report/scrape logic still works headless before relying on it) |
| Step 1 fails on one specific report with a click/timeout error, others succeed | Vendor rotated that report's GUID, or changed the export/search button markup | Compare the failing URL against the current GEARS UI; re-generate the report in the portal's report builder to get a fresh GUID and update the corresponding `REPORTS` tuple (lines 83-132); if it's a selector break, inspect the live DOM and update `search_selector`/`export_selector` |
| Step 1 login fails but Step 2 login succeeds (or vice versa) | The two logins use different field selectors (Section 5 table) — a markup change to the login form may only break one of the two paths | Update both selector sets; they must be kept in sync manually, there is no shared login function |
| Step 2 logs many `ERROR:` lines / grants stuck retrying | Portal slow, `PAGE_TIMEOUT` (45s, line 67) too short for current network/portal load, or a specific grant's landing page structure changed | Check console output for the specific exception per grant; if timeouts are widespread, consider raising `PAGE_TIMEOUT`; if isolated to one grant, check that grant's landing page manually |
| `Grants_Invoices.csv` / `Grants_QTR.csv` look correct in size but FY25 data is missing after a run | Ran with `RUN_MODE = "LIST"` (line 53) against CSVs that were empty, missing, or already stripped of FY25 rows — the documented hazard from Section 4 | Set `RUN_MODE = "FULL"`, re-run to rebuild both CSVs from the portal, then switch back to `"LIST"` for subsequent fast runs |
| `grants_data.json` missing a whole section (e.g. `financial: []`) | The corresponding source file was not found by `merge_json()` (a `⚠ ... not found — skipping` warning is printed, lines 438/443-445/464) | Confirm Step 1 exported that file successfully; confirm the exact filename/casing matches what `merge_json()` expects (Section 8 table) |
| Legacy grant/invoice/QTR numbers missing from `grants_data.json` | `old_gears_data.json` not found at `Path(__file__).parent / "old_gears_data.json"` — legacy merge silently skipped (lines 480-482) | Confirm `old_gears_data.json` exists next to the script |
| Console prints `CONFLICT [...]` warnings during the legacy merge | A grant/invoice/QTR/financial key exists in both `old_gears_data.json` and the freshly scraped data — an overlap the code comment (line 478) treats as unexpected | Investigate why a legacy key reappears in current GEARS; new-GEARS data is used automatically, but the underlying cause (duplicate numbering, re-issued grant number, etc.) should be understood, not just accepted |

---

## 11. Known vendor quirks

| Quirk | Where handled | Reference |
|---|---|---|
| Grant numbers carry trailing spaces from the portal (e.g. `"Vergennes "`) | Not corrected in this script itself — the raw value is written through to the CSV/JSON as scraped; consumers (dashboard) must `.trim()` both sides of any join | `architecture.md` INV-6 |
| Malformed DRE QTR numbers, `DREQTR1-...` instead of `DRE-QTR1-...` | `parse_qtrs`, lines 275-276, `master_scrape_v2.py` | `architecture.md`, "QTR Number Vendor Bug" section |
| Amended grants get a `-1` suffix on `Document Name` in the SHSO Financial Report, but the base grants list / invoices / QTRs stay on the unsuffixed grant number | Not handled in this script — the Financial Report is read as-is (`merge_json`, line 450) and passed through to `grants_data.json`; reconciliation (`startsWith` fallback) happens in the dashboard's `getFinancialRows()` | `architecture.md` — documented as **INV-9** in the file's own body (lines 179-187, "Financial row lookup uses startsWith fallback for amended grants"), but the same rule is cited as **INV-11** elsewhere in the project (`CLAUDE.md` root file, Critical Rule #2). `architecture.md` also has a *different* rule already numbered INV-9 (line 165, IC panel gating) — the file has a duplicate/inconsistent INV-9 label and an orphaned INV-11 reference. This is a documentation defect in `architecture.md` itself, not in the scraper, but a new developer cross-referencing invariant IDs should be aware the numbering does not currently line up. |
| Two distinct organizations ("Bennington County Sheriff's Department" and "Town of Bennington") both truncate to `Organization = "Bennington"` in the Grant Summary export | Not handled anywhere in the pipeline; `Grant Summary.csv` is read verbatim by `merge_json` (line 448) | `architecture.md` INV-8 |
| EE grants have multiple financial rows (OP, DUI, DD, Equipment — up to 4 EA-coded rows per grant) in the Financial Report | Not aggregated by this script; all rows are passed through as separate JSON records in `financial` — summation across matching rows is the dashboard's responsibility, not the scraper's | `architecture.md` INV-1 |

---

## Appendix: `master_scrape_v2.py` vs `master_scrape.py` — verified diff

The v2 docstring (lines 4-14) claims the only functional change from
`master_scrape.py` is the `RUN_MODE` switch and its startup banner line. A
direct line-by-line diff of the two files confirms this claim is accurate. The
only differences are:

1. The module docstring itself (header text, added explanation of `RUN_MODE`
   and a note that Financial Reimbursement form scraping is deferred).
2. The `RUN_MODE` / `LIST_FILES` / `GRANT_LIST` block (v2 lines 44-62), which
   replaces a single hardcoded line in v1 (`GRANT_LIST = SCRIPTS_DIR / "list_to_work.xlsx"`, v1 line 30).
3. Two `print()` string literals in `main()` (v2 lines 547 and 550) — the
   startup banner now says "(v2)" and prints the resolved `RUN_MODE` and
   `GRANT_LIST.name`.

Every function body — `export_report`, `run_exports`, `load_csv`,
`rows_changed`, `get_grant_type`, `parse_invoices`, `parse_qtrs`, `scrape_grant`,
`run_scrape_async`, `run_scrape`, `merge_json` — is byte-for-byte identical
between the two files. All configuration constants other than `GRANT_LIST`
(`PAGE_TIMEOUT`, `NAV_PAUSE`, `CONCURRENCY`, `HEADLESS`, the parent IDs, the
header/compare lists, and the full `REPORTS` list) are unchanged. This means
everything in Sections 5 through 11 of this document — authentication, the
Excel exports, the per-grant scrape, retry/carry-forward logic, and the
legacy merge — describes `master_scrape.py` (production) equally, except where
this document explicitly calls out `RUN_MODE`-specific behavior (Section 4).
