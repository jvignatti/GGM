// v2 → Directory adapter.
// The Directory was written against the old pipeline's row shape (grants_data_*.json).
// The v3 scraper publishes dataset schema 2 (api/ggm_data_*.json, docs/DATASET-CONTRACT.md).
// This converts schema 2 into the old shape so the Directory's logic runs unchanged.
// Nothing here invents a number: a value missing in schema 2 stays empty.
"use strict";
(function () {
  const MON = {Jan:"January",Feb:"February",Mar:"March",Apr:"April",May:"May",Jun:"June",Jul:"July",
               Aug:"August",Sep:"September",Oct:"October",Nov:"November",Dec:"December"};
  const norm = s => String(s ?? "").replace(/\s+/g, " ").trim();
  // Modification Summary repeats a field once per version; the last value is the current one.
  const last = v => Array.isArray(v) ? v[v.length - 1] : v;
  const cash = v => { const n = parseFloat(String(last(v) ?? "").replace(/[$,\s]/g, "")); return isNaN(n) ? null : n; };
  const money = v => { const n = cash(v); return n == null ? "" : "$" + n.toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2}); };
  const gearsDate = s => { const m = /(\d+)\/(\d+)\/(\d{4})\s+(\d+):(\d+):(\d+)\s*(AM|PM)/i.exec(s || ""); if (!m) return null;
    let h = +m[4] % 12; if (/PM/i.test(m[7])) h += 12; return new Date(+m[3], +m[1] - 1, +m[2], h, +m[5], +m[6]); };

  // Approved-budget keys the Directory reads, and their Modification Summary field.
  const APV = {"Apv Salaries":"monApvSalaries","Apv Contract":"monApvContract","Apv Total Personal":"lblApvTotalPersonal",
    "Apv Supplies":"monApvFedSupplies1","Apv Mileage/Travel":"monApvFedMileageTravel","Apv Equipment":"monApvEquipment",
    "Apv Other Operating":"monApvOperatingExpense","Apv Indirect Costs":"monApvIndirectCostsTotal",
    "Apv Total Operating":"lblApvTotalOperating","Apv Match Total":"lblApvMatchTotal","Apv Program Total":"lblApvProgramTotal",
    "Fed Total Personal":"lblFedTotalPersonal","Fed Indirect Costs":"lblIndirectCostsTotal","Fed Total Operating":"lblFedTotalOperating",
    "Fed Total":"lblFedTotal","Match Total":"lblMatchTotal","Program Total":"lblProgramTotal"};
  const TERMINAL = ["Agreement Executed", "Application Denied", "Amendment Request Cancelled"];

  function lifecycle(history, status) {
    const h = (history || []).map(x => ({status: x.status, at: gearsDate(x.at)})).filter(x => x.at);
    if (!h.length) return null;
    const stages = h.map((x, i) => ({status: x.status,
      days: Math.max(0, Math.round(((h[i + 1] ? h[i + 1].at : new Date()) - x.at) / 864e5))}));
    const total = stages.filter(s => !TERMINAL.includes(s.status)).reduce((s, x) => s + x.days, 0);
    return {stages, total_days: total, current_status: status, stage_count: stages.length};
  }

  function contacts(c) {
    c = c || {};
    const p = (n, ph, em) => ({name: c[n] || "", phone: c[ph] || "", email: c[em] || ""});
    return {projectDirector: p("Project Director", "PD Phone", "PD Email"),
            financialOfficer: p("Financial Officer", "FO Phone", "FO Email"),
            authorizingOfficial: p("Authorizing Official", "AO Phone", "AO Email")};
  }

  function grantRow(g) {
    const f = g.fields || {}, num = norm(g.number);
    const r = {"Grant Number": num, "Document Name": num, "Grant Type": g.program, "Sub Code": String(g.fiscal_year || ""),
      "Status": g.status, "Status Date": g.status_date, "Organization": norm(g.organization), "Project Title": g.project_title || "",
      "Landing Page URL": g.url, "Landing Page": g.url, "Document GUID": g.guid, "Org GUID": g.org_guid,
      "Authorizing Official": (g.contacts || {})["Authorizing Official"] || "",
      "Project Director": (g.contacts || {})["Project Director"] || "",
      "Financial Officer": (g.contacts || {})["Financial Officer"] || "",
      contacts: contacts(g.contacts), lifecycle: lifecycle(g.history, g.status),
      detail_blocked: g.detail_blocked || null, number_history: g.number_history || [],
      // Agreement Executed date (ISO) from the pipeline's cycle block; null until executed. Drives the
      // Directory's due-date rule (nothing is due before execution).
      executed: (g.cycle || {}).executed || null,
      // GEARS links read from the landing page (pipeline parse_form_links): the agreement PDF is
      // directly addressable; the forms are opened through the landing page (directory.html gearsLink).
      "Grant Agreement URL": (g.links || {}).agreement_pdf || (g.links || {}).agreement || "",
      // signed amendment file(s) by name (GR "Grant Amendment", MU "MOU Amendment"); the latest is linked
      "Amendment PDF URL": (((g.links || {}).amendment_pdfs || []).slice(-1)[0] || {}).url || "",
      "Agreement Type": g.agreement_type || "",
      "Project Details URL": (g.links || {}).project_details || "",
      "Indirect Costs Form URL": (g.links || {}).indirect_costs || "",
      "Scoring Sheet URL": (g.links || {}).scoring_sheet || "",
      // Status History, for the amendment freeze in the shared due rule (views/settings.js)
      history: g.history || []};
    for (const [k, src] of Object.entries(APV)) r[k] = money(f[src]);
    // Award: the agreement's cumulative total on its latest version, so amendments count.
    // lblApvTotal (EDUC/TRCC only) is the fallback; EE has no lblApvTotal.
    // Award, spent and match come from the pipeline's grant money block (master_scrape_v3.grant_money):
    // one rule for every view, every figure traceable to the grant's own GEARS records.
    const mo = g.money || {};
    r.money = mo;
    r["Apv Total"] = mo.award != null ? money(mo.award) : "";
    r["Award Source"] = mo.award_source || "";
    r["Apv Total Original"] = money(Array.isArray(f.AllFundsTotalCumulative) ? f.AllFundsTotalCumulative[0] : f.AllFundsTotalCumulative);
    r["Amendment"] = norm(last(f["Amendment#"]));
    return r;
  }

  function indirectRow(g) {
    const f = g.fields || {};
    if (!("IndirectCostRateCharged" in f) && !("TotIndirectCosts" in f)) return null;
    return {"Grant Number": norm(g.number), "Grant Type": g.program, "Indirect Costs URL": (g.links || {}).indirect_costs || g.url, "Landing Page URL": g.url,
      "Approved ICR Rate": norm(last(f.IndirectRate ?? f.IndirectCostRate ?? "")),
      "ICR Charged on Grant": norm(last(f.IndirectCostRateCharged ?? "")),
      "Sum Indirect Cost Base": money(f.SumIndirectCostBaseCategories),
      "Total Indirect Costs": money(f.TotIndirectCosts),
      "EE OP Indirect": money(f.TotIndirectCostsOP), "EE DUI Indirect": money(f.TotIndirectCostsDUI),
      "EE DD Indirect": money(f.TotIndirectCostsDD), "EE Equip Indirect": money(f.TotIndirectCostsEquip)};
  }

  // Grant numbers change on signature and amendment. Every number a grant has had, and its form without
  // the amendment suffix ("-GR1997-1" -> "-GR1997"), resolves to its current number. Only a suffix after
  // the agreement code is an amendment: "-00047" on an unsigned application is its sequence (review F-07).
  // A repeated GEARS field arrives as "A | A | A": the first value is the link (D-27).
  function parentResolver(grants) {
    const map = {};
    const key = s => norm(String(s || "").split("|")[0]).replace(/(-(?:GR|LU|MU)\d+)-\d+$/i, "$1");
    for (const g of grants) for (const n of [g.number, ...(g.number_history || [])]) {
      map[norm(n)] = norm(g.number); map[key(n)] ??= norm(g.number);
    }
    return p => { const first = norm(String(p || "").split("|")[0]); return map[first] || map[key(first)] || first; };
  }

  function totalBucket(b) {
    if (!b) return null;
    for (const k of ["TotalTotal", "Total", "TotalDRE"]) if (b[k]) return b[k];
    return Object.entries(b).filter(([k]) => /^Total/.test(k)).map(([, v]) => v).sort((x, y) => (y.bgt || 0) - (x.bgt || 0))[0] || null;
  }

  function invoiceRow(i, parent) {
    const mon = (/-INV-([A-Za-z]{3})-/.exec(i.number) || [])[1];
    const r = {"Parent Grant Number": parent(i.parent_grant), "Grant Type": i.program, "Invoice Number": norm(i.number),
      "Invoice Status": i.status, "Invoice Period": `${i.program} ${MON[mon] || ""} Invoice`.replace(/\s+/g, " "),
      "Invoice URL": i.url, "Organization": norm(i.organization), detail_blocked: i.detail_blocked || null,
      due: i.due, submitted_by: i.submitted_by, history: i.history};
    const t = totalBucket(i.buckets), f = i.fields || {};
    if (t) r.reimbursement = {...f, "Grant Type": i.program, "Invoice Number": r["Invoice Number"],
      Norm_Budget: t.bgt ?? "", Norm_AdjBudget: t.adj ?? "", Norm_PriorExp: t.prior ?? "", Norm_CurrentExp: t.current ?? "",
      Norm_Balance: t.balance ?? "", Norm_Payment: cash(f.GrantPayment ?? f.lblGrantPayment) ?? "",
      Norm_Comments: norm(last(f.Comments ?? f.txtComments ?? f.varComments ?? i.comments ?? ""))};
    return r;
  }

  function qtrRow(q, parent) {
    const n = (/-QTR(\d)-/.exec(q.number) || [])[1];
    return {"Parent Grant Number": parent(q.parent_grant), "Grant Type": q.program, "QTR Number": norm(q.number),
      "QTR Status": q.status, "QTR Period": n ? `${q.program} Progress Report - Quarter ${n}` : "",
      "QTR URL": q.url, detail_blocked: q.detail_blocked || null, due: q.due, history: q.history};
  }

  window.adaptV2 = function (d) {
    const parent = parentResolver(d.grants);
    const L = d.legacy || {}, flag = r => ({...r, legacy: true});
    const out = {
      generated: d.generated,
      grants: [...d.grants.map(g => grantRow(g)), ...(L.grants || []).map(flag)],
      invoices: [...d.invoices.map(i => invoiceRow(i, parent)), ...(L.invoices || []).map(flag)],
      qtrs: [...d.qtrs.map(q => qtrRow(q, parent)), ...(L.qtrs || []).map(flag)],
      financial: [...d.financial, ...(L.financial || []).map(flag)],
      indirect: [...d.grants.map(indirectRow).filter(Boolean), ...(L.indirect || []).map(flag)],
      supervisors: [...d.supervisors, ...(L.supervisors || []).map(flag)],
      v2: d,   // the untouched schema-2 dataset, for views that read it directly
    };
    return out;
  };
})();
