// GGM settings + shared rules. Loaded by every view and by the shell.
//
// Settings are PER PERSON and live only in this browser (localStorage). Nothing is
// sent anywhere; the pipeline never sees them. Only the values a person changed are
// stored, so a later change to a default reaches everyone who has not overridden it.
//
// The pipeline publishes `due` on each invoice / QTR and a `compliance` block, computed
// with the DEFAULT rules. `GGM.rules.apply(d)` recomputes both from the raw dataset
// (period, grant Status History, insurance expiry) with this person's settings, so every
// view follows the same numbers. With default settings it reproduces the pipeline's
// output exactly for the same day (see build_compliance in scripts/master_scrape_v3.py).
"use strict";
(function () {
  const KEY = "ggm_settings_v1";
  const SHSO_PREFIX = "shso_score_";

  const DEFAULTS = {
    due:       {day: 7, catchUpDays: 30, resubmitDays: 1, warningDays: 7, escalationDays: 14},
    signal:    {qtrWeight: 60, invWeight: 40, repeatQtrMisses: 2, repeatPenalty: 15, cleanBonus: 10,
                cut1: 10, cut2: 30, cut3: 55, cut4: 80},
    score:     {wFin: 25, wInv: 15, wQtr: 15, wConsist: 10, wComplete: 20, wShso: 15,
                util1: 85, util2: 70, util3: 50, newWeight: 75, tier1: 85, tier2: 70, tier3: 55},
    report:    {wInv: 40, wQtr: 30, wFin: 30, recentWeight: 60, shsoWeight: 15},
    insurance: {t1: 7, t2: 15, t3: 30, t4: 45},
    display:   {budgetGood: 92, budgetWarn: 50, perPage: 100},
    scope:     {includeDenied: 0, finalReport: 1},
  };

  // Every adjustable field: section, key, label, help, bounds, unit.
  const SECTIONS = [
    ["due", "Due dates", "When an invoice or quarterly report is due and how late it is."],
    ["signal", "Signal 0–5", "The per-grant risk light in the Grant Directory (current-system grants; legacy grants keep their own fixed rule)."],
    ["score", "Grantee Score", "The 0–100 organization score in Grantee Intelligence."],
    ["report", "Performance report", "The 1–10 scores in the exported Word performance report."],
    ["insurance", "Insurance notices", "How many days before expiry a policy is listed under Needs attention."],
    ["display", "Display", "Colours and paging."],
    ["scope", "What is counted", "Which applications and reports the dashboard counts, everywhere: lists, budgets, spending, awards, scores and reports."],
  ];
  const F = (section, key, label, help, min, max, unit = "", step = 1) => ({section, key, label, help, min, max, unit, step});
  const B = (section, key, label, help) => ({...F(section, key, label, help, 0, 1), bool: true});   // on/off, stored as 1/0
  const FIELDS = [
    F("due", "day", "Due on day of the following month", "Invoices are due this day of the month after the period; quarterly reports this day of the month after the quarter.", 1, 28, "day"),
    F("due", "catchUpDays", "Days allowed after signing", "Periods that ended before the agreement was executed are due this many days after execution.", 0, 120, "days"),
    F("due", "resubmitDays", "Days to resubmit after a send-back", "A document sent back for modifications is due this many days after it was sent back.", 0, 60, "days"),
    F("due", "warningDays", "Warning until", "Days past due shown as WARNING.", 1, 60, "days late"),
    F("due", "escalationDays", "Escalation until", "Days past due shown as ESCALATION; after this it is OVERDUE.", 2, 120, "days late"),
    F("signal", "qtrWeight", "Quarterly reports weight", "Share of the Signal score from missed quarterly reports.", 0, 100, "%"),
    F("signal", "invWeight", "Invoices weight", "Share of the Signal score from missed invoices. Must add to 100% with quarterly reports.", 0, 100, "%"),
    F("signal", "repeatQtrMisses", "Repeat misses from", "Number of missed quarterly reports that counts as a repeat pattern.", 1, 4, "quarters"),
    F("signal", "repeatPenalty", "Repeat-miss penalty", "Points added when the repeat pattern is reached.", 0, 50, "pts"),
    F("signal", "cleanBonus", "Nothing-missing credit", "Points removed when nothing is missing (the grant is then Signal 0).", 0, 50, "pts"),
    F("signal", "cut1", "Signal 1 up to", "Score at or below this is Signal 1.", 0, 100, "pts"),
    F("signal", "cut2", "Signal 2 up to", "", 0, 100, "pts"),
    F("signal", "cut3", "Signal 3 up to", "", 0, 100, "pts"),
    F("signal", "cut4", "Signal 4 up to", "Above this is Signal 5.", 0, 100, "pts"),
    F("score", "wFin", "Financial utilization", "Average share of the approved budget spent (closed fiscal years only).", 0, 100, "%"),
    F("score", "wInv", "Invoice compliance", "Invoices submitted ÷ invoices due.", 0, 100, "%"),
    F("score", "wQtr", "Quarterly report compliance", "Quarterly reports submitted ÷ due.", 0, 100, "%"),
    F("score", "wConsist", "Program consistency", "How steady utilization is across fiscal years.", 0, 100, "%"),
    F("score", "wComplete", "Grant completion", "Closed grants with all 12 invoices and QTR1–4.", 0, 100, "%"),
    F("score", "wShso", "SHSO score", "Your 1–10 judgment. When not entered, its weight is shared out across the others. The six weights must add to 100%.", 0, 100, "%"),
    F("score", "util1", "Full credit from", "Spent at least this share of the budget → full utilization credit.", 1, 100, "% spent"),
    F("score", "util2", "80% credit from", "", 1, 100, "% spent"),
    F("score", "util3", "50% credit from", "Below this (but above zero) earns 20% credit.", 1, 100, "% spent"),
    F("score", "newWeight", "Current-system data weight", "When an organization has both current-system and legacy (FY19–24) grants, the current system counts this much; legacy gets the rest.", 0, 100, "%"),
    F("score", "tier1", "Tier 1 (Preferred) from", "", 0, 100, "pts"),
    F("score", "tier2", "Tier 2 (Meets) from", "", 0, 100, "pts"),
    F("score", "tier3", "Tier 3 (Monitor) from", "Below this is Tier 4 (At Risk).", 0, 100, "pts"),
    F("report", "wInv", "Invoice compliance", "", 0, 100, "%"),
    F("report", "wQtr", "Quarterly report compliance", "", 0, 100, "%"),
    F("report", "wFin", "Financial utilization", "The three weights must add to 100%.", 0, 100, "%"),
    F("report", "recentWeight", "Current-year weight", "When the latest year is the current fiscal year, the general score weighs it this much against the year before.", 0, 100, "%"),
    F("report", "shsoWeight", "SHSO score weight", "Share of the general score taken by your SHSO score, when entered.", 0, 100, "%"),
    F("insurance", "t1", "First notice", "Days before expiry. Expired policies are always listed.", 1, 365, "days"),
    F("insurance", "t2", "Second notice", "", 1, 365, "days"),
    F("insurance", "t3", "Third notice", "", 1, 365, "days"),
    F("insurance", "t4", "Earliest notice", "Policies are listed from this many days before expiry.", 1, 365, "days"),
    F("display", "budgetGood", "Budget used: green from", "", 1, 100, "%"),
    F("display", "budgetWarn", "Budget used: amber from", "Below this is red.", 0, 99, "%"),
    F("display", "perPage", "Rows per page", "Grant Directory list.", 10, 1000, "rows", 10),
    B("scope", "includeDenied", "Include denied applications", "Off: applications GEARS marks \"Application Denied\" (and organizations that only have denied ones) are left out of every view, total and score."),
    B("scope", "finalReport", "Final report (QTR5) required", "On: QTR1–QTR4 and the final report QTR5 are all required (QTR5 is due like QTR4). Off: QTR1–QTR4 only."),
  ];

  const clone = o => JSON.parse(JSON.stringify(o));
  const esc1 = v => String(v).slice(0, 20);
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); return true; } catch { return false; } },
    del(k) { try { localStorage.removeItem(k); } catch {} },
    keys() { try { return Object.keys(localStorage); } catch { return []; } },
  };

  // Keep only known sections/keys with numeric values inside their bounds.
  function clean(raw) {
    const out = {}, ignored = [];
    if (!raw || typeof raw !== "object") return {out, ignored};
    for (const [sec, vals] of Object.entries(raw)) {
      if (!Object.prototype.hasOwnProperty.call(DEFAULTS, sec) || !vals || typeof vals !== "object" || Array.isArray(vals)) { ignored.push(sec); continue; }
      for (const [k, v] of Object.entries(vals)) {
        const f = FIELDS.find(x => x.section === sec && x.key === k);
        const n = typeof v === "number" ? v : typeof v === "string" && v.trim() !== "" ? Number(v) : NaN;
        if (!f || !Number.isInteger(n) || n < f.min || n > f.max) { ignored.push(`${sec}.${k}`); continue; }
        (out[sec] ||= {})[k] = n;
      }
    }
    return {out, ignored};
  }

  function merge(over) {
    const s = clone(DEFAULTS);
    for (const [sec, vals] of Object.entries(over || {})) Object.assign(s[sec], vals);
    return s;
  }

  // Cross-field rules. Returns [{section, key, msg}]; empty = valid.
  function validate(s) {
    const e = [], err = (section, key, msg) => e.push({section, key, msg});
    for (const f of FIELDS) {
      const v = s[f.section][f.key];
      if (!Number.isInteger(v) || v < f.min || v > f.max) err(f.section, f.key, `${f.label}: must be a whole number between ${f.min} and ${f.max}.`);
    }
    if (e.length) return e;
    const sum = (sec, keys) => keys.reduce((a, k) => a + s[sec][k], 0);
    if (s.due.warningDays >= s.due.escalationDays) err("due", "escalationDays", "Escalation must be later than Warning.");
    if (sum("signal", ["qtrWeight", "invWeight"]) !== 100) err("signal", "invWeight", "Quarterly reports + invoices must add to 100%.");
    const c = s.signal; if (!(c.cut1 < c.cut2 && c.cut2 < c.cut3 && c.cut3 < c.cut4)) err("signal", "cut4", "Signal cut-offs must increase: 1 < 2 < 3 < 4.");
    const w6 = sum("score", ["wFin", "wInv", "wQtr", "wConsist", "wComplete", "wShso"]);
    if (w6 !== 100) err("score", "wShso", `The six Grantee Score weights add to ${w6}%; they must add to 100%.`);
    if (s.score.wShso >= 100) err("score", "wShso", "SHSO score cannot be the whole score.");
    const u = s.score; if (!(u.util1 > u.util2 && u.util2 > u.util3)) err("score", "util3", "Utilization steps must decrease: full > 80% > 50%.");
    if (!(u.tier1 > u.tier2 && u.tier2 > u.tier3)) err("score", "tier3", "Tier cut-offs must decrease: Tier 1 > Tier 2 > Tier 3.");
    if (sum("report", ["wInv", "wQtr", "wFin"]) !== 100) err("report", "wFin", "Report weights must add to 100%.");
    const t = s.insurance; if (!(t.t1 < t.t2 && t.t2 < t.t3 && t.t3 < t.t4)) err("insurance", "t4", "Notices must increase: first < second < third < earliest.");
    if (s.display.budgetWarn >= s.display.budgetGood) err("display", "budgetWarn", "Amber must start below green.");
    return e;
  }

  function overrides() {
    let raw = null; try { raw = JSON.parse(store.get(KEY) || "null"); } catch {}
    const {out} = clean(raw);
    return validate(merge(out)).length ? {} : out;   // a broken store falls back to defaults
  }
  function diff(s) {
    const out = {};
    for (const f of FIELDS) if (s[f.section][f.key] !== DEFAULTS[f.section][f.key]) (out[f.section] ||= {})[f.key] = s[f.section][f.key];
    return out;
  }
  const changedFields = over => Object.entries(over || overrides()).flatMap(([sec, v]) => Object.keys(v).map(k => `${sec}.${k}`));

  function shsoScores() {
    const out = {};
    for (const k of store.keys()) if (k.startsWith(SHSO_PREFIX)) {
      const n = parseFloat(store.get(k)); if (n >= 1 && n <= 10) out[k.slice(SHSO_PREFIX.length)] = n;
    }
    return out;
  }

  // Write (or clear) the stored overrides and read them back; false when the browser refused.
  function persist(over) {
    const want = Object.keys(over).length ? JSON.stringify(over) : null;
    if (want === null) store.del(KEY); else store.set(KEY, want);
    return store.get(KEY) === want;
  }
  const NOT_SAVED = "This browser did not save the settings (storage blocked or full). Nothing was changed.";

  const settings = {
    KEY, DEFAULTS: clone(DEFAULTS), FIELDS, SECTIONS,
    get: () => merge(overrides()),
    overrides, changedFields, validate, merge, diff,
    isCustom: () => changedFields().length > 0,
    save(s) {
      const errors = validate(s); if (errors.length) return {ok: false, errors};
      return persist(diff(s)) ? {ok: true, errors: []} : {ok: false, errors: [{section: "", key: "", msg: NOT_SAVED}]};
    },
    reset(section) {
      const o = section ? overrides() : {};
      if (section) delete o[section];
      return persist(o);
    },
    exportObject: () => ({app: "GGM", kind: "settings", version: 1, exported: new Date().toISOString(),
                          settings: overrides(), shso_scores: shsoScores(), attention: attention.state()}),
    // Validates the whole file before writing anything. Unknown or out-of-range values are ignored.
    importText(text) {
      let obj; try { obj = JSON.parse(text); } catch { return {ok: false, errors: ["Not a JSON file."]}; }
      if (!obj || obj.app !== "GGM" || obj.kind !== "settings") return {ok: false, errors: ["This is not a GGM settings file."]};
      if (obj.version !== 1) return {ok: false, errors: [`Settings file version ${esc1(obj.version)} is not supported by this dashboard.`]};
      if (!obj.settings || typeof obj.settings !== "object" || Array.isArray(obj.settings)) return {ok: false, errors: ["The file has no settings in it."]};
      const {out, ignored} = clean(obj.settings);
      const errors = validate(merge(out)).map(x => x.msg);
      if (errors.length) return {ok: false, errors};
      const scores = Object.create(null);
      const raw = obj.shso_scores && typeof obj.shso_scores === "object" && !Array.isArray(obj.shso_scores) ? obj.shso_scores : {};
      for (const [org, v] of Object.entries(raw)) {
        const n = Number(v);
        if (typeof org === "string" && org.length <= 200 && n >= 1 && n <= 10) scores[org] = n; else ignored.push(`shso_scores.${org}`);
      }
      if (!persist(out)) return {ok: false, errors: [NOT_SAVED]};
      for (const [org, n] of Object.entries(scores)) if (!store.set(SHSO_PREFIX + org, String(n))) ignored.push(`shso_scores.${org} (not saved)`);
      if (obj.attention && !attention.importState(obj.attention)) ignored.push("attention (not saved)");   // merged, never replaces
      return {ok: true, errors: [], ignored, scores: Object.keys(scores).length};
    },
    shsoScores,
    // One line for headers and exported reports.
    stamp: () => settings.isCustom() ? `Custom settings (${changedFields().length} changed from default)` : "Default settings",
  };

  // ── Shared rules (mirror of the pipeline's BUSINESS RULES) ─────────────────
  const MONTHS = {Jan: 1, Feb: 2, Mar: 3, Apr: 4, May: 5, Jun: 6, Jul: 7, Aug: 8, Sep: 9, Oct: 10, Nov: 11, Dec: 12};
  const QUARTER_END = {1: 12, 2: 3, 3: 6, 4: 9, 5: 9};
  const STATUS_RANK = {
    invoice: {"invoice in process": 0, "invoice modifications required": 0, "invoice submitted": 1,
              "invoice modifications submitted": 1, "program coordinator in review": 2,
              "program administrator in review": 3, "accounts payable processing": 4, "payment processed": 5},
    qtr: {"progress report in process": 0, "progress report modifications required": 0, "progress report submitted": 1,
          "progress report modifications submitted": 1, "progress report in review": 2, "progress report complete": 3},
  };
  // Dates are plain calendar days, handled as UTC midnights so day arithmetic is exact.
  const D = (y, m, d) => new Date(Date.UTC(y, m - 1, d));
  const addDays = (d, n) => new Date(d.getTime() + n * 864e5);
  const dayDiff = (a, b) => Math.round((a - b) / 864e5);
  const iso = d => d ? d.toISOString().slice(0, 10) : null;
  const MON_ABBR = Object.keys(MONTHS);
  function portalDate(s) {
    s = String(s || "").replace(/\s+/g, " ").trim();
    let m = /^(\d{1,2})\/(\d{1,2})\/(\d{2,4})\b/.exec(s);
    if (m) { let y = +m[3]; if (y < 100) y += 2000; return realDay(y, +m[1], +m[2]); }
    m = /^([A-Z][a-z]{2}) (\d{1,2}) (\d{4})/.exec(s);
    if (m && MONTHS[m[1]]) return realDay(+m[3], MONTHS[m[1]], +m[2]);
    return null;
  }
  // Only real calendar days (02/30 is rejected, as Python's strptime does).
  function realDay(y, mo, d) { const x = D(y, mo, d); return x.getUTCMonth() === mo - 1 && x.getUTCDate() === d ? x : null; }
  const isoDate = s => { const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s || ""); return m ? D(+m[1], +m[2], +m[3]) : null; };
  const docKey = s => String(s || "").trim().replace(/^DREQTR(\d)/i, "DRE-QTR$1");
  const monthEnd = (y, m) => addDays(D(y + Math.floor(m / 12), m % 12 + 1, 1), -1);
  const nthAfter = (d, day) => D(d.getUTCFullYear() + Math.floor((d.getUTCMonth() + 1) / 12), (d.getUTCMonth() + 1) % 12 + 1, day);
  const nthOnOrAfter = (d, day) => d.getUTCDate() <= day ? D(d.getUTCFullYear(), d.getUTCMonth() + 1, day) : nthAfter(d, day);

  function periodEnd(number) {
    number = docKey(number);
    let m = /-INV-([A-Z][a-z]{2})-(\d{4})-/.exec(number);
    if (m && MONTHS[m[1]]) { const fy = +m[2], mo = MONTHS[m[1]]; return monthEnd(mo >= 10 ? fy - 1 : fy, mo); }
    m = /-QTR(\d)-(\d{4})-/.exec(number);
    if (m) { const mo = QUARTER_END[+m[1]], fy = +m[2]; if (mo) return monthEnd(mo === 12 ? fy - 1 : fy, mo); }
    return null;
  }
  function freezes(steps) {
    const out = []; let start = null;
    for (const s of steps || []) {
      if (s.status === "Amendment Request In Process" && start === null) start = portalDate(s.at);
      else if (s.status === "Agreement Executed" && start !== null) { out.push([start, portalDate(s.at)]); start = null; }
    }
    if (start !== null) out.push([start, null]);
    return out;
  }
  const firstExecution = steps => { const s = (steps || []).find(x => x.status === "Agreement Executed"); return s ? portalDate(s.at) : null; };

  // Due date for a period that closed on `close`, or null when nothing is due yet.
  function dueFor(close, executed, frz, S) {
    if (!executed) return null;
    let due = close < executed ? addDays(executed, S.due.catchUpDays) : nthAfter(close, S.due.day);
    for (const [start, end] of frz) {
      if (start <= due && (end === null || due <= end)) {
        if (end === null) return null;
        due = nthOnOrAfter(end, S.due.day);
      }
    }
    return due;
  }
  // WARNING / ESCALATION / OVERDUE for a number of days past due (> 0), else null.
  function lateTier(daysLate, S) {
    if (!(daysLate > 0)) return null;
    return daysLate <= S.due.warningDays ? "WARNING" : daysLate <= S.due.escalationDays ? "ESCALATION" : "OVERDUE";
  }
  const insTiers = S => [S.insurance.t1, S.insurance.t2, S.insurance.t3, S.insurance.t4];
  function insuranceTier(days, S) {
    if (days < 0) return "expired";
    const t = insTiers(S).find(x => days <= x);
    return t == null ? null : String(t);
  }
  const rank = (kind, status) => STATUS_RANK[kind][String(status || "").trim().toLowerCase()];
  function heldDays(steps, today) {
    let sent = null;
    for (const s of steps) {
      if (s.status.includes("Modifications Required")) sent = portalDate(s.at);
      else if (s.status.includes("Submitted")) sent = null;
    }
    return sent ? dayDiff(today, sent) : 0;
  }
  const localToday = () => { const n = new Date(); return D(n.getFullYear(), n.getMonth() + 1, n.getDate()); };

  // Recompute every invoice/QTR `due` and the whole `compliance` block on a schema-2
  // dataset, in place. Mirrors build_compliance(); `today` defaults to the viewer's day.
  function apply(d, S = settings.get(), today = localToday()) {
    if (!d || d.schema !== 2) return d;
    // Denied applications are left out everywhere unless this person includes them.
    const DENIED = "Application Denied", hideDenied = !S.scope.includeDenied;
    const denied = new Set(hideDenied ? d.grants.filter(g => String(g.status).trim() === DENIED).map(g => g.number) : []);
    // every number a grant has had resolves to it; a report's grant comes only from its GEARS link
    const byNum = {}, keyGrants = {};
    const gkey = (p, org, fy) => `${p}|${String(org).trim().toLowerCase()}|${fy}`;
    for (const g of d.grants) {
      for (const n of [...(g.number_history || []), g.number]) byNum[docKey(n)] = g;
      const p = String(g.number).split("-");
      if (p.length >= 3) (keyGrants[gkey(p[0], p[2], p[1])] ||= []).push(g);
    }
    const docGrantKey = number => {
      const p = docKey(number).split("-");
      if (p.length >= 5 && p[1] === "INV" && (MONTHS[p[2]] || p[2] === "Ext")) return [p[0], p[4], p[3]];
      if (p.length >= 4 && p[1].startsWith("QTR")) return [p[0], p[3], p[2]];
      return null;
    };
    const out = {late: [], sent_back: [], waiting_shso: [], delinquent: [], insurance: [], parent_unknown: []};
    const covered = new Set();   // "grant number|Feb" / "grant number|QTR3" that have a document, any status
    // reports GEARS links to no grant: never guessed (operator 2026-12-02). Listed with their candidate
    // grants; those grants' matching period is "needs review", not late. Same as build_compliance().
    const unresolved = new Set();
    // `key` identifies an item across builds (acknowledgements); `fy` = its fiscal year. Same fields,
    // same order as the pipeline's build_compliance().
    const itemFy = number => { const p = docKey(number).split("-").slice(1, 4); return p.find(x => /^\d{4}$/.test(x)) || null; };
    const item = (kind, doc, reason, since, due, days, extra = {}) => {
      const {key, fy, ...rest} = extra;
      return {kind, guid: doc.guid || "", number: doc.number, org: doc.organization || "", reason, since: iso(since), due: iso(due),
        days: days ?? null, key: key || `${kind}|${doc.guid || doc.number}`, fy: fy || itemFy(doc.number), ...rest};
    };
    for (const [kind, docs, review] of [["invoice", d.invoices, [1, 2, 3, 4]], ["qtr", d.qtrs, [1, 2]]]) {
      for (const doc of docs) {
        const k = docGrantKey(doc.number);
        const grant = byNum[docKey(String(doc.parent_grant || "").split("|")[0])];
        const token = docKey(doc.number).split("-")[kind === "qtr" ? 1 : 2];
        if (grant && denied.has(grant.number)) { doc._denied = true; continue; }
        // QTR5 not required in this person's Settings: a final report is not tracked at all (G-04, F-09)
        if (kind === "qtr" && token === "QTR5" && !S.scope.finalReport) { doc.due = null; continue; }
        if (grant) covered.add(grant.number + "|" + token);
        else {
          const cands = k ? (keyGrants[gkey(...k)] || []).concat(k[0] === "EDUC" ? keyGrants[gkey("TRCC", k[1], k[2])] || [] : []) : [];
          cands.forEach(c => unresolved.add(c.number + "|" + token));
          if (!cands.length || !cands.every(c => denied.has(c.number)))
            out.parent_unknown.push(item(kind, doc, "no parent grant in GEARS", null, null, null, {candidates: cands.map(c => c.number)}));
        }
        const hist = grant ? grant.history || [] : [];
        const close = periodEnd(doc.number);
        const due = close ? dueFor(close, firstExecution(hist), freezes(hist), S) : null;
        doc.due = iso(due);
        const last = doc.history || [];
        const since = last.length ? portalDate(last[last.length - 1].at) : portalDate(doc.status_date);
        const r = rank(kind, doc.status);
        if (r === undefined) continue;
        if (String(doc.status).includes("Modifications Required")) {
          const sent = since || today, days = last.length ? heldDays(last, today) : dayDiff(today, sent);
          doc.held_days = days;
          out.sent_back.push(item(kind, doc, doc.status, sent, addDays(sent, S.due.resubmitDays), days));
        } else if (r === 0 && due && today > due) {
          out.late.push(item(kind, doc, "not submitted", since, due, dayDiff(today, due)));
        } else if (review.includes(r)) {
          out.waiting_shso.push(item(kind, doc, doc.status, since, null, since ? dayDiff(today, since) : null));
        }
      }
    }
    if (hideDenied) {
      d.invoices = d.invoices.filter(x => !x._denied); d.qtrs = d.qtrs.filter(x => !x._denied);
      const lc = s => String(s || "").toLowerCase();
      const deniedOrgs = new Set(d.grants.filter(g => denied.has(g.number)).map(g => lc(g.org_guid)));
      d.grants = d.grants.filter(g => !denied.has(g.number));
      const live = new Set(d.grants.map(g => lc(g.org_guid)));
      // drop an organization only when every application it has is denied
      d.orgs = (d.orgs || []).filter(o => live.has(lc(o.guid)) || !deniedOrgs.has(lc(o.guid)));
      const L = d.legacy || {};
      if (L.grants) {
        const ld = new Set(L.grants.filter(g => String(g["Status"] || "").trim() === DENIED).map(g => String(g["Grant Number"] || "").trim()));
        L.grants = L.grants.filter(g => !ld.has(String(g["Grant Number"] || "").trim()));
        for (const k of ["invoices", "qtrs", "financial", "indirect", "supervisors"]) if (Array.isArray(L[k]))
          L[k] = L[k].filter(r => !ld.has(String(r["Parent Grant Number"] || r["Document Name"] || r["Grant Number"] || "").trim()));
      }
    }
    // Required documents never created in GEARS are late once past due (operator 2026-11-30). Ext
    // invoices are optional and never listed; QTR5 follows Settings (required by default).
    const FYM3 = ["Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep"];
    for (const g of d.grants) {
      if (String(g.status).trim() === DENIED) continue;
      const hist = g.history || [], ex = firstExecution(hist), frz = freezes(hist), p = String(g.number).split("-");
      if (!ex || p.length < 3 || !/^\d+$/.test(p[1])) continue;
      const fy = +p[1];
      const periods = FYM3.map(m => [m, monthEnd(MONTHS[m] >= 10 ? fy - 1 : fy, MONTHS[m]), "invoice", `${m} invoice`])
        .concat([1, 2, 3, 4, 5].filter(q => q < 5 || S.scope.finalReport)
          .map(q => [`QTR${q}`, monthEnd(QUARTER_END[q] === 12 ? fy - 1 : fy, QUARTER_END[q]), "qtr", q === 5 ? "final report (QTR5)" : `QTR${q} report`]));
      for (const [token, close, kind, label] of periods) {
        if (covered.has(g.number + "|" + token) || unresolved.has(g.number + "|" + token)) continue;
        const due = dueFor(close, ex, frz, S);
        if (due && today > due)
          out.late.push(item(kind, {guid: "", number: `${g.number} · ${label}`, organization: g.organization || ""}, "not in GEARS",
            null, due, dayDiff(today, due), {key: `missing|${g.guid || g.number}|${token}`, fy: String(fy), grant: g.number, period: token}));
      }
    }
    // EE and DRE grants have no Project Title in the GEARS register (86 of 177 on 2026-11-30), which
    // showed as "—". Their agreement carries one: GrantTitle / FedAwardProjectDesc (first version),
    // else the register's grant name ("DRE 2026").
    const firstText = v => (Array.isArray(v) ? v : [v]).map(x => String(x ?? "").trim()).find(Boolean) || "";
    for (const g of d.grants) if (!String(g.project_title || "").trim()) {
      const f = g.fields || {}, t = firstText(f.GrantTitle) || firstText(f.FedAwardProjectDesc) || String(g.grant_name || "").trim();
      if (t) { g.project_title = t; g.project_title_source = firstText(f.GrantTitle) || firstText(f.FedAwardProjectDesc) ? "agreement" : "grant name"; }
    }
    for (const g of d.grants) if (g.status === "Delinquent")
      out.delinquent.push(item("grant", g, "Delinquent", portalDate(g.status_date), null, null, {contacts: g.contacts || {}}));
    // insured through VLCT (box checked in GEARS): no policy notices, as build_compliance()
    for (const o of d.orgs || []) if (!(o.insurance || {}).vlct) for (const p of (o.insurance || {}).policies || []) {
      const exp = portalDate(p.expires); if (!exp) continue;
      const tier = insuranceTier(dayDiff(exp, today), S); if (!tier) continue;
      const days = dayDiff(exp, today);
      out.insurance.push({kind: "org", guid: o.guid || "", number: "", org: o.name || "",
        reason: tier === "expired" ? `${p.type} expired ${-days} days ago` : `${p.type} expires in ${days} days (${tier}-day notice)`,
        tier, since: null, due: iso(exp), days, key: `insurance|${o.guid || ""}|${p.type}|${iso(exp)}`, fy: null});
    }
    // figures that disagree between GEARS sources come from the pipeline (grant money); denied left out
    out.review = ((d.compliance || {}).review || []).filter(x => !denied.has(x.number));
    d.compliance = out;
    d.rules_applied = {today: iso(today), custom: settings.isCustom()};
    return d;
  }

  // ── Needs attention: acknowledged / disregarded items and completed fiscal years ───────────────
  // Per person, in this browser (operator 2026-11-30). An item in a fiscal year marked completed is
  // set aside as "FY closed": nothing can change once the year is closed, and it was already scored.
  // A single item can be acknowledged (seen, being handled) or disregarded, each with a reason.
  // Scores and Signals are not affected; only what Needs attention lists as open.
  const ATT_KEY = "ggm_attention_v1";
  const attState = () => {
    let s = null; try { s = JSON.parse(store.get(ATT_KEY) || "null"); } catch {}
    s = s && typeof s === "object" ? s : {};
    const closed = Array.isArray(s.closedFY) ? s.closedFY.map(String).filter(x => /^\d{4}$/.test(x)) : [];
    const marks = {};
    if (s.marks && typeof s.marks === "object") for (const [k, v] of Object.entries(s.marks))
      if (typeof k === "string" && k.length <= 300 && v && (v.status === "ack" || v.status === "disregard"))
        marks[k] = {status: v.status, reason: String(v.reason || "").slice(0, 500), at: String(v.at || "").slice(0, 40)};
    return {closedFY: [...new Set(closed)].sort(), marks};
  };
  const attSave = s => { const want = JSON.stringify(s); store.set(ATT_KEY, want); return store.get(ATT_KEY) === want; };
  const attention = {
    KEY: ATT_KEY, state: attState,
    isClosed: fy => fy != null && attState().closedFY.includes(String(fy)),
    setClosed(fy, on) { const s = attState(), set = new Set(s.closedFY); on ? set.add(String(fy)) : set.delete(String(fy));
      s.closedFY = [...set].sort(); return attSave(s); },
    mark(key, status, reason) { const s = attState(); s.marks[key] = {status, reason: String(reason || "").slice(0, 500), at: new Date().toISOString()}; return attSave(s); },
    unmark(key) { const s = attState(); delete s.marks[key]; return attSave(s); },
    // "closed" | "ack" | "disregard" | null (open)
    classify(item, s = attState()) { if (item.fy != null && s.closedFY.includes(String(item.fy))) return "closed";
      const m = s.marks[item.key]; return m ? m.status : null; },
    // the compliance lists with only the open items
    active(c) { const s = attState(); return Object.fromEntries(Object.entries(c || {}).map(([k, L]) => [k, (L || []).filter(x => !attention.classify(x, s))])); },
    importState(obj) {   // from a settings file; validated through attState's rules
      if (!obj || typeof obj !== "object") return true;
      const cur = attState(), prev = store.get(ATT_KEY);
      store.set(ATT_KEY, JSON.stringify(obj)); const inc = attState();
      if (prev == null) store.del(ATT_KEY); else store.set(ATT_KEY, prev);
      return attSave({closedFY: [...new Set(cur.closedFY.concat(inc.closedFY))].sort(), marks: {...cur.marks, ...inc.marks}});
    },
  };

  window.GGM = Object.assign(window.GGM || {}, {settings, attention, rules: {apply, dueFor, lateTier, insuranceTier, insTiers, periodEnd,
    freezes, firstExecution, portalDate, isoDate, localToday, iso}});
})();
