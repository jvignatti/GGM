# GGM dataset contract — schema 2

The script publishes this file. The dashboard reads **only** this file and
`cycle_status.json`. If the vendor ever provides a real API, a new adapter fills
the same shape and the dashboard doesn't change. The script that writes it is
`v3/scripts/master_scrape_v3.py` (Stage G, `build_dataset`).

## Files (`v3/api/`, git-ignored, served to the dashboard)

| File | What | Written |
|---|---|---|
| `manifest.json` | `{current, generated, schema, records:{section: count}}` | only when every stage of the run succeeded |
| `ggm_data_YYYY-MM-DD_HHMMSS.json` | the dataset below, one file per run (newest 5 kept, plus always the file `manifest.json` names; a failed run's file is kept but never named) | every publishing run |
| `cycle_status.json` | `{state, last_attempt, last_success, message, pulled, pending, events}` | every cycle, including quiet ones |

`cycle_status.state` is one of `ok`, `quiet`, `session_expired`, `failed`, or
`outside_hours`. The dashboard shows "GEARS data as of `last_success`". It turns amber when
`last_success` is more than one hour old during 07:00–17:00 Mon–Fri **and** an update was
attempted in the last 24 hours (JC, 2026-11-11: a PC where cycles run by hand stays neutral
and says so in the tooltip), and red for `session_expired` / `failed`.

## Top level

| Key | Type | Source |
|---|---|---|
| `schema` | `2` | constant |
| `generated` | ISO-8601 UTC | build time |
| `cycle` | object | `cycle_status.json` at build time |
| `grants` | list | Application Search + document store + Application Status Report |
| `invoices` | list | Application Status Report rows + document store |
| `qtrs` | list | Application Status Report rows + document store |
| `orgs` | list | organization store (org page + insurance page) |
| `financial` | list | SHSO Financial Report (monthly columns as numbers) |
| `supervisors` | list | Supervisors Report (EE + DRE activity per invoice per funding source) |
| `scores` | list | DRE / EE / TRCC-Education Score Sheet Reports, each row with `program` |
| `fain` | list | FAIN Report, **UEI / STARS / VISION columns removed** |
| `legacy` | object | FY2019–FY2024 legacy file, unchanged |
| `changes` | list | `change_log.jsonl`, last 90 days |

Every document list (grants, invoices, QTRs) has a row for **every** document in
GEARS, including ones not yet read in detail. Their detail keys are then empty
(`fields: {}`, `history: []`, `attachments: null`).

## `grants[]`

`guid` (lower-case Document GUID, **the join key**) · `number` (current) ·
`number_history` (every number this GUID has had: signature and amendment
renames) · `program` (`EDUC` / `DRE` / `EE` / `TRCC`) · `agreement_type` (`GR` /
`LU` / `MU` or `null` before signature) · `fiscal_year` · `grant_name` ·
`organization` · `org_guid` · `project_title` · `status` · `status_date` ·
`url` (GEARS landing page) · `contacts` (`Project Director`, `PD Phone`,
`PD Email`, `Financial Officer`, `FO …`, `Authorizing Official`, `AO …`) ·
`history` · `attachments` (count) · `fields` · `pulled_at` · `money` (below).

`money` (2026-12-02, operator: every figure traceable to the grant's own GEARS records, never
estimated; `master_scrape_v3.grant_money`):

| Field | Source |
|---|---|
| `award`, `award_source` | agreement cumulative total (latest version) → the program's approved federal total on the agreement (EE `lblApvProgramTotal`, EDUC/TRCC `lblApvTotal`, DRE `lblDREApvTotal`) → FAIN funding lines |
| `match_committed` | approved match on the agreement (EE `lblOPDUIMatch`, EDUC/TRCC `lblApvMatchTotal`; DRE none → `null`) |
| `total_project` | approved federal + match on the agreement (EE `lblApvProgramTotalMatch`, EDUC/TRCC `lblApvProgramTotal`) |
| `claimed`, `claimed_source` | federal share (`FedShare` only: a total can include match) on the grant's **submitted** invoices (not In Process / Modifications Required) linked to it by GEARS → `"invoices"` (none submitted = 0). Only when GEARS blocks some of those invoices: the SHSO Financial Report total → `"financial report"`; blocked and no report row → `null` / `""` (unknown, never 0) |
| `claimed_known_invoices`, `invoices_unreadable` | (2026-12-04) what the readable submitted invoices claim, and how many could not be read; kept even when `claimed` comes from the Financial Report |
| `claimed_by_month` | the same, per invoice month (`Oct`…`Sep`, `Ext`); `null` when not from invoices |
| `match_provided` | match the grantee reported on those invoices: EE `CashMatch + InKindMatch`, EDUC/TRCC `HardMatch + SoftMatch` (equals the Financial Report's match column on 47 of 48 EE grants and all EDUC) |
| `match_required` | match the invoices say is due (EE `MatchAmt` = 25 % of the claim, EDUC/TRCC `ReqMatch`) |
| `financial_report` | `{spent, match}` from the SHSO Financial Report: a cross-check only |
| `flags[]` | `{code, text, …}` when sources disagree: `fr_mismatch`, `fr_duplicate_rows` (identical rows under two account codes, e.g. GR2030 NH26402-122/-123), `match_fr_mismatch`, `fields_inconsistent` (federal + match ≠ total project), `invoices_unreadable`, `fr_without_invoices`. Both figures are kept; none is picked |

`fields` is the whole Modification Summary flattened to `{field name: value}`,
with repeated rows as lists. It includes the scoring sheet (`ddlReview1…`),
approved budget (`lblApvTotal`, `monApv*`), agreement amounts (`AwardAmount1` for
the original, and again with `AmendNumber` after an amendment), line items with
their justification (`txtSuppliesName`, `txtSuppliesDescription`,
`monSuppliesAmount`, …), and `AgreementExeEventDate`. **Never present:** salary
names, titles and hourly rates, or UEI / EIN / DUNS / vendor IDs (dropped when
read).

## `invoices[]`

`number` · `guid` · `program` · `organization` · `status` · `status_date` · `url`
· `parent_grant` · `period_from` / `period_to` · `buckets` · `comments` ·
`submitted_by` (person on the `Invoice Submitted` step) · `attachments` (count
only, proof of payment) · `history` · `fields` · `pulled_at`.

`buckets` = `{category: {bgt, adj, prior, current, balance}}` as numbers. EE
categories carry the OP / DUI / DD suffix (`SalariesDUI`). `adj` is the
budget-adjustment column, so a category that moved shows a non-zero `adj`, and
comparing `bgt + adj` across invoices shows amendments (F-31: the landing page
never updates, the invoice does).

## `qtrs[]`

`number` · `guid` · `program` · `organization` · `status` · `status_date` · `url`
· `parent_grant` · `measures` · `submitted_by` · `attachments` · `history` ·
`fields` · `pulled_at`.

`measures` (EDUC-style forms) = `[{goal, previous, this_quarter, current_total,
type}]`, one per measure. DRE and EE report forms have different layouts: their
numbers (evaluations, hours by enforcement type and campaign) and narrative
answers are in `fields`.

## `history[]` (grants, invoices, QTRs)

`{seq, status, at, person, notes}`, from the document's Status History, in order.
`at` is GEARS' local timestamp text (`9/28/2026 2:55:39 PM`).

## `orgs[]`

`guid` · `name` · `phone` · `address` · `address2` · `city` · `zip` · `county`
(one of Vermont's 14, `Statewide` for state agencies, or `Unknown` when the city
is missing from `v3/data/county_lookup.csv`) · `insurance` (`{year, vlct, policies:
[{type, amount, effective, expires}]}`, types `Each_Occurence`,
`General_Aggregate`, `Products`, `Personal`, `Auto`, `WC`; `vlct` = the GEARS
`Yes_VLCT` box is checked: `true` / `false`, `null` when the page has no box, absent
on records read before 2026-11-30) · `checked_at`.

## `changes[]`

`{source, id, kind, field, old, new, from, to}`. `from` → `to` is the window the
change happened in (the previous successful cycle → this cycle). Special `field`
values: `__new__`, `__removed__`, and `__renamed__` (`old` → `new` number).

## `compliance` (Compliance Center)

Computed at build time, as of the build date. GGM is a mirror: an item disappears
once GEARS shows it fixed. Each list holds items
`{kind, guid, number, org, reason, since, due, days, key, fy}`. `key` identifies the item across
builds (the dashboard's acknowledge / disregard marks attach to it); `fy` is its fiscal year
(`null` for insurance), used by the dashboard's "fiscal year completed" setting.

| List | Rule |
|---|---|
| `late` | invoice / QTR still with the grantee (rank 0) and past its due date; `days` = days overdue. Also (2026-11-30) every **required document never created in GEARS** once past due: a month with no invoice, a quarter with no report, QTR5 included; `reason` = `not in GEARS`, `number` = `<grant> · <period>`, plus `grant` and `period`. A period is not called late while a report GEARS links to no grant could be it (see `parent_unknown`). Ext invoices are optional and never listed |
| `sent_back` | status `… Modifications Required`; `due` = the day after it was sent back; `days` = days the grantee has held it |
| `waiting_shso` | invoice at Submitted / PC / PA / AP, or QTR submitted / in review; `days` = days at that step |
| `delinquent` | grant status `Delinquent` (set by contract administration), with `contacts` |
| `parent_unknown` | (2026-12-02) an invoice / QTR GEARS links to no grant: no side-panel entry and no grant number on the document (QTR5 has none). Never assigned by its number; `candidates` = the grants with the same program, organization and fiscal year. `due` is `null`. The cycle re-reads the candidates' side panels when such a report appears; `--link-parents` does it once for all |
| `review` | (2026-12-02) one item per `grants[].money.flags` entry (`code`, `reason` = the flag text), for SHSO to review |
| `insurance` | a policy expiring within 45 / 30 / 15 / 7 days, or already expired; `tier` = `45`, `30`, `15`, `7` or `expired`. Organizations with `orgs[].insurance.vlct = true` are never listed (operator 2026-11-30: a checked "insurance through the Vermont League of Cities & Towns" box in GEARS is the whole test; town, city, county or sheriff status alone does not exempt) |

Due dates: invoice = the 7th of the month after the period; QTR = the 7th after
the quarter ends (Q5, the final report, is treated as Q4). Nothing is due before
`Agreement Executed`; periods that ended before execution are due 30 days after
it. An amendment (from `Amendment Request In Process` to its execution) freezes
everything, and anything that fell due inside it is due on the first 7th after.

The build also annotates documents in place: `invoices[].due`,
`invoices[].awaiting_payment` (status at PA or later and not paid, D-18),
`qtrs[].due`, `held_days` on sent-back items, and `grants[].cycle` =
`{started, submitted, executed, days_submit_to_execute}` from the Status History.

`grants[].links` (2026-11-30): links read from the grant's landing page —
`agreement_pdf` (the signed agreement file, directly addressable) with
`agreement_pdf_name`, `amendment_pdfs` (`[{name, url}]`) and `agreement_expected`. Since
2026-12-02 files are matched by name by agreement type, never "the first file": GR → "Grant
Agreement" (+ "Grant Amendment"), MU → "MOU" (+ "MOU Amendment"); LU agreements are internal
(`agreement_expected: false`, nothing looked for). An `agreement_pdf` recorded before that rule
(no `agreement_pdf_name`) is not published until `--links` re-reads the grant. Also the
`agreement`, `project_details`, `indirect_costs`, `scoring_sheet` form URLs. A
form URL names the form, not the grant: GEARS shows whatever document the
session opened last, so the dashboard opens the landing page first, then the
form. Filled on each grant fetch; `--links` reads them once for all grants.

**Dashboard override (2026-11-30).** The values above are the *defaults*. Each
viewer can change them in **Settings** (stored only in their browser,
`views/settings.js`). Every view recomputes `invoices[].due`, `qtrs[].due` and the
whole `compliance` block in the browser (`GGM.rules.apply`), as of the viewer's
day, from the raw fields this contract already publishes (document number, grant
Status History, insurance `expires`). With default settings the result is
identical to the build's for the same day (checked on the 2026-11-09 and
2026-11-11 datasets). A change to the pipeline's rule must be made in both
places: `build_compliance()` and `GGM.rules`.

**Run id (2026-12-04, D-32).** Top-level `run_id` names the run that built the dataset; the run's record
(operator, start/end, GEARS pages read by type, documents pulled, changes, links, inconsistencies,
published file, result) is `v3/data/runs/<run_id>.json`, one line per run in `v3/data/runs/runs.log`
(git-ignored). `cycle_status.json` also carries `run_id`.
