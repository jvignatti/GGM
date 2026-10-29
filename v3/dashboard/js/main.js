// Boot and routing.
//
// Routing is the URL fragment, so every view and every grant is a link somebody can
// send to a colleague, and the browser's back button behaves as expected. No router
// library: the whole mechanism is hashchange plus a lookup.

import { load, DataError, all, grants, invoices } from "./data.js";
import { esc } from "./util.js";
import * as overview from "./views/overview.js";
import * as grantsView from "./views/grants.js";
import * as timing from "./views/timing.js";
import * as punctuality from "./views/punctuality.js";
import * as worklist from "./views/worklist.js";
import * as pipeline from "./views/pipeline.js";

const ROUTES = [
  { id: "overview",    label: "Overview",    icon: "◧", group: "Programme", view: overview },
  { id: "grants",      label: "Grants",      icon: "▤", group: "Programme", view: grantsView },
  { id: "timing",      label: "Processing",  icon: "◷", group: "Analysis",  view: timing },
  { id: "punctuality", label: "Punctuality", icon: "◑", group: "Analysis",  view: punctuality },
  { id: "worklist",    label: "Attention",   icon: "◆", group: "Action",    view: worklist },
  { id: "pipeline",    label: "How it runs", icon: "⌗", group: "Reference", view: pipeline },
];

const main = () => document.getElementById("view");

function currentRoute() {
  const hash = location.hash.replace(/^#\/?/, "");
  const [head, param] = hash.split("/");
  const route = ROUTES.find((r) => r.id === head);
  if (head === "grant" && param) return { route: ROUTES[1], detail: decodeURIComponent(param) };
  return { route: route ?? ROUTES[0], detail: null };
}

function renderNav(activeId) {
  let group = null;
  return ROUTES.map((r) => {
    const head = r.group !== group ? `<div class="nav-group">${esc(r.group)}</div>` : "";
    group = r.group;
    return head + `
    <a class="nav-item" href="#/${r.id}"${r.id === activeId ? ' aria-current="page"' : ""}>
      <span class="nav-icon" aria-hidden="true">${r.icon}</span>${esc(r.label)}
    </a>`;
  }).join("");
}

/** Global counters in the top bar: the size of what is being looked at, always visible. */
function renderChips() {
  const g = grants().length, i = invoices().length;
  const legacyG = all().grants.length - g;
  return `
    <span class="chip">Grants <b>${g}</b></span>
    <span class="chip">Invoices <b>${i.toLocaleString()}</b></span>
    <span class="chip" title="Closed grants and historical invoices, held but excluded from current totals">Archive <b>${legacyG}</b></span>`;
}

function paint({ keepFocus = null } = {}) {
  const { route, detail } = currentRoute();
  document.getElementById("nav").innerHTML = renderNav(route.id);

  const root = main();
  root.innerHTML = detail
    ? grantsView.renderDetail(detail)
    : route.view.render();

  route.view.mount?.(root, paint);
  root.querySelector("#back")?.addEventListener("click", () => { location.hash = "#/grants"; });

  if (keepFocus) {
    const el = root.querySelector(keepFocus);
    if (el) { el.focus(); el.setSelectionRange?.(el.value.length, el.value.length); }
  } else {
    // Not scrollIntoView: that aligns the content top with the VIEWPORT top, which
    // tucks the page heading underneath the sticky top bar.
    window.scrollTo({ top: 0 });
  }
  document.title = `${route.label} — GGM Dashboard`;
}

function showFailure(err) {
  const detail = err instanceof DataError ? err.detail : String(err?.message ?? err);
  main().innerHTML = `
    <div class="state">
      <div class="state-title">${esc(err instanceof DataError ? err.message : "The dashboard could not start")}</div>
      <div class="state-detail">${esc(detail ?? "")}</div>
    </div>`;
  console.error(err);
}

async function boot() {
  main().innerHTML = '<div class="state"><div class="state-detail">Loading data…</div></div>';
  try {
    await load();
  } catch (err) {
    return showFailure(err);
  }

  document.getElementById("generated").textContent = all().generated.slice(0, 10) || "unknown";
  document.getElementById("chips").innerHTML = renderChips();
  if (!location.hash) location.hash = "#/overview";
  window.addEventListener("hashchange", () => paint());
  paint();
}

document.getElementById("theme")?.addEventListener("click", () => {
  const root = document.documentElement;
  const now = root.getAttribute("data-theme");
  const next = now === "dark" ? "light" : now === "light" ? "dark"
    : (matchMedia("(prefers-color-scheme: dark)").matches ? "light" : "dark");
  root.setAttribute("data-theme", next);
  try { localStorage.setItem("ggm-theme", next); } catch { /* private mode; not important */ }
});

try {
  const saved = localStorage.getItem("ggm-theme");
  if (saved) document.documentElement.setAttribute("data-theme", saved);
} catch { /* storage unavailable; system preference applies */ }

boot();
