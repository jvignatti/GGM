// Parsing and formatting primitives.
//
// The portal emits money as display strings -- "$72,599.50 " with a trailing space,
// "(1,200.00)" for negatives, "" for absent. Nothing downstream should ever see a
// raw portal string, so every value crosses through num() or str() exactly once,
// here, and is a real number or a trimmed string from that point on.

/** Trimmed string, never null/undefined. Portal fields carry trailing spaces. */
export function str(v) {
  return v == null ? "" : String(v).trim();
}

/**
 * Money/number from a portal value.
 *
 * Returns 0 for anything unparseable rather than NaN: these values are summed, and
 * one NaN silently turns an entire grant's total into NaN. A missing figure means
 * "nothing recorded", which sums as zero.
 *
 * Accounting negatives "(1,200)" are recognised -- the portal uses them for credits.
 */
export function num(v) {
  if (typeof v === "number") return Number.isFinite(v) ? v : 0;
  const s = str(v);
  if (!s) return 0;
  const negative = /^\(.*\)$/.test(s);
  const cleaned = s.replace(/[()$,\s]/g, "");
  if (cleaned === "" || cleaned === "-") return 0;
  const n = Number(cleaned);
  if (!Number.isFinite(n)) return 0;
  return negative ? -n : n;
}

/** True when the portal recorded no value at all -- distinct from a recorded zero. */
export function blank(v) {
  return str(v) === "";
}

const MONEY = new Intl.NumberFormat("en-US", {
  style: "currency", currency: "USD", maximumFractionDigits: 0,
});
const MONEY_CENTS = new Intl.NumberFormat("en-US", {
  style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 2,
});

/** Money for display. Whole dollars; cents only where they carry meaning. */
export function money(v, cents = false) {
  const n = num(v);
  return (cents ? MONEY_CENTS : MONEY).format(n);
}

/** Money, or an em dash when nothing was recorded. Keeps "$0" meaningful. */
export function moneyOrDash(v) {
  return blank(v) ? "—" : money(v);
}

export function pct(part, whole, digits = 0) {
  const w = num(whole);
  if (!w) return "—";
  return `${((num(part) / w) * 100).toFixed(digits)}%`;
}

export function plural(n, one, many) {
  return `${n.toLocaleString()} ${n === 1 ? one : many ?? one + "s"}`;
}

/** Days between two dates, floored. Null when either is unparseable. */
export function daysBetween(a, b) {
  if (!(a instanceof Date) || !(b instanceof Date)) return null;
  if (Number.isNaN(a.getTime()) || Number.isNaN(b.getTime())) return null;
  return Math.floor((b - a) / 86400000);
}

/**
 * Portal timestamps: "8/17/2026 1:09:07 PM" and "8/17/2026 13:09:07".
 * Parsed explicitly rather than with Date(string) because that constructor's
 * handling of non-ISO input differs between browsers.
 */
export function parsePortalDate(v) {
  const s = str(v);
  if (!s) return null;
  const m = s.match(
    /^(\d{1,2})\/(\d{1,2})\/(\d{4})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(AM|PM)?)?$/i
  );
  if (!m) return null;
  const [, mo, day, yr, hh, mi, ss, ampm] = m;
  let hour = hh ? Number(hh) : 0;
  if (ampm) {
    const upper = ampm.toUpperCase();
    if (upper === "PM" && hour !== 12) hour += 12;
    if (upper === "AM" && hour === 12) hour = 0;
  }
  const d = new Date(Number(yr), Number(mo) - 1, Number(day), hour, Number(mi || 0), Number(ss || 0));
  return Number.isNaN(d.getTime()) ? null : d;
}

export function fmtDate(d) {
  if (!(d instanceof Date) || Number.isNaN(d.getTime())) return "—";
  return d.toLocaleDateString("en-US", { year: "numeric", month: "short", day: "numeric" });
}

/** HTML-escape. Every portal-sourced string passes through this before rendering. */
export function esc(v) {
  return str(v).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

/** Median of a numeric array. Returns null for an empty array rather than NaN. */
export function median(xs) {
  const v = xs.filter(Number.isFinite).sort((a, b) => a - b);
  if (!v.length) return null;
  const mid = v.length >> 1;
  return v.length % 2 ? v[mid] : (v[mid - 1] + v[mid]) / 2;
}

/** Percentile (0-100) by nearest-rank. Returns null for an empty array. */
export function percentile(xs, p) {
  const v = xs.filter(Number.isFinite).sort((a, b) => a - b);
  if (!v.length) return null;
  const idx = Math.min(v.length - 1, Math.max(0, Math.ceil((p / 100) * v.length) - 1));
  return v[idx];
}

export function sum(xs) {
  return xs.reduce((a, b) => a + num(b), 0);
}
