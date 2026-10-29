// Every number the dashboard shows is computed here, and nowhere else.
//
// Views format and lay out; they never do arithmetic. Keeping the maths in one file
// is what makes docs/CALCULATIONS.md able to describe the dashboard completely, and
// what makes a figure on screen checkable against a single function.
//
// Each exported function states its source fields and its rule. Where a rule looks
// arbitrary it is because the portal made it so, and the reason is written down.

import { str, num, median, percentile, sum, parsePortalDate, daysBetween } from "./util.js";
import { financialRows, grantBundle, all, grants } from "./data.js";

// Federal fiscal year runs October through September. Display and accumulation both
// follow that order, so a "start of year" spike lands in the first column.
export const FY_MONTHS = [
  "October", "November", "December", "January", "February", "March",
  "April", "May", "June", "July", "August", "September",
];

const MONTH_INDEX = {
  Jan: 1, Feb: 2, Mar: 3, Apr: 4, May: 5, Jun: 6,
  Jul: 7, Aug: 8, Sep: 9, Oct: 10, Nov: 11, Dec: 12,
};

// ─────────────────────────────────────────────────────────────────────────────
// BUDGET AND SPEND
// ─────────────────────────────────────────────────────────────────────────────

const frBudgetCache = new Map();

/**
 * Federal budget as stated on the grant's Financial Reimbursement forms.
 *
 * The FR form carries the budget the claim was measured against. Verified against the
 * grant record: Norm_Budget equals "Apv Total" EXACTLY on 61 of the 65 grants that
 * carry both (93.8%). It is therefore the same federal-share figure, not the programme
 * total. The four exceptions are amended grants, where the FR figure is current and
 * "Apv Total" is the pre-amendment number.
 *
 * The maximum across the grant's forms is taken, not a sum: every monthly form restates
 * the same annual budget, so summing would multiply it by the number of invoices.
 */
export function frBudgetOf(grantNumber) {
  const key = str(grantNumber);
  if (frBudgetCache.has(key)) return frBudgetCache.get(key);
  const rows = grantBundle(key)?.invoices ?? [];
  let best = 0;
  for (const r of rows) {
    const fr = r.reimbursement;
    if (fr && typeof fr === "object") best = Math.max(best, num(fr.Norm_Budget));
  }
  frBudgetCache.set(key, best);
  return best;
}

/**
 * Approved budget for a grant: the federal award.
 *
 * "Apv Total" where the portal records one. Where it does not -- every enforcement (EE)
 * grant, 48 of them, has no "Apv Total" at all -- the Financial Reimbursement form's
 * federal budget is used instead. Without that fallback those grants show a $0 award
 * against real expenditure, hiding roughly $6.7M of programme value.
 *
 * "Apv Program Total" is NEVER used. It includes the grantee's match, so measuring
 * federal spend against it understates utilisation on every matched grant.
 */
export function budgetOf(grant) {
  const direct = num(grant?.["Apv Total"]);
  if (direct > 0) return direct;
  return frBudgetOf(str(grant?.["Grant Number"]));
}

/** Where a grant's budget figure came from, so the dashboard can say so. */
export function budgetSourceOf(grant) {
  if (num(grant?.["Apv Total"]) > 0) return "Apv Total";
  if (frBudgetOf(str(grant?.["Grant Number"])) > 0) return "Financial Reimbursement";
  return "none recorded";
}

/**
 * Where the grant record and the FR form disagree about the federal budget.
 *
 * Reported, never reconciled. A materially higher FR budget means "Apv Total" predates
 * an amendment -- which is exactly why a grant can appear to have overspent when it has
 * not. The reader needs to see the disagreement, not have it silently resolved.
 */
export function budgetDisagreement(grant) {
  const apv = num(grant?.["Apv Total"]);
  const fr = frBudgetOf(str(grant?.["Grant Number"]));
  if (!(apv > 0) || !(fr > 0)) return null;
  const delta = fr - apv;
  if (Math.abs(delta) / apv < 0.02) return null;
  return { apv, fr, delta };
}

export function matchOf(grant) {
  return num(grant?.["Apv Match Total"]);
}

/**
 * Total expenditure for a grant.
 *
 * A grant may hold several financial rows -- an enforcement grant has one per
 * programme area (occupant protection, impaired driving, distracted driving,
 * equipment), each with its own expenditure authority. 60 of 596 grants carry more
 * than one. Taking the first row silently under-reports every one of them, so all
 * matching rows are summed.
 *
 * Rows are summed from the twelve monthly columns rather than the row's own
 * "Total Monthly", because that total is absent on some rows while the monthly
 * columns are present. spendCheck() below reports where the two disagree.
 */
export function spendOf(grantNumber) {
  return sum(financialRows(grantNumber).map(rowSpend));
}

function rowSpend(row) {
  return sum(FY_MONTHS.map((m) => row[`Monthly ${m}`]));
}

/** Recorded match expenditure, summed the same way. */
export function matchSpendOf(grantNumber) {
  return sum(financialRows(grantNumber).map((row) =>
    sum(FY_MONTHS.map((m) => row[`Monthly ${m} Match`]))
  ));
}

/**
 * Monthly expenditure across the fiscal year, summed over every financial row.
 * Returns twelve numbers in fiscal order (October first).
 */
export function monthlySeries(grantNumber) {
  const rows = financialRows(grantNumber);
  return FY_MONTHS.map((m) => sum(rows.map((r) => r[`Monthly ${m}`])));
}

/**
 * Utilisation: spend as a fraction of approved budget.
 * Null when there is no budget to measure against -- a zero-budget grant is not
 * "0% spent", it is unmeasurable, and showing 0% invites a wrong conclusion.
 */
export function utilisationOf(grantNumber, grant) {
  const budget = budgetOf(grant);
  if (budget <= 0) return null;
  return spendOf(grantNumber) / budget;
}

/**
 * Consistency check between the two expenditure sources: the summed monthly columns
 * and the row's own stated total. Reported rather than silently reconciled -- a
 * mismatch means the portal disagrees with itself and a human should look.
 */
export function spendCheck(grantNumber) {
  const rows = financialRows(grantNumber);
  const monthly = sum(rows.map(rowSpend));
  const stated = sum(rows.map((r) => r["Total Monthly"]));
  const anyStated = rows.some((r) => str(r["Total Monthly"]) !== "");
  return {
    monthly, stated, anyStated,
    agrees: !anyStated || Math.abs(monthly - stated) < 0.01,
    delta: monthly - stated,
  };
}

// ─────────────────────────────────────────────────────────────────────────────
// INDIRECT COST
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Indirect cost position for a grant.
 *
 * `show` gates the panel: a rate on its own is a draft, not an approval. The panel
 * appears only when a rate has been charged AND an approved dollar amount exists.
 * Showing a rate without an approved amount has previously been read as an approval
 * that had not happened.
 */
export function indirectOf(grantNumber) {
  const rows = grantBundle(grantNumber)?.indirect ?? [];
  if (!rows.length) return { show: false, rows: [] };
  const charged = sum(rows.map((r) => r["ICR Charged on Grant"]));
  const total = sum(rows.map((r) => r["Total Indirect Costs"]));
  const base = sum(rows.map((r) => r["Sum Indirect Cost Base"]));
  const approvedRate = num(rows[0]["Approved ICR Rate"]);
  return {
    show: charged > 0 && total > 0,
    charged, total, base, approvedRate,
    /** Effective rate actually applied, which can differ from the stated rate. */
    effectiveRate: base > 0 ? total / base : null,
    rows,
  };
}

// ─────────────────────────────────────────────────────────────────────────────
// SUBMISSION PUNCTUALITY
//
// How promptly a grantee submits an invoice for a period it has already finished.
// This is the only measure in the dashboard that shows change over time, and it is
// computed entirely from records already held -- no historical snapshots required.
// ─────────────────────────────────────────────────────────────────────────────

/**
 * End of the period an invoice covers, derived from the invoice NUMBER.
 *
 * The "Invoice Period" field cannot be used: it reads "DRE October Invoice" and
 * carries no year. The invoice number does -- "EDUC-INV-Apr-2026-VTDPS-00249".
 *
 * The year in that number is the FEDERAL FISCAL year, so October, November and
 * December belong to the previous calendar year. Ignoring that rule shifts a
 * quarter of every year by twelve months and inverts the result.
 *
 * Returns null for extension invoices ("-INV-Ext-"), which cover no month.
 */
export function periodEndOf(invoiceNumber) {
  const m = str(invoiceNumber).match(/-INV-([A-Za-z]{3})-(20\d\d)-/);
  if (!m) return null;
  const month = MONTH_INDEX[m[1][0].toUpperCase() + m[1].slice(1).toLowerCase()];
  if (!month) return null;                       // "Ext" and anything unrecognised
  const fy = Number(m[2]);
  const year = month >= 10 ? fy - 1 : fy;        // Oct-Dec sit in the prior calendar year
  return new Date(year, month, 0);               // day 0 of next month = last day of this
}

let submittedCache = null;

/** First "Invoice Submitted" timestamp per invoice, from the merged history. */
function submittedDates() {
  if (submittedCache) return submittedCache;
  submittedCache = new Map();
  for (const h of allHistory()) {
    if (h.status !== "Invoice Submitted") continue;
    const d = parsePortalDate(h.datetime);
    if (d && !submittedCache.has(h.inv)) submittedCache.set(h.inv, d);
  }
  return submittedCache;
}

function allHistory() {
  return all().invoice_history ?? [];
}

/** Grant-level transitions. Empty until the grant history scrape has run. */
export function hasGrantHistory() {
  return (all().grant_history ?? []).length > 0;
}

/**
 * Days from the end of the covered period to submission.
 * Lower is better. Null when either date is unavailable.
 */
export function submissionLag(invoiceNumber) {
  const end = periodEndOf(invoiceNumber);
  const submitted = submittedDates().get(str(invoiceNumber));
  if (!end || !submitted) return null;
  return daysBetween(end, submitted);
}

/**
 * How complete a period's data is.
 *
 * An invoice that will be submitted late has not been submitted YET, so it is absent
 * from the data entirely. Recent periods therefore look punctual purely because the
 * late submissions have not happened. Periods younger than this cutoff are marked
 * incomplete and must not be read as improvement.
 */
export const CENSOR_DAYS = 90;

/**
 * Below this many invoices a period's median describes individuals, not a cohort.
 * Three invoices from 2023 produced medians near 500 days and, charted, compressed
 * every real value into the bottom third of the plot. Marked `sparse` and excluded
 * from charts and averages, but kept in the returned data so nothing is hidden.
 */
export const MIN_PERIOD_N = 5;

export function isCensored(periodEnd, asOf = new Date()) {
  const age = daysBetween(periodEnd, asOf);
  return age !== null && age < CENSOR_DAYS;
}

/**
 * Punctuality per covered period: median lag, count, and whether the period is still
 * accruing late submissions. Sorted oldest first.
 */
export function punctualityByPeriod({ includeLegacy = true } = {}) {
  const buckets = new Map();
  for (const inv of all().invoices ?? []) {
    if (!includeLegacy && inv.legacy) continue;
    const n = str(inv["Invoice Number"]);
    const end = periodEndOf(n);
    const lag = submissionLag(n);
    if (end === null || lag === null) continue;
    const key = `${end.getFullYear()}-${String(end.getMonth() + 1).padStart(2, "0")}`;
    let b = buckets.get(key);
    if (!b) buckets.set(key, (b = { key, periodEnd: end, lags: [] }));
    b.lags.push(lag);
  }
  return [...buckets.values()]
    .map((b) => ({
      key: b.key,
      periodEnd: b.periodEnd,
      n: b.lags.length,
      median: median(b.lags),
      p90: percentile(b.lags, 90),
      censored: isCensored(b.periodEnd),
      sparse: b.lags.length < MIN_PERIOD_N,
    }))
    .sort((a, b) => a.key.localeCompare(b.key));
}

/**
 * Punctuality per organisation, with a direction of travel.
 *
 * `trend` compares the median of an organisation's later half against its earlier
 * half, ordered by covered period. Negative means improving (submitting sooner).
 * Computed only where there are enough invoices for halves to mean anything.
 */
export function punctualityByOrg({ minInvoices = 6 } = {}) {
  const orgFor = new Map(
    grants({ includeLegacy: true }).map((g) => [str(g["Grant Number"]), str(g.Organization)])
  );
  const buckets = new Map();
  for (const inv of all().invoices ?? []) {
    const n = str(inv["Invoice Number"]);
    const end = periodEndOf(n);
    const lag = submissionLag(n);
    if (end === null || lag === null) continue;
    const org = orgFor.get(str(inv["Parent Grant Number"])) || str(inv["Parent Grant Number"]);
    if (!org) continue;
    let b = buckets.get(org);
    if (!b) buckets.set(org, (b = { org, points: [] }));
    b.points.push({ end, lag });
  }
  const out = [];
  for (const b of buckets.values()) {
    if (b.points.length < minInvoices) continue;
    b.points.sort((x, y) => x.end - y.end);
    const lags = b.points.map((p) => p.lag);
    const half = Math.floor(lags.length / 2);
    const trend = half >= 3
      ? median(lags.slice(half)) - median(lags.slice(0, half))
      : null;
    out.push({ org: b.org, n: lags.length, median: median(lags), p90: percentile(lags, 90), trend });
  }
  return out.sort((a, b) => (b.median ?? 0) - (a.median ?? 0));
}

// ─────────────────────────────────────────────────────────────────────────────
// PROCESSING TIME
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Stages that describe a finished state rather than work in progress.
 *
 * "Agreement Executed" accumulates time-since-execution, which for an active grant
 * grows forever. Left in, it dominates every total and reads as the largest
 * bottleneck in the programme when it is not a bottleneck at all.
 */
export const TERMINAL_STAGES = new Set(["Agreement Executed", "Agreement Closed"]);

/**
 * Where grant processing time actually goes, aggregated across grants.
 * Source: each grant's `lifecycle.stages` ({status, days}).
 */
export function grantStageDwell() {
  const byStatus = new Map();
  for (const g of grants({ includeLegacy: true })) {
    for (const s of g.lifecycle?.stages ?? []) {
      const status = str(s.status);
      if (!status || TERMINAL_STAGES.has(status)) continue;
      const days = num(s.days);
      let b = byStatus.get(status);
      if (!b) byStatus.set(status, (b = { status, days: [] }));
      b.days.push(days);
    }
  }
  return [...byStatus.values()]
    .map((b) => ({
      status: b.status,
      n: b.days.length,
      total: sum(b.days),
      median: median(b.days),
      max: Math.max(...b.days),
    }))
    .sort((a, b) => b.total - a.total);
}

/** Total elapsed processing time per grant, from the same source. */
export function grantProcessingDays() {
  return grants({ includeLegacy: true })
    .map((g) => ({ grant: g, days: num(g.lifecycle?.total_days) }))
    .filter((x) => x.days > 0)
    .sort((a, b) => b.days - a.days);
}

/**
 * Invoice processing dwell, per status, from the merged transition history.
 * Time in a status is the gap to the next transition of the same invoice.
 */
export function invoiceStageDwell() {
  const byInvoice = new Map();
  for (const h of allHistory()) {
    let list = byInvoice.get(h.inv);
    if (!list) byInvoice.set(h.inv, (list = []));
    list.push(h);
  }
  const byStatus = new Map();
  for (const list of byInvoice.values()) {
    list.sort((a, b) => a.seq - b.seq);
    for (let i = 0; i < list.length - 1; i++) {
      const from = parsePortalDate(list[i].datetime);
      const to = parsePortalDate(list[i + 1].datetime);
      if (!from || !to || to < from) continue;
      const status = str(list[i].status);
      let b = byStatus.get(status);
      if (!b) byStatus.set(status, (b = { status, days: [] }));
      b.days.push((to - from) / 86400000);
    }
  }
  return [...byStatus.values()]
    .map((b) => ({
      status: b.status,
      n: b.days.length,
      median: median(b.days),
      mean: b.days.length ? sum(b.days) / b.days.length : 0,
      max: Math.max(...b.days),
    }))
    .sort((a, b) => b.mean - a.mean);
}

export function resetCaches() { submittedCache = null; frBudgetCache.clear(); }

// ─────────────────────────────────────────────────────────────────────────────
// ATTENTION
//
// What a person should look at today. Every item states the rule that produced it,
// so nothing appears on the list without an explainable reason.
// ─────────────────────────────────────────────────────────────────────────────

/** Statuses that mean an invoice has finished its journey. */
const INVOICE_DONE = new Set(["Payment Processed"]);

/** An invoice sitting in the same non-terminal status for longer than this. */
export const STALL_DAYS = 21;

/**
 * Invoices that have stopped moving.
 *
 * Age is measured from the LAST recorded transition, not from submission: an
 * invoice that moved yesterday is not stalled however old it is.
 */
export function stalledInvoices(asOf = new Date()) {
  const last = new Map();
  for (const h of all().invoice_history ?? []) {
    const d = parsePortalDate(h.datetime);
    if (!d) continue;
    const prev = last.get(h.inv);
    if (!prev || h.seq > prev.seq) last.set(h.inv, { seq: h.seq, at: d, status: str(h.status) });
  }
  const byNumber = new Map(
    (all().invoices ?? []).map((i) => [str(i["Invoice Number"]), i])
  );
  const out = [];
  for (const [inv, x] of last) {
    if (INVOICE_DONE.has(x.status)) continue;
    const days = daysBetween(x.at, asOf);
    if (days === null || days < STALL_DAYS) continue;
    const row = byNumber.get(inv);
    out.push({
      invoice: inv,
      status: x.status,
      since: x.at,
      days,
      grant: str(row?.["Parent Grant Number"]),
      type: str(row?.["Grant Type"]),
    });
  }
  return out.sort((a, b) => b.days - a.days);
}

/**
 * Grants whose recorded expenditure exceeds the approved federal award.
 * Reported at any overage: this is a reconciliation prompt, not an accusation.
 */
export function overspentGrants() {
  const out = [];
  for (const g of grants()) {
    const gn = str(g["Grant Number"]);
    const budget = budgetOf(g);
    if (budget <= 0) continue;
    const spend = spendOf(gn);
    if (spend > budget) {
      out.push({ grant: g, grantNumber: gn, budget, spend, over: spend - budget, ratio: spend / budget });
    }
  }
  return out.sort((a, b) => b.over - a.over);
}

/**
 * Active grants with no expenditure recorded at all.
 * Either nothing has been spent, or nothing has been reported -- both worth knowing.
 */
export function zeroSpendGrants() {
  return grants()
    .filter((g) => budgetOf(g) > 0 && spendOf(str(g["Grant Number"])) === 0)
    .map((g) => ({ grant: g, grantNumber: str(g["Grant Number"]), budget: budgetOf(g) }))
    .sort((a, b) => b.budget - a.budget);
}

/** Grants where the portal's own monthly columns disagree with its stated total. */
export function inconsistentGrants() {
  const out = [];
  for (const g of grants()) {
    const gn = str(g["Grant Number"]);
    const c = spendCheck(gn);
    if (c.anyStated && !c.agrees) out.push({ grant: g, grantNumber: gn, ...c });
  }
  return out.sort((a, b) => Math.abs(b.delta) - Math.abs(a.delta));
}
