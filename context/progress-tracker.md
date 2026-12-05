# Progress Tracker

---

## 2026-12-04: review board, fixes, one-script run, run log (uncommitted)

- **Operator fixes:** tooltip fixed at 340 px at every position (flips at window edges, larger text);
  Funding map scrolls the selected organization's card into view and its tooltips render apostrophes;
  Blocked invoices page handles Ext invoices and links grants through GEARS only.
- **Review board** (two independent external reviews, code-only snapshot, no data, PII checked absent):
  36 findings, 27 fixed, 4 need operator decisions, 5 deferred — `v3/docs/REVIEW-2026-12-04.md`.
  Live impact found: Berlin Sep invoice hidden in the Directory (joined grant link), 6 unsigned
  applications labelled as amendments, Spending-by-month missing Ext. Money block: claimed is never an
  invented 0, federal share only, known invoice subtotal kept, -1 Financial Report rows joined.
- **D-31/D-32/D-33 built:** `py master_scrape_v3.py` with no options is the whole on-demand job; every
  run writes `v3/data/runs/<id>.json` + `runs.log` (git-ignored); insurance: all organizations monthly,
  near-expiry daily; every unlinked report re-checked each run; cycle status written before the build;
  pending documents hold the manifest; publishing reserves its file atomically.
- **Golden rule cleanup:** AI-tool names removed from REVIEW-2026-12-01, this tracker, HANDOFF and
  DECISIONS; run log records no git, tool or session identifier.
- Verified: pytest 182 (incl. Python ↔ browser parity via Node), dashboard check 65/65, live parity
  exact, run `run-20261204T065644Z` (13 pulled, 53 changes, 1 relinked, 5 orgs, published).
- **Later 2026-12-04:** blocked documents: 135 of 166 last tried 2026-11-08 (5-per-run cap); cap removed
  (D-34). Run `run-20261204T172649Z` retried 41 -- all still blocked -- then failed when the GEARS browser
  closed (28 min in); nothing published; its progress was lost because the update run saved only at the
  end -> now saves every 25 documents and on exit. Dashboard server: `serve.bat` starts `serve.py`
  (http.server + `Cache-Control: no-cache`, 127.0.0.1 only) so browsers never keep an old page.
- **Run `run-20261204T212137Z` (16:21–17:01 EST, ok):** first try 16:19 failed on a slow SHSO Financial
  Report (timed out twice); the retry succeeded. Pulled 138, 38 changes, published
  `ggm_data_2026-12-04_170113.json`. GEARS unblocked 81 of 158 blocked invoices (AOT TRCC 28, VDH 33,
  Milton 11, RCPS 9); 57 retried still blocked; 77 invoices + 8 DMV LU grants remain blocked (60 are FY2025).
  Needs attention: waiting on SHSO 3 -> 0 (VDH Ext invoices paid), money review 26 -> 25 (MU0459-1 readable).
- **Run `run-20261204T232102Z` (18:21 EST, ok):** one-off retry of the 22 blocked documents not tried today
  (retry wait lowered to 1 day for this run only, from a wrapper; script unchanged). 17 now read (4 DMV FY2026
  LU grants, 13 FY2026 invoices). Still blocked: 64 invoices + 4 DMV FY2025 LU grants, all tested 2026-12-04;
  64 of 68 are FY2025. List: `v3/docs/GEARS-MODSUM-ERROR-PENDING-2026-12-04.csv` (latest + 2026-11-03 error IDs).
- **Navigation + filter (operator 2026-12-04):** Grants & invoices has ‹ Prev / Next › ("n of N") in the
  grant header and ←/→ (↑/↓) keys, walking the filtered list (`grantList`/`stepGrant`, quality.html).
  Organizations has ONE program filter for the whole section (table + invoice grid + QTR grid; `st.orgProg`,
  `st.heatProg` removed) -- replaces the 2026-12-02 "grids keep their own filter". Dashboard check 66/66
  (new nav check; Milton blocked check moved to FY2025), pytest 182.
- **D-34 frequency fixed:** blocked documents retried on EVERY run (`BLOCKED_RETRY_DAYS = 0`); the weekly
  wait kept TRCC-INV-Jun-2026-VDH-00230 (cleared during the day) showing blocked. Test added (pytest 183).
  Run `run-20261205T004956Z` (19:49 EST, ok): 68 retried, 4 cleared, published `ggm_data_2026-12-04_201239.json`.
  **Blocked now = FY2025 only:** 60 invoices = every invoice of 5 grants (Milton GR1924, RCPS/Stafford GR1902,
  VDH MU0428, MU0429, MU0430; all Payment Processed, claimed from the Financial Report) + 4 DMV LU agreements
  (LU0234/35/36/38). FY2026: 0 blocked. CSV refreshed (64 rows, all tested this evening).
- **Open for JC:** D-36 verification notice; decisions R12 (due date source),
  F-15 (Grantee Score), default fiscal year, Signal clean bonus; `--links` re-read for D-30 file names.

## 2026-12-02 (afternoon): nothing guessed — grant money, report-to-grant links, agreement files (uncommitted)

Operator rules: never invent figures; link reports to grants only through GEARS; match is its own
amount and KPI (used across all organizations to meet the federal requirement).
- **Grant money** (`grant_money`, `grants[].money`): award, match committed, total project (agreement
  fields), **claimed = federal share on the grant's submitted invoices**, match provided (EE Cash+In-kind,
  EDUC/TRCC Hard+Soft), match required; Financial Report kept as a cross-check with flags. Found: the
  SHSO Financial Report doubles some funding lines (GR2030: 402 line under NH26402-122 and -123, each at
  2x → $240,214 vs $120,327.87 claimed; same on GR2000, GR2014, GR2022-1). EE `MatchAmt` is the required
  25 %, not match provided. Agreement fields consistent on 146 grants; Bennington GR1992 flagged.
- **Views**: Overview Summary (Claimed, Match provided tiles), Grants (match committed / provided / total
  project, ⚠ review), Organizations (Match provided), Money flow (amendment = "source not in GEARS", G-02);
  Directory financial panel (Claimed, Match committed/provided, Total project, Needs review box, monthly
  from invoices), Word report uses the same figures. Needs attention: new lists **Parent unknown** (32)
  and **Money review** (31).
- **Report-to-grant links**: no number-based fallback and no elimination (pipeline, `GGM.rules`,
  Overview); a grant resolves by every number it has had. Cycle re-reads candidate grants' side panels
  when a new report has no link; `--link-parents` one-time pass (30 reports, 32 grant pages, read-only).
- **Agreement files (G-11)**: GR "Grant Agreement" (+ "Grant Amendment"), MU "MOU" (+ "MOU Amendment"),
  LU internal; never the first file. Old-rule links (no file name) not published until `--links`.
- Also fixed: G-03 (FAIN commas), G-04 (QTR5 off hides existing QTR5), G-08 (no invented due date),
  Ext invoices get candidate grants.
- Verified: pytest 168, parity exact (7 lists + every due date), dashboard check 65/65 (Summary now
  8 tiles), browser check of GR2030 in Overview and Directory.
- Organizations grids: a period with no linked report but an unlinked one for the same program-org-FY
  shows "?" (exists, not linked yet), not "missing" (GR2005 Jul/Aug/Sep + QTR4; 32 cells). Regression
  from removing the Overview's number guess, caught by JC the same day.
- **Needs JC / GEARS login**: `py master_scrape_v3.py --link-parents` then `--links` (both read-only).
  Still open: G-05 (solved by linking), G-12, P4/P5/P10, G-07, G-13, G-15, P6, P9, P3, P2.

## 2026-12-02: review fixes G-06, G-09, G-10, P1, G-01 + Organizations program filter (uncommitted)

- **G-06** Directory spending now includes **Monthly Extra** (`getFinancialSummary`, directory.html); the
  monthly table shows an EXT column when a grant has one. LU0242: $15,203 → $15,965.38 (= Total Monthly).
- **G-09/G-10** Enforcement: "Reports" counts each invoice once (352 for FY2026, was one per Supervisors
  row); numbers parsed with `$`/`,` stripped.
- **P1** `publish_dataset`: each run writes its own `ggm_data_<date>_<HHMMSS>.json`; manifest moves only on
  success; rotation (newest 5) never deletes the manifest's file. Two new tests.
- **G-01** tooltips: `safeTip()` (overview.html, quality.html) escapes everything, then restores `<br>`/`<b>`.
- **Organizations · FY** table has its own program filter (All/EDUC/EE/DRE/TRCC, `st.orgProg`); the
  Invoice/QTR timeliness grids keep their own filter and are not affected by it.
- Housekeeping (approved by JC): deleted `api/ggm_data_2026-11-08/09/11/30.json` and
  `data/doc_store.before-person-scrub-2026-11-11.json` (held staff names); removed a grantee's personal
  email/phone from `SCRAPER-AUDIT-2026-08-25.md` (v3/docs and the test_v2 coming-next copy; still in git history).
- Operator: Scoring Sheet link works now.
- Verified: pytest 158 pass, dashboard check 65/65 (0 JS errors), browser spot check of each fix on the
  2026-12-02 dataset.
- **G-14** fixed: an empty landing-page parse no longer wipes stored links (`run_links` and the cycle's
  `_fetch_once`); test `test_run_links_keeps_prior_links_when_parse_is_empty`. pytest 159.
- **Found (not fixed, waiting on JC):** 27 QTR5 + 1 QTR4 reports have no parent grant. Cause: the cycle
  reads a NEW child document but never re-reads its parent grant's side panel (e.g. Hardwick GR2013 side
  panel read 2026-11-08, its QTR5 created 2026-11-24). Effect: Organizations QTR grid shows "no report /
  late" for 28 grants whose final report exists; pipeline elimination hides it in Needs attention.
  Proposed: when a new invoice/QTR appears, re-read the side panel of its candidate parent grant(s).
- Operator rule 2026-12-02: never invent figures; unclear data is flagged and brought to JC.

## 2026-11-30: per-person Settings in the v3 dashboard (uncommitted)

New **Settings** section (sidebar → You). Each person's values live only in their browser
(`localStorage` key `ggm_settings_v1`, only the values changed from default); export / import a
`.json` (settings + SHSO scores), reset per section or all. Adjustable: due day (7th), catch-up after
execution (30 d), resubmit after send-back (1 d), Warning/Escalation (7/14 d); Signal weights 60/40,
repeat-miss penalty, cut-offs 10/30/55/80; Grantee Score six weights, utilization steps, legacy split,
tiers; Word-report weights 40/30/30, current-year 60%, SHSO 15%; insurance notices 7/15/30/45;
budget colours 92/50; rows per page. Live "What changes" preview and a generated "How it works".
Header shows "Custom settings · N"; PDF and Word exports carry the settings stamp.
Code: `v3/views/settings.js` (defaults, validation, storage, and `GGM.rules.apply`, a JS port of
`build_compliance()` that recomputes every due date and the Needs-attention lists in the browser),
`v3/views/settings.html`, wiring in `index.html`, `directory.html`, `overview.html`, `quality.html`,
`v2adapter.js` (grant history for the amendment freeze). Contract note in `v3/docs/DATASET-CONTRACT.md`.
Verified: defaults reproduce the pipeline's due dates and compliance lists exactly (2026-11-09 and -11
datasets); all 182 default Grantee Scores and all 659 Signals unchanged; dashboard check 55/55 (new
settings flow test). External review: 8 findings, all fixed (Directory now uses the shared due rule incl.
open amendments; verified storage writes; strict import; integers only; strict dates; cross-tab reopen).
Not adjustable on purpose: the refresh schedule (server-side) and the legacy-grant Signal rule.

**VLCT insurance exemption (same day).** Operator rule: an organization that checked "insurance through
the Vermont League of Cities & Towns" in GEARS gets no insurance notices; that box is the whole test
(town/city/county/sheriff status alone does not exempt). Pipeline reads the `Yes_VLCT` checkbox
(`parse_insurance` → `insurance.vlct`), `build_compliance()` and `GGM.rules.apply` skip VLCT orgs,
Organizations shows "✓ VLCT". One-time catch-up re-read all 40 orgs: 17 VLCT, 23 not. Insurance list
26 → 19 policies (St. Johnsbury off via VLCT; Windham renewed). Tests 151 pass, dashboard 55/55, parity exact.
Note: Department of Public Safety and Hartford Community Restorative Justice Center also have the box checked.

**Round 3 (same day).** Pipeline: VLCT-insured and denied-only organizations are no longer re-read
(`org_needs_no_refresh`); denied documents are never in the weekly blocked retry. Dashboard: denied
applications are excluded everywhere by default (Settings → What is counted → Include denied, off);
the final report QTR5 is required by default (operator, superseding INV-5; Settings can turn it off);
documents with no GEARS parent link take the grant their number names (fixes Rutland Jul–Sep 2026);
FAIN award is the last-resort approved budget (fixes DMV utilization, its agreements are GEARS-blocked);
Word report counts per grant and sums (fixes DMV "100%" hiding LU0243 Sep), names the grant on each
missing item. Sub-form links (Agreement, Project Details, Indirect Costs, Scoring Sheet) open the
landing page with a tooltip (GEARS only allows the landing page to be linked). Organizations →
Invoice timeliness is per grant: ✓ submitted, yellow ? = submitted late / sent back (hover for why),
◷ not due, ! late by tier. Enforcement: Organization / Grant switch, EE / DRE filter, click a row for
months + YTD + trend. Tests 153, dashboard 58/58, parity exact (denied included).

**Round 4 (same day).** GEARS form links: a form URL names the form, not the grant (shows the
session's last document); live test showed landing page → form in the same tab selects the right
grant, and the agreement PDF (GetFile) is directly addressable. Pipeline `parse_form_links` records
per-grant links (`grants[].links`, read on every grant fetch; `--links` read all 171 once).
Directory: Grant Agreement → the PDF; Project Details / Indirect Costs / Scoring Sheet open the
landing page then the form in one `ggm_gears` tab. Needs attention: required documents never created
in GEARS are now late (pipeline + JS, parity exact; unlinked documents matched by elimination when
several grants share program-org-FY), each item has `key` + `fy`; Acknowledge / Disregard (reason
required to disregard) with undo; fiscal years can be marked completed (Settings card and chips in
Needs attention) and their items move to "FY closed"; all per browser, in export/import. Ext (extra)
invoices: shown in the Directory grid, the timeliness grid and the Word report, never counted as
missing. Timeliness grid ~40% smaller, ? dot pinned top-right. Directory keyboard shortcuts (↑↓ Enter
←→ Esc / ?). INV-5 rewritten in context/architecture.md. Tests 156, dashboard 62/62, parity exact.
**Round 5 (2026-12-01).** Project-title fallback (agreement GrantTitle; fixes "—" on 86 EE/DRE grants),
QTR timeliness by quarter grid, smaller ? dot, Funding map (views/vt_geo.js from public Census data,
scripts/build_vt_geo.py), link labels per v2 (DRE/EE). External review + verification documented in
v3/docs/REVIEW-2026-12-01.md (G-01..G-15; confirmed on data: G-06 Monthly Extra left out of Directory
spending on 6 grants, G-09 Enforcement "Reports" overcount, G-10 comma numbers). Scoring Sheet live check
and `--links` re-run wait for a GEARS login. Tests 156, dashboard 65/65.
2026-12-02: yellow dot 3 px; timed `--cycle`: 389 s, ok, 10 pulled, 490 events, published
ggm_data_2026-12-02.json, parity exact. HANDOFF.md written at the repo root for the next session.
Open from the external full review: P1 publish boundary, P3/P2 test_v2, P4/P5/P10 partial publishes,
P6/P7/P8 award/due consistency in Overview; a grantee's personal email in SCRAPER-AUDIT-2026-08-25.md.

## 2026-11-11: overnight deep audit of v3 (uncommitted)

Report: `v3/docs/AUDIT-2026-11-11.md`. Script run offline (`--stages g`, `c`, `2`), 149 tests
pass, headless dashboard check 54/54 with 0 JS errors (`v3/tests/dashboard_check.py`,
screenshots in `v3/data/audit-2026-11-11/`). Fixed: staff names leaking into the dataset
(E2, store scrubbed, backup kept), empty DRE invoice buckets (E3), blocked list from the
dataset flag (E4), 3 counties (E5), data stamp per contract (E6), three UX nits (E7–E9),
gitignore for logs/screenshots (E13). A stray server on port 8765 serving the home folder (E1) ended on its own;
`v3/serve.bat` added as the launcher and 8765 re-verified 54/54. Morning decisions by JC:
Directory moved to the pipeline's due-date rule (E12), Ext invoices stay without a due date
(E11), Stages C2 and D removed (E10, −695 lines); re-verified 149 tests / 54 checks; committed.
Open for JC: delete the older `api/ggm_data_*.json` and the store backup (still hold staff
names), Q-D amber-chip rule, keep/combine/drop of the 12 sections, weekday hand cycle.

## 2026-11-09: dashboard functional check + fixes (uncommitted)

Headless check of all 12 sections and every control (87 pass, 0 JS errors). Fixed: stale blocked rule (overview),
apostrophe org names breaking Directory buttons (`jsArg`), shell not following in-view nav (`ggmNav`), stale
Data collected text and the blocked invoice detail, one due-date source for all views. Pipeline: the invoice-number
year is the fiscal year (`period_end`, `_doc_grant_key`); compliance prefers the side-panel parent grant.
370 due dates corrected. Tests 146 passed. Details: `v3/docs/STATE-2026-11-03.md` top section.

## 2026-11-08: v3 deep pass finalized

P1 (GEARS-error documents kept as `detail_blocked`, retried weekly, no longer
block completion) and P2 (invoice/QTR → grant from the grant landing page's
side panel) built with tests (140 passing). Live deep pass: 359 read, 0 failed,
160 detail-blocked, complete; snapshots written; first hand cycle `quiet`.
Every invoice and QTR now has its grant. Details: `v3/docs/STATE-2026-11-03.md`
§"Update 2026-11-08".

## 2026-11-03 — v3 deep pass run live; vendor error; dashboards prototyped

Deep pass ran 11-01/02: all readable documents read (169/177 grants,
1,145/1,297 invoices, 470/470 QTRs, 40 orgs). 160 documents fail in GEARS'
own Modification Summary (vendor bug, reported with
`v3/docs/GEARS-MODSUM-ERROR-REQUESTS.csv`). Found that opening GEARS form pages
records a save as the user, so form pages are never opened. Two local dashboard
prototypes in `v3/prototype/`. Awards now include amendments (FAIN shows only the
original). Cycles not started (no snapshots).

**Full handoff, decisions, pending P1–P9 and open questions:
`v3/docs/STATE-2026-11-03.md`.**

## 2026-11-01 — v3 forced-API pipeline (code complete, not yet run live)

Branch `v3-forced-api`. `master_scrape_v3.py` now works as an API built by
scraping: one resumable deep pass of every grant, invoice, QTR and organization,
then a 30-minute change-driven cycle (07:00–17:00 Mon–Fri) that re-opens only
what the pull rules call for. It publishes `v3/api/ggm_data_<date>.json`
(schema 2, `v3/docs/DATASET-CONTRACT.md`) with a `compliance` block (late, sent
back, waiting on SHSO, delinquent, insurance 45/30/15/7). No v2 inputs, no
Excel, no machine paths. The Organization Details Report, salary names and
rates, and UEI/EIN/vendor IDs are never kept. 112 tests on synthetic pages
(`v3/tests`).

**Next:** the live steps in `v3/docs/STATE-2026-11.md` (operator logged in),
then Plan 2: the new dashboard.

---

## 2026-08-31 — `test_v2/to-ads/` portable deployment folder (complete)

A self-contained, hand-off-able folder that runs the **v2** pipeline and the
`test_v2` dashboard on a machine that has never seen this project. Built for the
service machine; replaces "drop the JSON next to the HTML" with nothing at all —
the scraper publishes into the same folder the dashboard is served from.

### 2026-11-08 — Dashboards merged into one (v3/index.html)
- `v3/index.html` is now the single GGM dashboard, an Adminator-style shell (sidebar, top bar, dark mode) with 12 sections.
- Sections come from `v3/views/`: `directory.html` (JC's Grant Directory, moved from `v3/index.html` with `git mv`), `overview.html` (was `prototype/dashboard.html`) and `quality.html` (was `prototype/index.html`).
- The Directory now reads the 11-08 data (`api/manifest.json`) through `views/v2adapter.js`, which converts schema 2 to its old row shape. The Directory's logic is unchanged.
- Amended awards reach the Directory: BAADA shows $20,000. All 1,305 invoices and 482 QTRs resolve to a grant.
- Shared tokens are in `views/theme.css`.
- Checked headless: all 12 sections render with no errors, in both themes. Nothing is committed.
- Next: JC reviews the functionalities, then the redesign (solution phase).

### Layout

```
to-ads/  index.html · data-manifest.json · grants_data_2026-08-14.json · vendor/
         1-SETUP.bat · 2-OPEN-DASHBOARD.bat · 3-UPDATE-DATA.bat
         set-password.bat · CHECK.bat · serve.py
         READ ME FIRST.txt · START-HERE.md
         scraper/  master_scrape_v2.py + every input it cannot regenerate
```

14 MB total.

### The only code change to the scraper

`DEPLOY_DIR` was the single machine-layout-dependent line in `master_scrape_v2.py`:

```python
DEPLOY_DIR = SCRIPTS_DIR.parent / "GGM" / "GGM" / "test_v2"   # before
DEPLOY_DIR = SCRIPTS_DIR.parent                                # after
```

Audited the whole file first: **no absolute paths anywhere**, everything already
resolved from `Path(__file__).parent`. That one line was the entire portability
defect. The folder now works under any drive, user name, or machine name.

`SHSO/scripts/master_scrape_v2.py` is untouched and still deploys to `test_v2/`.

### New files (why each exists)

- **`serve.py`** — `index.html` fetches its data, and browsers block `fetch()` on
  `file://`. Nothing makes double-clicking work, so the folder ships its own
  server. Binds `127.0.0.1` only, sends `no-store` on the manifest, and 404s
  `/scraper/` so the pipeline is not browsable.
- **`check_setup.py` / `CHECK.bat`** — pass/fail on Python, the five packages,
  Chromium, credentials, all seven un-regenerable inputs, and the dashboard files.
  Names the fix for each failure. Changes nothing.
- **`set_credentials.py` / `set-password.bat`** — writes the portal login to the
  Windows Credential Manager, per machine. **No password ever lands in the folder**,
  which is what keeps the folder safe to copy.
- **Three numbered `.bat` files** — CRLF, `cd /d "%~dp0"`, `py` with a `python`
  fallback and a real message when neither exists.

### Docs split (2026-08-31, second pass)

Instructions were too long for the front door. Now three files, nothing dropped:

- **`READ ME FIRST.txt`** — an ASCII flow diagram and three notes. Renders the same
  in Notepad, VS Code, and on paper.
- **`START-HERE.md`** — same flow, the five scripts as a table, the three things
  that bite (no double-click, don't delete `scraper/`, don't ship via git), and a
  troubleshooting table. Written for a junior IT reader.
- **`scraper/HOW-IT-WORKS.md`** — everything technical, moved intact: portability
  and `DEPLOY_DIR`, the two-request manifest contract, publish atomicity and
  rollback, `serve.py` behaviour, the settings table, the seven un-regenerable
  inputs, the three-step run, moving to a web server + server config, the git
  caveat.

### Verified

- `CHECK.bat` → READY, all checks pass, em-dashes render (stdout reconfigured to
  UTF-8, same guard as `master_scrape_v2.main()`).
- Server probed live: `index.html` 200 · manifest 200 with `Cache-Control:
  no-store` · 6.6 MB dataset 200 · `vendor/fonts.css` 200 · `/scraper/` **404** ·
  `/scraper/Grant Summary.csv` **404**.
- `index.html`, `vendor/fonts.css` and the dataset are **byte-identical** (md5) to
  the live `test_v2/` copies.
- Not verified in-session: visual render. The Chrome extension was not connected;
  the page is byte-identical to the one already in use.

### `coming-next/` — v3 preview for review (2026-08-31, third pass)

Added inside `to-ads/`, review-only, explicitly **not deployable** (deployment for
v3 is still open work):

- `coming-next/dashboard/` — full copy of `v3/dashboard/`. The modular successor:
  `index.html` + 2 stylesheets + 6 modules + 6 views (~138 KB), no build step, ES
  modules loaded natively. Ships its own dataset (16,518 records, 2026-08-26) so it
  renders with zero setup. Its own `check_paths.py` passes on the copy.
- `coming-next/scraper/` — `master_scrape_v3.py` plus all of `v3/docs/`
  (audit F-1…F-72 / D-1…D-18, design, build plan, DOM map, data sources) and
  `V3-README.md`.
- `coming-next/README.md` — review note: what the script changes (never logs in /
  CDP-attach, change feed 1,712→11, Excel eliminated, label-driven fields), what the
  index changes (six sections; Processing and Punctuality are new), the stage table
  with F still open, and the five known-open items. No deployment steps.

⚠ `dashboard/README.md` came across carrying a standalone "Deploying" section. It
was **not** edited — that document is part of what is under review — so both
`coming-next/README.md` and `START-HERE.md` say plainly to ignore it.

### Defect found and fixed while testing this pass

`serve.py` set `socketserver.TCPServer.allow_reuse_address = True`. On Windows
`SO_REUSEADDR` lets a second socket bind a port another process is already
listening on; two servers then split requests at random. Caught live — an older
copy of `serve.py` kept answering some requests with pre-edit behaviour while the
new one answered others. Removed, with the reason written at the line. The port
loop now moves to 8011 instead, which is the intended behaviour.

Also widened the `/scraper/` guard from `startswith` to a per-path-segment match,
so `/coming-next/scraper/` and any future `*/scraper/` are 404 too.

Re-verified after both changes: one listener; `/index.html` 200 ·
`/coming-next/dashboard/index.html` 200 · `/scraper/master_scrape_v2.py` 404 ·
`/coming-next/scraper/master_scrape_v3.py` 404. `CHECK.bat` still READY.

Folder is now 28 MB.

### Shipped inputs that the scraper cannot regenerate

`Grant Summary.csv`, `Indirect Cost.csv` (hand-exported 1–2×/year),
`Grants_Invoices.csv`, `Grants_QTR.csv` (the FY25 rows a LIST run carries forward),
`old_gears_data.json`, both `list_to_work*.xlsx`. Deleting any of them does not
error — it silently produces a dataset missing a year. Called out in `START-HERE.md`.

### ⚠ Git does not ship this folder

`.gitignore` (correctly) excludes `grants_data*.json`, `old_gears_data*.json`,
`data-manifest.json`, `*.xlsx`, `*.csv`. Git tracks only the code and docs, so
**a clone of the repo is not a runnable folder**. Hand it over as a copied
folder or a zip, never as a `git clone`.

---

## 2026-08-25 — v3 pipeline: live portal audit + build started

Full findings: `v3/docs/SCRAPER-AUDIT-2026-08-25.md` (F-1..F-51, D-1..D-8).
Design: `v3/docs/PIPELINE-DESIGN.md` · Build plan: `v3/docs/BUILD-PLAN.md`

### What the audit overturned

| Belief before | Verified reality |
|---|---|
| Budgets refresh when the pipeline runs | `grants[]` is timestamped **2026-04-23**; no step regenerates it. Today's run refreshed **zero** budgets. |
| The landing page shows the amended budget | It **never** updates. RutlandCSD served $51,750 while its real budget had been $76,250 since March. |
| An amendment is a new document | It is a **rename** — same `documentGUID`, new grant number. Verified on all 7 FY26 amendments. |
| Budget changes = amendments | **Two** change types. Reallocations move money between categories with `AdjBgtTotal` = $0 and no amendment at all. |
| The dashboard needs an FR feature built | The **FR drill-down UI already exists** in `test_v2/index.html`, waiting for data. |
| Excel exports are required | Every report is a scrapable Kendo/HTML grid. Excel is redundant. |

### Decisions

- **D-1** IT approved internal use; obligation is *disclosure* of the data inventory.
- **D-2** Two-cadence model → superseded by **D-6**.
- **D-3** Split-and-conquer: navigate together, dispatch subagents, orchestrator audits.
- **D-4** A reallocation is **not** an amendment. `Comments` is required. Granularity is the product.
- **D-5** Every dashboard row deep-links back to its GEARS record.
- **D-6** **One script**, not one entry point. ~1,900 lines accepted deliberately.
- **D-7** One browser, one login. Stage A stays strictly serial (vendor constraint).
- **D-8** Contacts join **per grant**, never per organization — DMV has 16 grants and 9 distinct Project Directors.

### Status (end of 2026-08-26 session)

**See `v3/docs/STATE-2026-08-26.md` for the handoff document.**

Built and verified: Stage A (report grids, Excel eliminated), B (register, 177
docs with Document GUID), C (register diff), C2 (change feed — the primary run
driver), D (label-driven budgets), G (normalise/merge/publish gated).
Stage E was eliminated — the AOT reports carry document links, so landing-page
walking was never needed. Stage F exists as `_probe/fr_cdp.py` but is not yet
folded in or driven by C2.

**The change feed proven live:** 1,712 documents scanned, 11 needed attention
(9 new, 2 changed), 1,701 skipped — roughly a 100× reduction against a full sweep.

Data refreshed: FR detail 377 → 1,099 rows (97% of invoices); Indirect Cost
re-scraped and verified unchanged since April; invoice Status History being
captured for the first time (timestamps and names per transition).

Findings F-1…F-72 and decisions D-1…D-18 in `v3/docs/SCRAPER-AUDIT-2026-08-25.md`.

### Status (end of 2026-08-25 session)

**Built, verified, committed:** Stage A (report grids — Excel replaced, all 7
reports parity-checked), Stage B (register — 177 docs, GUID join spine), Stage C
(change detection, GUID-keyed), Stage G (normalise / merge / publish-gated).

**A working v3 dashboard exists** at `v3/index.html` with `grants_data_*.json`
beside it. Served over HTTP it renders FR expense drill-downs for the first time.

**Not built:** Stage D (budget/IC — blocked on confirming the EE/DRE budget-table
label structure), Stage E (invoices/QTRs), Stage F (FR via CDP).

**Three near-miss data-loss defects found and closed in `scrape_financial.py`:**
login reported success it never verified (F-55/F-56); a mid-run session loss
degraded into 97 silent skips (F-59); and the writer *replaced* rather than merged,
so a partial run would have deleted 178 good rows while reporting success. Now:
login asserts `/Dashboard`, 5 consecutive skips abort, and output unions with the
prior extract on `Invoice Number`.

- `v3/` created and committed (`531351f`) — docs only, no code moved.
- `master_scrape_v3.py` **Stage A in progress**. Stages B–G specified, not built.
- `master_scrape_v2.py` **untouched** and remains the working pipeline / fallback.
- Root `.gitignore` added — the repo previously had none while 14 MB of grant
  financial JSON sat untracked in `test_v2/`.

### Reclassified

- **LOG-2** is a **scraper** defect, not a dashboard one. All 48 EE grants return an
  empty `Apv Total` because `grants_full_scrape.py`'s budget-totals block is
  hard-coded to EDUC/TRCC aliases. Fixing the dashboard fallback would only hide it.
- **INV-11 / FIN-2** (`startsWith(gn + '-')`) exist only because the join key mutates.
  Keyed on `Document GUID` they are unnecessary.
- **Open question "do amendments have different landing page URLs?"** — answered:
  same GUID, same URL, new number.

### Still open

- Publish gating (F-7): a partial run republishes stale data under today's date.
  Agreed in principle 2026-08-25; not yet implemented.
- ~759-invoice FR catch-up has not been run.
- Risk Assessment sub-window `5006133` and parent-link `5000007` remain unscraped.

---

## 2026-07-29 — test_v2 web deployment prep (complete)

`test_v2/` is a separate track from the Chrome extension: the standalone dashboard
is being moved to a **public-facing HTTPS server** with SSO to be added by IT.

### Delivered

| Goal | Status | Notes |
|---|---|---|
| G1 — Remove manual upload; auto-load from same folder | ✅ | Manifest indirection, relative URLs only |
| G2 — Prepare for SSO without implementing it | ✅ | 3 marked integration points + full spec. **No stub auth code written.** |
| G3 — Technical documentation | ✅ | 5 documents in `test_v2/docs/` |
| G4 — Security and logic review | ✅ | `test_v2/docs/AUDIT.md` |
| G5 — Presentation email | ✅ | `test_v2/docs/EMAIL-TO-IT.txt` |

### Data loading — new design

`index.html` fetches `./data-manifest.json`, then the dated file it names. Both URLs
relative. `master_scrape_v2.py` Step 3 publishes both directly to `DEPLOY_DIR` — the
manual copy/rename step is gone. Dated filenames defeat browser/CDN caching of stale
financial figures. Data staged via `os.replace`, manifest written last, so a partial
8 MB file can never be served. Retention: 5 versions.

**Constraint:** `fetch()` is blocked on `file://`. The dashboard must be served over
HTTP. This is a browser rule with no workaround.

### Code removed

Nine unreachable upload functions (`handleXLSX`, `processXLSX`, `readSheet`,
`handleCSV`, `handleFinancial`, `handleSupervisors`, `readFinancial`, `parseCSV`,
`splitCSVLine`) — leftovers from the pre-JSON multi-file upload workflow. They
referenced DOM elements that no longer exist and a `SHEETS` constant that was never
defined. Their removal eliminated the `xlsx@0.18.5` dependency and its two CVEs
without an upgrade — the patched SheetJS is no longer on npm/cdnjs.

All CDN assets vendored to `test_v2/vendor/`. **Zero external runtime requests.**

### ⚠ Open decisions — both affect displayed numbers, neither changed unilaterally

| ID | Issue | Blast radius |
|---|---|---|
| **LOG-2** | `num(grant["Apv Total"] \|\| grant["Apv Program Total"])` falls back to the match-inclusive field, violating CLAUDE.md rule 3 | **48 of 596 grants**, all FY25 EE. Budget and remaining overstated; utilization understated. Largest: GR1910-1 at $874,604. |
| **LOG-1** | On-screen Grantee Score (6 dimensions, 0–100, `renderGI:2182`) and .docx report score (3 dimensions, 1–10, `rpOrgMetrics:2816`) use unrelated formulas | Every organization. The exported report is the artifact that leaves the building. |

### Fixed

SEC-4 (unescaped `EA` field), LOG-4 (dead `icApproved`), OPS-1 (scraper crashed under
non-UTF-8 stdout when piped/scheduled — verified reproduced and fixed), LOG-5 (dead
`SECTIONS`), DOC-1 (architecture.md defined **INV-9 twice**; second renumbered to
INV-11), DOC-2 (docstring said 7 reports, actually 8), DOC-3 (INV-1 said 4 financial
rows; **actual max is 5**, measured across 60 multi-row grants).

### Verified against live data (596 grants, 11,202 records)

INV-1, INV-3, INV-4, INV-5, INV-6, INV-9, INV-10, INV-11 all **pass**. ORG-1
re-measured: **zero key collisions** across 61 organizations — lower severity than
previously recorded, though 13 orgs produce keys containing special characters.

### ⚠ Go-live gate — SEC-1 (Critical)

The dataset is a static file. **Page-level SSO does not protect it.** Server-side
authorization on the entire directory is mandatory, with the acceptance test in
`SSO-INTEGRATION.md` §2. The site must not be publicly reachable until then.
`CLAUDE.md` and `project-overview.md` updated — they previously stated "no server is
involved at any stage", which is no longer true for `test_v2/`.

### Note

`scripts/grants_data.json` was regenerated 2026-07-29 (11,389 records) and is newer
than the published `grants_data_2026-07-01.json` (11,202). Not published — confirm
the newer run included the Financial Reimbursement pass first.

---

## Current Phase

**Phase 0 — Foundation & Bug Fixes (complete)**
**Phase 1 — Extension Scaffold (not started)**

## Current Status

The standalone dashboard (`index.html`) is stable and production-quality for EDUC
and DRE grants as of 2026-06-06. All known data bugs and display inconsistencies
have been fixed. Foundation documentation is complete. Chrome extension not started.

---

## ⚠️ REQUIRED BEFORE PRODUCTION — Full Pipeline Re-Run

Once all dashboard bugs are fixed and the canonical schema is stable, the entire
pipeline must be re-run from scratch. The current `grants_data.json` (and the
`old_gears_data.json` used as the legacy base) were generated before these fixes:

- **FIN-1**: Multi-EA financial sum — FY25 EE grants show understated expenditures
  (first EA row only). All FY25 EE financial figures are wrong in the current JSON.
- **FIN-2**: Amendment `-1` join — FY25 amended grants may have missing financial
  data depending on when the Financial Report suffix changed.
- **Budget field** (`Apv Total` priority) — any FY25 EDUC grant with both fields
  populated was showing `Apv Program Total` (federal + match) as approved budget.
- **Vendor inconsistencies** (trailing spaces, QTR normalization) — handled at
  runtime but should be normalized at write time before extension build.

**Re-run order:**
1. Finish remaining bug fixes (SIG-1, GI-1, canonical schema design)
2. Re-run `master_scrape.py` full (Step 1 exports + Step 2 scraper + Step 3 merge)
3. Verify FY25 EE financial figures match portal for a sample of grants
4. Regenerate EDUC FY25 vs FY26 Word report from corrected data
5. Use new clean JSON as authoritative base going forward

**Do not build the Chrome extension against the current JSON.**

---

## Completed Work

### Pipeline (master_scrape.py — in scripts/, not in git repo)
- [x] Step 1: Excel exports (8 reports) — working
- [x] Step 2: Async scraper with concurrency=4 — working
- [x] **Retry fix (2026-06-05)**: Timed-out grants retry 2× and carry forward
      previous data on persistent failure. Sentinel `None` vs `{}`. All 58 FY26
      grants now successfully scraped on each run.
- [x] Step 3: JSON merge + legacy merge — working

### Dashboard (index.html) — all fixes as of 2026-06-06

| Fix | Commit | Description |
|---|---|---|
| Dark mode to header | 6119ba8 | Moved toggle from hidden toolbar to always-visible header |
| MONTHS crash | 6119ba8 | `showDetail()` crashed after FIN-1 removed local MONTHS; fixed via global FIN_MONTHS |
| **FIN-1** | 6119ba8 | `financial.find()` → `getFinancialRows()` + `getFinancialSummary()` sums ALL EA rows. EE grants have 4 rows; using first only understated expenditures by up to $238k |
| **FIN-2** | 6119ba8 | `startsWith(gn + '-')` fallback catches grants where Financial Report appends `-1` suffix. Affects all 7 amendment grants. |
| **Budget field** | 6b5b624 | `Apv Total` (federal award only) takes priority over `Apv Program Total` (federal+match). Fixes inflated approved budget display. |
| IC panel false-positive | 5e789b1 | Panel now requires `charged > 0 AND totalIC > 0`. Rate-only grants (2 EE grants: St.Johnsb, Woodstock) no longer show empty IC panel. |
| IC category checkmarks | 2d7a433 | ✅ only shows when category is IN the IC base (has IC amount > 0). Column renamed "Has Cost" → "In IC Base". |
| **SIG-1** | — | `calcINVStatus` now pre-filters out "Invoice In Process" invoices — calendar flags now match signal. |
| **GI-1** | — | Grant Completion now requires QTR1–4 only (not QTR5) — aligns with compliance signal counting. |

### Foundation Docs
- [x] CLAUDE.md
- [x] context/project-overview.md
- [x] context/architecture.md — portal HTML map, 11 invariants, join keys, vendor patterns
- [x] context/code-standards.md
- [x] context/ai-workflow-rules.md
- [x] context/ui-context.md — full color token tables, signal/badge specs
- [x] context/progress-tracker.md (this file)
- [x] context/specs/00-build-plan.md — 18-unit extension build plan
- [x] context/specs/00-fin1-financial-sum-fix.md ✅ complete
- [x] context/specs/00-fin2-amendment-join-fix.md ✅ complete

### Analysis & Reporting
- [x] EDUC FY25 vs FY26 Word report — 19 orgs, 48 grants, scored 1–10
      Saved locally: `EDUC_FY25_FY26_Report.docx` (not in repo — contains data)
      **Note:** Needs re-run after full pipeline re-run (FY25 EE financials were wrong)

---

## Open Bugs (not yet fixed)

| ID | Severity | Description | File/Location |
|---|---|---|---|
| ORG-1 | Low | SHSO score localStorage key uses raw org name string — special chars (`&`, `/`, spaces) create inconsistent keys | `index.html` ~line 1983 |

---

## Known Vendor Data Inconsistencies (documented in architecture.md)

| INV | Description | Impact |
|---|---|---|
| INV-1 | EE grants have 4 financial rows per EA — must sum all | ✅ Fixed FIN-1 |
| INV-6 | Trailing spaces in grant numbers (`Vergennes `) | Handled via .trim() |
| INV-7 | Extension must never store credentials | Extension constraint |
| INV-8 | "Bennington" org name shared by CSD and Town of Bennington in new GEARS | Deferred — EE out of scope |
| INV-9 | IC panel: rate can be entered without dollar approval | ✅ Fixed |
| INV-10 | `Apv Match Total = $0` is valid for no-match grants | Documented |
| INV-11 | Financial Report appends `-1` to Document Name on amended grants | ✅ Fixed FIN-2 |
| QTR bug | Portal emits `DREQTR1` without dash for some DRE QTRs | Normalized on scrape |

---

## Open Questions for Next Session

- [ ] **Canonical schema redesign**: User wants to make the system vendor-proof.
  Normalize all fields at write time (in merge_json) so the dashboard reads clean
  canonical fields, not raw portal field names with defensive fallbacks everywhere.
  See discussion in session 2026-06-06 — design agreed in principle, not implemented.
- [ ] **list_to_work.xlsx**: Do the 7 amendment grants have different landing page
  URLs under the `-1` number? If so, scraper needs updating before next run.
- [ ] **SIG-1 fix**: Small — Invoice In Process should be excluded from calendar
  display to match signal calculation.
- [ ] **GI-1 fix**: Small — QTR5 should not be required for Grant Completion score.
- [ ] **EDUC report re-run**: After full pipeline re-run, regenerate Word report.

---

## Next Unit to Build

**Canonical schema** — vendor-proof field normalization at merge time
**Spec 01 verification** — feature is implemented; run through the spec's verify checklist before marking complete

---

## Build Plan (Chrome Extension)

| Unit | Name | Status |
|---|---|---|
| 00-FIN1 | Fix financial sum in index.html | ✅ Complete |
| 00-FIN2 | Fix amendment financial join (startsWith) | ✅ Complete |
| SIG-1 | Fix Invoice In Process calendar vs signal | ✅ Complete |
| GI-1 | Fix QTR5 Grant Completion alignment | ✅ Complete |
| Spec 01 | Grant Report Generator (📊 button → .docx download) | ⚠️ Needs verify |
| 01 | Extension scaffold: manifest, background, db.js, shared/ | 🔲 |
| 02 | IndexedDB schema + migration | 🔲 |
| 03 | Scraper: landing page (invoices + QTRs) | 🔲 |
| 04 | Scraper: indirect costs per grant | 🔲 |
| 05 | Scraper: EE invoice sub-reports (OP/DUI/DD) | 🔲 |
| 06 | Retry logic + carry-forward in scraper | 🔲 |
| 07 | Dashboard shell: HTML + CSS | 🔲 |
| 08 | Dashboard: grant list + signal rendering | 🔲 |
| 09 | Dashboard: per-grant detail view | 🔲 |
| 10 | Dashboard: financial panel (multi-EA sum) | 🔲 |
| 11 | Dashboard: IC panel | 🔲 |
| 12 | Dashboard: Grantee Intelligence + SHSO score | 🔲 |
| 13 | Dashboard: enforcement activity (EE/DRE) | 🔲 |
| 14 | Content script: read grant number from portal URL | 🔲 |
| 15 | Side panel: signal + grantee score display | 🔲 |
| 16 | Financial xlsx import (manual upload) | 🔲 |
| 17 | Dark mode + UI polish | 🔲 |
| 18 | PDF export | 🔲 |
