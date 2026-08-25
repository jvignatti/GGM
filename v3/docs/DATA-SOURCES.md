# Data Sources Inventory

Every input the pipeline touches, where it comes from, whether anything reads it,
and how fresh it was on **2026-08-25**. Compiled by reading
`master_scrape_v2.py` and measuring the files on disk.

The headline: **`master_scrape_v2.py` Step 1 downloads eight Excel reports and
`merge_json()` reads two of them.** Six are written to disk on every run and
discarded. Meanwhile two files the merge *does* read are produced by no step at
all and have been stale since April.

---

## 1. What Step 1 exports vs what Step 3 consumes

| File | Rows | Exported by Step 1 | Read by `merge_json()` | Columns |
|---|---|:--:|:--:|---|
| `SHSO Financial Report.xlsx` | 274 | ✅ | ✅ `financial` | Document Name, Grant Number, Project Title, Organization, EA, Monthly Oct–Sep (+Match), Monthly Extra, Total Monthly (+Match) |
| `Supervisors Report.xlsx` | 1514 | ✅ | ✅ `supervisors` | Program Name, Document Name, Funding Source, Agency, mileage/hours/salaries, 30+ enforcement activity counts |
| `DocumentList.xlsx` | 177 | ✅ | ❌ | Grant Number, Organization, Grant Name, Status, Sub Code, Status Date |
| `AOT MonitoringReporting 2025.xlsx` | 390 | ✅ | ❌ | Report Number, Report Name, Sub Code, Organization, Status, Status Date |
| `AOT RequisitionClaimsInvoices 2025.xlsx` | 1109 | ✅ | ❌ | Invoice Number, Organization, Invoice Name, Status, Sub Code, Status Date |
| `Application Status Report SHSO.xlsx` | 1676 | ✅ | ❌ | Grantee, Application ID, Status, Status Date, **Days In Current Status**, Project Director + phone + email, Financial Officer + phone + email, Authorizing Official + phone + email |
| `Status Report.xlsx` | 2296 | ✅ | ❌ | Application ID, Organization Name, Status, **Days in Status** |
| `Organization Details Report.xlsx` | 69 | ✅ | ❌ | Organization Name, Short Name, Address, City, State, Zip, **FEIN**, VISION Vendor ID, VISION Address ID, STARS Vendor ID, **DUNS** |

### Inputs the merge reads that nothing produces

| File | Last generated | Read as | Produced by |
|---|---|---|---|
| `Grant Summary.csv` | **2026-04-23** | `grants` — the master list | `grants_full_scrape.py`, run manually |
| `Indirect Cost.csv` | **2026-04-23** | `indirect` — the whole IC panel | `grants_full_scrape.py`, run manually |

`Grant Summary.csv` carries every budget field the dashboard displays —
`Apv Total`, `Apv Program Total`, all Fed/Apv category splits, roles, and the
sub-form URLs. It is four months old, and running the pipeline does not refresh it.

### Produced but never consumed

| File | Rows / size | Produced by | Last run |
|---|---|---|---|
| `Financial_Reimbursement_Detail.csv` | 626 KB, ~280 cols | `scrape_financial.py` | 2026-06-26 |
| `grants_enriched.json` | 1.9 MB | `scrape_financial.py` | 2026-06-26 |
| `Grants_Full_Extract.xlsx` | 5 sheets | `grants_full_scrape.py` | manual |

`scrape_financial.py` is not called from `master_scrape_v2.py` at all — its
docstring records the omission as deliberate and deferred. Its output holds
per-invoice line-item detail: budget / adjusted budget / prior expenditure /
current expenditure / balance, per category, split OP / DUI / DD, plus payee,
object code, fund source and signature dates.

`grants_full_scrape.py` produces five sheets, of which only two ever become CSVs:
Grant Summary, Forms Status, Project Details, Indirect Costs, **Scoring Sheet**
(EDUC/TRCC 10 questions, DRE 8, EE 30 across OP/DUI/DD).

---

## 2. What the dashboard actually loads

`index.html` fetches `./data-manifest.json`, then the dated file it names, and
binds six arrays (`ingestJSON`, ~line 1053):

```
grants · invoices · qtrs · financial · indirect · supervisors
```

Measured in `grants_data.json` generated 2026-08-25 09:56 — 11,528 records:

| Section | Records |
|---|---|
| `grants` | 596 |
| `indirect` | 114 |
| `invoices` | 6405 |
| `qtrs` | 2134 |
| `financial` | 739 |
| `supervisors` | 1540 |

### Freshness, measured by `Scrape Timestamp`

| Section | Fresh (2026-08-25) | Carried forward |
|---|---|---|
| `invoices` | **498** | 635 @ 2026-04-23 (FY25, correct under `RUN_MODE=LIST`) |
| `qtrs` | **151** | 248 @ 2026-04-23 (same) |
| `grants` | **0** | 114 @ 2026-04-23 + 482 @ 2026-05-04 (legacy GEARS merge) |

Step 2 is healthy. The staleness is confined to the budget/IC layer.

---

## 3. Amendments

Eleven executed amendments exist. `DocumentList.xlsx` and
`SHSO Financial Report.xlsx` list **the same eleven**, with zero disagreement in
either direction — two independent vendor exports corroborate the set, and both
are downloaded on every run.

| Amendment | In a grant list? | In `Grant Summary.csv`? | In Financial Report? |
|---|:--:|:--:|:--:|
| `EE-2025-Bennington-00006-GR1897-1` | ✅ | ✅ | ✅ |
| `EDUC-2025-Vergennes -00016-GR1900-1` | ✅ | ✅ | ✅ |
| `EE-2025-Chittenden-00005-GR1910-1` | ✅ | ✅ | ✅ |
| `EDUC-2025-VPA-00030-GR1934-1` | ✅ | ✅ | ✅ |
| **`EE-2026-Vergennes -00003-GR2001-1`** | ❌ | ❌ | ✅ |
| **`EE-2026-Washington-00013-GR2027-1`** | ❌ | ❌ | ✅ |
| **`EE-2026-Winhall-00014-GR2022-1`** | ❌ | ❌ | ✅ |
| **`EDUC-2026-RutlandCSD-00003-GR2007-1`** | ❌ | ❌ | ✅ |
| **`EDUC-2026-VDH-00023-MU0461-1`** | ❌ | ❌ | ✅ |
| **`EDUC-2026-VDH-00012-MU0459-1`** | ❌ | ❌ | ✅ |
| **`EDUC-2026-BAADA-00031-GR1997-1`** | ❌ | ❌ | ✅ |

The seven in bold were all executed June–July 2026, after the 2026-04-23 budget
extract. They have expenditure rows but **no budget row**, so any panel comparing
spend to budget computes against a missing denominator.

Amendments have historically been registered by hand-editing a `-1` suffix into
`list_to_work*.xlsx`. That is what the seven missed. The search grid publishes
them automatically — see `PORTAL-DOM-MAP.md` §2.

---

## 4. Security note on the unused reports

The dataset is a static file served from a directory. Two of the unused reports
would materially change what a leak exposes:

- `Application Status Report SHSO.xlsx` — 1,676 rows of names, phone numbers and
  email addresses for Project Directors, Financial Officers and Authorizing
  Officials.
- `Organization Details Report.xlsx` — FEIN, DUNS, VISION and STARS vendor IDs.

IT has approved the system for internal use. The outstanding obligation is
**disclosure**: IT should be told in writing which fields the published dataset
contains before these are merged. The operational columns (`Status`,
`Status Date`, `Days In Current Status`, `Days in Status`) carry none of this and
can be merged independently of that conversation.
