# Scraper Audit — 2026-08-25

Running log for the v2 work session. Every finding, decision, and implementation
gets an entry here. Append only; do not rewrite history.

Scope: audit `master_scrape_v2.py` against the live portal, then implement the
resulting requirements in `test_v2/index.html`.

Sources read for this pre-flight pass:
- `scripts/master_scrape_v2.py` (648 lines)
- `scripts/` directory listing + column headers of every export on disk
- `test_v2/data-manifest.json`, `test_v2/index.html` (`ingestJSON`, line 1053)
- `context/progress-tracker.md`, `test_v2/docs/SCRAPER-TECHNICAL.md`

---

## Stage 0 — Pre-flight findings (before touching the portal)

### F-1 · Six of eight exported reports are downloaded and then discarded

Step 1 (`REPORTS`, line 100) exports 8 Excel files. `merge_json()` (line 445)
reads only **two** of them. These six are written to `scripts/` on every run and
never reach `grants_data.json`:

| File | Rows | Columns |
|---|---|---|
| `DocumentList.xlsx` | 177 | Grant Number, Organization, Grant Name, Status, Sub Code, Status Date |
| `AOT MonitoringReporting 2025.xlsx` | 390 | Report Number, Report Name, Sub Code, Organization, Status, Status Date |
| `AOT RequisitionClaimsInvoices 2025.xlsx` | 1109 | Invoice Number, Organization, Invoice Name, Status, Sub Code, Status Date |
| `Application Status Report SHSO.xlsx` | 1676 | Grantee, Application ID, Status, Status Date, Days In Current Status, Project Director, PD Phone, PD Email, Financial Officer, FO Phone, FO Email, Authorizing Official, AO Phone, AO Email |
| `Status Report.xlsx` | 2296 | Application ID, Organization Name, Status, Days in Status |
| `Organization Details Report.xlsx` | 69 | Organization Name, Short Name, Address, City, State, Zip, FEIN, VISION Vendor ID, VISION Address ID, STARS Vendor ID, DUNS Number |

Consumed: `SHSO Financial Report.xlsx`, `Supervisors Report.xlsx`.

**Impact:** the largest "show more information" opportunity in the project needs
no new scraping. The data is already on disk (exported 2026-08-14). It only needs
merge + render. Notably `Days In Current Status` / `Days in Status` is a
ready-made aging signal the dashboard currently has no equivalent for.

### F-2 · Two merge inputs are 4 months stale and no step regenerates them

`merge_json()` reads `Grant Summary.csv` and `Indirect Cost.csv` from disk.
Both are dated **2026-04-26**. Nothing in `master_scrape_v2.py` produces them —
the inline comment calls them "exported manually 1-2x/year".

`out["grants"]` is the master grant list and carries every budget field
(`Apv Total`, `Apv Program Total`, all Fed/Apv category splits, roles, URLs).
`out["indirect"]` carries the entire IC panel.

**Impact:** any grant approved, amended, or re-budgeted since April is invisible
or wrong in the published dashboard, regardless of how fresh the Aug 14 run was.
This outranks F-1 in severity.

### F-3 · The Financial Reimbursement pass is orphaned

`scrape_financial.py` (414 lines) produces `Financial_Reimbursement_Detail.csv`
(626 KB, ~280 columns, last run **2026-06-26**) and `grants_enriched.json`.
Neither is read by `merge_json()`. The `master_scrape_v2.py` docstring confirms:
"Financial Reimbursement form scraping … is NOT in this file yet — deferred."

That CSV holds per-invoice line-item detail — budget / adjusted budget / prior
expenditure / current expenditure / balance, per category, split OP/DUI/DD, plus
signatures, payee, object code, and fund source. It is the richest unused source
in the project.

### F-4 · Published record count went backwards

| Date | Records | Note |
|---|---|---|
| 2026-07-01 | 11,202 | published |
| 2026-07-29 | 11,389 | generated, never published (per progress-tracker) |
| 2026-08-14 | 11,054 | currently published |

The live dataset has **148 fewer records than the July 1 one**. Unexplained.
Must be resolved before v2 surfaces more fields, or new panels will render off a
dataset that is quietly missing rows.

### F-5 · `RUN_MODE = "LIST"` — the Aug 14 run was not a full refresh

Line 52. LIST scrapes only FY26 (~58 grants from `list_to_work.xlsx`); FY25 rows
are carried forward verbatim from the existing CSVs. Correct by design, but the
published file is not a from-scratch rebuild, which is what the progress-tracker
"full pipeline re-run" gate requires.

### F-6 · Two different login selectors across the two steps

- Step 1 (line 195): `input[name='username'], input[type='text']` / `input[name='pass'], input[type='password']` / `#btnLogin`, against `BASE_URL`
- Step 2 (line 355): `#UserName` / `#Password` / `#btnLogin`, against `LOGIN_URL`

One of these is stale or the portal serves two forms. Cheap to confirm during the
live audit; a silent login failure in Step 1 degrades to F-7.

### F-7 · A partial run publishes anyway, dated as fresh

Step 1 export failures are caught per-report and only printed (line 209).
`read_csv` / `read_xlsx_sheet` print "⚠ not found" and return `[]`. `main()` then
runs `merge_json()` unconditionally, and `publish()` writes a **new dated file
plus a new manifest** regardless. There is no staleness check on any input.

Two failure shapes, both silent to the dashboard user:
1. An export fails → the previous day's file on disk is merged and republished
   under today's date, i.e. old numbers presented as today's.
2. A file is missing entirely → that section publishes empty under today's date.

### F-8 · Security — new fields carry PII and financial identifiers

`grants_data_*.json` is a static asset served from a public-facing directory.
**SEC-1 remains an open go-live gate** (`docs/SSO-INTEGRATION.md` §2): page-level
SSO does not protect the data file.

Two of the F-1 candidates raise exposure materially:
- `Application Status Report SHSO.xlsx` — names, phone numbers, and email
  addresses for Project Director, Financial Officer, Authorizing Official
  across 1,676 rows.
- `Organization Details Report.xlsx` — FEIN, DUNS, VISION and STARS vendor IDs.

Merging these into the published JSON increases the blast radius of SEC-1 from
grant financials to subrecipient PII and taxpayer identification numbers.

---

## Decisions

**D-1 · IT has approved the system for internal use.** (user, 2026-08-25)
This resolves the *blocking* half of F-8. The remaining obligation is
**disclosure, not restriction**: IT must be told in writing which fields the
published dataset contains, specifically the subrecipient contact block (PD/FO/AO
names, phones, emails) and the organization identifiers (FEIN, DUNS, VISION and
STARS vendor IDs), before those fields are merged. Deliverable: an updated
`SSO-INTEGRATION.md` / IT memo listing the data inventory.

**D-2 · Two-script split.** (user, 2026-08-25)
| | Script | Cadence | Owns |
|---|---|---|---|
| **A** | `master_scrape_v2.py` | recurring | Excel exports, invoices, QTRs, merge, publish — everything critical to the dashboard's day-to-day accuracy |
| **B** | on-demand cycle script | when the grant cycle changes or an amendment is approved | landing-page budgets, indirect costs — the "once a year, except when it isn't" data |

Rationale: `Grant Summary.csv` / `Indirect Cost.csv` genuinely only change once
per cycle, so putting them in the recurring run is waste. But **approved
amendments break the once-a-year assumption** — the user reports 6 grants with
approved amendments whose budgets have changed. Script B must therefore be
runnable against a *subset* of grants, not all-or-nothing.

**D-3 · Work order: one problem at a time, split and conquer.** (user, 2026-08-25)
Per problem: (1) navigate the live portal together, (2) user identifies the
fields to harvest, (3) orchestrator dispatches subagents for coding /
integration / testing, (4) orchestrator audits subagent output and continues
working with the user. Orchestrator stays on Opus; mechanical subtasks go to
cheaper models per `feedback_model_dispatch`.

---

## Stage 0b — Follow-up findings

### F-9 · Script B already exists — `grants_full_scrape.py`

852 lines. Docstring: *"Runs once or twice per year. Covers EDUC, TRCC, EE, and
DRE grant types."* Output `Grants_Full_Extract.xlsx`, five sheets:

1. **Grant Summary** — landing page budget + resolved sub-form URLs → this is the
   source of `Grant Summary.csv`
2. **Forms Status** — sidebar save/unsaved status per form
3. **Project Details**
4. **Indirect Costs** — EDUC/TRCC/DRE and EE structures → source of `Indirect Cost.csv`
5. **Scoring Sheet** — EDUC/TRCC 10 questions, DRE 8, EE 30 across OP/DUI/DD

So D-2 does not need a new script written. It needs `grants_full_scrape.py`
(a) to emit the two CSVs `merge_json()` actually reads, and (b) to accept a grant
subset so a single amended grant can be refreshed without a 114-grant run.

Sheets 2, 3 and 5 are additional unused sources — **Scoring Sheet** in particular
is per-grant application scoring the dashboard has never displayed.

### F-10 · Four amendments are already in the data; the user reports six

`Grant Summary.csv` (114 rows, from `list_to_work_allhistoric.xlsx`) contains four
grant numbers carrying a `-N` suffix:

| Grant Number | Organization | Apv Total |
|---|---|---|
| `EDUC-2025-Vergennes -00016-GR1900-1` | Vergennes | $187,019.00 |
| `EDUC-2025-VPA-00030-GR1934-1` | VPA | $554,250.00 |
| `EE-2025-Bennington-00006-GR1897-1` | Bennington | *(blank)* |
| `EE-2025-Chittenden-00005-GR1910-1` | Chittenden | *(blank)* |

Two observations:
- The user reports **6** approved amendments. Two are therefore either newer than
  the 2026-04-26 extract or were never captured. This is directly checkable in
  the portal.
- Both **EE amendments have a blank `Apv Total`**, which is the exact field
  CLAUDE.md rule 3 requires as the budget figure. Related to open issue LOG-2,
  where 48 FY25 EE grants fall back to the match-inclusive `Apv Program Total`.

**Open question carried from `progress-tracker.md`:** does an approved amendment
get a *new landing page URL* under the `-1` number, or does the existing landing
page update in place? This determines whether `list_to_work*.xlsx` needs new rows
before Script B can refresh an amended budget. **This is the first thing to look
at in the live portal.**

---

## Implementation log

_(empty)_

---

## Stage 1 — Legacy data / amendments

### F-11 · The amendment list is already in an export we download and discard

Correction to F-10: the amendment pattern is a `-N` appended **after** the
`GR####` / `MU####` document id (`-(GR|MU)\d+-\d+$`). A plain `-\d+$` over-matches
grant numbers that simply end in their sequence number.

Under the correct pattern, `DocumentList.xlsx` (177 rows, exported by Step 1 on
**every** run, currently discarded — see F-1) contains **11 amendments**, each with
`Status` and `Status Date`:

| Grant Number | Status | FY | Status Date |
|---|---|---|---|
| `EE-2025-Bennington-00006-GR1897-1` | Agreement Executed | 2025 | 2025-10-14 |
| `EDUC-2025-Vergennes -00016-GR1900-1` | Agreement Executed | 2025 | 2025-10-14 |
| `EE-2025-Chittenden-00005-GR1910-1` | Agreement Executed | 2025 | 2025-10-17 |
| `EDUC-2025-VPA-00030-GR1934-1` | Agreement Executed | 2025 | 2025-10-20 |
| `EE-2026-Vergennes -00003-GR2001-1` | Agreement Executed | 2026 | 2026-06-02 |
| `EE-2026-Washington-00013-GR2027-1` | Agreement Executed | 2026 | 2026-06-03 |
| `EE-2026-Winhall-00014-GR2022-1` | Agreement Executed | 2026 | 2026-06-03 |
| `EDUC-2026-RutlandCSD-00003-GR2007-1` | Agreement Executed | 2026 | 2026-06-11 |
| `EDUC-2026-VDH-00023-MU0461-1` | Agreement Executed | 2026 | 2026-06-17 |
| `EDUC-2026-VDH-00012-MU0459-1` | Agreement Executed | 2026 | 2026-06-25 |
| `EDUC-2026-BAADA-00031-GR1997-1` | Agreement Executed | 2026 | 2026-07-29 |

**`DocumentList.xlsx` and `SHSO Financial Report.xlsx` agree exactly** — same 11,
zero disagreement in either direction. Two independent vendor exports corroborate
the list, and both are already downloaded on every run.

**Consequence:** the manual `-1` edit to `list_to_work*.xlsx` is not the only way
the system can learn about an amendment. It is derivable automatically.

### F-12 · Gap analysis — the 7 missing amendments, identified

| Grant Number | `list_to_work` | `list_..._allhistoric` | `Grant Summary.csv` | Financial Report |
|---|---|---|---|---|
| `EDUC-2025-VPA-00030-GR1934-1` | ✗ | ✓ | ✓ | ✓ |
| `EDUC-2025-Vergennes -00016-GR1900-1` | ✗ | ✓ | ✓ | ✓ |
| `EE-2025-Bennington-00006-GR1897-1` | ✗ | ✓ | ✓ | ✓ |
| `EE-2025-Chittenden-00005-GR1910-1` | ✗ | ✓ | ✓ | ✓ |
| **`EDUC-2026-BAADA-00031-GR1997-1`** | ✗ | ✗ | ✗ | ✓ |
| **`EDUC-2026-RutlandCSD-00003-GR2007-1`** | ✗ | ✗ | ✗ | ✓ |
| **`EDUC-2026-VDH-00012-MU0459-1`** | ✗ | ✗ | ✗ | ✓ |
| **`EDUC-2026-VDH-00023-MU0461-1`** | ✗ | ✗ | ✗ | ✓ |
| **`EE-2026-Vergennes -00003-GR2001-1`** | ✗ | ✗ | ✗ | ✓ |
| **`EE-2026-Washington-00013-GR2027-1`** | ✗ | ✗ | ✗ | ✓ |
| **`EE-2026-Winhall-00014-GR2022-1`** | ✗ | ✗ | ✗ | ✓ |

The seven bolded FY26 amendments are in **no** grant list and **no** budget source.
This matches the user's independently-counted total of 7 exactly. All seven were
executed June–July 2026 — i.e. *after* the 2026-04-23 `Grant Summary.csv` extract.

**Dashboard effect:** these grants have financial *expenditure* rows (from the
Financial Report) but **no budget row** — no `Apv Total`, no landing page, no entry
in `grants[]`. Any panel comparing spend against budget is computing against a
missing denominator.

### F-13 · Today's fresh run still publishes April budgets

`scripts/grants_data.json` regenerated 2026-08-25T09:56 — 596 grants,
11,528 records. `Scrape Timestamp` distribution in `grants[]`:

- **114 rows @ 2026-04-23** ← the entire current-GEARS grant list
- 482 rows @ 2026-05-04 ← old-GEARS legacy merge

Running the pipeline today does not refresh a single budget figure. This is F-2,
confirmed empirically on the newest possible data rather than inferred from a
file mtime.

---

## Stage 1a — Live portal session (read-only harness)

**Harness:** `scripts/_probe/session.py` (headed Chromium, CDP on :9222, own profile
dir, stays alive) + `scripts/_probe/grab.py` (attach, dump HTML, detach). New folder;
no existing pipeline file touched. Navigation and reads only — no submits, no writes.

### F-6 · RESOLVED — the login flow, precisely

`LOGIN_URL = f"{BASE_URL}/Account/Login"` **404s**. The app catches it and redirects:

```
/Account/Login
  -> /IGXLogin/Index?ReturnTo=/ErrorHandler/NotFound?aspxerrorpath=/Account/Login
  -> (POST #btnLogin) -> /Dashboard?InMobile=False
```

The Step-2 selector set (`#UserName` / `#Password` / `#btnLogin`) is the correct
one and works. The pipeline survives the 404 because the redirect lands on a page
carrying the same selectors. Not breaking, but the URL is wrong and the redirect
race can swallow a `goto()` issued immediately after login — which it did on the
first probe run. **Recommendation:** point `LOGIN_URL` at `/IGXLogin/Index` and
assert `"/Dashboard" in page.url` after login instead of trusting `networkidle`.

### F-14 · Today's pipeline run was healthy — F-13 is isolated to budgets

`Scrape Timestamp` distribution after the 2026-08-25 09:56 run:

| File | 2026-04-23 (carried fwd) | 2026-08-25 (fresh) |
|---|---|---|
| `Grants_Invoices.csv` | 635 | **498** |
| `Grants_QTR.csv` | 248 | **151** |

Step 2 ran correctly. The FY25 rows are carried forward as designed under
`RUN_MODE=LIST`. So the staleness in F-13 is **specific to the budget/IC layer**
(`Grant Summary.csv`, `Indirect Cost.csv`) and not a general pipeline failure.

### F-15 · Landing-page URL format confirmed

The portal renders document links as:

```
/DocumentFramework?sym=E7AE802C-9ABA-436C-9427-60E595888F5F&documentGUID=<GUID>
```

This is the **same shape and the same `sym` value** as the `Landing Page` column in
`list_to_work.xlsx`. `documentGUID` is upper-case in the DOM and lower-case in the
spreadsheet — cosmetic, the portal accepts either. Approach C is therefore viable
in principle: a landing page URL can be constructed from a `documentGUID` harvested
out of the page.

**Caveat found:** the 25 such anchors present on the AOT Application Search page
*before* running the search live in the **navbar dropdown**
(`ul.nav.navbar-nav > … > li.IGXdropdown-menu-item`), not in a results grid. They
are the user's recent/assigned documents and are capped at 25. Not a usable source
for all 177 documents. Confirming Approach C requires reading the **search results
grid**, which needs the Search button pressed.

### F-16 · APPROACH C CONFIRMED — the results grid carries the landing-page URLs

After pressing Search, the page renders a **plain HTML table `#DocumentList`** —
not a Kendo/JS grid (`div.k-grid`, `[data-role=grid]`, `table.k-grid-table` all
return 0). BeautifulSoup can parse it directly, exactly as the existing scrapers
parse `auxNavSubWindow`.

Columns match `DocumentList.xlsx` one-for-one:
`Grant Number · Organization · Grant Name · Status · Sub Code · Status Date`

Each row's **Grant Number cell is an anchor**:

```html
<td><a href="/DocumentFramework?documentGUID=86713362-f7a9-4ab5-8c18-081a1c872881
             &sym=E7AE802C-9ABA-436C-9427-60E595888F5F">EDUC-2025-Milton-00001-GR1924</a></td>
```

That is the `Landing Page` column of `list_to_work.xlsx`, with the parameter order
reversed and the GUID lower-cased — both cosmetic. **Amendments are present in the
grid**: `EE-2025-Chittenden-00005-GR1910-1` appears on page 1 with its own GUID,
confirming an amendment is a first-class document with its own landing page rather
than an in-place edit of the parent. This answers the open question carried in
`progress-tracker.md` since 2026-06-06.

**Consequence: `list_to_work*.xlsx` can become a generated artifact.** The manual
`-1` edit is no longer the only way the system can learn about an amendment.

### F-17 · Grid mechanics (what a scraper has to do)

| Item | Value |
|---|---|
| Form | `#DocumentListSearch` → `POST /CustomSearch/SearchTable?tableIdentifier=DocumentList` |
| Hidden fields | `__RequestVerificationToken`, `CustomSearch.SearchName`, `SearchID` |
| Filters | `SearchParameters.Name`, `.Year` (defaults `2026`), `.DocumentTypeID`, `.StatusID`, `.OrganizationName`, `.PersonName` |
| Page size | 50 rows, fixed — no page-size selector exists |
| Pages | 4 (= 177 documents, matching `DocumentList.xlsx`) |
| Paging | `<button onclick="getTablePage(this, N)">`, **N is 0-indexed**, plus `getNextTablePage` / `getPreviousTablePage`. No `href` — buttons only, so a scraper must click or POST directly |

Note `.Year = 2026` does **not** filter by Sub Code — the result set spans Sub Codes
2025/2026/2027, same as the export.

### F-18 · Bonus — organization landing pages are in the same grid

The Organization cell is also an anchor:
`/Organization/Index?keyID=ab260060-4f49-4623-bf28-43c35b9af57b&sym=A0D…`

A per-organization landing page URL for all 69 orgs, harvestable in the same pass.
Not needed for the amendment fix; recorded for the "show more information" work.

### F-19 · Grid capture verified end-to-end — 177/177, exact match

Paged through all 4 pages (50/50/50/27 = **177**) and parsed `#DocumentList`.

| Check | Result |
|---|---|
| Unique documents scraped | **177** |
| vs `DocumentList.xlsx` (177) | **exact match** — zero in export-only, zero in scrape-only |
| Amendments found | **11** — the full set from F-11 |
| The 7 missing FY26 amendments | **all 7 found, with landing-page URLs** |

Approach C is proven on live data. Prototype output:
`scripts/_probe/dumps/grant_register_PROTOTYPE.csv`.

### F-20 · The grid cell carries more than the export does

Each Grant Number `<td>` holds hidden spans the Excel export drops entirely:

```html
<td>
  <span id="DocumentList[0].Name">
    <a class="documentIdentifier" data-original-title="Project Title:&#10;Safe Streets"
       href="/DocumentFramework?documentGUID=8671…&sym=E7AE…">EDUC-2025-Milton-00001-GR1924</a>
  </span>
  <span hidden name="DocumentList[0].ObjectGUID">86713362-f7a9-4ab5-8c18-081a1c872881</span>
  <span hidden name="DocumentList[0].TooltipValue">Project Title:&#10;Safe Streets</span>
  <span hidden name="DocumentList[0].OrgGuid">ab260060-4f49-4623-bf28-43c35b9af57b</span>
</td>
```

So one pass yields **11 fields**, not the export's 6: Grant Number, Organization,
Grant Name, Status, Sub Code, Status Date, **Landing Page, Document GUID, Org GUID,
Project Title, Org Page**. Scraping the grid strictly dominates exporting the xlsx.

⚠ **Parser note:** the hidden spans are inside the same `<td>`, so a naive
`td.get_text()` returns `"EDUC-2025-Milton-00001-GR1924 86713362-… ab260060-…"`.
Read the anchor text, or `.decompose()` hidden spans first.

### F-21 · ⚠ Paging trap — `.active` flips before the table body swaps

The pagination button gains `class="active"` **before** the AJAX row replacement
lands. A scraper that waits on the active button captures the *previous* page's
rows and reports success. Hit during this audit: the page-4 capture silently
returned page 3, producing 150 unique rows instead of 177 with no error.

**Correct wait:** poll the first data row's anchor text until it changes from the
value observed before the click. Do not trust `.active`, and do not trust
`networkidle` alone.

### F-22 · Document-id prefixes are GR / LU / MU — and unsigned grants have none

User correction, 2026-08-25: FY2027 grants have no document id yet because the
grant agreements are still being signed. Once executed they receive a **GR, LU or
MU** number. Verified against the 177-row register:

| Prefix | Count |
|---|---|
| `GR` | 77 |
| `MU` | 22 |
| **`LU`** | **15** |
| *(none)* | **63** |

**My earlier amendment regex `-(?:GR|MU)\d+-\d+$` was incomplete — it omits `LU`.**
The correct pattern is `-(?:GR|LU|MU)\d+-\d+$`. The amendment count is 11 under
either pattern today (no LU grant has been amended yet), so F-11/F-12/F-19 stand
as recorded — but an LU amendment would have been silently missed.

**Status rule (verified, no exceptions in 177 rows):** a document has a
`-(GR|LU|MU)####` id **if and only if** it is past execution. All 63 ids-less rows
are `Application In Review` (60) or `Application Denied` (3). Zero are
`Agreement Executed`. Sixty of the 63 are Sub Code 2027.

### F-23 · ⚠ The Grant Number is not a stable key — it mutates on signature

`EE-2027-Barre-00001` becomes `EE-2027-Barre-00001-GR####` when the agreement is
executed. The join key the entire dashboard is built on **changes identity
mid-lifecycle**, and again on amendment (`…-GR2007` → `…-GR2007-1`).

Consequences:
- A register captured before signing and one captured after will show the same
  grant as two different rows. Any naive union double-counts the FY2027 cohort.
- `Document GUID` (F-20) is the candidate stable key. **Untested assumption:**
  that the GUID survives both signature and amendment. This is cheap to verify —
  re-run the register after the next signing and diff GUIDs — and it should be
  settled before the canonical-schema work in `progress-tracker.md`, which is
  exactly the "vendor-proof field normalization" this feeds.
- Until proven, treat `Document GUID` as the primary key and `Grant Number` as a
  display label, not an identity.

### F-6 · WITHDRAWN — not a bug

User correction, 2026-08-25: the login behaviour I recorded under F-6 is not a
defect. The `/Account/Login` → `/IGXLogin/Index` redirect is how the portal is
expected to work; the pipeline's login is fine as written. **No change to
`LOGIN_URL` or the login selectors is warranted.** The only thing worth keeping
from F-6 is operational, not a fix: a `goto()` issued immediately after clicking
`#btnLogin` can be swallowed by the in-flight redirect, so navigate after the
login has settled. Nothing in the pipeline does otherwise today.

Login for audit sessions is handled by the user directly, not by script.

---

## Stage 2 — Amended grant landing page (manual-login session)

Target: `EDUC-2026-RutlandCSD-00003-GR2007-1` (Agreement Executed, 2026-06-11),
reached from the register's Landing Page URL. Read-only navigation.

### F-24 · `grants_full_scrape.py` reads amended budgets correctly — no change needed

Field lookup is by `data-igx-alias` on `input`/`textarea`/`select`, reading the
`data-igx-saved` attribute (`get_field`, `grants_full_scrape.py`). The landing page
carries **36 such aliases**, including the full budget block.

Values read off the amended grant:

| Alias | Column | Value |
|---|---|---|
| `lblApvTotal` | **Apv Total** (the correct budget per CLAUDE.md rule 3) | **$51,750.00** |
| `lblApvProgramTotal` | Apv Program Total (match-inclusive — must not be used) | $64,687.50 |
| `lblApvMatchTotal` | Apv Match Total | $12,937.50 |
| `lblFedTotal` | Fed Total (requested) | $97,407.29 |
| `monApvSalaries` | Apv Salaries | $35,000.00 |
| `lblIndirectCostsTotal` | Fed Indirect Costs | $12,706.73 |

**Conclusion: the scraper needs no parser change to pick up an amended EDUC budget.**
The amendment is an ordinary document at an ordinary landing page. All that is
missing is the grant's presence in the input list — which the register now supplies.
This reduces the amendment fix to: register → add rows → run subset → re-merge.

### F-25 · Four aliases in the scraper do not exist — 3 columns are empty for every grant

`docStatus`, `docOrganization`, `userRole`, `docDueDate` return nothing.
Measured across all 114 rows of `Grant Summary.csv`:

| Column | Missing |
|---|---|
| `Status` | **114 / 114** |
| `Your Role` | **114 / 114** |
| `Due Date` | **114 / 114** |
| Organization | 0 / 114 *(populated from a different alias)* |
| Project Title | 0 / 114 |

Three columns have been dead in every extract. The register supplies `Status` and
`Status Date` directly from the search grid, so this is fixed as a side effect
rather than needing new scraping.

### F-26 · ⚠ Root cause of LOG-2 — EE landing pages use different budget aliases

`Apv Total` missing in `Grant Summary.csv`, by grant type:

| Type | Rows | `Apv Total` missing |
|---|---|---|
| EDUC | 48 | 0 |
| DRE | 11 | 0 |
| TRCC | 7 | 0 |
| **EE** | **48** | **48 — all of them** |

Every EE grant is missing `Apv Total` and `Apv Match Total`, while
`Apv Program Total` is populated. This is exactly the population LOG-2 describes
("48 of 596 grants, all FY25 EE"), including `GR1910-1` at $874,604.

`grants_full_scrape.py` defines EE/DRE alias variants **only for the six
`DETAIL_ALIASES`**. The 24-entry budget-totals block uses single hard-coded
EDUC/TRCC aliases (`lblApvTotal`, `lblApvMatchTotal`, …). EE landing pages
evidently name those fields differently, so the scrape returns empty and the
dashboard falls back to the match-inclusive `Apv Program Total`.

**LOG-2 is therefore a scraper defect, not a dashboard defect.** Fixing the
dashboard's fallback would only hide it; the budget figure is absent at source.

**Next check:** open an EE grant landing page and enumerate its `data-igx-alias`
values to recover the correct EE names for the totals block.

### Corrections to earlier entries in this document

- **Stage 2, first pass:** I reported "the landing page has no budget fields",
  having searched by element `id`. The scraper looks up `data-igx-alias`. The
  budget block **is** on the landing page. F-24 supersedes.
- A fill-rate measurement using `.astype(str).replace({"nan":""})` reported every
  column 114/114 populated, which is false. `.isna()` gives the correct figures
  used in F-25 and F-26.

---

## Stage 2b — BAADA (`EDUC-2026-BAADA-00031-GR1997-1`)

### F-27 · ⭐ An amendment is a RENAME of the same document — Document GUID is stable

Compared the `documentGUID` in `Grant Summary.csv`'s `Landing Page URL`
(captured **2026-04-23, before these amendments existed**) against the register's
Landing Page URL (captured **today, after**):

| Check | Result |
|---|---|
| `Grant Summary.csv` rows with a parsable GUID | 114 / 114 |
| GUID still present in today's register | **114 / 114** |
| ...of which the **Grant Number changed** | **7** |
| GUIDs that disappeared | **0** |

All seven renames are the seven amendments, and in every case the GUID is
**identical** before and after:

```
EDUC-2026-BAADA-00031-GR1997        -> EDUC-2026-BAADA-00031-GR1997-1
EDUC-2026-RutlandCSD-00003-GR2007   -> EDUC-2026-RutlandCSD-00003-GR2007-1
EDUC-2026-VDH-00012-MU0459          -> EDUC-2026-VDH-00012-MU0459-1
EDUC-2026-VDH-00023-MU0461          -> EDUC-2026-VDH-00023-MU0461-1
EE-2026-Vergennes -00003-GR2001     -> EE-2026-Vergennes -00003-GR2001-1
EE-2026-Washington-00013-GR2027     -> EE-2026-Washington-00013-GR2027-1
EE-2026-Winhall-00014-GR2022        -> EE-2026-Winhall-00014-GR2022-1
```

The parent number does **not** exist in the portal any more — only the `-1` form.

**This settles the open question in F-23: `Document GUID` survives amendment and
is the stable key.** (Survival across *signature* is still untested — no grant has
been signed since the April extract.)

Consequences:
- The `-1` join machinery — INV-11, FIN-2, `startsWith(gn + '-')` — exists only
  because the join is keyed on a mutating string. Keyed on GUID it is unnecessary.
- Merging an old extract with a new one **by Grant Number** produces 7 phantom
  duplicate grants. Keyed on GUID, they reconcile to 7 updates.
- The seven amendments are **not new grants that need discovering**. They are
  grants already in the dataset, under their pre-amendment names.

### F-28 · CORRECTION to F-12 / F-24 — the seven budgets are STALE, not MISSING

Earlier entries (and the v3 commit message) state that the seven amendments have
"no budget row" and that spend is measured "against a missing denominator". That
overstates it. The correct position:

- `grants[]` holds each of the seven under its **parent** number with its
  **2026-04-23** budget.
- `financial[]` holds the expenditure rows under the **`-1`** name.
- The dashboard's FIN-2 rule (`startsWith(gn + '-')`) joins parent → `-1`
  successfully, so the panels do render.

So the defect is **staleness, not absence**: the displayed budget is the
pre-amendment figure. The size of the error equals whatever the amendment changed.

Measured for BAADA:

| | `Apv Total` |
|---|---|
| Parent `GR1997`, `Grant Summary.csv`, 2026-04-23 | $10,000.00 |
| Amendment `GR1997-1`, portal, today | **$10,000.00** |

**Unchanged.** This amendment altered something other than the approved total —
the sidebar carries `Amendment Justification` and `Modification Summary` forms
that would say what. The remaining six are unmeasured; each needs its landing page
read to know whether its total moved.

### F-29 · Third auxNav sub-window is Risk Assessment — unmapped by the scraper

`div.auxNavSubWindow[data-aux-nav-parent-id="5006133"]` appears on both amended
grants inspected, holding `Risk Assessment` and `Risk Assessment - A1`. The
scrapers know only `5000008` (invoices) and `5000009` (QTRs). Risk Assessment has
never been captured, and is directly relevant to a risk/Signal dashboard.

### F-30 · Amendment-only sidebar forms

Present on amended grants, absent otherwise — a landing-page-level amendment
indicator independent of the grant-number suffix:

- `Amended Education Grant Agreement`
- `Amended MOU Education Grant Agreement`
- `Amendment Justification`
- `Modification Summary`

Also present and never scraped on any grant: `Project Goals and Objectives`,
`Project Schedule and Milestones`, `SubGranting Information`, `Budget Summary`,
`Status History`, `Attachment Repository`, `Risk Assessment`.

---

## Stage 3 — The Financial Reimbursement form is the budget ledger

User-guided navigation: grant -> March invoice -> April invoice -> FR form.

### F-31 · ⭐⭐ CORRECTION to F-24 and F-28 — the landing page NEVER shows the amended budget

The user stated it directly ("the only way to see budget modifications, go to the
invoice") and the data confirms it. For `EDUC-2026-RutlandCSD-00003-GR2007-1`:

| Source | `Apv Total` / Budget |
|---|---|
| Landing page `lblApvTotal`, read **today**, two months after the amendment | $51,750.00 |
| Invoice FR form, **March onward** | **$76,250.00** |

The landing page still serves the pre-amendment figure. **F-24 is wrong**: adding
the seven amendments to the grant list and re-running `grants_full_scrape.py`
would faithfully re-scrape landing pages and return the same stale numbers. It
would look like a successful fix and change nothing.

**F-28 is also wrong.** It recorded BAADA as a $0 amendment based on (a) the
landing page, which never updates, and (b) `Financial_Reimbursement_Detail.csv`,
which was scraped 2026-06-26 and only held BAADA invoices through March — before
the 2026-07-29 amendment. Read live from the **April** invoice:

| | Through March | **April invoice** |
|---|---|---|
| `BgtTotal` | $10,000.00 | **$20,000.00** |
| `BgtFedShare` | $10,000.00 | **$20,000.00** |
| `BgtReqMatch` | $0.00 | **$5,000.00** |
| `FundSourceAward1` | — | $20,000.00 |

BAADA's award **doubled and gained a $5,000 match requirement**. The invoice's
`SubmitDate` is 07/29/2026 — the same day the amendment was executed — so the
April invoice was held pending the amendment and then submitted against the new
budget.

Both of my earlier "unchanged" indicators were stale in different ways. **The FR
form is the only reliable budget source, and it must be scraped fresh.**

### F-32 · FR form field grammar (111 aliases; verified on BAADA April)

| Prefix | Meaning |
|---|---|
| `Bgt*` | Budget |
| `AdjBgt*` | Adjusted budget |
| `PE*` | Prior expenditure |
| `CPE*` | Current-period expenditure |
| `Bal*` | Balance |

Categories: `Salaries`, `Contract`, `Personal`, `Supplies`, `Travel`, `Equip`,
`OOE`, `ICTRC`, `OpEx`, `Total`, `FedShare`, `ReqMatch`, `HardMatch`, `SoftMatch`.
EE grants add `OP` / `DUI` / `DD` suffixed variants; DRE adds `*DRE`.

Fund source, up to three EAs: `FundSourceEA<n>`, `FundSourceAward<n>`,
`FundSourcePrior<n>`, `FundSourceCurrent<n>`, `FundSourceBalance<n>`.
For BAADA April: `FundSourceEA1 = NH26402-410`, `FundSourceAward1 = $20,000.00`.

### F-33 · Approval chain — captured already, and easy to wire up backwards

Every field the user asked for is **already in `Financial_Reimbursement_Detail.csv`**.
Verified against the March BAADA row:

| Field on screen | Alias / column | Value |
|---|---|---|
| EA source | `FundSourceEA1` | `NH26402-410` |
| Subrecipient Authorizing Official | `SubrecipientAO` | `Karren Meyer` |
| — its date | **`SubmitDate`** | `03/31/2026` |
| Comments | `Comments` | `MARCH INVOICE LOOKS GOOD 4/1/26 RPB.` |
| VTrans Program Coordinator | `ProgramCoordSignature` | `Robert Bigelow` |
| — its date | **`PCSigDate`** | `04/01/2026` |
| VTrans Program Administrator | `ProgramAdminSignature` | `Danielle Record` |
| — its date | **`PASigDate`** | `04/01/2026` |

> ⚠ `PA` = Program **Administrator**, `PC` = Program **Coordinator**, and the
> *subrecipient's* date is `SubmitDate` — **not** `PASigDate`. Wiring these by
> guesswork produces a plausible but wrong approval chain.

`scrape_financial.py` therefore needs **no new field work**. The entire gap is
that `merge_json()` never reads its output and it has not run since 2026-06-26.

### F-34 · Fourth auxNav sub-window — `5000007`, the parent link

An invoice's landing page carries
`div.auxNavSubWindow[data-aux-nav-parent-id="5000007"]` holding its parent
application with the parent's **GUID** and its **post-amendment** name. Combined
with F-27, this gives a child->parent walk that never touches a grant-number
string. Full map:

| parent-id | Contents | Scraped today? |
|---|---|---|
| `5000007` | parent application | ❌ |
| `5000008` | invoices | ✅ |
| `5000009` | quarterly reports | ✅ |
| `5006133` | Risk Assessment | ❌ |

### F-35 · ⭐ A SECOND kind of budget change — reallocation, total unchanged

`EDUC-INV-Apr-2026-VTCJC-00167` (parent `EDUC-2026-VTCJC-00014-MU0462`, **not** an
amendment). Read live from the FR form:

| Category | `AdjBgt*` |
|---|---|
| Salaries | **+8,000.00** |
| Contract | **−46,000.00** |
| *Personal subtotal* | *−38,000.00* |
| Supplies | **−30,000.00** |
| Travel | **+60,000.00** |
| Other Operating | **+8,000.00** |
| *OpEx subtotal* | *+38,000.00* |
| **Total** | **$0.00** |

Money moved out of Contract and Supplies into Travel. `FundFrom = 25`,
`FundTo = 26` records the fund transfer. `BgtTotal` stays $614,200.00 throughout.

**This change is invisible to every totals-based view:**

| Indicator | Shows the change? |
|---|---|
| Landing page `Apv Total` | ❌ never updates |
| `BgtTotal` / `Norm_Budget` | ❌ $614,200 before and after |
| `AdjBgtTotal` / `Norm_AdjBudget` | ❌ **$0.00** — the reallocation nets to zero |
| Per-category `AdjBgt*` | ✅ **only here** |

So there are **two distinct budget-modification types**, and they need different
detection:

1. **Amendment** — `BgtTotal` steps between invoice periods (BAADA $10,000 →
   $20,000 at the April invoice). Detect by diffing the series.
2. **Reallocation** — per-category `AdjBgt*` non-zero while `AdjBgtTotal` is zero
   (VTCJC April). Detect by scanning categories, never totals.

A dashboard that watches only `Norm_AdjBudget` reports "no budget change" for
type 2. In the 2026-06-26 extract, 6 of 377 rows carry a category reallocation and
1 of those has `AdjBgtTotal == 0` — invisible in a totals-only view. Those counts
are from a two-month-old scrape and are a floor, not the current figure.

Also captured on this form and not on BAADA's: `PESoftMatch` $17,620.36 /
`CPESoftMatch` $2,968.85 (soft-match tracking), `BgtReqMatch` $153,550.00.

### F-36 · `scrape_financial.py` already navigates by link — no clicking required

Confirmed by reading the script. Its docstring calls it **"v2 Step 2b"** — it was
written to slot into `master_scrape_v2.py` and never wired in.

```
reads  Grants_Invoices.csv  (READ-ONLY, never writes it)
  -> for each row with an http Invoice URL:
       1. goto Invoice URL   (/DocumentFramework/Index?documentGUID=...)
       2. find the <a> whose text == "Financial Reimbursement" -> href
       3. goto that form and parse
```

`Grants_Invoices.csv` is produced fresh by Step 2 on every run and carries the
`Invoice URL` column, so the whole FR corpus is reachable without a search, a
click, or a hand-maintained list. The manual click-path the user demonstrated is
only how a human reaches it.

**Everything needed for the budget ledger already exists and is already wired to
its own input. The single missing link is that nothing calls it and
`merge_json()` never reads its output.**

### F-37 · Incremental mode does not exist in `scrape_financial.py` yet

The script has four batch modes and **none of them skip already-scraped invoices**:

| Mode | Selection |
|---|---|
| `TEST` (default) | one invoice per grant type |
| `SAMPLE` | curated audit batch |
| `active` | every invoice whose parent is in `list_to_work.xlsx` (FY26) |
| `all` | every invoice in `Grants_Invoices.csv` with a URL |

There is no read-back of the prior output. Incremental selection has to be added.

### F-38 · ⚠ Incremental keyed on Invoice Number alone would silently lose data

**Invoices mutate after they are first written.** Evidence from this session:

- `EDUC-INV-Apr-2026-BAADA-00236` — the April invoice carries
  `SubmitDate 07/29/2026`, `PCSigDate 07/31/2026`, `PASigDate 07/31/2026`.
  Submitted and approved **three months after** its own period. An extract taken
  before 07/29 would hold that invoice with an empty approval chain, and a
  number-keyed incremental run would never revisit it.
- The same invoice's `BgtTotal` went $10,000 -> $20,000 on that submission. A
  skipped re-scrape keeps the old budget forever.

Current status distribution across 1,133 invoices in `Grants_Invoices.csv`:

| Status | Count |
|---|---|
| Payment Processed | 1113 |
| Invoice in Process | 9 |
| Accounts Payable Processing | 8 |
| Invoice Modifications Required | 2 |
| Program Coordinator In Review | 1 |

Twenty invoices are mid-flight right now, and `Invoice Modifications Required`
guarantees the row will change.

**Safe rule — re-scrape an invoice if any of:**
1. it is not in the prior extract, **or**
2. its current `Invoice Status` is not a terminal state (`Payment Processed`), **or**
3. its `Invoice Status` differs from the status recorded at last scrape.

⚠ **Blocker for rule 3:** `Financial_Reimbursement_Detail.csv` **does not carry an
`Invoice Status` column** (it has `Invoice Number`, `Invoice Period`,
`FR Form URL`, `ScrapedAt`). It must be added before status-aware incremental
selection is possible.

### F-39 · Sizing — one catch-up run, then near-zero

| | Count |
|---|---|
| Invoices in `Grants_Invoices.csv` | 1,133 |
| Already in the FR extract | 377 |
| **Never scraped** | **756** |
| Already scraped but non-terminal | 3 |
| **A status-aware incremental run would fetch** | **~759** |

The 756 backlog exists because the 2026-06-26 run was an `active` (FY26-only)
batch. After one catch-up, steady state is small: newly-appeared invoices plus the
~20 currently in flight. The user's instinct — run from the prior output and fetch
only what is new — is correct and makes this cheap to run often; it just needs the
status guard so mutating invoices are not frozen at their first observation.

### F-40 · ⚠ Status History / Attachment Repository are NOT deep-linkable

`Status History`, `Attachment Repository`, `Modification Summary` and `Notes` all
render as **bare, GUID-less hrefs, identical on every document**:

```
/DocumentFramework/DocumentStatusHistory
/DocumentFramework/DocumentAttachments
/DocumentFramework/DocumentModificationSummary
/DocumentFramework/DocumentNotes
```

The server resolves them against whichever document is current in the session.
Tested explicitly: context was set to `EDUC-INV-Apr-2026-VTCJC-00167`, then
`DocumentStatusHistory?documentGUID=<BAADA's GUID>&sym=...` was requested.

**Result: the GUID parameter is ignored — the page returned VTCJC's history.**

**Consequence for D-5 (deep links):** a dashboard link pointing at
`/DocumentFramework/DocumentAttachments` would open **whatever document the
operator last viewed**, not the intended one — silently, with no error. For
attachments, which the user flags as very sensitive, that is a
wrong-record-disclosure hazard, not merely a broken link.

**Correct pattern:** deep-link to the *document landing page* (which **is**
GUID-addressable and already captured as `Invoice URL` / `Landing Page`), and let
the operator click through to Attachments or Status History from there. One extra
click, always the right record. GGM never touches attachment files — it points at
the document, exactly as the user specified.

### F-41 · Status History content and what it costs

`table#DocumentProcessStepList` — a plain table, columns
`Status | Date/Time | Person | Notes`. For `EDUC-INV-Apr-2026-VTCJC-00167`:

| Status | Date/Time | Person | Notes |
|---|---|---|---|
| Invoice in Process | 6/1/2026 9:54:23 AM | JamieLee Kiley Bedard | |
| Invoice Submitted | 6/1/2026 10:00:27 AM | JamieLee Kiley Bedard | |
| Program Coordinator In Review | 6/1/2026 10:00:29 AM | JamieLee Kiley Bedard | |
| Program Administrator In Review | 6/3/2026 3:18:22 PM | Jean Carlo Vignatti | JCV |
| Accounts Payable Processing | 6/3/2026 3:29:09 PM | Danielle Record | |

**Cost:** because of F-40 it cannot be fetched standalone. It must follow a visit
to the parent document, which the FR scrape already does — so it is **one extra
navigation per invoice**, taking the crawl from 2 page loads to 3 (**+50%**), or
roughly +760 page loads on the catch-up run.

**Value against what is already free:** the FR form already yields
`SubmitDate`, `PCSigDate`, `PASigDate`, `ProgramCoordSignature`,
`ProgramAdminSignature` at zero extra cost. The user has stated that
**`PCSigDate` alone is what matters** — and that is already captured.

Status History adds only: intermediate transitions, the person per step, and
per-step `Notes`. **Recommendation: skip it for invoices.** If the transition
trace is wanted later, apply it to the 177 grant documents rather than the 1,133
invoices — same information shape, one seventh of the crawl.

### F-42 · ⭐ FR aliases differ by grant type — a naive read is blind to 49% of invoices

Investigating the incremental rule surfaced this. `PCSigDate` appeared missing on
38 of 377 FR rows. It is not missing — **the FR form uses different alias names per
grant type**, matching the script's own note ("DRE ~67, EDUC ~111, EE ~152,
TRCC ~111 fields").

| Concept | EDUC / TRCC | EE | DRE |
|---|---|---|---|
| **Budget total** | `BgtTotal` | **`BgtTotalTotal`** | **`lblBgtTotalDRE`** |
| PC signature date | `PCSigDate` | `PCSigDate` | **`lblPCSigDate`** |
| PC signature name | `ProgramCoordSignature` | `ProgramCoordSignature` | **`lblProgramCoordSignature`** |
| Submit date | `SubmitDate` | `SubmitDate` | **`lblSubmitDate`** |
| Payment | `GrantPayment` | `GrantPayment` | **`lblGrantPayment`** |
| Comments | `Comments` | `Comments` | **`txtComments`** |

Population under the correct per-type alias is **100%** in every cell — 159/159
EDUC, 32/32 TRCC, 154/154 EE, 32/32 DRE. **No data is missing.** It was an alias
mapping problem throughout.

**Impact:** any consumer reading `BgtTotal` directly gets **nothing for EE (154
rows) and nothing for DRE (32 rows)** — 186 of 377 invoices, **49%**. EE splits its
totals across OP/DUI/DD (`BgtTotalOP`, `BgtTotalDUI`, `BgtTotalDD`) with
`BgtTotalTotal` as the grand total; DRE uses the `lbl*DRE` family.

This is the same class of defect as F-26 (EE budget-total aliases missing from
`grants_full_scrape.py`) and reinforces the canonical-schema work already open in
`progress-tracker.md`: **normalise per grant type at write time**, so the dashboard
reads one field name and never carries per-type fallbacks.

`scrape_financial.py` itself is fine — it captures every alias dynamically with no
hardcoded list, which is why all three variants are present in the CSV. The
normalisation gap is downstream.

### F-43 · Incremental stop-condition — the user's rule validated

Proposed (user, 2026-08-25): keep re-scraping an invoice until it reaches
`Accounts Payable Processing`, then stop.

**Sound, and conservative.** From the observed lifecycle
(`Invoice in Process -> Invoice Submitted -> Program Coordinator In Review ->
Program Administrator In Review -> Accounts Payable Processing -> Payment
Processed`), AP Processing sits *after* both signatures, so the financial figures
and the approval chain are already fixed when it is reached.

**Simpler and cheaper equivalent:** stop once the **type-mapped PC signature date**
is populated — `PCSigDate` for EDUC/TRCC/EE, `lblPCSigDate` for DRE. It is the
field the user cares about (stated 2026-08-25), it arrives one step earlier than
AP Processing, and it comes from the FR fetch itself — so **no `Invoice Status`
column is needed in the output at all**, removing the F-38 blocker.

Against the 2026-06-26 extract this leaves only **6 invoices** unsigned and still
in scope (3 EDUC, 3 EE); the other 371 are final.

⚠ **One guard to keep.** `Invoice Modifications Required` can send a signed invoice
back. `Grants_Invoices.csv` carries fresh status on every run, so a regression is
detectable for free — re-scrape any invoice whose status moves backwards, even if
it already has a signature date. Cheap insurance against silently freezing a
reopened invoice.

---

## Stage 4 — What the index actually consumes

### F-44 · `Application Status Report SHSO.xlsx` feeds the index: NOTHING

`merge_json()` reads six files. That report is not one of them (F-1). Confirmed by
reference count in both `index.html` (v1) and `test_v2/index.html`:

| Field | refs in index |
|---|---|
| `Days In Current Status` | **0** |
| `Days in Status` | **0** |
| `Application ID` | **0** |
| `Status Date` | **0** |
| `PD Phone` / `PD Email` | **0** |
| `FO Phone` / `FO Email` | **0** |
| `AO Phone` / `AO Email` | **0** |

The contact cards rendered at `test_v2/index.html:1341-1343` read
`grant["Authorizing Official"]`, `grant["Project Director"]`,
`grant["Financial Officer"]` — from `grants[]`, i.e. **`Grant Summary.csv`**, which
carries **names only, no phone and no email**.

So everything the Application Status Report adds is currently absent from the
dashboard: the three phone numbers, the three email addresses, `Application ID`,
`Status Date`, and the two aging columns.

### F-45 · The "last successful run" indicator the user asked for already exists

`test_v2/index.html:1068` and `setHeaderMeta()` at 1085:

```js
const stamp = manifest?.generated || data.generated;
dataGenerated = stamp ? new Date(stamp).toLocaleString() : "unknown";
// -> header shows "Data as of <timestamp>"
```

with an existing comment stating it deliberately uses the scrape timestamp rather
than today's date, "which would make stale data look freshly refreshed".

**The admin signal is therefore already built.** What breaks it is F-7: `publish()`
writes a fresh manifest even when a stage failed, so the header advances to the
failed run's time. Gating publish on stage success (user requirement, 2026-08-25)
is exactly what makes this indicator trustworthy — a failed 10:00 run then leaves
the header reading 20:00, which is the behaviour the user described wanting.

### F-46 · ⭐ The FR drill-down UI is already built in `test_v2/index.html`

Not a gap — a *finished consumer waiting for data*:

- `1074` counts `invoices.filter(i => typeof i.reimbursement === "object")` and
  renders a header banner: **"⚠ No FR breakdown data in this file"** when zero.
- `1501` reads `r.reimbursement` per invoice row, with an expand/collapse caret and
  an "⛁ expenses" tag.
- `1531 frDrilldown(fr)` renders canonical chips from
  `Norm_Budget`, `Norm_AdjBudget`, `Norm_PriorExp`, `Norm_CurrentExp`,
  `Norm_Balance`, `Norm_Payment`, plus an EE per-category table over
  `{Bgt|AdjBgt|PE|CPE|Bal}Total{OP|DUI|DD|Equip}`, plus reviewer comments.
- The invoice row already renders a deep link from `Invoice URL` — **D-5 satisfied
  in the existing code.**

### F-47 · `scrape_financial.py` ALREADY normalises per grant type

Correcting the scope of F-42: the alias divergence is solved *inside the FR
extract*. `Norm_*` population is **100% across all four grant types**:

| Type | n | Budget | AdjBudget | PriorExp | CurrentExp | Balance | Payment |
|---|---|---|---|---|---|---|---|
| EDUC | 159 | 159 | 159 | 159 | 159 | 159 | 159 |
| TRCC | 32 | 32 | 32 | 32 | 32 | 32 | 32 |
| EE | 154 | 154 | 154 | 154 | 154 | 154 | 154 |
| DRE | 32 | 32 | 32 | 32 | 32 | 32 | 32 |

The EE per-category fields the dashboard expects are also fully populated
(`BgtTotalOP`, `BgtTotalDUI`, `BgtTotalDD`, `BgtTotalEquip`, `AdjBgtTotalOP`,
`BalTotalOP` — all 154/154).

**F-42 therefore applies only to the *grants* layer** (`grants_full_scrape.py`'s
budget-totals block, F-26 / LOG-2), not to the FR layer.

### F-48 · The remaining gap is one join

```
scrape_financial.py  writes Norm_* per invoice        ✅ exists
test_v2/index.html   reads invoice.reimbursement.Norm_*  ✅ exists
merge_json()         nests FR rows onto invoices      ❌ MISSING
```

The producer and the consumer already agree on the schema. Nothing needs
designing — `merge_json()` has to key the FR rows by `Invoice Number` and attach
each as `invoice.reimbursement`. That is the whole integration.

### D-8 · Contacts are PER GRANT, never per organization  ⚠ hard constraint

**User correction, 2026-08-25:** organization-level contact data must not be used.
An organization runs multiple grants with **different points of contact on each**.
The Application Status Report is required because it states, per grant, who to
contact.

Verified across the 177 grant-level rows:

| | |
|---|---|
| Organizations running >1 grant whose contacts **differ between grants** | **27** |
| Department of Motor Vehicles | **16 grants, 9 distinct Project Directors** |

DMV also varies its Financial Officer (Heather Matott vs Russell Johnstone) across
its own grants. Keying contacts on organization would be wrong for 27 orgs.

**Rule:** join contacts on `Application ID` (= grant number). Never on `Grantee` /
`Organization`. Never cache a contact at org level.

### F-49 · The Organization page is not a contacts source (independent of D-8)

`/Organization/Index?keyID=…` carries **no role labels** (no Project Director /
Financial Officer / Authorizing Official), **no `data-igx-alias` fields**, and a
single email + phone for the org as a whole — for BAADA, a personal email / phone (removed 2026-12-02)
which belong to one of the three people, not all three. Unusable even
before D-8 rules it out.

### F-50 · Landing-page contact names agree with the Application Status Report

The `lblOrganizationAOs` / `lblOrganizationPDs` / `lblOrganizationFOs` aliases are
misleadingly named — the values are **per document**, not per organization.
Compared across the 107 grants present in both sources (321 comparisons):

| Role | Disagreements |
|---|---|
| Authorizing Official | **0 / 107** |
| Financial Officer | 1 / 107 |
| Project Director | 2 / 107 |

All three are name-formatting only — `Jon` vs `Jonathan Marcoux`,
`Chris` vs `Christopher Norton`, `Jessica Perron` vs `Jessica Perron-Hall`.

**No correctness defect in the current dashboard.** The landing page supplies
correct per-grant *names*; the Application Status Report is the only source of
**phone and email**, and is authoritative for the full contact block.

### F-51 · ReportBuilder renders a scrapable Kendo grid — Excel is not required

`ReportBuilder/Report?stringGUID=fd3132e6-…` (SHSO Financial Report), after Search:

- `div.k-grid` / `table.k-grid-table` — a real Kendo grid, columns identical to the
  Excel export (`Document Name`, `Grant Number`, `Project Title`, `Organization`,
  `EA`, `Monthly October`, `Monthly October Match`, …)
- Pager: **"1 - 25 of 274 items"**, 11 pages
- Page-size selector: **`25 · 50 · 75 · 100 · All`**

Selecting **All** renders the full set in one page — no pagination loop, no
download, no Excel. Strictly better than the CustomSearch grid (F-17), which is
fixed at 50 rows per page.

All 8 sources are therefore web pages: `DocumentList` via CustomSearch (F-16), the
other 7 via ReportBuilder. **"No Excel" does not mean "no reports" — it means
reading the report grids as HTML.** Every field survives.

---

## Stage A — built and verified (2026-08-25 13:16)

`v3/scripts/master_scrape_v3.py`, 437 lines. Attaches to an already-logged-in
browser over CDP; refuses to launch a browser or log in. All 7 ReportBuilder
reports scraped **strictly sequentially**, one page at a time.

### F-52 · Excel is provably redundant — all 7 reports reproduce their export

Excel exported 09:51–09:52; HTML scrape 13:16. Two independent extraction methods,
3.5 hours apart.

| Report | Rows | Columns | Key-set loss |
|---|---|---|---|
| AOT MonitoringReporting 2025 | 399 = 399 | ✅ | 0 |
| AOT RequisitionClaimsInvoices 2025 | 1127 = 1127 | ✅ | 0 |
| SHSO Financial Report | 274 = 274 | ✅ | 0 |
| Application Status Report SHSO | 1703 = 1703 | ✅ | 0 |
| Status Report | 2302 = 2302 | ✅ | 0 |
| Organization Details Report | 69 = 69 | ✅ | 0 |
| Supervisors Report | 1540 = 1540 | ✅ | 0 |

**Zero rows lost and zero rows gained on every report.** Column names and order
identical throughout.

> ⚠ Correction to an intermediate claim made during this session: I reported that
> 5 reports had *more* rows than the exports. That was wrong — I was comparing
> against counts taken from the **2026-08-14** files early in the session, before
> the operator's 09:51 pipeline run refreshed them. The counts match exactly.

### F-53 · Cell-level differences — three kinds, all benign or favourable

**1. Number formatting (expected).** HTML renders display strings, Excel stores
numbers: `1,398.84` vs `1398.84`, `0.00` vs `0`. Same value.
→ Stage G must strip thousands separators when normalising.

**2. The scrape is STRICTLY BETTER on ZIP codes.** Excel coerces Vermont ZIPs to
integers and **drops the leading zero**:

| Organization | Scrape | Excel |
|---|---|---|
| Barre City - Police Department | `05641` | `5641` |
| Town of Woodstock | `05091` | `5091` |
| Town of Winhall | `05340` | `5340` |

All 69 organizations are affected. Moving off Excel fixes a silent data corruption
that has been present in every export ever taken.

**3. Two genuine data changes in 3.5 hours** — the freshness argument, demonstrated:

| Application ID | Field | 09:51 export | 13:16 scrape |
|---|---|---|---|
| `EE-2027-Washington-00007` | Authorizing Official | Bret Meyer | **Marc Poulin** |
| `EDUC-2027-WindhamCSD-00013` | Project Director | Christopher Norton | **Kaylie Cadorette** |

Both are FY2027 applications in review — exactly where contacts churn during the
signing cycle. A once-daily Excel export would have carried the stale names all day.

### F-54 · Implementation notes worth keeping

- **Page size is set via the grid's own API, not a dropdown click.** Kendo's
  `.k-pager-sizes` popup is virtualised (DOM nodes recycle on scroll), so a
  simulated click intermittently hits a stale node. `set_page_size()` calls
  `dataSource.pageSize()` through `page.evaluate` — the same code path the
  dropdown's own change handler invokes. Read-only, client-side paging state only.
  ⚠ It depends on `window.jQuery` and Kendo internals, so a vendor upgrade breaks
  it. The page-size-100 + next-page fallback is implemented but was never exercised
  live, because `All` succeeded on every report including the 2302-row Status Report.
- **The paging wait checks row COUNT as well as first-row TEXT.** A page-size change
  leaves row 0 identical and only grows the count; a next-page click changes the
  text but may keep the count. Checking text alone — as originally specified —
  would have hung on every page-size change.
- **The retry-at-end path was exercised for real.** Supervisors Report failed its
  first pass (Search timed out waiting for the grid) and was recovered by the
  end-of-stage retry. Working as designed, on the largest report.

---

## Stage F catch-up — ABORTED. The script account cannot authenticate.

### F-55 · ⚠ `scrape_financial.py`'s login is failing — 100% of fetches returned the Login page

Launched `scrape_financial.py all` (1133 invoices). Killed at **90/1133 with 90
skips and zero successes** — every invoice logged
`no 'Financial Reimbursement' link — skipping`, across DRE *and* EDUC.

**Not a DRE problem, not a selector problem, not the F-6 URL redirect.** Diagnosed:

| Test | Result |
|---|---|
| Same invoice opened in the operator's browser session | FR link present: `text='Financial Reimbursement'` |
| Script's own login via `/Account/Login`, then GET | **HTTP 200, 17,679 bytes, `<title>Login</title>`, zero DocumentForm links** |
| Retried against the correct `/IGXLogin/Index` with a 15 s settle | Still lands on `Login`, `AUTH=False` |
| Forced navigation to `/Dashboard` after login | Bounced back to `IGXLogin/Index?ReturnTo=%2FDashboard` |

The keyring credentials for the service account are **not authenticating**. The
page is reached fine; the session is never established, so every authenticated GET
returns the login page, which contains no FR link — hence the uniform skip.

**Testing stopped after 3 attempts** to avoid locking a production account. The
cause needs the operator: expired/changed password, a locked account, or the
service account now also requiring the extra verification step the operator's own
account has.

### F-56 · The script reports success it never verified

`scrape_financial.py` prints `✓ Logged in` immediately after clicking `#btnLogin`,
with no check that the session exists. `master_scrape_v2.py` does the same. A
credential failure therefore presents as *"the portal stopped exposing FR links"*
rather than *"login failed"* — the run continues for its full length, skipping
everything, and would have finished by **overwriting a good 377-row dataset with
an empty one**.

**Fix for v3:** assert `"/Dashboard" in page.url` after login and abort loudly
otherwise. (This was proposed as part of F-6 and withdrawn when F-6 was ruled not
a bug. The URL half of F-6 was indeed not a bug — **the missing assertion was.**)

### No data lost

`Financial_Reimbursement_Detail.csv` is untouched: still **377 rows, ScrapedAt
2026-06-26**. The script writes only after the full gather, so killing it mid-run
wrote nothing. A copy was taken beforehand regardless:
`scripts/_fr_baseline/Financial_Reimbursement_Detail_2026-06-26.csv`.

### Implication for v3 — this failure mode is already designed out

`master_scrape_v3.py` never logs in. It attaches to an already-authenticated
browser over CDP and refuses to run otherwise, so it cannot silently operate
unauthenticated. Stage F must inherit that model rather than porting
`scrape_financial.py`'s own login.

### D-9 · Legacy data is carried, never enriched

**User, 2026-08-25:** `old_gears_data.json` (FY19–FY24) must be carried into the
new system so nothing disappears, but there is **no intention of back-filling it**
with new-system data. Legacy grants show whatever they already have; the current
work must be shown in full.

Verified in the 2026-08-25 output:

| | Legacy | Current |
|---|---|---|
| grants | **482** (all carried, **byte-identical**, 0 altered) | 114 |
| grants with `contacts` | **0** | **114** |
| grants with `Document GUID` | **0** | **114** |
| invoices | **5272** (all carried) | 1133 |
| invoices with `reimbursement` | **0** | 377 |
| financial rows | 465 (all carried) | 274 |

Nothing is lost in any section and nothing legacy is modified. Enrichment —
contacts, register GUIDs, FR nesting — applies only to current-GEARS records.

**Implementation rule:** enrichment joins must be driven from the *register* (the
177 live documents), never from the merged `grants[]` array. Driving from the
merged array would attempt to enrich 482 legacy rows that have no counterpart in
the portal, producing either silent misses or bad matches.

**Incidental:** `old_gears_data.json` contains 1735 `qtrs` rows but only 1660
distinct `QTR Number` values — 75 duplicate keys in the source export. All 1735
rows are carried; the duplication is pre-existing vendor data, not a merge defect.
Recorded so it is not later mistaken for one.

### D-9 (amended) · `old_gears_data.json` is frozen

**User, 2026-08-25:** that run was already executed and **nothing about it will
change**. It is the only input taken verbatim. The sole processing applied is a
set of **renaming notes correcting vendor inconsistencies** — nothing else, and
no back-filling from the new system.

Treat it as an immutable historical artifact: read-only, append-only into the
merge, never re-derived and never enriched.

### D-10 · No hardcoded field mappings — pull meaning from the system

**User, 2026-08-25:** *"no hard code for this stage, it has to be pulled from the
system — this script is a workaround for the lack of an API from the vendor."*

This rules out the obvious fix for LOG-2 (F-26). Adding EE and DRE alias variants
to the 24-entry budget-totals block would only relocate the defect: the next grant
type, or the next vendor rename, breaks it again silently — exactly how all 48 EE
grants came to return an empty `Apv Total` in the first place.

### F-57 · The landing page exposes its own semantics — Stage D can be label-driven

Walking up the DOM from `data-igx-alias="lblApvTotal"` on an EDUC landing page:

```
[0] span.labelNoBorder                 $10,000.00
[5] div.repeatableBoxSeparator         Total | $10,000.00 | $10,000.00
[7] section.col-sm-12.pad-15           Budget Category | Federal Requested Amount
                                       | Estimated Approved Amount
                                       Personal Services | Salaries and Benefits | $0.00 | $0.00
                                       Contract Services | $10,000.00 | $10,000.00
                                       Total Personal Services | ...
```

The immediate element carries no human label — `aria-label` merely repeats the
internal alias — but the **enclosing section renders column headers and row
labels as vendor text**.

So the approved federal total is addressable structurally as
**(row `Total`, column `Estimated Approved Amount`)** rather than by the internal
name `lblApvTotal`. The meaning comes from the portal, satisfying D-10.

**Design for Stage D:**
1. Harvest the budget section as a **label matrix** — row label × column header ×
   value — plus every `data-igx-alias` / `data-igx-saved` pair, raw and complete.
   Nothing is discarded, so a vendor change is visible rather than silent.
2. Derive canonical fields from the matrix, keyed on rendered labels.
3. If an expected label is absent, **fail loudly** — never fall back to a
   different figure. The current silent fallback to the match-inclusive
   `Apv Program Total` is precisely LOG-2.

⚠ **Unverified:** whether EE and DRE landing pages use the same column headers
(`Federal Requested Amount` / `Estimated Approved Amount`) as EDUC. This must be
confirmed against an EE page before Stage D is built — EE is the type currently
broken, and EE budgets are split OP/DUI/DD, so its table may be shaped
differently. An attempt to fetch one was abandoned when the portal began timing
out (see below).

### F-58 · Portal instability observed 2026-08-25 ~15:0x

Both an interactive navigation and the running catch-up scrape hit
`ETIMEDOUT 52.227.143.66:443` **on the same request**, at invoice 214/1133.
Portal-side, not client contention. The catch-up's retry pass is expected to
recover it. Recorded because at 3–4 runs/day this will recur, and the run must
degrade rather than publish a partial dataset — which is what D-7's publish gate
now guarantees.

### F-59 · ⚠⚠ A mid-run session loss degrades silently into data destruction

Second catch-up attempt, with a confirmed human login, aborted manually at
312/1133:

| | |
|---|---|
| successful | **199** (last one at **#211**) |
| skipped `no 'Financial Reimbursement' link` | **97** — every invoice from #216 on |
| network errors | 16 (11 × DNS `ENOTFOUND`, 2 × `ECONNRESET`, 2 × `ETIMEDOUT`, 1 × 120 s timeout) |

The DNS/network instability around #214 killed the session. From #216 onward
every authenticated GET returned the login page, which carries no FR link, so
every invoice logged a benign-looking "skipping" line. **No error was raised and
the run continued happily toward completion.**

**The destructive part:** `scrape_financial.py` writes its results by *replacing*
the output file, not merging into it. Had the run finished, it would have written
**199 rows over the existing 377**, deleting 178 rows of good data while
reporting success. The only reason it did not is that the run was watched and
killed at 312.

This is the same root cause as F-55/F-56 — *no session-health check* — but with a
worse outcome, because this time login initially **succeeded** and then lapsed
mid-run. A login-time assertion alone would not have caught it.

**Three requirements for v3 Stage F, all mandatory:**
1. **Check session health continuously, not just at login.** A run of consecutive
   "no FR link" results is not a data property — it is an auth failure. Abort on a
   short consecutive-skip streak (e.g. 5) and say why.
2. **Merge, never replace.** Incremental output must be unioned with the prior
   extract keyed on `Invoice Number`. A run that collects fewer rows than it
   started with must never be able to shrink the dataset.
3. **Never publish a shrinking dataset silently.** If the record count drops
   versus the previous run, that is a gate failure for Stage G, not a new
   baseline.

Requirement 2 also removes the need for perfect runs: a 20 %-complete run simply
contributes its 20 % and the next run continues, which suits a job that runs 3–4
times a day on a flaky network.

---

## D-11 · ⭐ The Application Status Report is the change feed — it drives every run

**User design, 2026-08-25.** Run the Application Status Report **first**. Diff it
against the previous snapshot. Scrape only the documents that changed. If nothing
changed, finalise and publish.

### Why it beats the register diff (Stage C as built)

| | Register (Stage B) | **Application Status Report** |
|---|---|---|
| Documents covered | 177 — grants only | **1703 — grants + invoices + QTRs** |
| Fields per row | 11 | 16, including 9 contact fields |
| Fetch cost | 5 page loads | **1** |
| Detects contact changes | ❌ | ✅ |

All 1703 rows carry a `Status`, so one report is a complete change feed for the
whole portal: new documents, status transitions on grants, invoices *and*
quarterly reports, and personnel changes.

### The insight that makes it necessary, not merely faster

**A Project Director change updates the report without triggering any status
change.** A status-based detector cannot see it, so the dashboard would keep
showing a stale point of contact indefinitely.

This was observed live before it was articulated — F-53 recorded two contact
changes between the 09:51 Excel export and the 13:16 scrape:

| Application | Field | 09:51 | 13:16 | Status |
|---|---|---|---|---|
| `EE-2027-Washington-00007` | Authorizing Official | Bret Meyer | Marc Poulin | **unchanged** |
| `EDUC-2027-WindhamCSD-00013` | Project Director | Christopher Norton | Kaylie Cadorette | **unchanged** |

Both remained `Application In Review` with an unchanged `Status Date`. Only a
full-row comparison catches these.

### Detection rule

Hash each row over **all columns except `Days In Current Status`**, keyed on
`Application ID`. Classify as new / changed / unchanged, then fetch only the
changed documents (grant → budget + IC, invoice → FR form, QTR → status).

> ⚠⚠ **`Days In Current Status` MUST be excluded from the hash.** It increments
> daily, so including it marks all 1703 documents changed every morning. The
> optimisation would appear implemented while delivering nothing — every run would
> still scrape everything. It is also the column the user has confirmed is broken.

### Effect

Replaces ~1133 FR fetches per run with a fetch of only what moved — the user
reports 3 modified documents today. A quiet run becomes one report fetch plus a
merge, which is what makes 3–4 runs per weekday practical.

### ⚠ Residual blind spot, accepted knowingly

The report carries status, not money. A budget edit on an invoice already at
`Payment Processed`, with no status change and no contact change, would be
invisible to this detector. Judged near-zero risk — terminal invoices are not
re-costed, and both change types examined today (BAADA's amendment, VTCJC's
reallocation) moved through status transitions. Recorded so it is a known
limitation rather than a future surprise. A periodic full sweep (e.g. weekly)
would close it if it ever matters.

### Consequence for the build

Stage C is re-scoped: the register diff becomes a secondary check for the GUID
rename signal (F-27), while the Application Status Report diff becomes the
**primary driver** of every run. Stage A must therefore run this report first, not
in arbitrary order.

### F-60 · ⭐ The SHSO Financial Report is a ledger of PAYMENTS — verified

**User's model, 2026-08-25:** the Financial Report only changes when an invoice
reaches `Payment Processed`; it does not move while the invoice is upstream of
Accounts Payable.

**Verified exactly.** For `EDUC-2026-BAADA-00031-GR1997`, every monthly column
equals that month's invoice `GrantPayment`, to the cent:

| Month | Financial Report | Invoice payment |
|---|---|---|
| October | 1,000.00 | 1,000.00 |
| November | 155.00 | 155.00 |
| December | 1,000.00 | 1,000.00 |
| January | 250.00 | 250.00 |
| … | … | … |
| July | 2,000.00 | 2,000.00 |
| **Total** | **13,405.00** | **13,405.00** |

Generalised across every grant whose invoice set is fully captured in the FR
extract: **15 of 15 reconcile to the cent, 0 mismatches**, spanning EDUC, TRCC,
EE and DRE.

### Consequences

1. **`financial[]` only needs refreshing when an invoice reaches
   `Payment Processed`.** Under D-11, that is a specific status transition the
   change feed already detects — so the report can be skipped entirely on runs
   where no invoice was paid.
2. **It is a derived view, not an independent source.** Everything in it is
   recoverable from FR `GrantPayment` grouped by invoice month.
3. **Therefore it is a free integrity check (INV-12).** Sum of `GrantPayment`
   over `Payment Processed` invoices must equal the Financial Report's monthly
   total, per grant. A mismatch means the scrape is incomplete, an invoice status
   is stale, or the vendor's own numbers disagree — all worth surfacing rather
   than silently rendering.

### ⚠ The alias trap struck again — third time today

The first reconciliation run reported **6 mismatches, all DRE, all showing
`paid = 0.00`** against report totals of up to $39,880.51. The data was fine.
DRE renders **`lblGrantPayment`** where every other type renders `GrantPayment`
(F-42), so the payment column read as empty and the check invented six confident
financial discrepancies.

Same root cause as LOG-2 (F-26) and the EE/DRE budget-total divergence (F-57).
Reading a vendor alias without type-mapping does not fail loudly — it produces
plausible, precisely-wrong numbers. This is the third independent instance in one
day and is the strongest argument yet for D-10: capture everything raw, map
explicitly per type, and fail loudly on a missing label rather than defaulting.

### F-61 · The payment boundary is `Payment Processed`, not Accounts Payable — verified

`EDUC-INV-May-2026-VTDPS-00210`, status `Accounts Payable Processing`:

| Field | Value |
|---|---|
| `GrantPayment` | $14,629.67 |
| `PCSigDate` | 08/24/2026 — **signed** |
| `PASigDate` | 08/24/2026 — **signed** |
| `PETotal` | $245,106.83 |
| `CPETotal` | $14,629.67 |

Its parent grant's Financial Report contains **October through April — no May row.**

So an invoice can be fully signed by both the Program Coordinator and the Program
Administrator, carry a payment amount, and sit in Accounts Payable, while the
ledger still does not show it. **The Financial Report registers only at
`Payment Processed`.**

### INV-13 · `PETotal` reconciles against the Financial Report

Summing that grant's Financial Report months:

```
17,959.11 + 14,897.49 + 26,441.26 + 79,028.11
         + 14,166.39 + 27,144.24 + 65,470.23  =  245,106.83
```

Exactly the invoice's `PETotal`, to the cent. Two independently maintained vendor
views agreeing gives a second free integrity check:

> On any invoice, `PETotal` == sum of the Financial Report's monthly columns for
> all prior months of that grant. A mismatch means a missed payment, a stale
> scrape, or a vendor inconsistency — surface it rather than render it.

(INV-12, from F-60: sum of `GrantPayment` over `Payment Processed` invoices ==
the Financial Report's monthly total per grant. Verified 15/15.)

### F-62 · A dashboard state neither vendor view shows: AWAITING PAYMENT

Between `Program Administrator` signature and `Payment Processed` there is a real
window where money is fully authorised but absent from the ledger. For the grant
above that is **$14,629.67 committed and undisbursed** — invisible in the
Financial Report (not yet paid) and unremarkable in the invoice list (just another
status).

GGM can show it because it holds both views. Proposed derived field per grant:

```
awaiting_payment = sum(GrantPayment) over invoices whose status is past
                   signature but not yet Payment Processed
```

There are 14 non-terminal invoices portal-wide right now, 8 of them at Accounts
Payable Processing.

---

## D-12 · The optimised run — check, stop, or act

**User, 2026-08-25:** *"run, check — no changes, stop. Changes detected, verify,
run the changes, and there you go."*

```
1. FETCH   Application Status Report                        1 request, ~10s
2. DIFF    vs status_snapshot.csv, hashing every column
           EXCEPT Days In Current Status                    offline
3. STOP    if nothing changed -> commit snapshot, done      a quiet run ends here
4. ACT     only on what changed:

     contact fields only    -> NO FETCH AT ALL. The report already carries the
                               new contact; merge it straight into the JSON.
     grant row changed      -> landing page (budget + IC) + register row
     invoice changed        -> that invoice's FR form
     invoice -> Payment Processed
                            -> ALSO refresh the SHSO Financial Report (F-60/F-61:
                               it moves at this transition and no other)
     QTR changed            -> status already in the report; no fetch

5. VERIFY  INV-12 and INV-13 against the refreshed data
6. MERGE   union on key; never replace, never shrink
7. PUBLISH gated on every stage that ran having succeeded
8. COMMIT  the snapshot ONLY after a successful publish
```

**Why step 4's first branch matters:** a Project Director change costs *zero*
fetches. The Application Status Report already contains the new value, so the
change is detected and applied in the same request. Under the old model this
change was not merely expensive — it was undetectable (F-53, D-11).

**Cost profile.** A quiet weekday run is one request and a diff. A typical run —
the user reported 3 modified documents today — is one request plus three. The
full 1133-invoice pass being run now is a one-time baseline, not a recurring cost.

**The AOT reports are dropped entirely** — verified fully redundant with the
Application Status Report (identical 1127 invoice keys, identical 399 report keys,
zero status disagreements).

### D-13 · Zero expenditure is EXPECTED for AOT-internal orgs — and the key is the ORGANIZATION, not `LU`

**User, 2026-08-25:** *"within VTrans they do send us invoices — we cannot pay
ourselves, it takes another path."*

**The reason is intra-agency payment, not a reporting preference.** SHSO sits
inside the Agency of Transportation, so it cannot pay a VTrans-internal unit
through the grant payment mechanism. Those invoices are still submitted and
progress reports still filed, but payment routes elsewhere and never reaches the
Financial Report ledger. A $0 expenditure figure is therefore correct and must
never be flagged as missing data.

This rationale — rather than "they use another system" — is what makes the list
extensible: any VTrans-internal unit qualifies; any external grantee does not.

**Verified — organizations that are entirely zero in the Financial Report:**

| Organization | Rows | Total |
|---|---|---|
| `AOT Employee Grant Org` | 3 | **$0.00** |
| `Agency of Transportation` | 1 | **$0.00** |

⚠ **State agency does NOT imply exempt.** Other state bodies report normally, in
seven figures:

| Organization | Rows | Total |
|---|---|---|
| Department of Public Safety | 16 | $1,208,887.64 |
| Vermont Department of Health | 7 | $969,190.99 |
| **Department of Motor Vehicles** | 14 | **$44,373.46** |

DMV is explicitly **not** exempt despite sitting under the AOT umbrella — it is a
payable counterparty and reports real expenditure. Only the two units SHSO cannot
pay are exempt.

⚠ **Do NOT key this rule on the `LU` document-id prefix.** All four of those grants
carry `LU` numbers, which makes `LU` look like the signal. It is not — other `LU`
grants report real expenditure:

| Grant | Total |
|---|---|
| `EE-2026-VTDMV-00017-LU0240` | $8,407.73 |
| `EDUC-2025-VTDMV-00018-LU0234` | $5,900.95 |
| `EDUC-2026-VTDMV-00021-LU0241` | $4,632.82 |
| `DRE-2025-VTDMV-00010-LU0237` | $1,361.09 |

`LU` totals **$44,373.46 across 12 non-zero rows**. Suppressing on the prefix would
silently write all of it off as an expected zero.

**Implementation:** maintain an explicit `NO_FINANCIAL_REPORTING` organization list
(currently `AOT Employee Grant Org`, `Agency of Transportation`). For those grants:
- render expenditure as *"reported externally"*, not `$0` or "missing"
- exempt from utilisation / burn-rate signals
- exempt from INV-12 and INV-13 reconciliation, which would otherwise flag them
- still expect invoices and progress reports — absence of THOSE is a real finding

**Distinguish from ordinary unspent EAs.** The other 26 zero rows are individual EA
lines with no spend yet on normal grants (Montpelier, WindsorCSD, St. Johnsbury,
Randolph…). Those are genuine zeros on reporting grantees and must stay visible —
they are exactly the under-utilisation the dashboard exists to surface. Only the
two organizations above are exempt.

### F-63 · ⚠ Stored FR form URLs are session-dependent — a third instance of F-40

**User, 2026-08-26:** *"the FR link doesn't work — the link is a construction of
what you have open. If I have April open and click the form for July, it shows
April."*

**Confirmed.** Session context was set to `EE-INV-Oct-2026-Vergennes -00005`, then
the *stored* `FR Form URL` for `TRCC-INV-Apr-2026-AOT Employ-00137` was requested
directly. It returned neither invoice's figures — the expected `$115,000.00` was
absent. The URL's own `omnGUID`/`pgeGUID`/`opgGUID` do not address the document;
the session's current document does.

Same defect as `DocumentStatusHistory` and `DocumentAttachments` (F-40). Third
instance, so treat it as the portal's general rule: **only `/DocumentFramework`
landing-page URLs carrying `documentGUID` are addressable. Every sub-form URL
resolves against session state.**

### F-64 · Why the scrape is nonetheless correct — two different access patterns

This does NOT invalidate the concurrency finding (F-…, A/B tested). The two
patterns differ:

| Pattern | Context | Result |
|---|---|---|
| `GET /Index?documentGUID=X` then immediately `GET` the FR link found in that response | set to X moments earlier | **correct** |
| `GET` a *stored* FR URL later, from another document's context | whatever the session last opened | **wrong** |

The scraper always does the first; a dashboard click does the second.

**Verified on real data:** 12 invoices captured during the concurrent run were
re-fetched one at a time and compared on `Norm_Budget` and `Norm_CurrentExp` —
**12/12 identical, 0 mismatched.** The concurrent extract is sound.

### Dashboard fix

`frDrilldown()` linked to `fr["FR Form URL"]`. It now links to the invoice's
**landing page** (`Invoice URL`), which is GUID-addressable, with Financial
Reimbursement one click away — the same workaround adopted for attachments under
D-5. The stored FR URL is retained in the data as provenance but must never be
rendered as a clickable link.

**Rule for any future link in the dashboard:** only ever deep-link to a
`documentGUID`-bearing landing page. Never to a sub-form.

---

## Decisions (continued)

**D-4 · A reallocation is not an amendment, and must not be modelled as one.**
(user, 2026-08-25)

VTCJC requested no additional money. Items and expenses were moved between
categories, so no amendment was raised — the grant number never changes and no
`-1` document is created. Under the current status quo this is the correct and
expected process, not an anomaly.

Consequences for the data model:

- **Amendment detection cannot be the budget-change detector.** The grant-number
  suffix, the register rename (F-27), and `BgtTotal` steps all miss reallocations
  entirely. They are indicators of *one* change type out of two (F-35).
- **`Comments` is a required field, not a nice-to-have.** It is the only record of
  *why* a budget moved. `"Up 39,003.94 - 39,003.94 Do / Has soft match 2,968.85
  no backup"` and `"MARCH INVOICE LOOKS GOOD 4/1/26 RPB."` are not reconstructable
  from any number on the form.
- **Granularity is the product.** Per-invoice, per-category
  `Bgt* / AdjBgt* / PE* / CPE* / Bal*` is the level the user works at. Rolling up
  to grant totals destroys exactly the signal being sought.

**D-5 · Every dashboard row carries a deep link back to GEARS.** (user, 2026-08-25)

The dashboard replaces the click-navigation, it does not replace the portal.
Drill-down must be one click from the row to the authoritative record.
`Grants_Invoices.csv` already carries `Invoice URL`; the FR extract already
carries `FR Form URL`. Both must survive into the published JSON.

### Requirements coverage — all three are already captured

| Requirement (D-4, D-5) | Source | Status |
|---|---|---|
| Granular per-category budget/expense | `Bgt*`, `AdjBgt*`, `PE*`, `CPE*`, `Bal*` in `Financial_Reimbursement_Detail.csv` | ✅ captured |
| Comments / justification | `Comments`, `Norm_Comments` | ✅ captured |
| Deep link to the invoice | `Invoice URL` (`Grants_Invoices.csv`), `FR Form URL` (FR extract) | ✅ captured |

**No new scraping is required to satisfy D-4 or D-5.** The work is: run
`scrape_financial.py`, have `merge_json()` read its output, and render it.

### F-65 · GEARS keeps no history of contact changes — GGM can

**User, 2026-08-26:** *"the changes in GEARS never update this — another win for
the vendor."*

The Application Status Report carries only the **present** Project Director,
Financial Officer and Authorizing Official. When one changes, the previous value
is overwritten with no record anywhere in the portal. This is structurally the
same defect as the budget problem (F-60/F-61): the vendor stores current state and
discards the transition.

Observed live during this session: between the 09:51 export and the 13:16 scrape,
`EE-2027-Washington-00007` changed Authorizing Official (Bret Meyer -> Marc
Poulin) and `EDUC-2027-WindhamCSD-00013` changed Project Director (Christopher
Norton -> Kaylie Cadorette). Neither transition is recoverable from the portal —
only the fact that the value is now different from a snapshot we happened to hold.

**GGM can close this at near-zero cost.** Stage C2 already performs a full-row
diff and reports the changed field names, e.g.
`{"id": "...", "reason": "changed", "fields": ["Project Director"]}`.
A contact ledger is therefore only a matter of *appending* rather than
overwriting:

```
contact_history.csv
  changed_at, grant_number, document_guid, role, old_name, new_name,
  old_email, new_email, source_status, source_status_date
```

No additional fetching: the old value is in the snapshot, the new value is in the
report just pulled. Requires the snapshot to be retained (it already is) and the
diff to emit before/after values (it currently emits field names only).

**Why it matters operationally:** the question the user actually asked was *"wasn't
she on a different year?"* — a question about *when* a contact changed, which no
vendor view can answer. Same class as "when did this budget move", which is the
founding purpose of the system (see `project_why_ggm_exists`).

⚠ Note this makes the dataset a record of personnel changes over time. It is
internal-use only (D-1) and already covered by the PII disclosure obligation, but
a change *ledger* is more sensitive than a current-value snapshot and should be
named explicitly in the IT data inventory.

### F-66 · ⭐ Contact history IS recoverable — the FR form records who submitted

Correction to F-65's conclusion. I stated that a contact change leaves no trace and
that a ledger could only be built forward from C2 diffs. That is wrong: **every
Financial Reimbursement form records `SubrecipientAO` and `SubmitDate`** — the
person who actually submitted that invoice, at that time. The history is not
missing, it is distributed across invoices instead of held in a contact record.

Example the user pointed at, `EDUC-INV-Jun-2026-VTDPS-00216`:

| Field | Value |
|---|---|
| `SubrecipientAO` | **Aldijana Zolj** |
| `SubmitDate` | 07/21/2026 |
| `ProgramCoordSignature` / `PCSigDate` | Jean Carlo Vignatti / 07/22/2026 |
| `ProgramAdminSignature` / `PASigDate` | Danielle Record / 07/22/2026 |

Reconstructed across all captured VTDPS invoices:

| Submitter | Range | Invoices |
|---|---|---|
| **Aldijana Zolj** | 2026-03-18 → 2026-08-20 | **28** |
| Melissa Austin | 2026-03-18 | 1 |

### F-67 · Contact of record != who actually submits

`Nathalie Townsley` is the Financial Officer of record on **nine** VTDPS grants
across FY25 and FY26 (per the Application Status Report), yet has submitted
**zero** invoices. Aldijana Zolj submits them.

Neither vendor view shows this: the Application Status Report gives only the
current nominal contact, and the invoice gives only the submitter. Holding both,
GGM can surface the divergence — which matters directly for the "who do I call
about this grant" question the contacts panel exists to answer.

**Proposed dashboard signal:** alongside the three contact cards, show the actual
submitter derived from that grant's most recent invoice, flagged when it differs
from the Financial Officer of record.

**Proposed derived dataset** (no new fetching — all from FR data already collected):

```
submitter_history: grant_number, document_guid, submitter, first_submit,
                   last_submit, invoice_count
```

⚠ Currently derived from 695 of 1133 invoices; the timeline will fill in as the
catch-up completes. Any range shown must be labelled as bounded by the data
captured, not presented as authoritative history.

### F-68 · ⚠ `DREQTR` vs `DRE-QTR` is a permanent false positive in the change feed

The vendor emits DRE quarterly report numbers without the dash in some places:
`DREQTR1-2026-Chittenden-00003`. The Step-2 scraper normalises this to
`DRE-QTR1-...` on capture (long-standing known issue), but the **Application
Status Report emits the raw un-dashed form**.

Measured coverage of documents we hold URLs for:

| | In status report | URL held | True gap |
|---|---|---|---|
| Invoices | 1127 | 1127 | **0** |
| QTRs | 399 | 395 | **0** — the 4 "missing" are all `DREQTR*`, present under the normalised name |

**Consequence for C2 (D-11):** the change feed keys on `Application ID`. Those four
QTRs will never match our stored key, so every run classifies them as `new`,
triggers a needless fetch, and reports change where none exists. A permanent
false positive — and the real damage is that it teaches the operator to ignore
"new document" signals.

**Fix:** normalise the key in ONE place — a canonical `document_key()` applied to
both sides of the C2 diff and in Stage G, not inside a single scraper. Rule:
`^DREQTR(\d)` -> `DRE-QTR\1`. Anything added later that touches document numbers
must use the same function rather than re-implementing it.

### Stage E — scope, revised (user, 2026-08-26)

The user observed that invoice URLs are already held and asked whether only QTRs
remain. Verified: **for every document that exists today, both invoice and QTR
URLs are already held — Stage E adds nothing.**

It is still required, for future documents only:

- The Application Status Report reports a new invoice or QTR **exists** but
  carries **no URL** (ReportBuilder grids have no document links, F-51).
- A new document's URL exists only on its **parent grant's landing page**.
- Without Stage E, C2 would report "new invoice detected" and nothing downstream
  could fetch it — returning to a hand-maintained list.

Two corrections to the framing:
1. Not "only QTRs" — invoices and QTRs are in the **same** auxNav sub-windows
   (`5000008`, `5000009`) on the **same** landing page. One fetch yields both.
2. Under D-12 it is nearly free: Stage E runs only for grants C2 flagged. A quiet
   run costs zero fetches; a month-end costs at most 58 landing pages.

---

### F-69 · ⭐ CORRECTION — the AOT reports DO carry document links. Stage E is unnecessary.

**This reverses F-51 and the "AOT reports are droppable" claim in F-…/D-11.**

F-51 stated that ReportBuilder grids carry no document links. That was generalised
from **two** reports (Application Status, SHSO Financial) and never tested on the
two that matter. Verified live 2026-08-26:

| Report | Rows rendered | Rows with `documentGUID` |
|---|---|---|
| AOT RequisitionClaimsInvoices | 25 (of 1128) | **25** |
| AOT MonitoringReporting | 25 | **25** |

```
EDUC-INV-Apr-2025-VTDPS-00103
  -> ../DocumentFramework?documentGUID=00B94696-AD9B-4DD1-AA0F-A52BA6E94985
                         &sym=FC231835-73C6-440F-...
```

Note invoices and QTRs use `sym=FC231835-...`, distinct from the grant documents'
`sym=E7AE802C-...`.

**The AOT reports are therefore NOT droppable.** They are redundant with the
Application Status Report in *content* (identical keys, identical statuses) but
they are the **only source of invoice and QTR URLs**. Dropping them, as previously
recommended, would have removed the pipeline's only way to reach a newly-appeared
invoice or quarterly report.

### D-14 · The run loop, as the operator specified it

```
1. Application Status Report  ->  detect what changed
2. route by change type:
     invoice changed      -> AOT RequisitionClaimsInvoices  -> invoice URLs
     QTR changed          -> AOT MonitoringReporting        -> QTR URLs
     grant status changed -> CustomSearch / DocumentList    -> grant landing pages
     contact fields only  -> no fetch; the report already carries the value
     nothing changed      -> STOP
3. fetch only the affected documents (FR form / QTR / grant), any combination
4. merge, verify invariants, publish gated, commit snapshot on success
```

Worked examples given by the operator: *5 changes all invoices -> only the invoice
path runs. 1 QTR change -> only the quarterly path. 3 grant status changes -> open
those documents and see what moved.*

**Stage E (landing-page auxNav scraping for invoice/QTR lists) is removed from the
build.** Its sole purpose was discovering URLs for new documents; the AOT reports
supply them directly, at one fetch per document type rather than one per grant.

Remaining build work is therefore only:
- **Stage F** — fold `_probe/fr_cdp.py` into `master_scrape_v3.py` and drive it
  from the C2 change plan rather than a full sweep.
- **document_key()** — canonical `DREQTR<n>` -> `DRE-QTR<n>` on both sides of the
  diff (F-68).
- **submitter_history** — derived, no fetching (F-66/F-67).

### D-15 · An EE or DRE invoice also triggers the Supervisors Report

**User, 2026-08-26.** Verified: `Supervisors Report` has **1540 rows, all 1540
joining to an invoice number** — never to a grant number. By grant type of the
matched invoice:

| Type | Rows |
|---|---|
| EE | **1437** |
| DRE | **103** |
| EDUC / TRCC | **0** |

So the trigger is exact: **an EE or DRE invoice change requires refetching the
Supervisors Report; an EDUC or TRCC invoice never does.** Added to the D-14 routing
table.

### F-70 · ⭐ The Status Report is a per-grant LIFECYCLE HISTORY — entirely unused

`Status Report` looked like a thin subset of the Application Status Report. It is
not. **2302 rows across only 177 unique Application IDs** — roughly 13 rows per
grant, one per status the grant has passed through, with days spent in each.

`EDUC-2026-VTDPS-00024-MU0456`, 21 rows in lifecycle order:

| Status | Days |
|---|---|
| Application in Process | 7 |
| Application Submitted | 0 |
| **Application In Review** | **117** |
| Application Modifications Required | 9 |
| Application Modifications Submitted | 0 |
| Application In Review | 117 |
| **Review Complete** | **56** |
| Risk Assessment In Process | 5 |
| Agreement In Review | 7 |
| Program Coordinator / Director of Highways / CFO / Fed Program Admin / AAG Signature Required | 0–1 each |
| Subrecipient Signature Submitted | 2 |
| Executive Signatures Submitted | 5 |
| **Agreement Executed** | **216** |

**The entire amendment workflow is present as distinct statuses** — `Amendment
Request In Process` (17), `Amendment Request In Review` (19), `Amendment In Review`
(25), `Amendment Risk Assessment In Process` (14), `Amendment Subrecipient
Signature Required` (17), `Amendment Executive Signatures Submitted` (12). That is
the multi-step signing process the user described, fully observable.

**It feeds nothing in the dashboard today** (0 references, F-44).

What it enables, with no new fetching:
- **Real aging per grant** — time spent in each stage, replacing the broken
  `Days In Current Status` (D-13 note).
- **Bottleneck analysis** — the example above sat 117 days in Application In
  Review and 56 in Review Complete. Across 177 grants this shows where the
  process actually stalls.
- **Approval-chain timing** — PC -> Director of Highways -> CFO -> Fed Program
  Admin -> AAG -> Subrecipient -> Executive, per grant.
- **Amendment lifecycle tracking**, distinct from the base grant workflow.

⚠ **Limitation:** rows carry `Days in Status` but **no absolute dates**. The
sequence gives durations and ordering, not timestamps. Elapsed time is derivable
by summing; a calendar date is not. Do not present derived dates as if observed.

⚠ Row order appears to be lifecycle order but the export carries no explicit
sequence column. Confirm ordering is stable across runs before relying on it.

### F-71 · Lifecycle timing — 88% of the wait is review, 3.5% is signatures

**User, 2026-08-26:** `Agreement Executed` must be excluded — it is the *current*
status of an executed grant, so its day count is "time since execution", not time
spent waiting. Including it inflates every average and hides the real picture.

Excluding terminal statuses (`Agreement Executed`, `Application Denied`,
`Amendment Request Cancelled`), across all 177 grants — **38,142 waiting days**:

| Group | Days | Share |
|---|---|---|
| **Application In Review + Review Complete** | **33,470** | **87.8%** |
| All seven signature stages combined | 1,332 | 3.5% |
| Risk assessment stages | 372 | 1.0% |
| Everything else | 2,968 | 7.8% |

Per status:

| Status | Total | Avg | Max | n |
|---|---|---|---|---|
| Application In Review | 26,475 | **131.7** | 277 | 201 |
| Review Complete | 6,995 | 35.5 | 131 | 197 |
| Application in Process | 1,662 | 9.4 | 26 | 177 |
| Subrecipient Signature Required | 457 | 3.4 | 47 | 136 |
| Agreement In Review | 457 | 2.2 | 36 | 205 |
| Amendment Request In Review | 302 | 15.9 | 63 | 19 |

**Time to execution per grant: median 206 days, mean 215, max 424**
(`EDUC-2025-Vergennes -00016-GR1900-1`).

**Interpretation:** the elaborate seven-stage signing chain — Program Coordinator,
Director of Highways, CFO, Fed Program Admin, AAG, Subrecipient, Executive — costs
3.5% of total elapsed time, most stages averaging under four days. The delay is
concentrated almost entirely in review.

**Dashboard rule:** exclude terminal statuses from any aging or bottleneck metric.
A grant's *current* status accumulates days indefinitely and is not a measure of
process friction.

This is derived entirely from `Status Report`, a file the pipeline downloaded and
discarded on every run (F-1, F-44).

### D-16 · Indirect Cost refresh stays MANUAL and operator-owned

**User, 2026-08-26:** *"it shouldn't change, but normally changes sometimes, and I
will manually run a script to update the JSON — that is on me."*

No automatic trigger will be built for indirect cost. Recorded so a later session
does not "helpfully" add one.

**Current state:** `Indirect Cost.csv` is the **2026-04-26** extract — 114 rows, 40
columns. Four months stale.

**Two distinct things, easily conflated:**

| | Source | Status |
|---|---|---|
| IC summary — `lblIndirectCostsTotal`, `monApvIndirectCostsTotal` | grant landing page | ✅ Stage D reads it live |
| **IC detail — 40 columns** (approved ICR rate, ICR charged, de minimis + cap, MTDC base, per-category cost/indirect splits, EE OP/DUI/DD indirect) | **Indirect Costs sub-form** | ❌ **April, manual refresh** |

CLAUDE.md rule 4 — the IC panel shows only when `ICR Charged on Grant > 0 AND
Total Indirect Costs > 0` — depends on the **detail** file. So the dashboard's IC
panel currently renders entirely from April data.

⚠ The Indirect Costs sub-form is reached by a **sidebar link**, which is the
session-context URL class from F-63. Any script touching it must visit the grant
landing page and follow the link found *in that response* — never a stored URL.

### Proposed mitigation — surface IC staleness rather than hide it

The risk with a manual refresh is silent staleness: the panel shows April numbers
with no indication they are April. The vendor already provides a per-grant
`Last Saved` on the IC form (values observed: `1/24/2025 12:26 PM`,
`5/13/2024 9:09 AM`).

Rendering `Last Saved` on the IC panel — and flagging when it predates the grant's
most recent invoice — turns an invisible failure into a visible one, at zero
scraping cost. Consistent with the publish-gate principle: make staleness
observable rather than assuming freshness.

---

### F-72 · ⭐ Invoice Status History — timestamps AND names per transition

The operator opened an invoice's Status History page. It carries far more than
anything the pipeline held:

```
Invoice in Process               8/17/2026 11:11:15 AM   Aldijana Zolj
Invoice Submitted                8/17/2026  1:09:07 PM   Aldijana Zolj   "EDU April 2026"
Program Coordinator In Review    8/17/2026  1:09:08 PM   Aldijana Zolj
Program Administrator In Review  8/17/2026  2:25:10 PM   Jean Carlo Vignatti
Accounts Payable Processing      8/18/2026  1:17:49 PM   Danielle Record
Payment Processed                8/20/2026  6:15:53 AM   Lindsay White
```

Compared with what was already captured:

| Source | Dates | People | Transitions | Scope |
|---|---|---|---|---|
| `Status Report` | ❌ days only | ❌ | ✅ | **grants only** (177) |
| FR form | 3 signature dates | 3 names | ❌ final state | invoices |
| **Invoice Status History** | **✅ to the second** | **✅ per step** | **✅ all** | invoices |

`table#DocumentProcessStepList`, columns `Status | Date/Time | Person | Notes`.

**Unlocks:** real cycle time per stage (1h16m with the PC, 23h at Program
Administrator, 41h in Accounts Payable, 3 days to payment on the example above),
who touched what and when, invoice-level bottlenecks, and a properly dated contact
history.

### D-17 · ⚠⚠ Status History CANNOT be scraped concurrently

`/DocumentFramework/DocumentStatusHistory` carries **no `documentGUID`** and
resolves purely against the session's current document (F-40). Two concurrent
workers would interleave set-context and read-history, silently returning one
invoice's history labelled as another's.

**`CONCURRENCY` must stay 1 for this scrape.** This is the one job that cannot be
parallelised — unlike the FR form, whose URL is self-addressing and which was A/B
tested safe at concurrency 5.

Mitigation implemented in `_probe/hist_cdp.py`: after reading the page, the
document name in `#docAuxNavTopperLink` is compared against the invoice just
opened. On mismatch the response is **discarded**, not recorded.

### D-18 · Invoice accounting boundaries (operator)

| Status | Numbers countable? | Done? |
|---|---|---|
| Invoice in Process | no | no |
| **Invoice Modifications Required** | **no** — treated the same as in-process; not final until resubmitted | no |
| Invoice Submitted / Program Coordinator In Review | no | no |
| **Program Administrator In Review** | **yes — the number has reached the operator's desk and is final** | no |
| Accounts Payable Processing | yes | no |
| **Payment Processed** | yes | **yes — fully done** |

⚠ This supersedes the `awaiting_payment` rule implemented in Stage G, which keys on
"has a PC signature date". That wrongly includes an invoice previously signed and
since returned as `Invoice Modifications Required`. **Rekey on status reaching
`Program Administrator In Review` or later, excluding `Payment Processed`.**

Once `Payment Processed` is reached, the Status History holds the complete record —
which is why capturing it removes the need to infer timing from signature fields.
