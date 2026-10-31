# GGM Forced-API Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn `master_scrape_v3.py` into a self-sufficient "forced API". It does one
deep pass of everything in GEARS, then runs a 30-minute change-driven cycle that
re-opens only the documents the pull rules call for, and publishes a dataset plus a
change log that a dashboard (Plan 2) can render.

**Architecture:** Still **one script** (decision D-6, `v3/docs/PIPELINE-DESIGN.md`):
new code goes into `master_scrape_v3.py` under hard section banners, one named
function per job, with pure parsers kept separate from live Playwright code. Tests
live in `v3/tests/` and run against **synthetic** HTML fixtures. Real portal data is
never committed. Documents are keyed on Document GUID. Writers merge and never
replace. Publishing is gated, and snapshots advance only after a successful publish.

**Tech Stack:** Python 3.14, Playwright async (CDP attach to `127.0.0.1:9222`),
BeautifulSoup, pytest 9, keyring (launcher only).

**Spec:** `v3/docs/API-SPEC-2026-10-28.md` (requirements and decisions) and
`v3/docs/SCRIPT-MAP.md` (current vs target flow, source map). Background:
`v3/docs/STATE-2026-08-26.md`, `v3/docs/SCRAPER-AUDIT-2026-08-25.md`.

**Out of scope:** the new dashboard (Plan 2, written once Task 11's dataset
contract exists) and the move to a server with the service account.

## Global Constraints

- Never submit, save or download anything in GEARS. The Modification Summary page contains a `SaveReview` form: never submit it.
- Session-scoped pages (`DocumentStatusHistory`, `DocumentModificationSummary`, `DocumentAttachments`) run **one at a time**, and a result is kept only when `#docAuxNavTopperLink` matches the document just opened (D-17).
- Report grids run **one at a time** (vendor constraint).
- **Never pull the Organization Details Report.**
- **Drop as each page is read, never save:** salary-form names, titles and hourly rates; UEI, EIN, FEIN, DUNS, STARS and VISION vendor IDs. Category totals are kept.
- Attachments: **count rows only**; never read names or open files.
- Join on **Document GUID**, never on grant number. Strip all strings before comparing (INV-6).
- Merge, never replace. A partial run must never shrink a dataset.
- Publish only if every stage that ran succeeded. Advance snapshots only after a successful publish.
- No absolute paths. Everything resolves from `Path(__file__)`.
- No AI calls, no network calls except to `grants.vermont.gov` through the attached browser.
- Data files are never committed (`.gitignore` already blocks `*.csv`, `grants_data*.json`).
- Schedule: every 30 minutes, **07:00–17:00, Monday–Friday**.
- Done states: grant `Agreement Executed` / `Application Denied` / `Amendment Request Cancelled`; invoice `Payment Processed`; QTR `Progress Report Complete`.

## Review Focus

1. **The session expires mid-cycle.** Expect no publish, no snapshot advance, `cycle_status.json` state `session_expired`, and the next cycle redoing the same work. Test in Task 9.
2. **The document-name check fails** (the page shows another document). Expect the result discarded, one retry, then the document left pending for the next cycle, never stored under the wrong GUID. Test in Task 5.
3. **The vendor renames or reorders a report column.** Expect a hard failure that names the column, never a silent remap. Test in Task 2 (`parse_kendo_grid` column check plus the AOT Monitoring alignment check).
4. **The grant number changes** (signature suffix, `-1` amendment, DRE dash-drop). Expect the same GUID updated in place, with no duplicate grant. Test in Task 6.
5. **The deep pass stops at hour 5** (crash, logout, laptop sleep). Expect a resume that skips everything already stored and loses nothing. Test in Task 10.

---

## File Structure

| File | Responsibility |
|---|---|
| `v3/scripts/master_scrape_v3.py` | the one script. New banners: CONFIG (relative paths), SENSITIVE FILTER, DOCUMENT PARSERS, DOCUMENT FETCH, DOCUMENT STORE, PULL RULES, CHANGE LOG, CYCLE, DEEP PASS, BUSINESS RULES. Stage G reworked |
| `v3/scripts/session_launch.py` | moved from `SHSO/scripts/_probe/session_manual.py`; opens the browser with CDP and pre-fills credentials from the keyring (Task 13) |
| `v3/scripts/run_cycle.bat` | what Task Scheduler runs |
| `v3/scripts/ggm_cycle_task.xml` | Task Scheduler definition, 07:00–17:00 weekdays, every 30 minutes |
| `v3/data/county_lookup.csv` | city/zip → county, 14 counties (static, safe to commit) |
| `v3/tests/conftest.py` | imports the script as module `m`, provides `fixture(name)` |
| `v3/tests/fixtures/*.html` | **synthetic** pages copied from real structure with fake values |
| `v3/tests/test_*.py` | one test file per banner |

Runtime state written by the script (git-ignored, all under `v3/data/`):
`doc_store.json`, `org_store.json`, `change_log.jsonl`, `cycle_status.json`,
`snapshots/*.csv`, plus the existing CSVs.

---

### Task 1: Test harness and synthetic fixtures

**Files:**
- Create: `v3/tests/conftest.py`, `v3/tests/fixtures/` (8 files listed below), `v3/tests/test_harness.py`
- Modify: `.gitignore` (allow `v3/tests/fixtures/*.html`, `v3/data/county_lookup.csv`)

**Interfaces:**
- Produces: pytest fixture `m` (the imported `master_scrape_v3` module) and helper `fixture(name: str) -> str` (reads `v3/tests/fixtures/<name>`).

Fixtures are hand-written to match the real DOM recorded in `API-SPEC` D-19 to D-23,
with **fake names, numbers and GUIDs**:
`modsum_grant.html` (3 blocks: Applicant Information with `txtUEINumber`; Salaries with `Name/Title/HourlyRate/FICA` rows plus `lblFedSalaries`; Budget Summary), `modsum_invoice_ee.html` (OP/DUI rows incl. `AdjBgtSalariesDUI = ($200.00)`, `EUINumber`), `modsum_qtr_educ.html` (3 measures: goal/Previous/ThisQuarter/CurrentTotal/Comment), `status_history.html` (6 invoice steps), `attachments.html` (3 rows), `org_page.html` (`Org_Name … Org_ZipCode`), `insurance.html` (6 policies, `Insurance` file input), `aot_invoices_grid.html` (Kendo grid, 2 rows each with a `documentGUID` anchor).

Each fixture has `#docAuxNavTopperLink` with the fake document number where the real page has one.

- [ ] **Step 1: Write `test_harness.py::test_module_imports_and_fixture_loads`**

```python
def test_module_imports_and_fixture_loads(m, fixture):
    assert hasattr(m, "parse_kendo_grid")
    assert "docAuxNavTopperLink" in fixture("status_history.html")
```

- [ ] **Step 2: Run** `py -m pytest v3/tests -q`. Expected: FAIL (no conftest).
- [ ] **Step 3: Write `conftest.py`.** Insert `v3/scripts` into `sys.path`, `import master_scrape_v3 as m`, and write the 8 fixtures.
- [ ] **Step 4: Run** `py -m pytest v3/tests -q`. Expected: `1 passed`.
- [ ] **Step 5: Check that no real data leaked.** Run `py -I -c "import pathlib,re;t=' '.join(p.read_text() for p in pathlib.Path('v3/tests/fixtures').glob('*.html'));print([w for w in ('Rutland','Geno','Woodstock','C8AUDTHZF9Z6','K1ZNLAKRJVK7') if w in t])"`. Expected: `[]`.
- [ ] **Step 6: Commit.** `git add .gitignore v3/tests && git commit -m "v3: test harness with synthetic portal fixtures"`

---

### Task 2: Self-sufficient config, report list, and link-preserving grid parser

**Files:**
- Modify: `v3/scripts/master_scrape_v3.py` (CONFIG block ~L100–130, `parse_kendo_grid` L131–188, `scrape_report`, Stage G path constants ~L1523–1532)
- Test: `v3/tests/test_reports.py`

**Interfaces:**
- Produces:
  - `V3_ROOT = Path(__file__).resolve().parents[1]`; `OUTPUT_DIR = V3_ROOT / "data"`; `LEGACY_JSON = OUTPUT_DIR / "legacy" / "old_gears_data.json"`.
  - `CYCLE_REPORTS` = Application Status Report SHSO, Status Report, SHSO Financial Report, Supervisors Report.
  - `URL_REPORTS` = AOT RequisitionClaimsInvoices 2025, AOT MonitoringReporting 2025.
  - `ANNUAL_REPORTS` = the 3 Score Sheet Reports + FAIN Report (GUIDs in API-SPEC D-22).
  - `parse_kendo_grid(html) -> (headers, rows, total)`, where each row gains `"Document URL"` (absolute) when its cell holds a `documentGUID` anchor, `""` otherwise.
  - `FAIN_DROP_COLUMNS = {"UEI/DUNS Number", "STARS Vendor Number", "Vision Vendor ID"}`, applied in `scrape_report` before returning.

- [ ] **Step 1: Write the failing tests.**

```python
def test_org_details_report_is_never_scraped(m):
    names = {n for _, n in m.CYCLE_REPORTS + m.URL_REPORTS + m.ANNUAL_REPORTS}
    assert "Organization Details Report" not in names

def test_no_absolute_user_paths(m):
    src = (m.V3_ROOT / "scripts" / "master_scrape_v3.py").read_text(encoding="utf-8")
    assert "C:\\Users" not in src and "SHSO\\scripts" not in src

def test_grid_keeps_document_links(m, fixture):
    _, rows, total = m.parse_kendo_grid(fixture("aot_invoices_grid.html"))
    assert total == 2
    assert rows[0]["Document URL"].startswith("https://grants.vermont.gov/DocumentFramework?documentGUID=")

def test_aot_monitoring_columns_are_aligned(m):
    row = {"Report Number": "EDUC-QTR2-2025-X-00048", "Organization": "Progress Report Complete",
           "Status": "2025"}
    with pytest.raises(ValueError, match="column"):
        m.check_aot_alignment("AOT MonitoringReporting 2025", [row])
```

- [ ] **Step 2: Run** `py -m pytest v3/tests/test_reports.py -q`. Expected: 4 FAIL.
- [ ] **Step 3: Implement.**
  - Relative paths. Move the legacy file's read location to `LEGACY_JSON`; copy it there by hand once (git-ignored).
  - Split `REPORTS` into the three lists. `run_stage_a` takes the list to run.
  - Make `parse_kendo_grid` capture the first `a[href*=documentGUID]` per row.
  - Add `check_aot_alignment(name: str, rows: list[dict]) -> None`. It raises `ValueError("… column …")` when an AOT row's `Status` value is a 4-digit year or its `Organization` value starts with `Progress Report` / `Invoice` / `Payment`. `scrape_report` calls it for `URL_REPORTS`.
  - Stage G loses every `PROD_DIR` read except legacy. Tasks 6 and 11 replace those inputs, so until Task 11 Stage G is expected to publish fewer records.
- [ ] **Step 4: Run** `py -m pytest v3/tests -q`. Expected: all pass.
- [ ] **Step 5: Live check (operator logged in).** Run `py v3/scripts/master_scrape_v3.py --cdp --stages a`. Expected: 4 cycle reports + 2 URL reports written, no Organization Details CSV, the AOT CSVs have a filled `Document URL` column, and the alignment check passes. If the alignment check fails on live data, fix the column mapping in `parse_kendo_grid` (headers may need reading from `th[data-field]`) and re-run.
- [ ] **Step 6: Delete the stale `v3/data/Organization Details Report.csv`** (sensitive, no longer produced).
- [ ] **Step 7: Commit.** `git commit -am "v3: relative paths, report lists, keep grid links, drop Organization Details"`

---

### Task 3: Document parsers (pure)

**Files:**
- Modify: `master_scrape_v3.py`, new banner `DOCUMENT PARSERS`
- Test: `v3/tests/test_parsers.py`

**Interfaces:**
- Produces:
  - `parse_mod_summary(html) -> {"doc": str, "blocks": [{"saved": str, "fields": [{"name","value","f","r","s","p"}]}]}`. `saved` is the text after `On:` preceding each table; `value` is Version B (3rd cell).
  - `parse_status_history(html) -> {"doc": str, "steps": [{"seq": int, "status": str, "at": str, "person": str, "notes": str}]}`, read from `table#DocumentProcessStepList`.
  - `count_attachments(html) -> {"doc": str, "count": int}`. Counts data rows only.
  - `parse_org_page(html) -> {"name","phone","address","address2","city","zip"}`.
  - `parse_insurance(html) -> {"year": str, "policies": [{"type","amount","effective","expires"}]}`. Types: `Each_Occurence, General_Aggregate, Products, Personal, Auto, WC`. Never reads the file inputs.
  - `fields_to_dict(blocks) -> dict[str, str | list[str]]`. Repeated names (rows `r` > 1) become lists in `r` order.

- [ ] **Step 1: Write the failing tests** (one per parser) with the fixture's exact fake values.

```python
def test_status_history(m, fixture):
    h = m.parse_status_history(fixture("status_history.html"))
    assert [s["status"] for s in h["steps"]][-1] == "Payment Processed"
    assert h["steps"][3] == {"seq": 4, "status": "Program Administrator In Review",
                             "at": "9/28/2026 2:55:39 PM", "person": "Test Admin", "notes": ""}

def test_qtr_measures(m, fixture):
    d = m.fields_to_dict(m.parse_mod_summary(fixture("modsum_qtr_educ.html"))["blocks"])
    assert d["CurrentTotal"] == ["710", "54", "8"]

def test_attachments_count_only(m, fixture):
    assert m.count_attachments(fixture("attachments.html"))["count"] == 3

def test_insurance_dates(m, fixture):
    ins = m.parse_insurance(fixture("insurance.html"))
    assert {"type": "Auto", "amount": "1,000,000.00", "effective": "07/01/2026",
            "expires": "07/01/2027"} in ins["policies"]
```

Also `test_mod_summary_blocks` (block count, first `saved`) and `test_org_page`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement the six functions.**
- [ ] **Step 4: Run** `py -m pytest v3/tests -q`. Expected: all pass, including Task 3.
- [ ] **Step 5: Commit.** `git commit -am "v3: pure parsers for modification summary, status history, attachments, org, insurance"`

---

### Task 4: Sensitive-field filter

**Files:**
- Modify: `master_scrape_v3.py`, new banner `SENSITIVE FILTER`
- Test: `v3/tests/test_sensitive.py`

**Interfaces:**
- Produces: `drop_sensitive(blocks: list[dict]) -> list[dict]`, where blocks have the Task 3 shape `{"saved": str, "fields": [{"name","value","f","r","s","p"}]}`. Also `SENSITIVE_NAME_RE` (case-insensitive, matches `UEI|EUI|EIN|FEIN|DUNS|Vendor`).

Rules:
1. Drop any field whose name matches `SENSITIVE_NAME_RE`.
2. In any block containing a field named `HourlyRate`, keep **only** fields whose name contains `Total` or starts with `lbl`. That drops `Name`, `Title`, `HourlyRate`, `HourWorkedprWeek`, `WeeksperYear`, `FICA`, `WorkersComp` and the like.

- [ ] **Step 1: Write the failing tests.**

```python
def test_drops_identifiers_and_salary_people(m, fixture):
    blocks = m.drop_sensitive(m.parse_mod_summary(fixture("modsum_grant.html"))["blocks"])
    names = {f["name"] for b in blocks for f in b["fields"]}
    assert not names & {"txtUEINumber", "Name", "Title", "HourlyRate", "FICA"}
    assert "lblFedSalaries" in names

def test_invoice_uei_dropped_buckets_kept(m, fixture):
    blocks = m.drop_sensitive(m.parse_mod_summary(fixture("modsum_invoice_ee.html"))["blocks"])
    names = {f["name"] for b in blocks for f in b["fields"]}
    assert "EUINumber" not in names and "AdjBgtSalariesDUI" in names
```

- [ ] **Step 2: Run.** Expected: FAIL (`drop_sensitive` not defined).
- [ ] **Step 3: Implement `drop_sensitive`.**
- [ ] **Step 4: Run** `py -m pytest v3/tests/test_sensitive.py -q`. Expected: pass.
- [ ] **Step 5: Commit.** `git commit -am "v3: drop sensitive fields at read time"`

---

### Task 5: Document fetch with the name check

**Files:**
- Modify: `master_scrape_v3.py`, new banner `DOCUMENT FETCH` (folds in `SHSO/scripts/_probe/hist_cdp.py` and `fr_cdp.py` logic)
- Test: `v3/tests/test_fetch.py`

**Interfaces:**
- Consumes: Task 3 parsers, Task 4 `drop_sensitive`.
- Produces:
  - `class SessionExpired(Exception)`.
  - `async fetch_document(page, number: str, url: str, parts: set[str]) -> dict | None`. `parts` ⊆ `{"full", "history"}`; `"full"` = Modification Summary + attachment count.
    - Opens `url`, then each session-scoped page in turn, checking the document name on each.
    - Returns `{"number", "url", "pulled_at": iso, "fields": dict, "blocks": list, "history": list, "attachments": int}` with only the requested parts filled.
    - On a name mismatch: retry the whole document once, then return `None`.
    - Raises `SessionExpired` if any response URL contains `IGXLogin`.
  - `async fetch_org(page, org_guid: str) -> dict` returns `{"org": parse_org_page(...), "insurance": parse_insurance(...)}`. Insurance URL from API-SPEC D-23 with `keyID=org_guid`.

Test with a fake `page` whose `goto(url)` sets `content()` from a dict of url → fixture.
- [ ] **Step 1: Write the failing tests.**
  - `test_mismatch_discarded_after_retry`: the fake always serves another document's name. Expect `None`, and `goto` called twice on the landing URL.
  - `test_login_redirect_raises`: the fake's `url` becomes `…/IGXLogin…`. Expect `SessionExpired`.
  - `test_full_and_history`: expect `attachments == 3`, history length 6, and no `EUINumber` in `fields`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Use `page.goto` + `asyncio.sleep(1.5)` settle (as in the probes) with `PAGE_TIMEOUT`.
- [ ] **Step 4: Run.** Expected: pass.
- [ ] **Step 5: Live check.** Run `py v3/scripts/master_scrape_v3.py --cdp --probe-doc <Rutland GR2007 landing URL>`; add `--probe-doc` as a debug flag that prints a summary only. Expected: 39 history steps; blocks ≈ 21; no salary names printed.
- [ ] **Step 6: Commit.** `git commit -am "v3: document fetch with session-context check"`

---

### Task 6: Document store and organization store

**Files:**
- Modify: `master_scrape_v3.py`, new banner `DOCUMENT STORE`
- Test: `v3/tests/test_store.py`

**Interfaces:**
- Produces:
  - `DOC_STORE = OUTPUT_DIR / "doc_store.json"`, `ORG_STORE = OUTPUT_DIR / "org_store.json"`.
  - `load_store(path) -> dict`, and `save_store(path, store) -> None` (atomic tmp + `os.replace`; refuses to write if the new store has fewer keys than the file on disk, raising `ValueError("store would shrink")`).
  - `upsert_doc(store, guid: str, kind: str, number: str, status: str, fetched: dict | None) -> None`.
    - Keyed on lower-cased GUID.
    - Keeps `number_history: list[str]`.
    - Sets `status`, `status_seen_at`.
    - Merges fetched parts over the old ones without dropping parts that were not re-fetched.
    - `frozen = status in DONE_STATES[kind]` and the history has been captured.
  - `guid_from_url(url) -> str`.
  - `DONE_STATES = {"grant": {...}, "invoice": {"Payment Processed"}, "qtr": {"Progress Report Complete"}}`.

- [ ] **Step 1: Write the failing tests.**
  - `test_rename_keeps_one_record`: upsert the same GUID as `…-00003`, then `…-00003-GR2007`, then `…-GR2007-1`. Expect 1 key, `number` is the last one, `number_history` has length 3.
  - `test_refetch_keeps_unrequested_parts`: `history` survives a `full`-only refetch.
  - `test_store_never_shrinks`.
  - `test_frozen_on_done_with_history`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: pass.
- [ ] **Step 5: Commit.** `git commit -am "v3: GUID-keyed document and org stores"`

---

### Task 7: Pull rules

**Files:**
- Modify: `master_scrape_v3.py`, new banner `PULL RULES`
- Test: `v3/tests/test_rules_pull.py`

**Interfaces:**
- Produces:
  - `STATUS_RANK = {"invoice": {...}, "qtr": {...}}`. Invoice: In Process 0, Modifications Required 0, Submitted 1, Program Coordinator In Review 2, Program Administrator In Review 3, Accounts Payable Processing 4, Payment Processed 5. QTR: In Process 0, Modifications Required 0, Submitted 1, in Review 2, Complete 3. Match statuses case-insensitively; an unknown status raises `ValueError`.
  - `decide_pull(kind: str, prior: dict | None, status: str, renamed: bool = False) -> set[str]`. Returns ⊆ `{"full", "history"}`. `prior` is the store record or `None`; it carries `status` and `following`.
  - `mark_following(record, kind, status) -> None` sets `following=True` on a regression and clears it at the done state.

Rules (API-SPEC "Pull rules"):

| kind | situation | result |
|---|---|---|
| invoice/qtr | new, rank 0 | `set()` |
| invoice/qtr | new, rank ≥ 1, not done | `{"full"}` |
| invoice/qtr | rank rises into 1 (submitted / resubmitted) | `{"full"}` |
| invoice/qtr | forward move at rank ≥ 2 and not `following` | `set()` |
| invoice/qtr | rank falls (regression) | `{"full"}` and following |
| invoice/qtr | any change while `following` | `{"full"}` |
| invoice/qtr | reaches the done state, or new and already done | `{"full", "history"}` if never fully pulled, else `{"history"}` |
| grant | any status change, or new | `{"history"}` |
| grant | becomes `Agreement Executed`, `renamed`, or new | `{"history", "full"}` |
| any | frozen | `set()` |

- [ ] **Step 1: Write the failing tests** as one parametrised test over the table, plus `test_unknown_status_raises`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: pass.
- [ ] **Step 5: Commit.** `git commit -am "v3: status-driven pull rules"`

---

### Task 8: Change log

**Files:**
- Modify: `master_scrape_v3.py`, new banner `CHANGE LOG` (extends C2)
- Test: `v3/tests/test_changelog.py`

**Interfaces:**
- Consumes: `compute_change_plan` (existing).
- Produces:
  - `CHANGE_LOG = OUTPUT_DIR / "change_log.jsonl"`.
  - `change_events(source: str, current_rows, prior_rows, key: str, window: tuple[str, str]) -> list[dict]`. One event per changed field: `{"source","id","kind","field","old","new","from","to"}`, plus `{"field": "__new__"}` for new rows. Excludes `Days In Current Status` / `Days in Status`.
  - `append_events(events) -> int` (append-only).
  - `last_cycle_at() -> str | None` comes from `cycle_status.json`; `from` is that time, or `"unknown"` on the first run.

- [ ] **Step 1: Write the failing tests.**
  - `test_status_change_event`: a row's Status changes. Expect 1 event with old/new and the window.
  - `test_days_column_ignored`.
  - `test_new_row_event`.
  - `test_append_only`: two appends → the file has both.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: pass.
- [ ] **Step 5: Commit.** `git commit -am "v3: append-only change log with 30-minute windows"`

---

### Task 9: The 30-minute cycle

**Files:**
- Modify: `master_scrape_v3.py`, new banner `CYCLE`, plus `main()` flags `--cycle`, `--force` (ignore the hours window)
- Test: `v3/tests/test_cycle.py`

**Interfaces:**
- Consumes: Tasks 2 and 4–8; existing `run_stage_b`, `scrape_report`, `compute_change_plan`.
- Produces:
  - `CYCLE_STATUS = OUTPUT_DIR / "cycle_status.json"`, shaped `{"state": "ok"|"quiet"|"session_expired"|"failed"|"outside_hours", "last_attempt", "last_success", "message", "pulled": int, "pending": [guid]}`.
  - `in_run_window(now: datetime) -> bool` is True Mon–Fri 07:00–17:00 local.
  - `async run_cycle(page, now: datetime) -> dict`.

Steps inside `run_cycle`, in order:
1. Check the session (GET `/Dashboard?InMobile=False`; `IGXLogin` → `SessionExpired`).
2. Run `CYCLE_REPORTS` + `run_stage_b`.
3. Diff each against `snapshots/<name>.csv` → `change_events`.
4. For each Application Status Report row that is new or changed, use `decide_pull`.
5. Only if some invoice needs a pull, scrape the AOT invoice report (URL lookup by number). Same for QTRs. Grants use `grant_register.csv` `Landing Page`.
6. `fetch_document` each; `None` adds to `pending` (retried next cycle).
7. A new `Org GUID` triggers `fetch_org`. Also re-fetch insurance for the **one** organization whose `insurance_checked_at` is oldest, when that is more than 7 days ago. That keeps the warnings fresh for about one extra request per cycle.
8. Upsert the stores.
9. Stage G publish.
10. Only on publish success: copy the reports to `snapshots/`, append events, write status `ok` or `quiet`.

On `SessionExpired` or any exception: write status, **no publish, no snapshot advance**, exit code 2 (session) or 1 (failure).

Also save `pending` from the last status into the next cycle's pull set.

- [ ] **Step 1: Write the failing tests** (fake page plus monkeypatched report scrapers returning fixture rows).
  - `test_quiet_cycle_publishes_nothing_new`: identical snapshots → state `quiet`, `fetch_document` not called.
  - `test_session_expired_mid_cycle_no_publish`: `fetch_document` raises `SessionExpired` → no `publish` call, snapshots unchanged, state `session_expired`.
  - `test_invoice_submitted_triggers_full_pull_only_for_that_invoice`.
  - `test_outside_hours_skips` (`in_run_window` Saturday 10:00 → False; weekday 06:59 → False; 17:01 → False).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: pass.
- [ ] **Step 5: Live check.** `py v3/scripts/master_scrape_v3.py --cdp --cycle --force`, run twice. Expected: the second run is `quiet` in about 1 minute.
- [ ] **Step 6: Commit.** `git commit -am "v3: 30-minute change-driven cycle"`

---

### Task 10: First deep pass (resumable)

**Files:**
- Modify: `master_scrape_v3.py`, new banner `DEEP PASS`, `main()` flag `--deep`
- Test: `v3/tests/test_deep.py`

**Interfaces:**
- Produces: `async run_deep(page, limit: int | None = None) -> dict`.
  - Builds the full document list: register (grants) + both AOT reports (invoices and QTRs, with `Document URL`).
  - Skips any GUID already in the store with `full` captured (and `history` when done).
  - Pulls `{"full", "history"}` for everything else.
  - Saves the store every 25 documents.
  - Pulls every organization once.
  - Runs `ANNUAL_REPORTS` once. `--annual` re-runs only them, for the next fiscal-year review.
  - Ends with Stage G publish and snapshots, as a cycle does.
  - `--deep --limit N` for a trial run.

- [ ] **Step 1: Write the failing test** `test_resume_skips_stored`: a store pre-filled with 2 of 3 documents → `fetch_document` called once.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: pass.
- [ ] **Step 5: Trial.** Run `--cdp --deep --limit 10`. Expected: 10 documents stored, no salary names in `doc_store.json` (`py -I -c "import json;s=open('v3/data/doc_store.json',encoding='utf-8').read();print('HourlyRate' in s, 'UEINumber' in s)"` → `False False`).
- [ ] **Step 6: Full run, overnight, operator present for login.** Expected: ~1,930 documents, `cycle_status.state == "ok"`.
- [ ] **Step 7: Commit** (code only). `git commit -am "v3: resumable first deep pass"`

---

### Task 11: Stage G builds from the store (the dataset contract)

**Files:**
- Modify: `master_scrape_v3.py` `run_stage_g` and helpers (L2285–2390), `attach_reimbursements`, `compute_submitters`, `compute_lifecycle`
- Test: `v3/tests/test_stage_g.py`
- Create: `v3/docs/DATASET-CONTRACT.md` (Plan 2 designs against this)

**Interfaces:**
- Consumes: the stores, the reports.
- Produces: the published JSON, with `"schema": 2`. Top-level keys:
  - `generated`
  - `cycle` (copy of `cycle_status`)
  - `grants` (register + store: GUID, numbers, status, contacts from the Application Status Report, `history`, budget fields, scores, agreement amounts, `org_guid`)
  - `invoices` (status, period, parent GUID, `buckets` per category `{bgt, adj, prior, current, balance, payment}` with OP/DUI/DD for EE, `comments`, `submitted_by`, `attachments`, `history`)
  - `qtrs` (`measures: [{goal, previous, this_quarter, current_total, type, comment}]` or raw `fields` for DRE/EE, `history`)
  - `orgs` (name, address, county, insurance)
  - `financial`, `supervisors`, `scores`, `fain` (no vendor columns)
  - `legacy`
  - `changes` (last 90 days of `change_log.jsonl`)

`DATASET-CONTRACT.md` lists every key, type and source.

- [ ] **Step 1: Write the failing tests.**
  - `test_contract_keys`: build from a tiny synthetic store → the exact top-level key set above.
  - `test_no_prod_dir_reads`: monkeypatch `Path.read_text`/`open` to fail on any path outside `V3_ROOT` → Stage G still succeeds.
  - `test_invoice_buckets_ee`: `adj` of DUI salaries = `-200.0`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Reuse the existing helpers where they still fit. Create `v3/data/county_lookup.csv` (`city,zip,county`: every Vermont town in the organizations' addresses → one of 14 counties; state agencies → `Statewide`) and map each organization through it. Unmatched → `Unknown`, listed in the Stage G log.
- [ ] **Step 4: Run.** Expected: pass.
- [ ] **Step 5: Live.** Run `--stages g` after the deep pass. Expected: record counts printed, manifest updated, no file under `SHSO/scripts` opened.
- [ ] **Step 6: Commit.** `git commit -am "v3: Stage G builds from stores; dataset contract v2"`

---

### Task 12: Business rules (due dates, holds, insurance, awaiting payment)

**Files:**
- Modify: `master_scrape_v3.py`, new banner `BUSINESS RULES`, called from Stage G into a `compliance` key
- Test: `v3/tests/test_rules_business.py`

**Interfaces:**
- Produces:
  - `invoice_due(period_end: date, executed_at: date | None, freezes: list[tuple[date, date | None]]) -> date | None`.
    - `None` if not executed, or if frozen and not yet lifted.
    - Normally the 7th of the month after `period_end`.
    - If the period ended before execution: `executed_at + 30 days`.
    - If the due date fell inside a freeze: the next 7th on or after the freeze end (no grace, "resume right away").
  - `qtr_due(quarter_end, executed_at, freezes) -> date | None`, same rules (the 7th after the quarter's last month).
  - `freezes_from_history(steps) -> list[tuple[date, date | None]]`: each `Amendment Request In Process` → the next `Agreement Executed`.
  - `held_days(steps, today) -> int`: days since the last `… Modifications Required` without a later submit. A sent-back item is due the next day.
  - `insurance_tier(expires: date, today: date) -> str | None`: `"expired"` < 0, `"7"` ≤ 7, `"15"` ≤ 15, `"30"` ≤ 30, `"45"` ≤ 45, else `None`.
  - `cycle_times(steps) -> {"started", "submitted", "executed", "days_submit_to_execute"}` — first `Application in Process`, first `Application Submitted`, first `Agreement Executed` (Rutland GR2007: 5/30/2025, 6/18/2025, 1/5/2026 → 201 days).
  - `is_awaiting_payment(status) -> bool`: rank ≥ PA (3) and not done (fixes D-18).
  - `compliance` key: lists of `{kind, guid, number, org, reason, since, due, days}` for `late`, `sent_back`, `waiting_shso` (PC/PA/AP/review), `delinquent`, `insurance`.

- [ ] **Step 1: Write the failing tests** with exact dates.
  - `invoice_due(Oct 31 2025, executed Jan 5 2026, [])` → `Feb 4 2026`.
  - `invoice_due(Jan 31 2026, Jan 5 2026, [])` → `Feb 7 2026`.
  - `invoice_due(Mar 31 2026, Jan 5 2026, [(Mar 27 2026, Jun 11 2026)])` → `Jul 7 2026`.
  - `invoice_due(Mar 31 2026, Jan 5 2026, [(Mar 27 2026, None)])` → `None`.
  - `qtr_due(Dec 31 2025, Oct 1 2025, [])` → `Jan 7 2026`.
  - `insurance_tier(Jul 1 2027, Jun 24 2027)` → `"7"`; `(…, May 20 2027)` → `"45"`; `(…, Jul 2 2027)` → `"expired"`.
  - `cycle_times` on the Rutland fixture steps → `days_submit_to_execute == 201`.
  - `is_awaiting_payment("Program Coordinator In Review")` → False; `("Accounts Payable Processing")` → True.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: pass.
- [ ] **Step 5: Commit.** `git commit -am "v3: due dates, amendment freeze, holds, insurance tiers, awaiting-payment fix"`

---

### Task 13: Login launcher, scheduler, and docs

**Files:**
- Create: `v3/scripts/session_launch.py`, `v3/scripts/run_cycle.bat`, `v3/scripts/ggm_cycle_task.xml`
- Modify: `context/progress-tracker.md`, `v3/docs/STATE-2026-08-26.md` → new `v3/docs/STATE-2026-11.md`, `v3/README.md`

**Interfaces:**
- `session_launch.py` = `session_manual.py` moved into v3, with relative profile dir `v3/scripts/_profile_user` (git-ignored).
  - ⚠ **Before changing the login behaviour, confirm with the operator.** Option (a): the script fills the fields from the keyring **and clicks Login**; the operator completes only the verification step. The script never touches the verification step.
- `run_cycle.bat` runs `py "%~dp0master_scrape_v3.py" --cdp --cycle`. Outside the window it exits 0 with state `outside_hours`.
- The Task Scheduler XML: every 30 minutes from 07:00, duration 10 hours, Mon–Fri, "run only when user is logged on", no wake.

- [ ] **Step 1: Verify the window guard.** Run `run_cycle.bat` on a weekend or with the clock outside the window. Expected: `cycle_status.state == "outside_hours"`, no browser touched.
- [ ] **Step 2: Import the task** (operator runs): `schtasks /Create /XML v3\scripts\ggm_cycle_task.xml /TN "GGM Cycle"`. Expected: `schtasks /Query /TN "GGM Cycle"` shows Ready.
- [ ] **Step 3: Observe one scheduled firing** during the window. Expected: a new `last_attempt` in `cycle_status.json`.
- [ ] **Step 4: Update docs.** New STATE file (stages, run loop, data on disk, known-open), progress tracker entry, README run instructions.
- [ ] **Step 5: Commit.** `git commit -am "v3: launcher, 30-minute schedule, state docs"`
