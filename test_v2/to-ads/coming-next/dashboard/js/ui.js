// Render helpers shared by every view.
//
// Views compose these rather than writing markup by hand, so a table looks the same
// everywhere and every portal-sourced string goes through esc() exactly once.

import { esc, str } from "./util.js";

export function statTile({ label, value, sub = "", tone = "", fill = null }) {
  return `
    <div class="stat">
      <div class="stat-label">${esc(label)}</div>
      <div class="stat-value"${tone ? ` style="color:var(--${tone})"` : ""}>${value}</div>
      ${sub ? `<div class="stat-sub">${sub}</div>` : ""}
      ${fill !== null ? `<div class="stat-rail"><i style="width:${Math.max(0, Math.min(1, fill)) * 100}%"></i></div>` : ""}
    </div>`;
}

export function badge(text, tone = "mute") {
  return `<span class="badge badge-${tone}">${esc(text)}</span>`;
}

/** Grant type keeps one colour wherever it appears, so the coding is learnable. */
export function typeBadge(type) {
  const t = str(type).toUpperCase();
  const known = ["DRE", "EDUC", "EE", "TRCC"].includes(t);
  return `<span class="type type-${known ? t : "other"}">${esc(t || "—")}</span>`;
}

export function bar(frac, { label = "" } = {}) {
  const w = Math.max(0, Math.min(1, frac || 0)) * 100;
  const tone = frac > 1 ? " is-risk" : frac > 0.9 ? " is-warn" : "";
  return `
    <div class="bar">
      <div class="bar-track"><div class="bar-fill${tone}" style="width:${w.toFixed(1)}%"></div></div>
      ${label ? `<span class="bar-num">${esc(label)}</span>` : ""}
    </div>`;
}

/**
 * Table from column definitions and rows.
 * Columns: { key, label, num?, render?(row), width? }
 */
export function table(cols, rows, { empty = "Nothing to show." } = {}) {
  if (!rows.length) return `<div class="state"><div class="state-detail">${esc(empty)}</div></div>`;
  const head = cols.map((c) =>
    `<th${c.num ? ' class="num"' : ""}${c.width ? ` style="width:${c.width}"` : ""}>${esc(c.label)}</th>`
  ).join("");
  const body = rows.map((r) => {
    const tds = cols.map((c) => {
      const v = c.render ? c.render(r) : esc(str(r[c.key]));
      return `<td${c.num ? ' class="num"' : ""}>${v}</td>`;
    }).join("");
    return `<tr>${tds}</tr>`;
  }).join("");
  return `<div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

export function notice(text, tone = "info") {
  return `<div class="notice notice-${tone}">${text}</div>`;
}

/**
 * A finding: the figure that carries it, then the claim.
 * Reads at a glance and rewards a second's attention -- which is what an overview
 * is for. Paragraphs of prose do neither.
 */
export function finding({ figure, unit = "", body }) {
  return `
    <div class="finding">
      <div class="finding-fig">${figure}${unit ? `<small>${esc(unit)}</small>` : ""}</div>
      <div class="finding-body">${body}</div>
    </div>`;
}

/** Method notes fold away: the page stays scannable, the reasoning stays available. */
export function method(summary, body) {
  return `<details class="method">
    <summary>${esc(summary)}</summary>
    <div class="method-body">${body}</div>
  </details>`;
}

export function pageHead(title, lede = "", extra = "") {
  return `<div class="page-head">
    <div style="flex:1;min-width:280px">
      <h1 class="page-title">${esc(title)}</h1>
      ${lede ? `<p class="page-lede">${lede}</p>` : ""}
      ${extra}
    </div>
  </div>`;
}

export function card({ title, note = "", meta = "", body, flush = false }) {
  return `<div class="card${flush ? " flush" : ""}">
    <div class="card-head">
      <h2 class="card-title">${esc(title)}</h2>
      ${meta ? `<span class="card-meta">${meta}</span>` : ""}
    </div>
    ${note ? `<p class="card-note">${note}</p>` : ""}
    ${body}
  </div>`;
}

export function emptyState(title, detail = "") {
  return `<div class="state">
    <div class="state-title">${esc(title)}</div>
    ${detail ? `<div class="state-detail">${esc(detail)}</div>` : ""}
  </div>`;
}
