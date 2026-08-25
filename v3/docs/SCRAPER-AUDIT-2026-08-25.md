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
