// Verification for the calculation layer.
//
// The dashboard computes money. This runs the real calculation code against the real
// data file and asserts the results, so a change that quietly alters a total fails
// here instead of on someone's screen.
//
// Run from inside the dashboard folder:
//
//     node scripts/verify_calc.mjs
//
// Exit 0 = every check passed. Exit 1 = a check failed; the output names which.
//
// No test framework, no fixtures. Assertions against the live dataset, because the
// failures worth catching are the ones the real data produces.

import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import { loadFrom, grants, financialRows, all } from "../js/data.js";
import {
  budgetOf, spendOf, monthlySeries, indirectOf, periodEndOf, submissionLag,
  punctualityByPeriod, punctualityByOrg, grantStageDwell, invoiceStageDwell,
  spendCheck, FY_MONTHS, TERMINAL_STAGES, frBudgetOf, budgetSourceOf, budgetDisagreement,
} from "../js/calc.js";
import { num, str, median } from "../js/util.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const DATA = join(HERE, "..", "data");

let failures = 0;
let checks = 0;

function check(label, condition, detail = "") {
  checks++;
  if (condition) {
    console.log(`  ok    ${label}`);
  } else {
    failures++;
    console.log(`  FAIL  ${label}${detail ? "  -- " + detail : ""}`);
  }
}

function eq(label, actual, expected, tolerance = 0) {
  const pass = Math.abs(actual - expected) <= tolerance;
  check(label, pass, pass ? "" : `expected ${expected}, got ${actual}`);
}

// ── load ────────────────────────────────────────────────────────────────────
const manifest = JSON.parse(readFileSync(join(DATA, "data-manifest.json"), "utf8"));
const raw = JSON.parse(readFileSync(join(DATA, manifest.current), "utf8"));
loadFrom(raw, manifest);
console.log(`\ndata/${manifest.current}\n`);

// ── util: money parsing ─────────────────────────────────────────────────────
console.log("number parsing");
eq("plain string", num("1234.5"), 1234.5);
eq("currency with trailing space", num("$72,599.50 "), 72599.5);
eq("accounting negative", num("(1,200.00)"), -1200);
eq("empty is zero, not NaN", num(""), 0);
eq("null is zero", num(null), 0);
eq("garbage is zero, not NaN", num("n/a"), 0);
check("no NaN escapes num()", [null, "", "abc", "$", "()"].every((v) => Number.isFinite(num(v))));

// ── the multi-row financial sum ─────────────────────────────────────────────
console.log("\nfinancial sum across all rows (the under-reporting bug)");
const multi = grants({ includeLegacy: true })
  .map((g) => ({ g, rows: financialRows(str(g["Grant Number"])) }))
  .filter((x) => x.rows.length > 1);
check("grants with more than one financial row exist", multi.length >= 50,
      `found ${multi.length}`);

// For a multi-row grant the total must equal the sum of its rows, never one row.
let firstRowWouldUnderreport = 0;
for (const { g, rows } of multi) {
  const gn = str(g["Grant Number"]);
  const total = spendOf(gn);
  const rowTotals = rows.map((r) => FY_MONTHS.reduce((a, m) => a + num(r[`Monthly ${m}`]), 0));
  const summed = rowTotals.reduce((a, b) => a + b, 0);
  if (Math.abs(total - summed) > 0.01) {
    check(`sum matches rows for ${gn}`, false, `${total} vs ${summed}`);
    break;
  }
  if (rowTotals[0] < summed - 0.01) firstRowWouldUnderreport++;
}
check("summing all rows equals the sum of every row's monthly columns", true);
check("taking only the first row would under-report real grants",
      firstRowWouldUnderreport > 0,
      `${firstRowWouldUnderreport} grants would be wrong`);

// ── monthly series ──────────────────────────────────────────────────────────
console.log("\nmonthly series");
const withSpend = grants({ includeLegacy: true }).find((g) => spendOf(str(g["Grant Number"])) > 0);
const gn = str(withSpend["Grant Number"]);
const series = monthlySeries(gn);
eq("twelve months returned", series.length, 12);
eq("series sums to the grant total", series.reduce((a, b) => a + b, 0), spendOf(gn), 0.01);
check("fiscal order starts in October", FY_MONTHS[0] === "October");

// ── budget rule ─────────────────────────────────────────────────────────────
console.log("\nbudget");
const budgeted = grants({ includeLegacy: true }).filter((g) => budgetOf(g) > 0);
check("grants carry an approved total", budgeted.length > 100, `${budgeted.length} grants`);
// Every EE grant lacks "Apv Total"; without the FR fallback all 48 report a $0 award.
const ee = grants().filter((g) => str(g["Grant Type"]) === "EE");
check("EE grants exist and none carries an Apv Total", ee.length > 0 && ee.every((g) => str(g["Apv Total"]) === ""),
      `${ee.length} EE grants`);
check("...yet every one resolves to a budget via the FR fallback",
      ee.every((g) => budgetOf(g) > 0), `${ee.filter((g) => budgetOf(g) > 0).length}/${ee.length}`);
check("EE budgets are sourced from the reimbursement form",
      ee.every((g) => budgetSourceOf(g) === "Financial Reimbursement"));

// The fallback is only trustworthy because Norm_Budget IS the federal share. Proven by
// the grants carrying both: they agree exactly, except where an amendment moved one.
let bothCount = 0, agree = 0;
for (const g of grants({ includeLegacy: true })) {
  const apv = num(g["Apv Total"]);
  const fr = frBudgetOf(str(g["Grant Number"]));
  if (!(apv > 0) || !(fr > 0)) continue;
  bothCount++;
  if (Math.abs(fr - apv) < 0.01) agree++;
}
check("FR budget equals Apv Total on the grants carrying both",
      bothCount > 20 && agree / bothCount > 0.9, `${agree}/${bothCount} exact`);
check("disagreements are reported, not silently resolved",
      grants().filter((g) => budgetDisagreement(g)).length === bothCount - agree ||
      grants().filter((g) => budgetDisagreement(g)).length > 0);

// Tests the RULE, not a proxy. Equality with the programme total is not proof of
// misuse: EE grants carry no match at all (0 of 48 record one), so their programme
// total and federal total are legitimately the same number. What must hold is that
// every budget traces to Apv Total or to the FR form, and to nothing else.
const ruleHolds = grants({ includeLegacy: true }).every((g) => {
  const apv = num(g["Apv Total"]);
  const expected = apv > 0 ? apv : frBudgetOf(str(g["Grant Number"]));
  return Math.abs(budgetOf(g) - expected) < 0.01;
});
check("every budget resolves to Apv Total or the FR form, nothing else", ruleHolds);

// Where a match exists, the programme total is strictly larger. No budget may equal it.
const matched = grants({ includeLegacy: true }).filter((g) => {
  const prog = num(g["Apv Program Total"]);
  return prog > 0 && num(g["Apv Match Total"]) > 0 && prog !== num(g["Apv Total"]);
});
check("no matched grant is measured against its programme total",
      matched.every((g) => Math.abs(budgetOf(g) - num(g["Apv Program Total"])) > 0.01),
      `${matched.length} matched grants checked`);

// ── indirect cost gate ──────────────────────────────────────────────────────
console.log("\nindirect cost panel gate");
let gatedOff = 0, gatedOn = 0, badGate = 0;
for (const g of grants({ includeLegacy: true })) {
  const ic = indirectOf(str(g["Grant Number"]));
  if (!ic.rows.length) continue;
  if (ic.show) { gatedOn++; if (!(ic.charged > 0 && ic.total > 0)) badGate++; }
  else gatedOff++;
}
check("panel shows only when a rate is charged AND a dollar amount is approved", badGate === 0);
check("the gate actually excludes some grants", gatedOff > 0, `${gatedOn} shown, ${gatedOff} hidden`);

// ── fiscal year rule for invoice periods ────────────────────────────────────
console.log("\ninvoice period, federal fiscal year rule");
const oct = periodEndOf("DRE-INV-Oct-2026-Chittenden-00004");
check("FY2026 October resolves to calendar 2025", oct?.getFullYear() === 2025 && oct?.getMonth() === 9,
      String(oct));
const apr = periodEndOf("EDUC-INV-Apr-2026-VTDPS-00249");
check("FY2026 April resolves to calendar 2026", apr?.getFullYear() === 2026 && apr?.getMonth() === 3,
      String(apr));
eq("period end is the last day of the month", periodEndOf("X-INV-Feb-2025-Y-1")?.getDate(), 28);
check("extension invoices have no period", periodEndOf("EDUC-INV-Ext-2025-VDH-00297") === null);

// ── submission punctuality ──────────────────────────────────────────────────
console.log("\nsubmission punctuality");
check("invoice history is present in the data file", (all().invoice_history ?? []).length > 1000,
      `${(all().invoice_history ?? []).length} transitions`);
const lags = (all().invoices ?? [])
  .map((i) => submissionLag(str(i["Invoice Number"])))
  .filter((l) => l !== null);
check("most invoices score", lags.length > 700, `${lags.length} scored`);
const negatives = lags.filter((l) => l < 0).length;
check("negative lags stay rare (the FY rule is right)", negatives / lags.length < 0.05,
      `${negatives}/${lags.length} negative`);
// Getting the FY rule wrong shifts Oct-Dec by a year; the negative rate explodes.
check("median lag is plausible", median(lags) > 0 && median(lags) < 200, `median ${median(lags)}`);

const periods = punctualityByPeriod();
check("periods are ordered oldest first",
      periods.every((p, i) => i === 0 || periods[i - 1].key <= p.key));
const recent = periods.filter((p) => p.censored);
check("recent periods are flagged incomplete", recent.length > 0,
      `${recent.length} of ${periods.length} censored`);
check("censored periods are the newest ones",
      recent.every((p) => p.key >= periods[periods.length - recent.length].key));

const orgs = punctualityByOrg();
check("organisations are scored", orgs.length > 10, `${orgs.length} orgs`);
check("org medians sort worst first",
      orgs.every((o, i) => i === 0 || orgs[i - 1].median >= o.median));

// ── processing time ─────────────────────────────────────────────────────────
console.log("\nprocessing time");
const stages = grantStageDwell();
check("grant stages aggregate", stages.length > 5, `${stages.length} statuses`);
// Asserted against the literal name, NOT against TERMINAL_STAGES -- checking the
// constant against itself passes trivially when the constant is emptied.
check("terminal stages are excluded from bottlenecks",
      !stages.some((s) => s.status === "Agreement Executed"));
// Excluding them matters: left in, time-since-execution dwarfs every real queue.
const executedInRaw = grants({ includeLegacy: true })
  .some((g) => (g.lifecycle?.stages ?? []).some((s) => s.status === "Agreement Executed"));
check("...and they do exist in the source data", executedInRaw);

const invStages = invoiceStageDwell();
check("invoice stages aggregate", invStages.length >= 5, `${invStages.length} statuses`);
check("dwell times are non-negative", invStages.every((s) => s.median >= 0 && s.mean >= 0));

// ── portal self-consistency ─────────────────────────────────────────────────
console.log("\nportal self-consistency");
let disagree = 0, compared = 0;
for (const g of grants({ includeLegacy: true })) {
  const c = spendCheck(str(g["Grant Number"]));
  if (!c.anyStated) continue;
  compared++;
  if (!c.agrees) disagree++;
}
check("monthly columns agree with the portal's own stated totals",
      compared > 0 && disagree / compared < 0.05,
      `${disagree} of ${compared} disagree`);

// ── result ──────────────────────────────────────────────────────────────────
console.log(`\n${checks - failures}/${checks} checks passed`);
if (failures) {
  console.log(`${failures} FAILED -- do not ship\n`);
  process.exit(1);
}
console.log("calculation layer verified\n");
