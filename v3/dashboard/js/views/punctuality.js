// Punctuality -- how promptly grantees submit, and whether that is improving.
//
// The dashboard's change-over-time view. It needs no historical snapshots: the lag
// between a period ending and its invoice arriving is recoverable from records
// already held, so the series reaches back as far as the data does.

import { punctualityByPeriod, punctualityByOrg, CENSOR_DAYS, MIN_PERIOD_N } from "../calc.js";
import { esc, median } from "../util.js";
import { pageHead, table, badge, notice, bar, card, method, statTile } from "../ui.js";
import { barChart, rankChart } from "../chart.js";

const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const label = (d) => `${MON[d.getMonth()]} ${String(d.getFullYear()).slice(2)}`;

/** Federal fiscal year of a period end: October onwards belongs to the next FY. */
const fyOf = (d) => d.getFullYear() + (d.getMonth() >= 9 ? 1 : 0);

const tone = (d) => (d === null ? "mute" : d <= 30 ? "ok" : d <= 60 ? "warn" : "risk");

/** Contiguous index ranges sharing a fiscal year, for the bands behind the bars. */
function fyBands(points) {
  const bands = [];
  points.forEach((p, i) => {
    const fy = fyOf(p.periodEnd);
    const last = bands[bands.length - 1];
    if (last && last.fy === fy) last.to = i;
    else bands.push({ fy, from: i, to: i, label: `FY${fy}` });
  });
  // Alternate bands only, so the shading reads as grouping rather than noise.
  return bands.filter((_, i) => i % 2 === 0);
}

export function render() {
  const all = punctualityByPeriod();

  // Sparse periods are dropped from the chart entirely. Three periods hold two
  // invoices each with medians near 500 days; charted, they compress every real
  // value into the bottom third of the plot.
  const charted = all.filter((p) => !p.sparse);
  const complete = charted.filter((p) => !p.censored);
  const overallMedian = median(complete.map((p) => p.median));

  const points = charted.map((p) => ({
    label: label(p.periodEnd),
    periodEnd: p.periodEnd,
    value: p.median ?? 0,
    censored: p.censored,
    title: p.censored
      ? `${label(p.periodEnd)} — still accruing submissions, not comparable`
      : `${label(p.periodEnd)} — median ${Math.round(p.median)} days across ${p.n} invoices`,
  }));

  const orgs = punctualityByOrg();
  const improving = orgs.filter((o) => o.trend !== null && o.trend < -5).sort((a, b) => a.trend - b.trend);
  const slipping = orgs.filter((o) => o.trend !== null && o.trend > 5).sort((a, b) => b.trend - a.trend);
  const dropped = all.length - charted.length;

  const firstFY = complete.length ? fyOf(complete[0].periodEnd) : null;
  const lastFY = complete.length ? fyOf(complete[complete.length - 1].periodEnd) : null;

  return `
    ${pageHead("Submission punctuality",
      `Days from the end of the period an invoice covers to the moment it was submitted. Lower is better.`,
      method("How this is measured", `
        An invoice covering April submitted in late May is late; one covering July
        submitted in the first week of August is prompt. The period comes from the
        invoice <em>number</em>, not the period field &mdash; that field reads
        &ldquo;DRE October Invoice&rdquo; and carries no year. The year in the number is
        the <strong>federal fiscal year</strong>, so October to December belong to the
        previous calendar year; ignoring that shifts a quarter of every year by twelve
        months. Full derivation in <code>docs/CALCULATIONS.md</code> &sect;6.`))}

    <div class="grid grid-stats">
      ${statTile({
        label: "Median lag",
        value: overallMedian === null ? "—" : `${Math.round(overallMedian)}d`,
        sub: "across complete periods",
        tone: tone(overallMedian),
      })}
      ${statTile({ label: "Periods charted", value: charted.length, sub: `${complete.length} complete` })}
      ${statTile({ label: "Improving", value: improving.length, sub: "organisations submitting sooner", tone: improving.length ? "ok" : "" })}
      ${statTile({ label: "Slipping", value: slipping.length, sub: "organisations submitting later", tone: slipping.length ? "risk" : "ok" })}
    </div>

    ${card({
      title: "Median lag by period covered",
      meta: firstFY ? `FY${firstFY} – FY${lastFY}` : "",
      note: `Each column is one month being <em>claimed for</em>, not the month of
             submission. The sawtooth is the finding: every fiscal year opens slowly in
             October and recovers through it.`,
      body: barChart(points, {
        height: 240,
        format: (v) => `${Math.round(v)}`,
        axisFormat: (v) => `${Math.round(v)}d`,
        reference: overallMedian ? { value: overallMedian, label: `median ${Math.round(overallMedian)}d` } : null,
        bands: fyBands(points),
      }) + `
        <div class="legend">
          <span><i style="background:var(--data)"></i>Median days late</span>
          <span><i style="background:transparent;border:1px dashed var(--border-strong)"></i>Incomplete period &mdash; excluded</span>
          <span><i style="background:var(--reference)"></i>Overall median</span>
        </div>`,
    })}

    ${charted.some((p) => p.censored) ? notice(`
      <strong>The most recent periods are not yet comparable.</strong>
      An invoice that will be submitted late has not been submitted, so it is absent from
      the data entirely &mdash; which makes a recent period look punctual purely because
      its late submissions have not happened. Periods younger than ${CENSOR_DAYS} days are
      drawn hatched and excluded from every figure on this page.`, "warn") : ""}

    ${dropped ? notice(`
      <strong>${dropped} period${dropped === 1 ? "" : "s"} omitted from the chart.</strong>
      Fewer than ${MIN_PERIOD_N} invoices each, so the median describes individual
      invoices rather than a cohort. They remain in the underlying data.`, "info") : ""}

    ${card({
      title: "Slowest organisations",
      note: "Median days from period end to submission. Organisations with at least six scored invoices.",
      body: rankChart(
        orgs.slice(0, 12).map((o) => ({
          label: o.org.length > 20 ? o.org.slice(0, 19) + "…" : o.org,
          value: o.median,
          note: `${o.n} invoices`,
          tone: o.median > 90 ? "risk" : o.median > 45 ? "warn" : "data",
        })),
        { format: (v) => `${Math.round(v)}d` }
      ),
    })}

    ${card({
      title: "By organisation",
      flush: true,
      note: `<strong>Trend</strong> compares the median of an organisation's later
             invoices against its earlier ones, ordered by period covered. Negative means
             it is submitting sooner than it used to.`,
      body: table([
        { key: "org", label: "Organisation", render: (r) => esc(r.org) },
        { key: "n", label: "Invoices", num: true },
        { key: "median", label: "Median", num: true, render: (r) => badge(`${Math.round(r.median)}d`, tone(r.median)) },
        { key: "p90", label: "90th pct", num: true, render: (r) => `<span class="dim">${Math.round(r.p90)}d</span>` },
        { key: "spread", label: "", width: "26%", render: (r) => bar(Math.min(1, r.median / 180)) },
        {
          key: "trend", label: "Trend", num: true,
          render: (r) => r.trend === null
            ? '<span class="dim">—</span>'
            : badge(`${r.trend > 0 ? "+" : ""}${Math.round(r.trend)}d`,
                    r.trend < -5 ? "ok" : r.trend > 5 ? "risk" : "mute"),
        },
      ], orgs, { empty: "No organisation has enough scored invoices yet." }),
    })}

    <div class="grid grid-2">
      ${card({
        title: "Improving",
        note: "Submitting more than five days sooner than they used to.",
        body: table([
          { key: "org", label: "Organisation", render: (r) => esc(r.org) },
          { key: "trend", label: "Change", num: true, render: (r) => badge(`${Math.round(r.trend)}d`, "ok") },
          { key: "median", label: "Now", num: true, render: (r) => `${Math.round(r.median)}d` },
        ], improving.slice(0, 8), { empty: "No organisation shows a clear improvement." }),
      })}
      ${card({
        title: "Slipping",
        note: "Submitting more than five days later than they used to.",
        body: table([
          { key: "org", label: "Organisation", render: (r) => esc(r.org) },
          { key: "trend", label: "Change", num: true, render: (r) => badge(`+${Math.round(r.trend)}d`, "risk") },
          { key: "median", label: "Now", num: true, render: (r) => `${Math.round(r.median)}d` },
        ], slipping.slice(0, 8), { empty: "No organisation is slipping." }),
      })}
    </div>
  `;
}
