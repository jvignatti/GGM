# Handoff

> **Updated 2026-12-04.** Start from `context/progress-tracker.md` (top entry) and
> `v3/docs/REVIEW-2026-12-04.md` (review board findings and status) and `v3/docs/DECISIONS.md` (D-26..D-36).
> The run is now one command: `cd v3/scripts; py master_scrape_v3.py` (no options) after the GEARS
> session is open (`py session_launch.py`; login completed on the operator's instruction, D-35). Each run
> leaves a record in `v3/data/runs/`. Dashboard server: `v3\serve.bat` (starts `serve.py`, no-cache).
> **Waiting on JC (2026-12-04):** blocked-document re-check: (a) full (~1 h, two runs: GEARS logs out after
> ~40 min; progress now saved every 25 docs) or (b) a sample of 10 per run. Last check: 41 retried, all still
> blocked. Also open: R12 due-date source, F-15 Grantee Score, default fiscal year, Signal clean bonus,
> D-36 verification notice, `--links` re-read (D-30). Nothing is committed.
> The sections below describe 2026-12-02 and are kept for history.


> Generated: 2026-12-02 (EST)
> Project: GGM (Vermont SHSO grants monitor) — repo `C:\Users\JC\Desktop\SOV\SHSO\GGM\GGM`, work in `v3/`, branch `v3-forced-api`
> Session summary: five rounds of operator-driven improvements to the v3 dashboard and pipeline (per-person Settings, rules parity, VLCT, denied, QTR5, Needs-attention acknowledgements, timeliness grids, enforcement, funding map, GEARS links), two external reviews, a timed refresh run.

## Goal

Keep GGM v3 (pipeline `v3/scripts/master_scrape_v3.py` + static dashboard `v3/index.html` + `v3/views/*`)
accurate and useful for a few SHSO staff on a small internal server. The operator (JC) asks for features in
plain language, wants suggestions before big changes, and owns all commits/pushes. Next work: fix the
verified review findings (start with G-06, G-09, G-10, P1, G-01), finish the GEARS link verification, and
keep `context/progress-tracker.md` + docs current.

## Current State

**Working (verified 2026-12-01/02):**
- pytest **156 pass** (`cd v3; py -m pytest -q`); dashboard check **65/65, 0 JS errors**
  (`py tests/dashboard_check.py http://127.0.0.1:8765/ <out_dir>`, needs the server up).
- Browser rules == pipeline: `GGM.rules.apply` (views/settings.js) reproduces `build_compliance()` due dates
  and all five Needs-attention lists exactly at default settings (checked with a node parity script on the
  2026-11-09/11/30 datasets; denied must be *included* for parity because the pipeline keeps them).
- Settings (sidebar → You → Settings): per-browser localStorage `ggm_settings_v1` (only diffs stored),
  export/import JSON (settings + SHSO scores + acknowledgements), reset; "What is counted": include denied
  (default off), QTR5 required (default on). Header chip "Custom settings · N"; PDF/Word exports stamped.
- Needs attention: never-created required documents are late (`reason: "not in GEARS"`), every item has
  `key` + `fy`; Acknowledge/Disregard (reason required to disregard) + Undo; fiscal years can be marked
  completed (`ggm_attention_v1`) → items move to "FY closed". Scores/Signals unaffected.
- VLCT: `Yes_VLCT` checkbox read per org (`insurance.vlct`); VLCT orgs never get insurance notices; VLCT and
  denied-only orgs are not re-read; denied docs never in the weekly blocked retry.
- Organizations page: Invoice timeliness (per grant × month, Ext column when present) and QTR timeliness
  (per grant × Q1–Q4 + Final); ✓ submitted, 3 px yellow dot = something to know (hover), ◷ not due, ! late.
- Enforcement: Organization/Grant switch, EE/DRE filter (DRE has its own measures), click row → months+YTD+trend.
- Funding map (Analysis → Funding map): `views/vt_geo.js` (public Census, built by `scripts/build_vt_geo.py`).
- Project-title fallback (agreement `GrantTitle`) → no "—" in the Directory project column.
- Directory keyboard: ↑↓ select, Enter open, ←→ page/grant, Esc back, / search, ? help.
- Word report: per-grant counts summed (no cross-grant masking), names the missing grant+period, QTR5 counted,
  Ext noted (not scored), FAIN award fallback for GEARS-blocked agreements (adapter).

**Not verified / open:**
- **Scoring Sheet & Grant Agreement links** — operator reported both "not working". Changes made: labels per
  v2 (`FORM_LINK_RULES` in master_scrape_v3.py: DRE "Scoring Sheet - DRE", EE/DRE "Applicant Narrative…"),
  agreement file = agreement-named GetFile else first GetFile (v2 rule). The stored links in the doc store
  were read with the OLD rules (88 agreement files, 155 scoring sheets). Needs: live click-vs-direct test and
  `py master_scrape_v3.py --links` re-run (re-reads all ~171 grant landing pages, ~10 min, read-only).
- Review findings G-01..G-15 and P1..P10 — documented, **none fixed** (see `v3/docs/REVIEW-2026-12-01.md`).
- Timed refresh 2026-12-02: see "Refresh timing" below.

## Files in Play

| File | Why It Matters |
|------|---------------|
| `v3/scripts/master_scrape_v3.py` | pipeline; `build_compliance` (missing docs, key/fy, elimination), `parse_form_links`/`run_links`/`--links`, `parse_insurance` (vlct), `org_needs_no_refresh`, `blocked_due` |
| `v3/views/settings.js` | DEFAULTS/FIELDS/validate/storage, `GGM.rules.apply` (JS port of build_compliance + denied filter + parent fallback/elimination + title fallback), `GGM.attention` |
| `v3/views/settings.html` | Settings page, preview, How it works, Fiscal years card |
| `v3/views/directory.html` | Grant Directory: Signal, Grantee Score, Word report (`rpOrgMetrics`), QTR_REQ, links (`lbtn`/`heroLink`/data-form opener), Ext column, keyboard |
| `v3/views/overview.html` | Summary/Orgs (timeliness grids, `tcell`), Grants, Enforcement, Funding map (`mapView`) |
| `v3/views/quality.html` | Needs attention (`compliance()`, ack/disregard, FY chips), What GGM holds |
| `v3/views/v2adapter.js` | schema-2 → Directory rows; FAIN award fallback; grant `links` → URL fields |
| `v3/index.html` | shell: menu (14 sections), custom-settings chip, `ggmSettingsChanged`, iframe focus |
| `v3/views/vt_geo.js`, `v3/scripts/build_vt_geo.py` | map geometry (static) and its builder |
| `v3/tests/dashboard_check.py`, `test_parsers.py`, `test_rules_business.py` | checks/tests added this session |
| `v3/docs/DATASET-CONTRACT.md` | compliance fields (key, fy, missing docs), `insurance.vlct`, `grants[].links`, dashboard override |
| `v3/docs/REVIEW-2026-12-01.md` | **all review findings, verified, with recommended order** |
| `context/progress-tracker.md`, `context/architecture.md` (INV-5 rewritten) | project state |

## What Has Been Tried (and Why It Failed)

### Linking GEARS sub-forms directly
- **What:** link Project Details / Indirect Costs / Scoring Sheet form URLs.
- **Why it failed:** a `DocumentForm?omnGUID&pgeGUID` URL names the FORM, not the grant; GEARS shows the
  session's last-opened document (vendor defect). Linking everything to the landing page instead was
  rejected by the operator as useless. **Working approach (live-verified on Indirect Costs, 2 EE grants):**
  open the landing page, then the form in the same tab (`data-form`/`data-landing`, one `ggm_gears` window,
  3 s delay). Agreement file (`/IGXUtility/GetFile?f=`) is directly addressable.
### Opening new tabs in the GEARS CDP browser
- **Why it failed:** `context.new_page()` + `goto` times out repeatedly; use the EXISTING tab
  (`[p for p in ctx.pages if "grants.vermont.gov" in p.url][0]`), as the pipeline does.
### Scripted edits via `py -c "..."` / heredocs
- **Why it failed:** bash `$("#main")` inside double quotes ran command substitution; `\\b` in Python
  non-raw strings became backspace (0x08) in the file. Use the Write/Edit tools or files for code snippets;
  check `grep -c $'\x08'` after scripted edits.
### Treating the Word report's "40/30/30" as a bug
- It is correct: the report has its own scoring model, separate from the Grantee Score.

## Current Best Theory

- Scoring Sheet: likely fine with the landing-then-form opener once links are re-read with v2 labels; if a
  form still opens the wrong/blank page, compare `page.url` after *clicking* the sidebar link vs the stored
  href (v2 recorded the post-click URL) — test script pattern: `scratchpad/sstest.py` (recreate).
- Highest-value fixes (all small, verified on data): G-06 Directory `getFinancialSummary` omits
  `Monthly Extra` (DMV LU0242 $15,203 vs $15,965); G-09 Enforcement "Reports" counts Supervisors rows
  (555/689 invoices have several) → count distinct `Document Name`; G-10 comma numbers via `parseFloat`.

## Next Steps

1. Ask the operator which findings to fix (they said "document and report"; do not fix unasked).
2. If GEARS is logged in: run the Scoring Sheet click-vs-direct test on EE/DRE/EDUC landing pages (existing
   tab only), then `cd v3/scripts; py master_scrape_v3.py --links`, then re-check `grants[].links` coverage.
3. Fix in order (when approved): G-06 → G-09/G-10 → P1 (`publish_dataset`: unique file per run, manifest
   only on success) → G-01 (tooltip escaping in overview.html/quality.html) → G-04/G-05/G-08.
4. After any change: `py -m pytest -q`, dashboard check, and the parity check (node: load
   `views/settings.js` in a vm, `GGM.rules.apply(d, settings.merge({scope:{includeDenied:1}}), today=build date)`,
   compare `d.compliance` and every `due` to the published dataset).
5. Update `context/progress-tracker.md` and the relevant doc after each change.

## Key Constraints

- **Never commit or push** (operator owns git). Never put tool/session identifiers anywhere.
- Documents go in the project folder, never online.
- Data is sensitive state financial data: never send datasets/stores to external services. External reviews
  used a code-only snapshot with contact details redacted.
- GEARS is read-only: navigate and read; never submit, save or download into the repo. The operator logs in
  (`cd v3/scripts; py session_launch.py`, CDP 9222); sessions expire after a while.
- Refresh cycles run only Mon–Fri 07:00–17:00 unless `--force`.
- Serve the dashboard from `v3/`: `py -m http.server 8765 --bind 127.0.0.1` (or `v3\serve.bat`).
- Operator rules from this session: VLCT checkbox alone exempts insurance; denied applications excluded
  everywhere by default; QTR5 required by default; Ext invoices shown but never penalized; FY closed only
  when the operator marks it; settings/acks are per browser.
- A grantee's personal email sits in `v3/docs/SCRAPER-AUDIT-2026-08-25.md` (+ test_v2 copy) — operator not
  yet asked whether to remove.

## Refresh timing (2026-12-02)

`py master_scrape_v3.py --cycle` at 09:24 EST: **389 s (6.5 min) end to end, exit 0**, state `ok`,
pulled 10 changed documents, 490 change events, 0 pending; published `api/ggm_data_2026-12-02.json`
(177 grants, 1,319 invoices, 526 QTRs). The weekly blocked retry tried 5 documents (all still blocked by the
GEARS Modification Summary error). Parity on the new dataset: exact (late 110, waiting 6, insurance 19).
Time per stage was NOT measured; likely most of it is the cycle's full report pulls (Status Report,
Financial, Supervisors, AOT, register, each "page size = All") rather than the 10 document fetches —
add per-stage timestamps to `run_cycle` before optimizing. Note `changes` in a published dataset lags one cycle (events are appended after publish).

## Memory Pointers

- Memory files: `reference_gears_url_addressability.md` (updated: landing-then-form works),
  `project_v3_pipeline_state.md`, `feedback_git_workflow.md`, `feedback_working_style.md`.
- Searches worth re-running: `GGM settings parity build_compliance`, `GEARS form link landing page`,
  `GGM review findings`.
