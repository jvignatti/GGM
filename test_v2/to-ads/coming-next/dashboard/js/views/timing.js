// Processing time -- where the work actually sits.
//
// Two journeys with opposite characters: a grant takes most of a year to execute, an
// invoice clears in days. Shown together because the contrast is the finding.

import { grantStageDwell, invoiceStageDwell, grantProcessingDays, hasGrantHistory } from "../calc.js";
import { esc, str, median, sum } from "../util.js";
import { pageHead, table, badge, notice, statTile, card, method, typeBadge } from "../ui.js";
import { rankChart, barChart } from "../chart.js";

const d = (v) => `${Math.round(v).toLocaleString()}d`;

export function render() {
  const stages = grantStageDwell();
  const invStages = invoiceStageDwell();
  const processing = grantProcessingDays();
  const totalStage = sum(stages.map((s) => s.total));
  const allDays = processing.map((p) => p.days);

  const top = stages[0];
  const signatureDays = sum(
    stages.filter((s) => /signature|routing/i.test(s.status)).map((s) => s.total)
  );

  // Distribution of grant execution time, bucketed. Shows the shape, not just a median.
  const buckets = [];
  const width = 30;
  const maxDays = Math.max(...allDays, 0);
  for (let lo = 0; lo <= maxDays; lo += width) {
    buckets.push({
      label: `${lo}`,
      value: allDays.filter((v) => v >= lo && v < lo + width).length,
    });
  }

  return `
    ${pageHead("Processing time",
      "How long work sits at each stage. Grant execution and invoice processing are measured separately because they behave nothing alike.",
      method("What is counted, and what is not", `
        Grant stage durations come from each grant's recorded lifecycle; invoice
        durations are the gap between consecutive transitions in the status history.
        <strong>Time since execution is excluded.</strong> An executed grant keeps
        accruing days in &ldquo;Agreement Executed&rdquo; forever &mdash; counted as a
        stage it totals roughly 39,800 days and reads as the programme's largest delay,
        which it is not. See <code>docs/CALCULATIONS.md</code> &sect;7.`))}

    <div class="grid grid-stats">
      ${statTile({
        label: "Median grant execution",
        value: allDays.length ? d(median(allDays)) : "—",
        sub: `${processing.length} grants measured`,
      })}
      ${statTile({
        label: "Slowest grant",
        value: allDays.length ? d(Math.max(...allDays)) : "—",
        sub: allDays.length ? esc(str(processing[0].grant.Organization)) : "",
        tone: "risk",
      })}
      ${statTile({
        label: top ? "Longest stage" : "Largest stage",
        value: top ? `${((top.total / totalStage) * 100).toFixed(0)}%` : "—",
        sub: top ? `${top.status} · ${d(top.total)}` : "",
        tone: "warn",
        fill: top ? top.total / totalStage : null,
      })}
      ${statTile({
        label: "Signatures & routing",
        value: totalStage ? `${((signatureDays / totalStage) * 100).toFixed(0)}%` : "—",
        sub: `${d(signatureDays)} in total`,
        tone: "ok",
        fill: totalStage ? signatureDays / totalStage : null,
      })}
    </div>

    ${top ? notice(`
      <strong>Grant delay is concentrated in review, not in signatures.</strong>
      &ldquo;${esc(top.status)}&rdquo; alone holds ${d(top.total)} of ${d(totalStage)}
      recorded pre-execution days across ${top.n} passages, at a median of
      ${Math.round(top.median)} days each. Every signature and routing stage combined
      accounts for ${d(signatureDays)}.`, "warn") : ""}

    ${card({
      title: "Grant stages, by total time consumed",
      note: `Total is every passage through that stage across all grants. A stage can have
             a low median and still dominate, if enough grants pass through it.`,
      body: rankChart(
        stages.slice(0, 10).map((s) => ({
          label: s.status.length > 26 ? s.status.slice(0, 25) + "…" : s.status,
          value: s.total,
          note: `${s.n} passages, median ${Math.round(s.median)}d`,
          tone: s.total > totalStage * 0.2 ? "risk" : s.total > totalStage * 0.05 ? "warn" : "data",
        })),
        { format: (v) => (v >= 1000 ? `${(v / 1000).toFixed(1)}k` : String(Math.round(v))), labelW: 180 }
      ),
    })}

    ${card({
      title: "Grant stages in full",
      flush: true,
      body: table([
        { key: "status", label: "Stage", render: (r) => esc(r.status) },
        { key: "n", label: "Passages", num: true },
        { key: "median", label: "Median", num: true, render: (r) => d(r.median) },
        { key: "max", label: "Longest", num: true, render: (r) => `<span class="dim">${d(r.max)}</span>` },
        { key: "total", label: "Total", num: true, render: (r) => `<strong>${d(r.total)}</strong>` },
        {
          key: "share", label: "Share", num: true,
          render: (r) => badge(`${((r.total / (totalStage || 1)) * 100).toFixed(0)}%`,
                               r.total > totalStage * 0.2 ? "risk" : "mute"),
        },
      ], stages, { empty: "No grant lifecycle data in this dataset." }),
    })}

    ${card({
      title: "Invoice statuses, by average dwell",
      note: `Time in a status is the gap to that invoice's next transition. Sorted by mean
             rather than median because the tail is what hurts: a status can clear instantly
             in most cases and still hold a few invoices for weeks. The last column is that
             ratio.`,
      flush: true,
      body: table([
        { key: "status", label: "Status", render: (r) => esc(r.status) },
        { key: "n", label: "Observations", num: true },
        { key: "median", label: "Median", num: true, render: (r) => `${r.median.toFixed(1)}d` },
        { key: "mean", label: "Mean", num: true, render: (r) => `<strong>${r.mean.toFixed(1)}d</strong>` },
        {
          key: "max", label: "Longest", num: true,
          render: (r) => badge(`${Math.round(r.max)}d`, r.max > 30 ? "risk" : r.max > 7 ? "warn" : "mute"),
        },
        {
          key: "tail", label: "Mean ÷ median", num: true,
          render: (r) => r.median > 0
            ? `<span class="${r.mean / r.median > 5 ? "" : "dim"}">${(r.mean / r.median).toFixed(1)}×</span>`
            : '<span class="dim">—</span>',
        },
      ], invStages, { empty: "No invoice transition history in this dataset." }),
    })}

    ${card({
      title: "Distribution of grant execution time",
      note: `Each column counts grants whose total elapsed time falls in that 30-day band.
             A median alone hides whether the programme has one population or two.`,
      body: barChart(buckets, {
        height: 150,
        format: (v) => (v ? String(v) : ""),
        axisFormat: (v) => String(Math.round(v)),
        labelEvery: 2,
      }) + `<div class="legend"><span><i style="background:var(--data)"></i>Grants, by days to execution</span></div>`,
    })}

    ${card({
      title: "Slowest grants to execute",
      flush: true,
      body: table([
        { key: "grant", label: "Grant", render: (r) => `<a href="#/grant/${encodeURIComponent(str(r.grant["Grant Number"]))}" class="mono">${esc(str(r.grant["Grant Number"]))}</a>` },
        { key: "org", label: "Organisation", render: (r) => esc(str(r.grant.Organization)) },
        { key: "type", label: "Type", render: (r) => typeBadge(r.grant["Grant Type"]) },
        { key: "days", label: "Days", num: true, render: (r) => `<strong>${d(r.days)}</strong>` },
        { key: "stages", label: "Stages", num: true, render: (r) => `<span class="dim">${r.grant.lifecycle?.stage_count ?? "—"}</span>` },
      ], processing.slice(0, 12), { empty: "No lifecycle data." }),
    })}

    ${hasGrantHistory() ? "" : notice(`
      <strong>Grant stages show duration but not who held them.</strong> The portal records
      a person and a timestamp against every grant transition, exactly as it does for
      invoices, but that history has not been collected yet. Once it is, this view can show
      which desk a grant waits on rather than only which stage.`, "info")}
  `;
}
