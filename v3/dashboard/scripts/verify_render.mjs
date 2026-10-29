// Render check.
//
// Every view returns an HTML string and touches no DOM, so all of them can be
// rendered here against the real dataset. Catches import errors, undefined fields
// and thrown exceptions without a browser.
//
//     node scripts/verify_render.mjs
//
// Exit 0 = every view rendered. Exit 1 = one failed; the output names it.

import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import { loadFrom, grants } from "../js/data.js";
import { str } from "../js/util.js";
import * as overview from "../js/views/overview.js";
import * as grantsView from "../js/views/grants.js";
import * as timing from "../js/views/timing.js";
import * as punctuality from "../js/views/punctuality.js";
import * as worklist from "../js/views/worklist.js";
import * as pipeline from "../js/views/pipeline.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const DATA = join(HERE, "..", "data");

const manifest = JSON.parse(readFileSync(join(DATA, "data-manifest.json"), "utf8"));
loadFrom(JSON.parse(readFileSync(join(DATA, manifest.current), "utf8")), manifest);

let failures = 0;

function attempt(name, fn) {
  try {
    const html = fn();
    if (typeof html !== "string" || html.trim().length < 100) {
      console.log(`  FAIL  ${name} -- returned ${typeof html}, length ${html?.length ?? 0}`);
      failures++;
      return null;
    }
    // A view that renders "undefined" or "NaN" into the page is a bug that looks
    // like working software, so it fails here rather than reaching a reader.
    for (const bad of ["undefined", "NaN", "[object Object]"]) {
      if (html.includes(">" + bad) || html.includes(bad + "<")) {
        console.log(`  FAIL  ${name} -- rendered "${bad}" into the page`);
        failures++;
        return null;
      }
    }
    console.log(`  ok    ${name}  (${(html.length / 1024).toFixed(0)} KB)`);
    return html;
  } catch (err) {
    console.log(`  FAIL  ${name} -- ${err.message}`);
    console.log(`        ${err.stack?.split("\n")[1]?.trim() ?? ""}`);
    failures++;
    return null;
  }
}

console.log(`\nrendering every view against data/${manifest.current}\n`);

attempt("overview", () => overview.render());
attempt("grants (list)", () => grantsView.render());
attempt("timing", () => timing.render());
attempt("punctuality", () => punctuality.render());
attempt("worklist", () => worklist.render());
attempt("pipeline", () => pipeline.render());

// Detail views vary far more than the list, so several real grants are exercised:
// one with many financial rows, one amended, one closed, one with no expenditure.
const sample = [
  grants({ includeLegacy: true }).find((g) => g.amended_number),
  grants().find((g) => (g.lifecycle?.stages ?? []).length > 10),
  grants({ includeLegacy: true }).find((g) => g.legacy),
  grants().find((g) => str(g["Grant Type"]) === "EE"),
  grants().find((g) => !g.contacts),
].filter(Boolean);

for (const g of sample) {
  const gn = str(g["Grant Number"]);
  attempt(`grant detail ${gn.slice(0, 34)}`, () => grantsView.renderDetail(gn));
}

attempt("grant detail (unknown number)", () => grantsView.renderDetail("NO-SUCH-GRANT"));

console.log(failures ? `\n${failures} view(s) FAILED\n` : "\nevery view rendered\n");
process.exit(failures ? 1 : 0);
