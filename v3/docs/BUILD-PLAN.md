# v3 Build Plan — `master_scrape_v3.py`

One script. One browser. One login. Runs 3–4×/day, Mon–Fri, and behaves like an API.

Status legend: 🔨 in progress · 🔲 not started · ✅ done

| Stage | What it does | Concurrency | Status |
|---|---|---|---|
| **A** | Report grids — Excel replaced, parity-verified | **serial — vendor constraint** | ✅ |
| **B** | Register (CustomSearch grid) → grant list + GUIDs | serial | ✅ |
| **C** | Register diff → GUID rename = amendment *(secondary)* | offline | ✅ |
| **C2** | **Application Status Report diff — the change feed (primary)** | offline | ✅ |
| **D** | Budget + IC refresh — only for flagged grants | `CONCURRENCY` | 🔲 |
| **E** | Invoices + QTRs from landing pages | `CONCURRENCY` | 🔲 |
| **F** | FR forms, incremental | `CONCURRENCY` | 🔲 |
| **G** | Normalise → merge → publish (gated) | offline | ✅ |

### The run, as decided (D-12)

```
FETCH   Application Status Report            1 request
DIFF    vs snapshot, excluding Days In Current Status
STOP    if nothing changed
ACT     contacts only  -> no fetch, merge from the report itself
        grant changed  -> landing page (budget + IC) + register
        invoice        -> its FR form
        -> Payment Processed -> also the SHSO Financial Report
        QTR            -> no fetch, status already in the report
VERIFY  INV-12, INV-13
MERGE   union on key; never replace, never shrink
PUBLISH gated on stage success
COMMIT  snapshot only after a successful publish
```

A quiet run is one request and a diff. The AOT reports are dropped — verified
redundant with the Application Status Report.

Config targets: `PAGE_TIMEOUT = 25_000` · `NAV_PAUSE = 3.0` · `CONCURRENCY = 5`
(Stage A is exempt from `CONCURRENCY` and always runs one report at a time.)

---

## Stage A — Report grids  ✅

Replaces the 8 Excel exports. No downloads, no `.xlsx` on the read path.

- **ReportBuilder** (7 reports): `ReportBuilder/Report?stringGUID=<GUID>` → click
  `button.btn-primary:has-text('Search')` → `div.k-grid` / `table.k-grid-table`.
  Set page size to `All` via `.k-pager-sizes select`; verify the parsed row count
  equals the total in `span.k-pager-info` ("1 - 25 of 274 items"); fall back to
  size 100 plus a page loop if `All` under-delivers.
- **CustomSearch** (`DocumentList`): `table#DocumentList`, fixed 50/page, 4 pages.
  Shares Stage B's parser (F-16 / F-17).
- Failed reports are collected and **retried once at the end of the stage**.

Verified shapes: SHSO Financial **274 rows**; Application Status **1703 rows, 14 cols**.

---

## Stage B — Register  ✅

Scrape the CustomSearch grid into the **join spine**. Replaces the hand-maintained
`list_to_work*.xlsx` and the manual `-1` amendment edit entirely.

Emits 11 fields per document (F-20): Grant Number, Organization, Grant Name, Status,
Sub Code, Status Date, Landing Page, Document GUID, Org GUID, Project Title, Org Page.

**Parser traps — both produced real errors today:**

- Hidden spans (`ObjectGUID`, `TooltipValue`, `OrgGuid`) sit inside the Grant Number
  `<td>`. Read the anchor's text; `.decompose()` hidden spans before reading any
  other cell. A naive `td.get_text()` returns the grant number concatenated with GUIDs.
- The pagination button gains `class="active"` **before** the AJAX row swap lands.
  Wait on the first row's anchor text CHANGING — never on `.active`, never on
  `networkidle` alone. This silently returned 150 rows instead of 177 (F-21).

Exclude navbar-dropdown anchors (`ul.nav.navbar-nav … li.IGXdropdown-menu-item`) —
those are the operator's recent documents, capped at 25, and pollute the register (F-16).

---

## Stage C — Change detection  ✅

Diff this run's register against the previous one, **keyed on `Document GUID`**.

| Signal | Meaning | Triggers |
|---|---|---|
| GUID absent from prior register | new grant | Stage D |
| GUID present, **Grant Number changed** | **amendment** (F-27) | Stage D |
| `Status` changed | lifecycle move | Stage D |
| nothing changed | steady state | Stage D stays dormant |

**Why GUID and not grant number:** the grant number mutates twice in a grant's life —
on signature (`…-00001` → `…-00001-GR2031`) and on amendment (`…-GR2007` →
`…-GR2007-1`). Verified: all 7 FY26 amendments kept an **identical GUID** across the
rename, and 0 of 114 GUIDs ever disappeared (F-27). Keyed on grant number a merge
manufactures 7 phantom duplicates; keyed on GUID they reconcile to 7 updates.

Amendment regex, for labelling only: `-(?:GR|LU|MU)\d+-\d+$` — **`LU` included**.
Matching only `GR|MU` misses the 15 `LU` grants (F-22).

---

## Stage D — Budget + IC refresh (conditional)  🔲

Only for grants Stage C flagged. Ports `grants_full_scrape.py`'s landing-page read
(`get_field` → `data-igx-alias` / `data-igx-saved`).

⚠ **Must fix on the way in (F-26 / LOG-2):** the 24-entry budget-totals block is
hard-coded to EDUC/TRCC alias names, so **all 48 EE grants return an empty
`Apv Total`** and the dashboard silently falls back to the match-inclusive
`Apv Program Total`. EE/DRE variants exist today only for the 6 *detail* columns.

⚠ **Dead aliases to drop:** `docStatus`, `docOrganization`, `userRole`, `docDueDate`
return nothing — `Status`, `Your Role` and `Due Date` have been empty in **114 of 114**
rows of every extract ever taken (F-25). `Status` and `Status Date` now come from the
register instead.

⚠ **The landing page never reflects an amendment.** `lblApvTotal` still served
$51,750 for a grant whose real budget had been $76,250 since March (F-31). Stage D
yields the *approved award*; Stage F yields the *current budget*. Different numbers —
they must not be conflated.

---

## Stage E — Invoices + QTRs  🔲

Port of v2 Step 2. Landing page → `#auxNavContainer`, sub-windows by
`data-aux-nav-parent-id`: `5000008` invoices, `5000009` QTRs. Rows without an `<a>`
are period headings — carry forward as the current period. `aria-label` is
`"<number>: <status>"`. Normalise `DREQTR1` → `DRE-QTR1`.

Input list comes from **Stage B's register**, not `list_to_work.xlsx`.

Unmapped sub-windows found today, not yet scraped: `5000007` parent-application link
(enables a child→parent walk by GUID, F-34) and `5006133` Risk Assessment (F-29).

---

## Stage F — FR forms, incremental  🔲

Port of `scrape_financial.py`. Per invoice: `Invoice URL` → find the
`Financial Reimbursement` anchor → parse every `data-igx-alias` / `data-igx-saved`.
No hardcoded alias list — capture dynamically, since the portal contains typo'd aliases.

**Refetch when:** not in prior output · **or** type-mapped PC signature date empty ·
**or** invoice status moved backwards. PC signature alias: `PCSigDate` (EDUC/TRCC/EE),
`lblPCSigDate` (DRE).

Sizing: 1,133 invoices, 377 already captured → **~759 one-time catch-up**, then a
handful per run (F-39).

**Two budget-change types, two detectors** (F-35) — a totals-only view misses the second:

1. **Amendment** — `BgtTotal` steps between periods (BAADA $10,000 → $20,000).
2. **Reallocation** — per-category `AdjBgt*` non-zero while `AdjBgtTotal` is **$0**
   (VTCJC moved $46k out of Contract and $30k out of Supplies into Travel; total
   unchanged). No amendment is raised for these, and none is expected (D-4).

`Comments` is **required**, not optional — it is the only record of *why* a budget
moved, and is not reconstructable from any number on the form (D-4).

---

## Stage G — Normalise → merge → publish  ✅

1. **Normalise per grant type.** FR data already normalises itself into `Norm_*`
   (100% across all four types, F-47). The gap is the *grants* layer (F-26).
2. **Nest FR onto invoices**: `invoice.reimbursement = <FR row>`, keyed on
   `Invoice Number`. **This single join is the entire FR integration** — producer and
   consumer already agree on the schema (F-48).
3. **Attach per-grant contacts** from the Application Status Report, joined on
   `Application ID` = grant number. ⚠ **Never join on organization** — 27 orgs run
   multiple grants with different contacts, and DMV alone has 16 grants with 9
   distinct Project Directors (D-8). Drop `-INV-` / `QTR` rows (1,526 rows of
   guaranteed blanks). Drop `Days In Current Status` — the vendor's value is broken
   (user, 2026-08-25).
4. **Publish, gated.** Record per-stage success. If any stage that ran failed, write
   the data file but **do not update the manifest**. The dashboard keeps serving the
   last good dataset, and its header keeps reading the last good timestamp — exactly
   the admin signal wanted: *"if at 10:10 it still says 20:00, the 10:00 run failed."*
   The header already exists (`setHeaderMeta`, F-45); publish gating is what makes it
   honest. Today a partial run republishes regardless (F-7).

---

## Already built downstream — do not rebuild

`test_v2/index.html` **already contains a complete FR drill-down UI** (F-46). It counts
`invoice.reimbursement` objects, shows "⚠ No FR breakdown data in this file" when
there are none, renders canonical chips from `Norm_Budget` / `Norm_AdjBudget` /
`Norm_PriorExp` / `Norm_CurrentExp` / `Norm_Balance` / `Norm_Payment`, an EE
per-category table over `{Bgt|AdjBgt|PE|CPE|Bal}Total{OP|DUI|DD|Equip}`, reviewer
comments, and a deep link from `Invoice URL`.

The v3 index is built **after** the data is flowing, iterating together (user, 2026-08-25).
