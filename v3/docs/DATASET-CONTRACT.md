# GGM dataset contract — schema 2

The script publishes this file. The dashboard reads **only** this file and
`cycle_status.json`. If the vendor ever provides a real API, a new adapter fills
the same shape and the dashboard doesn't change. The script that writes it is
`v3/scripts/master_scrape_v3.py` (Stage G, `build_dataset`).

## Files (`v3/api/`, git-ignored, served to the dashboard)

| File | What | Written |
|---|---|---|
| `manifest.json` | `{current, generated, schema, records:{section: count}}` | only when every stage of the run succeeded |
| `ggm_data_YYYY-MM-DD.json` | the dataset below (newest 5 kept) | every publishing run |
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
`history` · `attachments` (count) · `fields` · `pulled_at`.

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
is missing from `v3/data/county_lookup.csv`) · `insurance` (`{year, policies:
[{type, amount, effective, expires}]}`, types `Each_Occurence`,
`General_Aggregate`, `Products`, `Personal`, `Auto`, `WC`) · `checked_at`.

## `changes[]`

`{source, id, kind, field, old, new, from, to}`. `from` → `to` is the window the
change happened in (the previous successful cycle → this cycle). Special `field`
values: `__new__`, `__removed__`, and `__renamed__` (`old` → `new` number).

## `compliance` (Compliance Center)

Computed at build time, as of the build date. GGM is a mirror: an item disappears
once GEARS shows it fixed. Each list holds items
`{kind, guid, number, org, reason, since, due, days}`.

| List | Rule |
|---|---|
| `late` | invoice / QTR still with the grantee (rank 0) and past its due date; `days` = days overdue |
| `sent_back` | status `… Modifications Required`; `due` = the day after it was sent back; `days` = days the grantee has held it |
| `waiting_shso` | invoice at Submitted / PC / PA / AP, or QTR submitted / in review; `days` = days at that step |
| `delinquent` | grant status `Delinquent` (set by contract administration), with `contacts` |
| `insurance` | a policy expiring within 45 / 30 / 15 / 7 days, or already expired; `tier` = `45`, `30`, `15`, `7` or `expired` |

Due dates: invoice = the 7th of the month after the period; QTR = the 7th after
the quarter ends (Q5, the final report, is treated as Q4). Nothing is due before
`Agreement Executed`; periods that ended before execution are due 30 days after
it. An amendment (from `Amendment Request In Process` to its execution) freezes
everything, and anything that fell due inside it is due on the first 7th after.

The build also annotates documents in place: `invoices[].due`,
`invoices[].awaiting_payment` (status at PA or later and not paid, D-18),
`qtrs[].due`, `held_days` on sent-back items, and `grants[].cycle` =
`{started, submitted, executed, days_submit_to_execute}` from the Status History.
