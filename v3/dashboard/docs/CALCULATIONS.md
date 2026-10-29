# Calculations

Every number the dashboard displays, how it is derived, and what it excludes.

All calculations live in one file, `js/calc.js`. Views format and lay out; they do no
arithmetic. Any figure on screen can therefore be traced to one named function here.

Verify the whole layer with:

```
node scripts/verify_calc.mjs
```

---

## 1. Reading values from the portal

The portal emits money as display strings: `"$72,599.50 "` with a trailing space,
`"(1,200.00)"` for accounting negatives, `""` where nothing was recorded.

`num()` in `js/util.js` converts these once, at the boundary. It returns **0** for
anything unparseable rather than `NaN`, because these values are summed and a single
`NaN` turns an entire grant's total into `NaN` silently. A missing figure means
"nothing recorded", which sums as zero.

`blank()` distinguishes *nothing recorded* from *a recorded zero*. The difference
matters: an award of `$0` is a real fact, and a missing award is not the same claim.
Where that distinction is visible, the dashboard shows an em dash, not `$0`.

---

## 2. Approved budget

**Function:** `budgetOf(grant)`
**Source fields:** `Apv Total`, falling back to the Financial Reimbursement form's
`Norm_Budget`

The approved budget is the **federal award**.

### 2.1 The rule

```
budget = Apv Total,           when the grant record carries one
       = FR Norm_Budget,      when it does not
       = never Apv Program Total
```

`Apv Program Total` is never used. It includes the grantee's matching contribution, so
measuring federal expenditure against it understates utilisation on every matched
grant — a grant that had spent its full federal award would appear partly unspent.
Required match is reported separately from `Apv Match Total` and never added to the
budget.

### 2.2 Why the fallback exists

**All 48 current enforcement (EE) grants have no `Apv Total` at all.** Without a
fallback every one of them reports a $0 award against real expenditure, and roughly
**$6.7M of programme value disappears** — about 40% of the total.

Of 114 current grants, 66 resolve through `Apv Total` and 48 through the FR form.

### 2.3 Why `Norm_Budget` is the right fallback

It is the same figure, not a different one. On the 65 grants carrying **both**, the FR
budget equals `Apv Total` **exactly on 61 (93.8%)**:

| Apv Total | Apv Program Total | FR `Norm_Budget` |
|---:|---:|---:|
| $190,325 | $237,906 | **$190,325** |
| $109,141 | $136,426 | **$109,141** |
| $617,995 | $754,377 | **$617,995** |

It tracks the federal share, not the programme total, including where the two differ.

The maximum across a grant's forms is taken, never a sum: every monthly form restates
the same annual budget, so summing would multiply it by the number of invoices.

For EE grants the FR budget happens to equal `Apv Program Total`. That is not the
programme total being used by the back door — **no EE grant records any match at all**
(0 of 48 carry an `Apv Match Total`), so for them the federal share and the programme
total are legitimately the same number.

### 2.4 Disagreements are reported, never reconciled

On 4 grants the FR budget exceeds `Apv Total` by more than 2%. Every one is an amended
grant where `Apv Total` predates the amendment and the FR figure is current.

The dashboard uses `Apv Total` for those grants — it is present, so the rule takes it —
and displays a notice on the grant naming both figures. This matters: two grants
currently flagged as *above approved award* are within budget once the amended figure
is used, and the flag is an artefact of a stale budget rather than an overspend. The
reader is shown the disagreement rather than having it silently resolved.

Every grant's budget provenance is displayed beneath its award figure.

---

## 3. Expenditure

**Function:** `spendOf(grantNumber)`
**Source fields:** `Monthly October` … `Monthly September`, summed across **every**
financial row belonging to the grant.

Two rules matter here, and both were defects before they were rules.

### 3.1 Sum every row, never the first

A grant may hold more than one financial row. An enforcement grant carries one per
programme area — occupant protection, impaired driving, distracted driving,
equipment — each with its own expenditure authority.

In the current dataset:

| Financial rows | Grants |
|---:|---:|
| 0 | 32 |
| 1 | 504 |
| 2 | 5 |
| 3 | 12 |
| 4 | 40 |
| 5 | 3 |

Taking the first matching row under-reports **60 grants**. All matching rows are
summed. `scripts/verify_calc.mjs` asserts this and fails if it regresses.

### 3.2 Match rows through the amendment rename

The portal changes a grant's number when it is amended, appending `-1`. A grant
numbered `X-GR1997` therefore owns rows filed under both `X-GR1997` and `X-GR1997-1`.

Matching is prefix-based and anchored on the separator, so `…-00002` never swallows
`…-000021`. Exact matches win outright. See `matchesGrant()` in `js/data.js`.

### 3.3 Monthly columns, not the stated total

Expenditure is summed from the twelve monthly columns rather than the row's own
`Total Monthly`, because that total is absent on some rows while the monthly columns
are present.

Where both exist and disagree, the dashboard uses the monthly columns and **reports
the disagreement** rather than reconciling it silently — see `spendCheck()`, surfaced
on the Attention page and on the affected grant. A source that contradicts itself is
a fact a person needs, not a problem to hide.

---

## 4. Utilisation

**Function:** `utilisationOf(grantNumber, grant)` — expenditure ÷ approved budget.

Returns **null** when the approved budget is zero or absent. A grant with no budget
is not "0% spent"; it is unmeasurable, and rendering 0% invites a false conclusion.
Null renders as an em dash.

---

## 5. Indirect cost

**Function:** `indirectOf(grantNumber)`
**Source fields:** `ICR Charged on Grant`, `Total Indirect Costs`, `Sum Indirect Cost Base`,
`Approved ICR Rate`

The panel appears only when **both** a rate has been charged **and** an approved
dollar amount exists:

```
show = (ICR Charged on Grant > 0) AND (Total Indirect Costs > 0)
```

A rate entered without an approved amount is a draft. Displaying it has previously
been read as an approval that had not happened.

**Effective rate** is `Total Indirect Costs ÷ Sum Indirect Cost Base`, shown alongside
the stated rate because the two can differ.

---

## 6. Submission punctuality

**Functions:** `periodEndOf()`, `submissionLag()`, `punctualityByPeriod()`, `punctualityByOrg()`

This is the dashboard's change-over-time measure. It requires no historical snapshots:
the lag is recoverable from records already held, so the series reaches as far back as
the data does.

### 6.1 The measure

```
lag = date the invoice was submitted  −  last day of the period it covers
```

Lower is better. An invoice covering April submitted in late May is late; one covering
July submitted in the first week of August is prompt.

**Submitted date** is the first `Invoice Submitted` transition in the status history.

### 6.2 Period end comes from the invoice number, not the period field

The `Invoice Period` field reads `"DRE October Invoice"` — it carries no year and
cannot be used. The invoice **number** does: `EDUC-INV-Apr-2026-VTDPS-00249`.

### 6.3 The federal fiscal year rule

The year in an invoice number is the **federal fiscal year**, which runs October to
September. So:

| Month in number | Calendar year |
|---|---|
| October, November, December | fiscal year − 1 |
| January … September | fiscal year |

`DRE-INV-Oct-2026-…` covers **October 2025**, not October 2026.

Ignoring this shifts a quarter of every year by twelve months and inverts the result.
The check is the proportion of negative lags — invoices apparently submitted before
the period they cover ended. With the rule applied: **13 of 784 (1.7%)**. Without it:
**255 of 784 (33%)**. `verify_calc.mjs` asserts the rate stays below 5%.

Extension invoices (`-INV-Ext-`) cover no month and are excluded.

### 6.4 Right-censoring — the trap in this measure

**An invoice that will be submitted late has not been submitted yet, so it is absent
from the data entirely.**

A recent period therefore looks punctual purely because its late submissions have not
happened. The most recent month in the current dataset shows 16 invoices against a
typical 53 — the missing 37 are the late ones, still to arrive.

Periods ending less than **90 days** ago (`CENSOR_DAYS`) are marked incomplete,
hatched on the chart, and excluded from every average on the page. Completed periods
are safe to compare; recent ones are not, and reading improvement into them is wrong.

### 6.5 Trend by organisation

`trend` compares the median lag of an organisation's later half against its earlier
half, ordered by period covered:

```
trend = median(later half) − median(earlier half)
```

Negative means improving. Computed only where an organisation has at least 6 scored
invoices, and a trend only where each half holds at least 3 — halves of one or two
invoices describe noise.

---

## 7. Processing time

### 7.1 Grant stages

**Function:** `grantStageDwell()` · **Source:** each grant's `lifecycle.stages` (`{status, days}`)

Aggregated across all grants: passages through each stage, median, longest, and total
days consumed.

**Terminal stages are excluded** (`TERMINAL_STAGES`). "Agreement Executed" accumulates
time-*since*-execution, which for an active grant grows without limit. Included, it
totals ~39,800 days and dominates every other stage — reading as the programme's
largest bottleneck when it is not a bottleneck at all. Only stages representing work
in progress are counted.

With that exclusion, two review stages account for roughly 26,500 of ~29,000 recorded
pre-execution days, while all signature and routing stages together account for under
1,500.

### 7.2 Invoice statuses

**Function:** `invoiceStageDwell()` · **Source:** merged transition history

Time in a status is the gap to that invoice's **next** transition. Sorted by mean
rather than median, because the tail is what matters: a status can clear instantly in
most cases and still hold a few invoices for weeks. Where mean far exceeds median,
that ratio is shown.

---

## 8. Attention rules

Each item on the Attention page states its rule on the page itself.

| Check | Rule |
|---|---|
| Stalled invoices | Not at `Payment Processed`, and the most recent transition was more than **21 days** ago (`STALL_DAYS`). Age runs from last movement, so a recently-touched invoice is never listed. |
| Above award | Summed expenditure across every financial row exceeds `Apv Total`. Match is excluded from both sides. |
| No expenditure | Approved award above zero, and every monthly column sums to zero. |
| Portal disagrees | The twelve monthly columns do not sum to the row's own stated total. |

These are prompts to check the portal record, not conclusions. Flagged items are
frequently explained by reconciliation timing.

---

## 9. Legacy and current

Records carry a `legacy` flag separating the historical cohort from the current one:

| | legacy | current |
|---|---:|---:|
| grants | 482 | 114 |
| invoices | 5,272 | 1,133 |
| progress reports | 1,735 | 399 |
| financial rows | 465 | 274 |

**Totals and rates on the Overview, Attention and Grants pages count current records
only.** Legacy records are held, searchable, and included in historical trends, where
excluding them would truncate the series.

---

## 10. Statistics used

| Statistic | Where | Why |
|---|---|---|
| Median | lags, stage durations | Robust to the long tail these distributions all have; a single 497-day outlier should not move the headline. |
| 90th percentile | punctuality | Describes the bad tail without letting one extreme define it. |
| Mean | invoice dwell only | Paired with the median precisely to expose the tail. Where mean ≫ median, a few cases are stuck. |
| Nearest-rank percentile | throughout | No interpolation, so every reported value is one actually observed. |

Medians of empty sets return **null**, never `NaN` or `0`. An absent measurement is
rendered as an em dash and excluded from aggregates.

---

## 11. What the dashboard cannot tell you

Stated plainly, because a dashboard that hides its limits is worse than one that has
none.

- **Grant stages have no named actor.** The portal records a person against every
  grant transition, as it does for invoices, but that history has not been collected.
  The dashboard can show which stage a grant waits in, not whose desk it sits on.
- **Budget change over time is not shown.** The scraper detects changes but has not
  been retaining them, so there is no history to plot. Punctuality is the only
  change-over-time measure currently available.
- **Recent punctuality is provisional.** See §6.4.
- **`Norm_AdjBudget` is populated on 1 of 1,099 financial reimbursement records** and
  is not displayed; it would be an em dash almost everywhere.
- **Expenditure is what the portal recorded**, not what was disbursed. Where the two
  differ, the portal is the system of record and the dashboard reflects it.
