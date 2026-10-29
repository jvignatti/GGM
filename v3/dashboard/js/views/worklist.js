// Worklist -- what to look at today.
//
// Every item names the rule that produced it. Nothing appears here for a reason a
// reader cannot check, and nothing is presented as a finding when it is a prompt.

import { stalledInvoices, overspentGrants, zeroSpendGrants, inconsistentGrants, STALL_DAYS } from "../calc.js";
import { money, esc, str, fmtDate } from "../util.js";
import { pageHead, table, badge, statTile, notice, card, typeBadge, method } from "../ui.js";

export function render() {
  const stalled = stalledInvoices();
  const over = overspentGrants();
  const zero = zeroSpendGrants();
  const odd = inconsistentGrants();

  return `
    ${pageHead("Needs attention", `
      Four checks against the current dataset. These are prompts to look at the portal
      record, not conclusions &mdash; a flagged item is frequently explained by
      reconciliation timing.`)}

    <div class="grid grid-stats">
      ${statTile({ label: "Stalled invoices", value: stalled.length, tone: stalled.length ? "warn" : "ok", sub: `no movement in ${STALL_DAYS}+ days` })}
      ${statTile({ label: "Above award", value: over.length, tone: over.length ? "risk" : "ok", sub: "spend exceeds approved total" })}
      ${statTile({ label: "No expenditure", value: zero.length, tone: zero.length ? "warn" : "ok", sub: "funded but nothing recorded" })}
      ${statTile({ label: "Portal disagrees", value: odd.length, tone: odd.length ? "warn" : "ok", sub: "monthly columns vs stated total" })}
    </div>

    <div class="card">
      <h2 class="card-title">Stalled invoices</h2>
      <p class="card-note">
        <strong>Rule:</strong> the invoice has not reached &ldquo;Payment Processed&rdquo;
        and its most recent transition was more than ${STALL_DAYS} days ago. Age runs from
        the last movement, so a recently-touched invoice is never listed however old it is.
      </p>
      ${table([
        { key: "invoice", label: "Invoice", render: (r) => `<span class="mono">${esc(r.invoice)}</span>` },
        { key: "type", label: "Type", render: (r) => typeBadge(r.type) },
        { key: "status", label: "Waiting in", render: (r) => esc(r.status) },
        { key: "since", label: "Since", render: (r) => fmtDate(r.since) },
        {
          key: "days", label: "Days", num: true,
          render: (r) => badge(`${r.days}d`, r.days > 60 ? "risk" : "warn"),
        },
      ], stalled.slice(0, 25), { empty: "Every invoice has moved within the last three weeks." })}
    </div>

    <div class="card">
      <h2 class="card-title">Expenditure above approved award</h2>
      <p class="card-note">
        <strong>Rule:</strong> summed monthly expenditure across every financial row for
        the grant exceeds <code>Apv Total</code>, the federal award. Match funding is not
        counted on either side.
      </p>
      ${table([
        { key: "grantNumber", label: "Grant", render: (r) => `<span class="mono">${esc(r.grantNumber)}</span>` },
        { key: "org", label: "Organisation", render: (r) => esc(str(r.grant.Organization)) },
        { key: "budget", label: "Award", num: true, render: (r) => money(r.budget) },
        { key: "spend", label: "Recorded", num: true, render: (r) => money(r.spend) },
        { key: "over", label: "Over by", num: true, render: (r) => `<strong>${money(r.over)}</strong>` },
      ], over, { empty: "No grant exceeds its approved award." })}
    </div>

    <div class="card">
      <h2 class="card-title">Funded with no expenditure recorded</h2>
      <p class="card-note">
        <strong>Rule:</strong> the grant has an approved award above zero and every
        monthly expenditure column sums to zero. Either nothing has been spent, or
        nothing has been reported.
      </p>
      ${table([
        { key: "grantNumber", label: "Grant", render: (r) => `<span class="mono">${esc(r.grantNumber)}</span>` },
        { key: "org", label: "Organisation", render: (r) => esc(str(r.grant.Organization)) },
        { key: "type", label: "Type", render: (r) => typeBadge(r.grant["Grant Type"]) },
        { key: "status", label: "Status", render: (r) => esc(str(r.grant.Status)) },
        { key: "budget", label: "Award", num: true, render: (r) => money(r.budget) },
      ], zero.slice(0, 25), { empty: "Every funded grant has expenditure recorded." })}
    </div>

    <div class="card">
      <h2 class="card-title">Portal disagrees with itself</h2>
      <p class="card-note">
        <strong>Rule:</strong> the twelve monthly columns do not sum to the row's own
        stated total. The dashboard uses the monthly columns, because the stated total is
        missing on some rows. A disagreement means the source record is internally
        inconsistent and a person should look.
      </p>
      ${table([
        { key: "grantNumber", label: "Grant", render: (r) => `<span class="mono">${esc(r.grantNumber)}</span>` },
        { key: "org", label: "Organisation", render: (r) => esc(str(r.grant.Organization)) },
        { key: "monthly", label: "Monthly columns", num: true, render: (r) => money(r.monthly) },
        { key: "stated", label: "Stated total", num: true, render: (r) => money(r.stated) },
        {
          key: "delta", label: "Difference", num: true,
          render: (r) => badge(money(Math.abs(r.delta)), "warn"),
        },
      ], odd.slice(0, 25), { empty: "Monthly columns agree with stated totals throughout." })}
    </div>
  `;
}
