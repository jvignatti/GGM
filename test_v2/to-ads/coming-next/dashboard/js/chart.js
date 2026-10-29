// Charts, as inline SVG.
//
// No charting library. These are two chart types drawn directly, which keeps the
// folder dependency-free and every mark explainable.
//
// A bar without a scale is decoration. Every chart here carries a labelled axis,
// gridlines and, where one is meaningful, a reference line -- so a reader can take a
// value off the chart rather than guess at relative heights.

import { esc } from "./util.js";

/** Round a raw step up to a human one: 1, 2, 2.5, 5 or 10 times a power of ten. */
function niceStep(raw) {
  const mag = Math.pow(10, Math.floor(Math.log10(raw || 1)));
  const norm = (raw || 1) / mag;
  const step = norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 2.5 ? 2.5 : norm <= 5 ? 5 : 10;
  return step * mag;
}

/** Axis maximum and tick values that end on a round number at or above `max`. */
function scale(max, targetTicks = 4) {
  if (!(max > 0)) return { top: 1, ticks: [0, 1] };
  const step = niceStep(max / targetTicks);
  const top = Math.ceil(max / step) * step;
  const ticks = [];
  for (let v = 0; v <= top + 1e-9; v += step) ticks.push(Number(v.toFixed(6)));
  return { top, ticks };
}

/**
 * Vertical bar chart.
 *
 * points   [{ label, value, censored?, dim?, title? }]
 * bands    [{ from, to, label }] index ranges shaded behind the bars (fiscal years)
 * reference { value, label } horizontal line, e.g. the median
 */
export function barChart(points, {
  height = 230,
  format = (v) => String(Math.round(v)),
  axisFormat = null,
  reference = null,
  bands = [],
  labelEvery = 1,
} = {}) {
  if (!points.length) {
    return `<div class="state"><div class="state-detail">Nothing to chart.</div></div>`;
  }

  const fmtAxis = axisFormat ?? format;
  const padL = 46, padR = 12, padT = 16, padB = 42;
  const bandH = bands.length ? 16 : 0;
  const colW = 30;
  const plotW = Math.max(points.length * colW, 260);
  const W = padL + plotW + padR;
  const H = height + padT + padB + bandH;
  const plotH = height;

  // Censored points are excluded from the scale: they are partial by definition and
  // would otherwise stretch the axis around a number nobody should read.
  const measurable = points.filter((p) => !p.censored).map((p) => p.value || 0);
  const { top, ticks } = scale(Math.max(...measurable, 0));

  const x = (i) => padL + i * colW;
  const y = (v) => padT + bandH + plotH - (Math.min(v, top) / top) * plotH;

  const gridlines = ticks.map((t) => `
    <line class="grid-line" x1="${padL}" x2="${W - padR}" y1="${y(t)}" y2="${y(t)}"/>
    <text class="tick" x="${padL - 8}" y="${y(t) + 3}" text-anchor="end">${esc(fmtAxis(t))}</text>`
  ).join("");

  const bandRects = bands.map((b) => {
    const bx = x(b.from), bw = (b.to - b.from + 1) * colW;
    return `
      <rect class="fy-band" x="${bx}" y="${padT}" width="${bw}" height="${bandH + plotH}"/>
      <text class="fy-label" x="${bx + bw / 2}" y="${padT + 11}" text-anchor="middle">${esc(b.label)}</text>`;
  }).join("");

  const bars = points.map((p, i) => {
    const v = p.value || 0;
    const barW = colW - 8;
    const bx = x(i) + 4;
    const by = p.censored ? y(top * 0.06) : y(v);
    const bh = Math.max(2, padT + bandH + plotH - by);
    const cls = p.censored ? "is-censored" : p.dim ? "is-dim" : "";
    const title = p.title ?? `${p.label}: ${format(v)}`;
    return `
      <g><title>${esc(title)}</title>
        <rect class="bar-rect ${cls}" x="${bx}" y="${by}" width="${barW}" height="${bh}" rx="2"/>
      </g>`;
  }).join("");

  const valueLabels = points.map((p, i) =>
    p.censored || (i % labelEvery !== 0) ? "" :
      `<text class="val-label" x="${x(i) + colW / 2}" y="${y(p.value || 0) - 4}" text-anchor="middle">${esc(format(p.value || 0))}</text>`
  ).join("");

  const xLabels = points.map((p, i) =>
    i % labelEvery !== 0 ? "" :
      `<text class="tick" transform="translate(${x(i) + colW / 2},${padT + bandH + plotH + 12}) rotate(-45)" text-anchor="end">${esc(p.label)}</text>`
  ).join("");

  const refLine = reference && reference.value > 0 && reference.value <= top ? `
    <line class="ref-line" x1="${padL}" x2="${W - padR}" y1="${y(reference.value)}" y2="${y(reference.value)}"/>
    <text class="ref-label" x="${W - padR}" y="${y(reference.value) - 4}" text-anchor="end">${esc(reference.label)}</text>` : "";

  return `
    <div class="table-wrap">
      <svg class="chart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet" role="img">
        ${bandRects}
        ${gridlines}
        ${bars}
        ${valueLabels}
        ${refLine}
        <line class="axis-line" x1="${padL}" x2="${W - padR}" y1="${padT + bandH + plotH}" y2="${padT + bandH + plotH}"/>
        ${xLabels}
      </svg>
    </div>`;
}

/**
 * Horizontal bar chart, for ranked categories where the labels are words.
 * rows [{ label, value, tone?, note? }]
 */
export function rankChart(rows, { format = (v) => String(Math.round(v)), labelW = 150 } = {}) {
  if (!rows.length) return `<div class="state"><div class="state-detail">Nothing to chart.</div></div>`;

  const rowH = 26, padT = 16, padR = 56, padB = 26;
  const plotW = 420;
  const W = labelW + plotW + padR;
  const H = padT + rows.length * rowH + padB;
  const { top, ticks } = scale(Math.max(...rows.map((r) => r.value || 0), 0));
  const x = (v) => labelW + (Math.min(v, top) / top) * plotW;

  const gridlines = ticks.map((t) => `
    <line class="grid-line" x1="${x(t)}" x2="${x(t)}" y1="${padT}" y2="${padT + rows.length * rowH}"/>
    <text class="tick" x="${x(t)}" y="${padT + rows.length * rowH + 14}" text-anchor="middle">${esc(format(t))}</text>`
  ).join("");

  const bars = rows.map((r, i) => {
    const yy = padT + i * rowH;
    const fill = r.tone ? ` style="fill:var(--${r.tone})"` : "";
    return `
      <g><title>${esc(`${r.label}: ${format(r.value)}${r.note ? " · " + r.note : ""}`)}</title>
        <text class="tick" x="${labelW - 8}" y="${yy + rowH / 2 + 3}" text-anchor="end">${esc(r.label)}</text>
        <rect class="bar-rect" x="${labelW}" y="${yy + 4}" width="${Math.max(1, x(r.value) - labelW)}" height="${rowH - 10}" rx="2"${fill}/>
        <text class="val-label" x="${x(r.value) + 6}" y="${yy + rowH / 2 + 3}">${esc(format(r.value))}</text>
      </g>`;
  }).join("");

  return `
    <div class="table-wrap">
      <svg class="chart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet" role="img">
        ${gridlines}
        ${bars}
        <line class="axis-line" x1="${labelW}" x2="${labelW}" y1="${padT}" y2="${padT + rows.length * rowH}"/>
      </svg>
    </div>`;
}

export { scale as _scale };
