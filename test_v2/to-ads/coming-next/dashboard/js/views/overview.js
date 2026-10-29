// Overview -- the programme in one screen.
//
// Deliberately short. Each finding leads with the figure that carries it, because an
// overview is read at a glance and prose does not survive that.

import { all, grants } from "../data.js";
import {
  budgetOf, spendOf, punctualityByPeriod, grantStageDwell, stalledInvoices,
  overspentGrants, grantProcessingDays, monthlySeries, FY_MONTHS,
} from "../calc.js";
import { money, str, median, sum, esc } from "../util.js";
import { statTile, pageHead, card, finding, table, badge, typeBadge, method } from "../ui.js";
import { barChart, rankChart } from "../chart.js";

const d = (v) => `${Math.round(v).toLocaleString()}d`;

export function render() {
  const active = grants();
  const budget = sum(active.map(budgetOf));
  const spend = sum(active.map((g) => spendOf(str(g["Grant Number"]))));
  const utilisation = budget > 0 ? spend / budget : 0;

  const complete = punctualityByPeriod().filter((p) => !p.censored && !p.sparse);
  const punctual = median(complete.slice(-6).map((p) => p.median));

  const stalled = stalledInvoices();
  const over = overspentGrants();
  const processing = grantProcessingDays();
  const medianProcessing = median(processing.map((p) => p.days));

  const stages = grantStageDwell();
  const worst = stages[0];
  const totalStageDays = sum(stages.map((s) => s.total));
  const signatureDays = sum(stages.filter((s) => /signature|routing/i.test(s.status)).map((s) => s.total));

  // Programme-wide expenditure by month, summed across every current grant.
  const monthTotals = FY_MONTHS.map((_, i) =>
    sum(active.map((g) => monthlySeries(str(g["Grant Number"]))[i]))
  );

  // Award concentration by grant type.
  const byType = new Map();
  for (const g of active) {
    const t = str(g["Grant Type"]) || "—";
    byType.set(t, (byType.get(t) ?? 0) + budgetOf(g));
  }
  const typeRows = [...byType.entries()]
    .map(([label, value]) => ({ label, value }))
    .sort((a, b) => b.value - a.value);

  return `
    ${pageHead("Overview",
      `Vermont SHSO grant programme as recorded in the portal.`,
      method("What these figures cover", `
        Totals count the <strong>${active.length} current grants</strong> only.
        ${(all().grants.length - active.length)} closed grants and
        ${(all().invoices.length - all().invoices.filter((i) => !i.legacy).length).toLocaleString()}
        historical invoices are held and searchable, and are included in historical
        trends where excluding them would truncate the series.`))}

    <div class="grid grid-stats">
      ${statTile({ label: "Approved federal award", value: money(budget), sub: `${active.length} current grants` })}
      ${statTile({
        label: "Recorded expenditure", value: money(spend),
        sub: `${(utilisation * 100).toFixed(0)}% of award`, fill: utilisation,
      })}
      ${statTile({
        label: "Median submission lag",
        value: punctual === null ? "—" : `${Math.round(punctual)}d`,
        sub: "last 6 complete periods",
        tone: punctual > 60 ? "risk" : punctual > 30 ? "warn" : "ok",
      })}
      ${statTile({
        label: "Median time to execution",
        value: medianProcessing === null ? "—" : d(medianProcessing),
        sub: `${processing.length} grants measured`,
      })}
    </div>

    ${card({
      title: "What the data says",
      note: "Findings the portal cannot show on its own, each drawn from records already held.",
      body: [
        worst ? finding({
          figure: `${((worst.total / totalStageDays) * 100).toFixed(0)}%`,
          unit: "of delay",
          body: `<b>Grant delay is concentrated in review, not signatures.</b>
                 &ldquo;${esc(worst.status)}&rdquo; alone holds ${d(worst.total)} of
                 ${d(totalStageDays)} recorded pre-execution days across ${worst.n} passages
                 &mdash; median ${Math.round(worst.median)} days each. Every signature and
                 routing stage combined accounts for ${d(signatureDays)}.
                 <a href="#/timing">Processing &rarr;</a>`,
        }) : "",
        finding({
          figure: punctual === null ? "—" : `${Math.round(punctual)}`,
          unit: "days late",
          body: `<b>Invoices clear quickly; submission is the slow part.</b>
                 Once submitted, an invoice reaches payment in days. The delay sits before
                 submission &mdash; a median of ${punctual === null ? "—" : Math.round(punctual)}
                 days after the period being claimed has already ended, and it repeats every
                 fiscal year. <a href="#/punctuality">Punctuality &rarr;</a>`,
        }),
        stalled.length ? finding({
          figure: String(stalled.length),
          unit: stalled.length === 1 ? "invoice" : "invoices",
          body: `<b>Stalled in the workflow.</b> No recorded movement in over three weeks.
                 The longest has sat in &ldquo;${esc(stalled[0].status)}&rdquo; for
                 ${stalled[0].days} days. <a href="#/worklist">Attention &rarr;</a>`,
        }) : "",
        over.length ? finding({
          figure: money(sum(over.map((o) => o.over))),
          unit: "above award",
          body: `<b>${over.length} grant${over.length === 1 ? "" : "s"} recorded above the
                 approved federal award.</b> Usually a reconciliation timing difference
                 rather than an overspend, but each is worth checking.
                 <a href="#/worklist">Attention &rarr;</a>`,
        }) : "",
      ].join(""),
    })}

    <div class="grid grid-2">
      ${card({
        title: "Expenditure by month",
        note: "Every current grant, summed. Federal fiscal year, October first.",
        body: barChart(
          monthTotals.map((v, i) => ({ label: FY_MONTHS[i].slice(0, 3), value: v })),
          {
            height: 170,
            format: (v) => (v >= 1000 ? `${Math.round(v / 1000)}k` : String(Math.round(v))),
            axisFormat: (v) => (v >= 1000 ? `${Math.round(v / 1000)}k` : String(Math.round(v))),
          }
        ),
      })}
      ${card({
        title: "Award by grant type",
        note: "Approved federal award across current grants.",
        body: rankChart(typeRows, {
          format: (v) => (v >= 1000 ? `$${Math.round(v / 1000)}k` : `$${Math.round(v)}`),
          labelW: 70,
        }),
      })}
    </div>

    ${over.length ? card({
      title: "Expenditure above approved award",
      flush: true,
      note: `Recorded spend exceeds the federal award (<code>Apv Total</code>). Match funding
             is excluded from both sides.`,
      body: table([
        { key: "grantNumber", label: "Grant", render: (r) => `<a href="#/grant/${encodeURIComponent(r.grantNumber)}" class="mono">${esc(r.grantNumber)}</a>` },
        { key: "org", label: "Organisation", render: (r) => esc(str(r.grant.Organization)) },
        { key: "type", label: "Type", render: (r) => typeBadge(r.grant["Grant Type"]) },
        { key: "budget", label: "Award", num: true, render: (r) => money(r.budget) },
        { key: "spend", label: "Recorded", num: true, render: (r) => money(r.spend) },
        { key: "over", label: "Over", num: true, render: (r) => `<strong>${money(r.over)}</strong>` },
        { key: "ratio", label: "", num: true, render: (r) => badge(`${(r.ratio * 100).toFixed(0)}%`, r.ratio > 1.1 ? "risk" : "warn") },
      ], over.slice(0, 10)),
    }) : ""}
  `;
}
