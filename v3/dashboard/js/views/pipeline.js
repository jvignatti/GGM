// Pipeline -- what the scraper does on each run, and how data reaches this page.
//
// Reference documentation, drawn rather than described. Someone deploying this needs
// to know what runs, in what order, what stops it, and where every figure came from.
//
// The diagrams are hand-drawn SVG rather than a diagramming library: there are two of
// them, they change rarely, and a dependency would have to be justified against that.

import { all } from "../data.js";
import { esc } from "../util.js";
import { pageHead, card, table, badge, notice, statTile, method } from "../ui.js";

// ── SVG primitives ──────────────────────────────────────────────────────────
// Deliberately small. Enough to draw two diagrams, not a general graph engine.

const box = (x, y, w, h, label, { tone = "", sub = "", rx = 7 } = {}) => `
  <g>
    <rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${rx}"
          class="flow-box${tone ? " flow-" + tone : ""}"/>
    <text x="${x + w / 2}" y="${y + (sub ? h / 2 - 3 : h / 2 + 4)}"
          text-anchor="middle" class="flow-label">${esc(label)}</text>
    ${sub ? `<text x="${x + w / 2}" y="${y + h / 2 + 12}" text-anchor="middle" class="flow-sub">${esc(sub)}</text>` : ""}
  </g>`;

const diamond = (cx, cy, w, h, label) => `
  <g>
    <path d="M ${cx} ${cy - h / 2} L ${cx + w / 2} ${cy} L ${cx} ${cy + h / 2} L ${cx - w / 2} ${cy} Z"
          class="flow-box flow-decision"/>
    <text x="${cx}" y="${cy + 4}" text-anchor="middle" class="flow-label">${esc(label)}</text>
  </g>`;

const arrow = (x1, y1, x2, y2, label = "", { dashed = false } = {}) => `
  <g>
    <line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}"
          class="flow-arrow${dashed ? " is-dashed" : ""}" marker-end="url(#arrowhead)"/>
    ${label ? `<text x="${(x1 + x2) / 2 + 6}" y="${(y1 + y2) / 2 - 4}" class="flow-edge">${esc(label)}</text>` : ""}
  </g>`;

/** Elbow connector: down, across, down. Keeps branches off each other. */
const elbow = (x1, y1, x2, y2, label = "") => {
  const midY = y1 + (y2 - y1) / 2;
  return `
    <g>
      <path d="M ${x1} ${y1} L ${x1} ${midY} L ${x2} ${midY} L ${x2} ${y2}"
            class="flow-arrow" fill="none" marker-end="url(#arrowhead)"/>
      ${label ? `<text x="${x1 + 8}" y="${midY - 6}" class="flow-edge">${esc(label)}</text>` : ""}
    </g>`;
};

const ruleTag = (x, y, n) => `
  <g><title>Rule ${n} — see the rules table below</title>
    <circle cx="${x}" cy="${y}" r="9" class="flow-rule"/>
    <text x="${x}" y="${y + 4}" text-anchor="middle" class="flow-rule-text">${n}</text>
  </g>`;

const defs = `
  <defs>
    <marker id="arrowhead" markerWidth="7" markerHeight="7" refX="6" refY="3.5"
            orient="auto" markerUnits="strokeWidth">
      <path d="M0,0 L7,3.5 L0,7 z" class="flow-head"/>
    </marker>
  </defs>`;

const svg = (w, h, body) => `
  <div class="table-wrap">
    <svg class="chart flow" viewBox="0 0 ${w} ${h}" preserveAspectRatio="xMidYMid meet" role="img">
      ${defs}${body}
    </svg>
  </div>`;

// ── Diagram 1: the run loop ─────────────────────────────────────────────────

function runLoop() {
  const W = 900, cx = 300;
  const bw = 250, bh = 40;
  let s = "";

  s += box(cx - bw / 2, 20, bw, bh, "Read Application Status Report", { sub: "1,712 documents", tone: "source" });
  s += arrow(cx, 60, cx, 92);

  s += diamond(cx, 122, 260, 58, "Anything changed since last run?");

  // The stop branch -- the whole point of the design.
  s += arrow(cx + 130, 122, cx + 250, 122, "no");
  s += box(cx + 250, 102, 150, 40, "STOP — fetch nothing", { tone: "stop" });

  s += arrow(cx, 151, cx, 186, "yes");
  s += box(cx - bw / 2, 186, bw, bh, "Route by what changed", { sub: "fetch only those documents" });

  // Routing table, drawn as rows rather than four parallel branches: four columns of
  // boxes would need more width than a page has, and read worse.
  const routes = [
    ["contacts only", "no fetch — the report already carries the value"],
    ["invoice", "AOT RequisitionClaimsInvoices → invoice URLs"],
    ["EE or DRE invoice", "+ Supervisors Report"],
    ["progress report", "AOT MonitoringReporting → report URLs"],
    ["grant status", "DocumentList + Status Report"],
  ];
  let ry = 250;
  routes.forEach(([k, v]) => {
    s += `<text x="${cx - bw / 2 + 8}" y="${ry}" class="flow-route-k">${esc(k)}</text>`;
    s += `<text x="${cx + 60}" y="${ry}" class="flow-route-v">${esc(v)}</text>`;
    ry += 19;
  });
  s += `<line x1="${cx - bw / 2}" y1="232" x2="${W - 40}" y2="232" class="flow-rule-line"/>`;
  s += `<line x1="${cx - bw / 2}" y1="${ry - 12}" x2="${W - 40}" y2="${ry - 12}" class="flow-rule-line"/>`;

  s += arrow(cx, ry - 8, cx, ry + 18);

  const steps = [
    ["Merge into the dataset", "union on key — never replace", 2],
    ["Verify", "row counts, required fields", null],
    ["Publish, gated", "manifest updated only if every stage succeeded", 3],
    ["Advance the snapshot", "last, so a failed run reprocesses", 4],
  ];
  let y = ry + 18;
  steps.forEach(([label, sub, rule], i) => {
    s += box(cx - bw / 2, y, bw, bh + 8, label, { sub, tone: i === 2 ? "gate" : "" });
    if (rule) s += ruleTag(cx + bw / 2 + 18, y + 24, rule);
    y += bh + 8;
    if (i < steps.length - 1) { s += arrow(cx, y, cx, y + 24); y += 24; }
  });

  y += bh + 8;
  s += arrow(cx, y - 48 + 48, cx, y - 4);
  s += box(cx - bw / 2, y, bw, bh, "data/grants_data_<date>.json", { tone: "output" });

  return svg(W, y + bh + 24, s);
}

// ── Diagram 2: how data reaches the page ────────────────────────────────────

function dataFlow() {
  const W = 1040;
  const colX = [30, 300, 570, 850];
  const bw = 230, bh = 34;
  let s = "";

  const sources = [
    ["7 ReportBuilder grids", "financial, supervisors, status…"],
    ["CustomSearch grid", "register: GUIDs + landing pages"],
    ["Document pages", "invoices, progress reports"],
    ["Reimbursement forms", "per-invoice federal budget"],
    ["Status History pages", "transitions: when, who"],
  ];
  // Sources feed a vertical bus rather than five arrows each pointing at nothing:
  // with the target box vertically centred, individual arrows miss it entirely.
  const busX = colX[1] - 40;
  let y = 40;
  const stubs = [];
  sources.forEach(([label, sub]) => {
    s += box(colX[0], y, bw, bh + 10, label, { sub, tone: "source" });
    stubs.push(y + 22);
    s += `<line x1="${colX[0] + bw}" y1="${y + 22}" x2="${busX}" y2="${y + 22}" class="flow-arrow"/>`;
    y += bh + 24;
  });
  s += `<line x1="${busX}" y1="${stubs[0]}" x2="${busX}" y2="${stubs[stubs.length - 1]}" class="flow-arrow"/>`;

  const mid = 40 + ((y - 24 - 40) / 2);
  s += arrow(busX, mid, colX[1] - 6, mid);
  s += box(colX[1], mid - 30, bw, 60, "Normalise", { sub: "read rendered labels, not aliases" });
  s += ruleTag(colX[1] + bw - 14, mid - 40, 6);
  s += arrow(colX[1] + bw, mid, colX[2] - 6, mid);

  s += box(colX[2], mid - 30, 190, 60, "Merge", { sub: "union on key" });
  s += ruleTag(colX[2] + 190 - 14, mid - 40, 2);

  s += elbow(colX[2] + 95, mid + 30, colX[2] + 95, mid + 96);
  s += box(colX[2] - 20, mid + 96, 230, bh + 10, "grants_data_<date>.json", { tone: "output" });
  s += box(colX[2] - 20, mid + 96 + bh + 26, 230, bh, "data-manifest.json", { tone: "output" });

  const dashX = colX[3] - 30, dashW = 170, dashCx = dashX + dashW / 2;
  s += box(dashX, mid - 30, dashW, 60, "This dashboard", { sub: "manifest first, then the file", tone: "dash" });

  // 1 - read the manifest; 2 - read the dated file it names.
  const manY = mid + 96 + bh + 26 + bh / 2;
  s += `<path d="M ${colX[2] + 210} ${manY} L ${dashCx} ${manY} L ${dashCx} ${mid + 34}"
        class="flow-arrow" fill="none" marker-end="url(#arrowhead)"/>`;
  s += `<text x="${colX[2] + 232}" y="${manY - 7}" class="flow-edge">1 · which file?</text>`;

  const fileY = mid + 96 + (bh + 10) / 2;
  s += `<path d="M ${colX[2] + 210} ${fileY} L ${dashCx - 34} ${fileY} L ${dashCx - 34} ${mid + 34}"
        class="flow-arrow" fill="none" marker-end="url(#arrowhead)"/>`;
  s += `<text x="${colX[2] + 232}" y="${fileY - 7}" class="flow-edge">2 · the data</text>`;

  s += `<text x="${colX[0]}" y="22" class="flow-col">GEARS portal</text>`;
  s += `<text x="${colX[1]}" y="22" class="flow-col">Processing</text>`;
  s += `<text x="${colX[2]}" y="22" class="flow-col">Published files</text>`;
  s += `<text x="${colX[3] - 30}" y="22" class="flow-col">Reader</text>`;

  return svg(W, mid + 96 + bh + 26 + bh + 30, s);
}

// ── View ────────────────────────────────────────────────────────────────────

const STAGES = [
  ["A", "Exports", "Scrapes 7 ReportBuilder grids plus the CustomSearch grid. Replaced the Excel step entirely.", "built"],
  ["B", "Register", "177 documents with landing-page URL, Document GUID, org GUID and project title. Replaced a hand-maintained spreadsheet.", "built"],
  ["C", "Register diff", "Compares against the previous register, keyed on Document GUID. A GUID whose grant number changed is an amendment.", "built"],
  ["C2", "Change feed", "Diffs the Application Status Report and decides what needs fetching. The primary driver of every run.", "built"],
  ["D", "Budgets + indirect cost", "Label-driven: reads the vendor's rendered column headers rather than hardcoded aliases.", "built"],
  ["E", "—", "Eliminated. The AOT reports carry document links, so walking landing pages was unnecessary.", "gone"],
  ["F", "Reimbursement forms", "Per-invoice federal budget and expenditure. Exists as a probe script; not yet folded into the main run.", "partial"],
  ["G", "Normalise, merge, publish", "Behind a success gate. Writes the data file always; updates the manifest only on full success.", "built"],
];

const RULES = [
  [1, "Never log in as a person", "Attach to an authenticated session and abort if absent. On a server this becomes a dedicated service account reading from the operating system keyring. A credential is never written to a file, a command line or a log.", "The account requires a verification step that must not be scripted."],
  [2, "Merge, never replace", "Every writer unions its output onto what already exists, keyed on a stable identifier. A partial run adds rows; it never shrinks a dataset.", "Violated twice in one night. Both times it cost data, recovered from backups."],
  [3, "Publishing is gated", "The data file is written on every run. The manifest that tells this page which file to read is updated only when every stage that ran succeeded.", "A failed run then leaves the last good data on screen with an obviously stale date — which is how anyone notices."],
  [4, "The snapshot advances last", "The change feed compares against the previous run's snapshot. It is advanced only after a successful publish.", "Advance it early and the changes a failed run never processed are skipped forever."],
  [5, "Status history is fetched one at a time", "That page carries no document identifier; it resolves against whichever document the session currently has open. Every fetched page is validated against the document that was requested.", "Two concurrent workers silently return one document's history labelled as another's — wrong data, no error."],
  [6, "No hardcoded field mappings", "Read the rendered column labels and map from those. When an expected label is missing, fail loudly.", "Never fall back to a different figure. A wrong number that looks right is the most expensive failure this system can produce."],
];

export function render() {
  const d = all();
  const counts = [
    ["grants", d.grants.length], ["invoices", d.invoices.length],
    ["progress reports", d.qtrs.length], ["financial rows", d.financial.length],
    ["indirect cost", d.indirect.length], ["enforcement activity", d.supervisors.length],
    ["status transitions", (d.invoice_history ?? []).length],
  ];

  return `
    ${pageHead("How the pipeline runs",
      "What the scraper does on each run, what stops it, and how every figure on this dashboard got here.",
      method("Why it is built this way", `
        The portal is the system of record and is only ever read. The scraper runs about
        six times a day, so the expensive part is deciding what <em>not</em> to fetch: it
        compares the status report against the previous run and fetches only documents
        that moved. A proven run scanned <strong>1,712 documents, found 11 needing
        attention</strong> and skipped 1,701 &mdash; roughly a hundredfold reduction
        against a full sweep, which is what makes the cadence affordable.`))}

    <div class="grid grid-stats">
      ${statTile({ label: "Runs per day", value: "6", sub: "about every 90 minutes" })}
      ${statTile({ label: "Documents scanned", value: "1,712", sub: "on a proven run" })}
      ${statTile({ label: "Needed fetching", value: "11", sub: "9 new, 2 changed", tone: "ok" })}
      ${statTile({ label: "Skipped", value: "1,701", sub: "unchanged since last run" })}
    </div>

    ${card({
      title: "The run loop",
      note: `Each run starts by asking whether anything changed. If nothing did it stops
             without fetching a single document. Numbered marks link to the rules below.`,
      body: runLoop(),
    })}

    ${card({
      title: "How data reaches this page",
      note: `The scraper never knows this dashboard exists, and this dashboard never knows
             the scraper exists. The published file is the entire interface between them,
             so either can be replaced without touching the other.`,
      body: dataFlow(),
    })}

    ${card({
      title: "Rules that govern a run",
      note: `Each was learned by breaking it. A change that violates one is wrong even if
             every test passes.`,
      flush: true,
      body: table([
        { key: "n", label: "#", num: true, render: (r) => `<strong>${r[0]}</strong>` },
        { key: "rule", label: "Rule", render: (r) => `<strong>${esc(r[1])}</strong>` },
        { key: "what", label: "What it means", render: (r) => esc(r[2]) },
        { key: "why", label: "Why", render: (r) => `<span class="dim">${esc(r[3])}</span>` },
      ], RULES),
    })}

    ${card({
      title: "Stages",
      flush: true,
      note: "The run is organised in named stages, each producing its own artefact.",
      body: table([
        { key: "id", label: "Stage", render: (r) => `<span class="mono"><strong>${esc(r[0])}</strong></span>` },
        { key: "name", label: "Name", render: (r) => esc(r[1]) },
        { key: "does", label: "What it does", render: (r) => esc(r[2]) },
        {
          key: "state", label: "State",
          render: (r) => r[3] === "built" ? badge("built", "ok")
                       : r[3] === "partial" ? badge("not yet in the main run", "warn")
                       : badge("eliminated", "mute"),
        },
      ], STAGES),
    })}

    ${notice(`
      <strong>Stage F is not yet part of a run.</strong> Reimbursement forms are fetched by
      a separate script and merged in by hand. Until it is folded in and driven by the
      change feed, budget figures sourced from those forms refresh only when that script is
      run.`, "warn")}

    ${card({
      title: "What is in the published file right now",
      flush: true,
      note: `Generated ${esc(d.generated.slice(0, 10))}. The scraper writes a dated filename on
             every run, so each refresh has a new URL &mdash; which is what stops a browser or
             proxy serving yesterday's figures.`,
      body: table([
        { key: "section", label: "Section", render: (r) => esc(r[0]) },
        { key: "n", label: "Records", num: true, render: (r) => r[1].toLocaleString() },
      ], counts),
    })}
  `;
}
