// Loading and indexing. Everything the dashboard renders is fed from the JSON that
// arrives here; no view reads a file, and no view scans a raw array.
//
// Views call the accessors at the bottom of this file rather than touching the
// dataset directly. That indirection is deliberate: it is the single place a future
// overlay of human-entered corrections would be merged in, and the single place a
// join key can change (see JOIN KEYS below).

import { str, num } from "./util.js";

const MANIFEST_URL = "./data/data-manifest.json";

// ─────────────────────────────────────────────────────────────────────────────
// JOIN KEYS
//
// The portal changes a grant's number when the grant is signed, and again when it
// is amended -- the amended document gains a "-1" suffix. So a grant numbered
// "X-GR1997" owns financial and invoice rows recorded against both "X-GR1997" and
// "X-GR1997-1".
//
// Matching is therefore prefix-based, anchored on a separator so that "…-00002"
// never swallows "…-000021". Exact match is tried first and wins outright.
// ─────────────────────────────────────────────────────────────────────────────

function matchesGrant(rowKey, grantNumber) {
  const a = str(rowKey), b = str(grantNumber);
  if (!a || !b) return false;
  return a === b || a.startsWith(b + "-");
}

const dataset = {
  loaded: false,
  generated: "",
  manifest: null,
  grants: [], invoices: [], qtrs: [], financial: [], indirect: [], supervisors: [],
  invoice_history: [], grant_history: [],
  lifecycleStats: null,
  index: null,
};

/** Thrown for conditions the operator can act on; message is shown verbatim. */
export class DataError extends Error {
  constructor(message, detail) { super(message); this.detail = detail; }
}

async function fetchJSON(url) {
  let res;
  try {
    res = await fetch(url, { cache: "no-store" });
  } catch (err) {
    // A fetch that rejects outright is almost always the file:// case or an
    // unreachable server -- both invisible in the generic message.
    throw new DataError(
      `Could not reach ${url}`,
      location.protocol === "file:"
        ? "This page was opened directly from disk. Browsers block data files loaded this way. Serve the folder over HTTP instead."
        : `The server did not respond. Check that the dashboard folder is being served and that ${url} exists.`
    );
  }
  if (res.status === 401 || res.status === 403) {
    throw new DataError("Not authorised", "Your session may have expired. Reload the page to sign in again.");
  }
  if (!res.ok) throw new DataError(`${url} returned HTTP ${res.status}`, res.statusText);
  try {
    return await res.json();
  } catch {
    throw new DataError(`${url} is not valid JSON`, "The file exists but could not be parsed. The run that produced it may have failed partway.");
  }
}

/**
 * Populate the dataset from an already-parsed object.
 *
 * Separated from load() so the calculations can be exercised outside a browser --
 * scripts/verify_calc.mjs feeds the same file the dashboard reads and checks the
 * arithmetic without a server. Same code path, no test-only branch in production.
 */
export function loadFrom(raw, manifest = null) {
  dataset.manifest = manifest;
  dataset.generated = str(raw.generated) || str(manifest?.generated);
  dataset.grants = raw.grants ?? [];
  dataset.invoices = raw.invoices ?? [];
  dataset.qtrs = raw.qtrs ?? [];
  dataset.financial = raw.financial ?? [];
  dataset.indirect = raw.indirect ?? [];
  dataset.supervisors = raw.supervisors ?? [];
  dataset.invoice_history = raw.invoice_history ?? [];
  dataset.grant_history = raw.grant_history ?? [];
  dataset.lifecycleStats = raw.lifecycle_stats ?? null;
  buildIndex();
  dataset.loaded = true;
  return dataset;
}

export async function load() {
  const manifest = await fetchJSON(MANIFEST_URL);

  // Trust boundary. The manifest decides which URL is fetched next, so the value is
  // validated rather than used as given: a plain .json filename, no path separators,
  // no traversal, no other origin.
  const file = str(manifest.current);
  if (!/^[A-Za-z0-9._-]+\.json$/.test(file)) {
    throw new DataError(
      "The data manifest is invalid",
      `"current" must name a .json file inside data/. Found: ${file || "(empty)"}`
    );
  }

  const raw = await fetchJSON("./data/" + file);
  if (!raw || !Array.isArray(raw.grants) || raw.grants.length === 0) {
    throw new DataError(
      `${file} contains no grants`,
      'The file loaded but its "grants" array is missing or empty. The scraper run that produced it may have failed.'
    );
  }

  return loadFrom(raw, manifest);
}

// ─────────────────────────────────────────────────────────────────────────────
// INDEX
//
// Built once at load. Without it every grant detail view scans 6,405 invoices and
// 739 financial rows; with 596 grants that is millions of comparisons per render.
// Prefix joins cannot use a plain map, so those rows are grouped by their exact key
// and the small set of candidate keys is resolved per grant.
// ─────────────────────────────────────────────────────────────────────────────

function groupBy(rows, keyFn) {
  const m = new Map();
  for (const r of rows) {
    const k = str(keyFn(r));
    if (!k) continue;
    let bucket = m.get(k);
    if (!bucket) m.set(k, (bucket = []));
    bucket.push(r);
  }
  return m;
}

function buildIndex() {
  const byFinancialDoc = groupBy(dataset.financial, (r) => r["Document Name"]);
  const byInvoiceParent = groupBy(dataset.invoices, (r) => r["Parent Grant Number"]);
  const byQtrParent = groupBy(dataset.qtrs, (r) => r["Parent Grant Number"]);
  const byIndirectGrant = groupBy(dataset.indirect, (r) => r["Grant Number"]);
  const bySupervisorDoc = groupBy(dataset.supervisors, (r) => r["Document Name"]);

  // Resolve prefix joins once, at build time, rather than on every render.
  const resolve = (grantNumber, map) => {
    const out = [];
    for (const [key, rows] of map) if (matchesGrant(key, grantNumber)) out.push(...rows);
    return out;
  };

  const perGrant = new Map();
  for (const g of dataset.grants) {
    const gn = str(g["Grant Number"]);
    if (!gn) continue;
    perGrant.set(gn, {
      grant: g,
      financial: resolve(gn, byFinancialDoc),
      invoices: resolve(gn, byInvoiceParent),
      qtrs: resolve(gn, byQtrParent),
      indirect: resolve(gn, byIndirectGrant),
    });
  }

  dataset.index = { perGrant, bySupervisorDoc };
}

// ─────────────────────────────────────────────────────────────────────────────
// ACCESSORS -- the only supported way for a view to reach data
// ─────────────────────────────────────────────────────────────────────────────

export function all() { return dataset; }

export function grants({ includeLegacy = false } = {}) {
  return includeLegacy ? dataset.grants : dataset.grants.filter((g) => !g.legacy);
}

export function invoices({ includeLegacy = false } = {}) {
  return includeLegacy ? dataset.invoices : dataset.invoices.filter((r) => !r.legacy);
}

/** Everything joined to one grant. Returns null for an unknown grant number. */
export function grantBundle(grantNumber) {
  return dataset.index?.perGrant.get(str(grantNumber)) ?? null;
}

/** Financial rows for a grant -- ALL of them. An EE grant has four; summing one under-reports. */
export function financialRows(grantNumber) {
  return grantBundle(grantNumber)?.financial ?? [];
}

export function supervisorRowsForInvoices(invoiceNumbers) {
  const map = dataset.index?.bySupervisorDoc;
  if (!map) return [];
  const out = [];
  for (const n of invoiceNumbers) {
    const rows = map.get(str(n));
    if (rows) out.push(...rows);
  }
  return out;
}

export function lifecycleStats() { return dataset.lifecycleStats; }

export { matchesGrant };
