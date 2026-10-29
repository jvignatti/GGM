// Grants -- the list, and one grant in full.
//
// Every row links back to its portal record. The dashboard aggregates; the portal
// remains the system of record, and a reader must always be one click from it.

import { grants, grantBundle, all } from "../data.js";
import {
  budgetOf, spendOf, matchOf, monthlySeries, indirectOf, utilisationOf,
  spendCheck, submissionLag, FY_MONTHS, budgetSourceOf, budgetDisagreement,
} from "../calc.js";
import { money, moneyOrDash, esc, str, num, sum, pct } from "../util.js";
import { pageHead, table, badge, bar, statTile, notice, emptyState, card, typeBadge, method } from "../ui.js";
import { barChart } from "../chart.js";

const state = { query: "", type: "all", legacy: false, sort: "budget" };

function statusTone(s) {
  const v = str(s).toLowerCase();
  if (v.includes("executed")) return "ok";
  if (v.includes("review") || v.includes("process")) return "warn";
  if (v.includes("required") || v.includes("modification")) return "risk";
  return "mute";
}

/** Portal landing page for a grant. Only landing pages are linkable -- sub-form URLs
 *  resolve against whatever document the viewer's session has open, so linking one
 *  sends the reader to the wrong record. */
function portalLink(g) {
  const url = str(g["Landing Page URL"]) || str(g["Landing Page"]);
  if (!/^https?:\/\//i.test(url)) return "";
  return `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">Portal ↗</a>`;
}

function rows() {
  const q = state.query.toLowerCase();
  let list = grants({ includeLegacy: state.legacy });
  if (state.type !== "all") list = list.filter((g) => str(g["Grant Type"]) === state.type);
  if (q) {
    list = list.filter((g) =>
      str(g["Grant Number"]).toLowerCase().includes(q) ||
      str(g.Organization).toLowerCase().includes(q) ||
      str(g["Project Title"]).toLowerCase().includes(q)
    );
  }
  const decorated = list.map((g) => {
    const gn = str(g["Grant Number"]);
    return { g, gn, budget: budgetOf(g), spend: spendOf(gn), util: utilisationOf(gn, g) };
  });
  const by = {
    budget: (a, b) => b.budget - a.budget,
    spend: (a, b) => b.spend - a.spend,
    util: (a, b) => (b.util ?? -1) - (a.util ?? -1),
    org: (a, b) => str(a.g.Organization).localeCompare(str(b.g.Organization)),
  };
  return decorated.sort(by[state.sort] ?? by.budget);
}

export function render() {
  const list = rows();
  const types = [...new Set(all().grants.map((g) => str(g["Grant Type"])).filter(Boolean))].sort();

  return `
    ${pageHead("Grants", `
      ${list.length.toLocaleString()} grant${list.length === 1 ? "" : "s"} shown.
      Utilisation is recorded expenditure against the approved federal award; a grant
      with no approved award shows no percentage rather than zero.`)}

    <div class="toolbar">
      <input class="input" id="q" type="search" placeholder="Search grant, organisation or title"
             value="${esc(state.query)}" aria-label="Search grants">
      <select class="select" id="type" aria-label="Grant type">
        <option value="all"${state.type === "all" ? " selected" : ""}>All types</option>
        ${types.map((t) => `<option value="${esc(t)}"${state.type === t ? " selected" : ""}>${esc(t)}</option>`).join("")}
      </select>
      <select class="select" id="sort" aria-label="Sort by">
        <option value="budget"${state.sort === "budget" ? " selected" : ""}>Largest award</option>
        <option value="spend"${state.sort === "spend" ? " selected" : ""}>Most spent</option>
        <option value="util"${state.sort === "util" ? " selected" : ""}>Highest utilisation</option>
        <option value="org"${state.sort === "org" ? " selected" : ""}>Organisation A–Z</option>
      </select>
      <label class="check">
        <input type="checkbox" id="legacy"${state.legacy ? " checked" : ""}> Include closed
      </label>
      <span class="spacer"></span>
      <span class="count">${list.length.toLocaleString()} shown</span>
    </div>

    ${table([
      {
        key: "gn", label: "Grant",
        render: (r) => `<a href="#/grant/${encodeURIComponent(r.gn)}" class="mono">${esc(r.gn)}</a>
          ${r.g.legacy ? badge("closed", "mute") : ""}`,
      },
      { key: "org", label: "Organisation", render: (r) => esc(str(r.g.Organization)) },
      { key: "type", label: "Type", render: (r) => typeBadge(r.g["Grant Type"]) },
      { key: "status", label: "Status", render: (r) => badge(str(r.g.Status) || "—", statusTone(r.g.Status)) },
      { key: "budget", label: "Award", num: true, render: (r) => moneyOrDash(r.budget || "") },
      { key: "spend", label: "Recorded", num: true, render: (r) => money(r.spend) },
      {
        key: "util", label: "Utilisation", width: "18%",
        render: (r) => r.util === null
          ? '<span style="color:var(--text-faint)">—</span>'
          : bar(r.util, { label: `${(r.util * 100).toFixed(0)}%` }),
      },
    ], list, { empty: "No grant matches those filters." })}
  `;
}

export function mount(root, rerender) {
  const q = root.querySelector("#q");
  if (q) {
    q.addEventListener("input", () => { state.query = q.value; rerender({ keepFocus: "#q" }); });
  }
  root.querySelector("#type")?.addEventListener("change", (e) => { state.type = e.target.value; rerender(); });
  root.querySelector("#sort")?.addEventListener("change", (e) => { state.sort = e.target.value; rerender(); });
  root.querySelector("#legacy")?.addEventListener("change", (e) => { state.legacy = e.target.checked; rerender(); });
}

// ─────────────────────────────────────────────────────────────────────────────
// DETAIL
// ─────────────────────────────────────────────────────────────────────────────

function contactBlock(g) {
  const c = g.contacts ?? {};
  const people = [
    ["Project Director", c.projectDirector, g["Project Director"]],
    ["Financial Officer", c.financialOfficer, g["Financial Officer"]],
    ["Authorizing Official", c.authorizingOfficial, g["Authorizing Official"]],
  ];
  const cards = people.map(([role, obj, fallback]) => {
    const name = str(obj?.name) || str(fallback);
    if (!name) return "";
    const phone = str(obj?.phone), email = str(obj?.email);
    const tel = phone.replace(/[^0-9+]/g, "");
    return `<div class="person">
      <div class="person-role">${esc(role)}</div>
      <div class="person-name">${esc(name)}</div>
      ${email ? `<div><a href="mailto:${esc(email)}">${esc(email)}</a></div>` : ""}
      ${phone ? `<div><a href="tel:${esc(tel)}">${esc(phone)}</a></div>` : ""}
    </div>`;
  }).filter(Boolean).join("");
  return cards
    ? card({ title: "Contacts", body: `<div class="grid grid-stats">${cards}</div>` })
    : "";
}

function monthlyBlock(gn) {
  const series = monthlySeries(gn);
  const total = sum(series);
  if (total === 0) return "";
  return card({
    title: "Expenditure by month",
    meta: money(total),
    note: "Federal fiscal year, October first. Summed across every financial row this grant holds.",
    body: barChart(
      series.map((v, i) => ({
        label: FY_MONTHS[i].slice(0, 3),
        value: v,
        title: `${FY_MONTHS[i]}: ${money(v)}`,
      })),
      {
        height: 160,
        format: (v) => (v >= 1000 ? `${Math.round(v / 1000)}k` : v ? String(Math.round(v)) : ""),
        axisFormat: (v) => (v >= 1000 ? `${Math.round(v / 1000)}k` : String(Math.round(v))),
      }
    ),
  });
}

function indirectBlock(gn) {
  const ic = indirectOf(gn);
  if (!ic.show) return "";
  return card({
    title: "Indirect cost",
    note: "Shown only where a rate has been charged and an approved amount exists. A rate without an approved amount is a draft, not an approval.",
    body: `<div class="grid grid-stats">
      ${statTile({ label: "Rate charged", value: `${ic.charged.toFixed(2)}%` })}
      ${statTile({ label: "Approved indirect", value: money(ic.total) })}
      ${statTile({ label: "Cost base", value: money(ic.base) })}
      ${statTile({
        label: "Effective rate",
        value: ic.effectiveRate === null ? "—" : `${(ic.effectiveRate * 100).toFixed(2)}%`,
        sub: "approved ÷ base",
      })}
    </div>`,
  });
}

export function renderDetail(grantNumber) {
  const bundle = grantBundle(grantNumber);
  if (!bundle) return emptyState("Grant not found", `No grant numbered "${grantNumber}" is in this dataset.`);

  const g = bundle.grant;
  const gn = str(g["Grant Number"]);
  const budget = budgetOf(g), spend = spendOf(gn), util = utilisationOf(gn, g);
  const check = spendCheck(gn);

  const invoiceRows = bundle.invoices.map((i) => ({
    ...i, __lag: submissionLag(str(i["Invoice Number"])),
  }));

  return `
    <button class="back" id="back">&larr; All grants</button>
    ${pageHead(str(g.Organization) || gn, `
      <span class="mono">${esc(gn)}</span> &middot; ${esc(str(g["Project Title"]))}
      ${portalLink(g) ? " &middot; " + portalLink(g) : ""}`)}

    ${g.amended_number ? notice(`
      <strong>This grant has been amended.</strong> The portal renumbered it to
      <span class="mono">${esc(str(g.amended_number))}</span>. Financial and invoice records
      recorded under either number are included below.`, "info") : ""}

    ${(() => {
      const dis = budgetDisagreement(g);
      return dis ? notice(`
        <strong>The grant record and the reimbursement forms disagree on the budget.</strong>
        The grant record states ${money(dis.apv)}; the Financial Reimbursement forms state
        ${money(dis.fr)}, ${money(Math.abs(dis.delta))} ${dis.delta > 0 ? "higher" : "lower"}.
        A higher FR figure usually means the grant record predates an amendment. Figures on
        this page use the grant record (${money(budget)}).`, "warn") : "";
    })()}

    ${!check.agrees ? notice(`
      <strong>The portal disagrees with itself on this grant.</strong> Its monthly columns
      sum to ${money(check.monthly)} but its stated total is ${money(check.stated)}, a
      difference of ${money(Math.abs(check.delta))}. The figures below use the monthly
      columns.`, "warn") : ""}

    <div class="grid grid-stats">
      ${statTile({ label: "Approved award", value: moneyOrDash(budget || ""), sub: `federal share · ${esc(budgetSourceOf(g))}` })}
      ${statTile({ label: "Recorded expenditure", value: money(spend) })}
      ${statTile({
        label: "Utilisation",
        value: util === null ? "—" : `${(util * 100).toFixed(0)}%`,
        tone: util === null ? "" : util > 1 ? "risk" : util > 0.9 ? "warn" : "ok",
      })}
      ${statTile({ label: "Required match", value: moneyOrDash(matchOf(g) || "") })}
    </div>

    ${card({ title: "Record", body: `
      <dl class="kv">
        <dt>Status</dt><dd>${badge(str(g.Status) || "—", statusTone(g.Status))}</dd>
        <dt>Type</dt><dd>${esc(str(g["Grant Type"]))}</dd>
        <dt>Sub code</dt><dd>${esc(str(g["Sub Code"]) || "—")}</dd>
        <dt>Financial rows</dt><dd>${bundle.financial.length} ${bundle.financial.length > 1 ? "(summed)" : ""}</dd>
        ${g.lifecycle ? `<dt>Time to current status</dt><dd>${num(g.lifecycle.total_days).toLocaleString()} days across ${g.lifecycle.stage_count} stages</dd>` : ""}
      </dl>` })}

    ${contactBlock(g)}
    ${monthlyBlock(gn)}
    ${indirectBlock(gn)}

    ${card({ title: "Invoices", flush: true,
      note: "Lag is days from the end of the claimed period to submission.",
      body: table([
        { key: "Invoice Number", label: "Invoice", render: (r) => `<span class="mono">${esc(str(r["Invoice Number"]))}</span>` },
        { key: "Invoice Period", label: "Period", render: (r) => esc(str(r["Invoice Period"])) },
        { key: "Invoice Status", label: "Status", render: (r) => badge(str(r["Invoice Status"]) || "—", statusTone(r["Invoice Status"])) },
        {
          key: "__lag", label: "Lag", num: true,
          render: (r) => r.__lag === null
            ? '<span style="color:var(--text-faint)">—</span>'
            : badge(`${r.__lag}d`, r.__lag <= 30 ? "ok" : r.__lag <= 60 ? "warn" : "risk"),
        },
      ], invoiceRows, { empty: "No invoices recorded for this grant." }) })}

    ${bundle.qtrs.length ? card({ title: "Progress reports", flush: true,
        body: table([
          { key: "QTR Number", label: "Report", render: (r) => `<span class="mono">${esc(str(r["QTR Number"]))}</span>` },
          { key: "QTR Period", label: "Period", render: (r) => esc(str(r["QTR Period"])) },
          { key: "QTR Status", label: "Status", render: (r) => badge(str(r["QTR Status"]) || "—", statusTone(r["QTR Status"])) },
        ], bundle.qtrs) }) : ""}
  `;
}
