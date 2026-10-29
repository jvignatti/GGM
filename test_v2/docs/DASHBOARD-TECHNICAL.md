# GGM Dashboard — Technical Reference

This document describes `index.html` as it exists in `test_v2/`.

> **Line numbers.** The body of this document was written against the 3,117-line
> version of `index.html`. The data-loading redesign it describes is now **implemented**
> (not "in progress"), and removing the obsolete upload code shortened the file to
> **3,070 lines**. Line citations in the sections below are therefore offset by roughly
> 45–65 lines in the second half of the file. The table immediately below is current
> and authoritative — prefer it, and search by function name rather than jumping to a
> line number.

### Current function index — verified 2026-07-29

| Function | Line | Role |
|---|---|---|
| `loadData` | 995 | Fetches the manifest, validates it, fetches the data file |
| `fetchJSON` | 1032 | Shared fetch helper; SSO integration point 3 |
| `explainLoadFailure` | 1046 | Produces the human-readable load-failure reason |
| `ingestJSON` | 1053 | Populates the six data arrays |
| `normalizeQTR` | 1094 | `DREQTR1` → `DRE-QTR1` vendor-bug fix |
| `filter` | 1139 | Applies search/type/FY/signal/legacy filters |
| `renderTable` | 1185 | Renders the grant list |
| `showDetail` | 1258 | Per-grant detail view |
| `icPanel` | 1660 | Indirect Cost panel; the INV-9 gate is at line 1663 |
| `calcSignal` | 1775 | Signal 0–5 |
| `calcINVStatus` | 1815 | Invoice compliance |
| `calcQTRStatus` | 1835 | QTR compliance |
| `str` / `esc` | 1990 / 1991 | String coercion / HTML escaping |
| `getFinancialRows` | 2002 | **Sums all matching rows** (INV-1, INV-11) |
| `getFinancialSummary` | 2013 | Financial totals per grant |
| `renderGI` | 2056 | Grantee Intelligence; on-screen score formula at 2182 |
| `renderGITable` | 2351 | Grantee Intelligence table |
| `rpOrgMetrics` | 2777 | Word report metrics; **separate** score formula at 2816 |

> **See `AUDIT.md` LOG-1.** `renderGI` (line 2182) and `rpOrgMetrics` (line 2816)
> implement two different, unreconciled scoring formulas. The on-screen score and the
> exported report score will not agree. This is an open decision, not a fixed defect.

---

## 1. Purpose and scope

`index.html` is a single-file, zero-build, client-side dashboard that renders the
Vermont Highway Safety Office's active grants portfolio (~58 grants across FY26,
types DRE / EE / EDUC / TRCC) plus legacy FY19–FY24 data, all loaded from one JSON
file. It is the operational replacement for a Python scraper + spreadsheet workflow.

The dashboard is a read-only reporting surface: it does not write back to the
Vermont grants.vermont.gov portal, does not call any external API at runtime (other
than fetching its own local JSON data file and, historically, CDN-hosted libraries —
see Section 2), and does not require a build step, package manager, or server-side
code to run. It is intended to be opened as a static file or served from a plain
web server / SharePoint document library.

This document does not cover the Chrome extension described in
`context/architecture.md` — that is a separate, not-yet-started project. It covers
only the standalone HTML dashboard in `test_v2/`.

---

## 2. Technology stack

| Layer | Choice | Evidence |
|---|---|---|
| Structure | Single HTML file, no templating | `index.html`, 3,117 lines, one `<script>` block (starts line 894) |
| Language | Vanilla ES2022 JavaScript | No framework import; uses template literals, arrow functions, optional chaining (`document.getElementById("per-page")?.value`, line 1236), spread/rest |
| Build | None | No `package.json`, no bundler config, no npm scripts anywhere in `test_v2/` |
| Styling | Plain CSS with custom properties | `:root { --primary: #0F172A; ... }` block starting line 18; dark mode via `[data-theme="dark"]` attribute set on `<html>` (line 951/954) |
| State | Module-level `let`/`const` arrays in the single `<script>` block | See Section 2.1 |

### 2.1 State variables (declared ~line 904)

```js
let grants = [], invoices = [], qtrs = [], financial = [], indirectData = [], supervisors = [];
let filtered = [], curPage = 1;
let sortCol = "__signal", sortDir = "asc", sortNum = true;
let navList = [], navIdx = -1;
let orgNavList = [];
let giSelectedFYs = [];
let giSelectedPrograms = [];
let giSortCol = null;
let giSortDir = "asc";
let showLegacy = true;
const PER = 100;
const today = new Date();
```

These six arrays (`grants`, `invoices`, `qtrs`, `financial`, `indirectData`,
`supervisors`) are the entire in-memory data model. There is no database, no
IndexedDB, no service worker in this version — everything lives in JS memory for
the lifetime of the page load. Reloading the page discards all scraped data and
re-fetches it (see Section 3).

### 2.2 Third-party libraries

Three libraries are loaded via `<script src>` tags in `<head>` (lines 8–10):

```html
<script src="https://cdnjs.cloudflare.com/ajax/libs/xlsx/0.18.5/xlsx.full.min.js"></script>
<script src="https://cdnjs.cloudflare.com/ajax/libs/html2pdf.js/0.10.1/html2pdf.bundle.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/docx@7.8.2/build/index.js"></script>
```

**These are being migrated from CDN URLs to locally vendored files under `vendor/`.**
Treat them as local dependencies going forward, not CDN dependencies:

| Library | Used for | Called at |
|---|---|---|
| `xlsx` (SheetJS 0.18.5) | Parsing `.xlsx`/`.csv` uploads in the old manual-upload flow (`processXLSX`, `readSheet`, `readFinancial`, `handleSupervisors` — lines 1039–1119) | Legacy upload path; largely superseded once the JSON manifest loader (Section 3) is the sole ingestion path |
| `html2pdf.js` 0.10.1 | Per-grant detail view PDF export | `exportPDF(gn)`, `html2pdf().set(opt).from(el).save()` at line 1963 |
| `docx` 7.8.2 | Word (`.docx`) portfolio report generator | `rpDownload()` (line 3094), `rpBuildDocx()` (line 2937), consumed via `window.docx` |

Once vendored, these must be referenced with relative paths (e.g. `vendor/xlsx.full.min.js`) so the page has zero external network dependencies at
runtime except for its own data file. This matters for a page that may be served from an internal file share with no internet egress.

Two Google Fonts are also pulled via a `<link>` tag (line 7: Lexend, Source Sans 3, JetBrains Mono). Per `context/ui-context.md`, these are intended to be bundled as local `woff2` files under `assets/fonts/` rather than loaded from Google's CDN — confirm this has been done before treating the page as fully offline-capable.

---

## 3. Data loading

**This section documents the target design.** The dashboard is being converted from a manual drag-and-drop / file-picker upload flow (the current `loadFromFile()` /`showUpload()` code at lines 924, 978–994, 2002–2006) to an automatic fetch-based loader. Do not reproduce the drag-and-drop upload pattern in new work — it is being removed.

### 3.1 Manifest indirection

On `DOMContentLoaded`, the page is to fetch a manifest file from a relative URL in the same folder as `index.html`:

```
./data-manifest.json
```

Never an absolute path — this is what lets the identical file work unmodified on a developer's laptop (`file://` equivalent, see 3.3) and on a hosted web server or SharePoint library, without any environment-specific configuration.

The manifest has this shape:

```json
{
  "current": "grants_data_2026-07-29.json",
  "generated": "2026-07-29T14:32:00Z",
  "records": 58
}
```

The page then fetches the file named in `manifest.current`, again as a relative
URL resolved against `index.html`'s own location.

### 3.2 Why the indirection exists

- **Cache busting without a stale-data risk.** A fixed data filename
  (`grants_data.json`) is attractive to browsers and any intermediary cache/CDN —
  which is exactly the problem. A user could silently be looking at yesterday's
  financial figures because the browser served a cached copy of a same-named file.
  Giving each refresh a new, dated filename (`grants_data_2026-07-29.json`) makes
  every data refresh a new URL, which cannot be served stale from cache.
- **Decoupling the dashboard from the data.** `index.html` never hardcodes a data
  filename. The manifest is the only place the current filename is recorded, so a
  data refresh (regenerating the JSON, updating the manifest) requires no edit to
  `index.html` at all — the dashboard and the data pipeline can be updated on
  independent schedules by independent processes.

### 3.3 `file://` constraint

Chrome (and most browsers) blocks `fetch()` against `file://` URLs for security
reasons (no CORS headers can be honored on the local filesystem). This means:

- Opening `index.html` by double-clicking it in Explorer will **not** load data
  under the manifest-fetch design — `fetch("./data-manifest.json")` will fail
  silently or throw, depending on the browser.
- The page must be served over HTTP(S) — a local static server (e.g. `python -m
  http.server`, VS Code Live Server, IIS, or a SharePoint/intranet host) is
  required for the fetch-based loader to work at all.
- This is a hard constraint, not a configuration option. Document it prominently
  for anyone deploying the dashboard, and expect a support question the first time
  someone double-clicks the file and sees a blank/loading page.

### 3.4 Ingestion pipeline

Once the JSON named by the manifest is fetched, the existing ingestion function
runs unchanged:

```js
function ingestJSON(data) {          // line 996
  grants       = data.grants      || [];
  invoices     = data.invoices    || [];
  qtrs         = data.qtrs        || [];
  financial    = data.financial   || [];
  indirectData = data.indirect    || [];
  supervisors  = data.supervisors || [];
  normalizeQTR();                    // line 1125 — DRE QTR-number vendor-bug fix
  ...
  tryInit();                         // line 1121
}
```

`tryInit()` (line 1121) is a guard — it only proceeds if `grants.length` is
truthy — then calls `initAll()` (line 1169), which populates the type/FY filter
dropdowns, runs the initial `filter()` (line 1195), and calls `showList()` (line
1995) to switch from the loading state to the list view.

The three view-state containers driving this switch (see Section 6) are:

| Element id | Purpose |
|---|---|
| `st-load` (line 748) | Loading spinner state |
| `st-upload` (line 755) | Manual upload UI — being removed |
| `view-list` (line 783) | Grant directory table |
| `view-detail` (line 885) | Per-grant / per-org detail panel |

---

## 4. Data model

### 4.1 Top-level JSON keys

The manifest-referenced JSON file (and the legacy manual-upload JSON) has this
shape, consumed directly by `ingestJSON()` (line 996):

| Key | Populates | Notes |
|---|---|---|
| `grants` | `grants[]` | One row per grant (Grant Summary export). Primary entity. |
| `invoices` | `invoices[]` | One row per submitted invoice. |
| `qtrs` | `qtrs[]` | One row per submitted quarterly report. |
| `financial` | `financial[]` | Monthly expenditure rows — **multiple rows per grant possible**, see 5a. |
| `indirect` | `indirectData[]` | One row per grant's indirect cost data. |
| `supervisors` | `supervisors[]` | Enforcement metrics, one row per invoice (DRE/EE only). |
| `generated` | header timestamp display only | ISO string, shown via `new Date(data.generated).toLocaleString()` (line 1009) |

### 4.2 Join keys

| Collection | Joins to `grants` via | Field | Cardinality | Code reference |
|---|---|---|---|---|
| `invoices` | `Parent Grant Number` === `Grant Number` | exact string match, `.trim()`-safe per INV-6 | many invoices per grant | `showDetail`, line 1324 |
| `qtrs` | `Parent Grant Number` === `Grant Number` | exact match, after `normalizeQTR()` | many QTRs per grant | line 1325 |
| `financial` | `Document Name` === `Grant Number` (or `-1`/etc. suffix) | see `getFinancialRows()`, Section 5a | **multiple rows per grant** (up to 4 for EE) | line 2049 |
| `indirect` | `Grant Number` === `Grant Number` | exact match | one row per grant | `indirectData.find(...)`, line 1327 |
| `supervisors` | `Document Name` === an invoice's `Invoice Number` | chained: grant → its invoices → supervisors rows whose `Document Name` is one of those invoice numbers | one row per invoice-month | `supervisorPanel()`, line 2509–2518 |

### 4.3 Identifier string formats

```
Grant Number:
  TYPE-YYYY-OrgShort-NNNNN-EACODE            standard
  TYPE-YYYY-OrgShort-NNNNN-EACODE-1          amendment (suffix -1, -2, ...)
  TYPE-YYYY-OrgShort-NNNNN-EACODE-A1         amendment (suffix -A1, -A2, ...)
  DD-YYYY-OrgShort-NNNNN-EACODE              legacy old-GEARS (type DD, not EE)
  Amendment detection regex (line 1821): /-(?:A?\d+)$/

Invoice Number:
  TYPE-INV-MonAbbrev-YYYY-OrgShort-NNNNN     split("-")[2] = month abbrev ("Oct", ...)
  TYPE-INV-Ext-YYYY-OrgShort-NNNNN           supplemental; isSupplemental() (line 1817)
                                              checks any "-"-segment equals "ext" (case-insensitive)

QTR Number:
  TYPE-QTR1-YYYY-OrgShort-NNNNN              split("-")[1] = QTR label ("QTR1"..."QTR4"/"QTR5")
  DREQTR1-YYYY-OrgShort-NNNNN                portal vendor bug, normalized on ingest (Section 8)
```

Trailing spaces are real data from the portal (e.g. an org component like
`"Vergennes "`), so every string comparison used for a join must be defensive.
`getFinancialRows()` explicitly `.trim()`s both sides (line 2050,2052-2053); other
join sites rely on the source values already being trimmed by the scraper/export —
confirm this holds for any new join you add. See INV-6 in `architecture.md`.

---

## 5. Calculation methodology

This is the section a new developer must read before touching any number shown on
the dashboard. Each subsection cites the exact function, its inputs, its formula,
and the reasoning behind it — not just what the code does, but why it does it that
way.

### 5a. Financial summary — `getFinancialRows()` / `getFinancialSummary()`

**Functions:** `getFinancialRows(gn)` (line 2049), `getFinancialSummary(gn)` (line
2060).

```js
function getFinancialRows(gn) {                       // line 2049
  const g = str(gn).trim();
  return financial.filter(r => {
    const dn  = str(r["Document Name"]).trim();
    const rgn = str(r["Grant Number"]).trim();
    return dn === g || rgn === g || dn.startsWith(g + '-');
  });
}
```

`getFinancialSummary(gn)` (line 2060) calls `getFinancialRows(gn)`, then for each
of the 12 `FIN_MONTHS` (line 2047), **sums** `Monthly {Month}` and
`Monthly {Month} Match` across every returned row into a synthetic combined row
(`synth`), and accumulates `actTotal` / `actMatch` totals across all rows and all
months.

**Why summation, never `.find()`:** the SHSO Financial Report is keyed by
`Document Name`, and a single grant can have multiple financial rows — one per EA
(expense account) code. EE grants in particular are structured with up to 4 rows:
Operations (OP), DUI, Distracted Driving (DD), and Equipment, each tracked as a
separate EA line in the portal export. `financial.find(...)` returns exactly one
of these rows; every downstream figure (expended amount, remaining balance,
utilization percentage) built on top of a `.find()`-based lookup would silently
reflect only one EA code's spending, not the grant's total. This is invariant
**INV-1** in `architecture.md`. The dollar impact is stated there directly:
underreporting expenditures by **up to $238,000 per grant** if only the first row
is used.

**Amendment fallback — `dn.startsWith(g + '-')`:** when a grant is formally
amended, the SHSO Financial Report switches that grant's `Document Name` to
`<GrantNumber>-1` (e.g. `EDUC-2026-BAADA-00031-GR1997-1`), while the Grant Summary,
`invoices`, and `qtrs` collections keep using the un-suffixed base grant number
(`EDUC-2026-BAADA-00031-GR1997`). Without the `startsWith` fallback, an amended
grant's financial rows would silently fail to join and the Financial Summary panel
would show "Financial data not loaded" for a grant that in fact has data — just
under a different Document Name. This is invariant **INV-11** (labeled INV-9 twice
in `architecture.md` — see that file's numbering note) and was confirmed on 7
amendment grants as of 2026-06-06. Every future amendment will trigger the same
pattern, so this fallback is load-bearing, not a one-off patch.

The `rgn === g` branch (exact match on the `Grant Number` field) is a secondary
fallback for rows where `Document Name` doesn't match but the row's own
`Grant Number` field does.

### 5b. Approved budget — `Apv Total` vs `Apv Program Total`

Approved budget is read as:

```js
const apvTotal = num(grant["Apv Total"] || grant["Apv Program Total"]);   // line 1332
```

`Apv Total` is the **federal award only** — the actual grant amount SHSO is
accountable for tracking against expenditures. `Apv Program Total` additionally
includes the grantee's required local match contribution. Using `Apv Program
Total` as "the budget" would inflate the approved figure by the match amount,
making a grant look like it has more federal money to spend than it actually does,
and would distort the Expended/Remaining percentages shown in the Financial
Summary panel (`finCell`, line 1476).

Note the code as written falls back to `Apv Program Total` **only when `Apv
Total` is falsy** (`||`) — this is a defensive fallback for incomplete source
data, not a preference; `Apv Total` is used whenever present.

Match figures are tracked separately in their own row
(`Match Approved` / `Match Actual` / `Match Remaining`, lines 1412–1417), and that
row is only rendered `if (apvMatch > 0)`. Some grants legitimately have `Apv Match
Total = $0.00` — no match obligation at all — and the dashboard correctly hides
the match row rather than showing a spurious $0/$0/0% block. This is invariant
**INV-10**: a $0 match is valid data, not a missing value, and must not be
inferred or backfilled from any other field.

### 5c. Signal 0–5 — `calcSignal()`

**Function:** `calcSignal(gn, fy)`, line 1830. Helpers: `calcINVStatus()` (line
1870), `calcQTRStatus()` (line 1890), `countDueMonths()` (line 1905),
`countDueQTRs()` (line 1916), `countInvSub()` (line 1923), `countQTRSub()` (line
1929).

**Inputs:** grant number, fiscal year. Returns `{ level, label }` where `level`
is `0`–`5` or the string `"na"` if `fy`/`gn` is missing.

**Exclusion of "Invoice In Process" (INV-4):** the invoice set used for signal
calculation is filtered before anything else:

```js
const gInv = invoices.filter(r =>
  r["Parent Grant Number"]===gn &&
  !isSupplemental(r["Invoice Number"]) &&
  str(r["Invoice Status"])!=="Invoice In Process");                       // line 1833
```

An invoice with status "Invoice In Process" has been submitted but not yet
finalized on the portal side; it does not count as "on time" for compliance
purposes. **The calendar display must apply the exact same exclusion** — `invCell()`
(line 1701) independently re-checks `str(r["Invoice Status"])!=="Invoice In
Process"` when deciding whether to show a ✅ for a given month (line 1704). If the
calendar counted an in-process invoice as submitted while the signal calculation
did not, the user would see a ✅ in the calendar for a month the signal is
simultaneously flagging as overdue — a direct visible contradiction. This is
invariant INV-4.

**Legacy vs. new-GEARS branches.** `isLegacy(gn)` (line 1812) looks up the grant's
own `legacy` flag. The two branches use different weighting and different
thresholds:

*Legacy grants* (lines 1844–1853):
```
if totalSubmissions == 0 and something is due → SIGNAL 5 immediately
score = round( (1 - qtrShortfallRate)*0.50 + (1 - invShortfallRate)*0.50 ) * 50, clamped [0,100]
```

| Condition | Signal |
|---|---|
| No invoices/QTRs submitted at all, but some are due | 5 |
| Zero missing invoices AND zero missing QTRs | 0 |
| `score <= 10` | 1 |
| `score <= 25` | 2 |
| otherwise | 3 |

Legacy grants cap out at Signal 3 — they never reach 4 or 5 through the scoring
formula (only through the zero-submission short-circuit above).

*New-GEARS (current) grants* (lines 1855–1867):
```
iRate = invSub/invDue (or 1 if nothing due)
qRate = qtrSub/qtrDue (or 1 if nothing due)
score = round( (1-qRate)*0.60 + (1-iRate)*0.40 ) * 100      // QTR weighted higher than invoices
consec = count of currently-missing QTR periods; if >= 2, score += 15
if zero missing invoices AND zero missing QTRs: score -= 10
score clamped to [0,100]
```

| Score band | Signal | Meaning |
|---|---|---|
| fully compliant, invoices due > 0 | 0 | Clean |
| `score <= 10` | 1 | Watch |
| `score <= 30` | 2 | Caution |
| `score <= 55` | 3 | Warning |
| `score <= 80` | 4 | High |
| `score > 80` | 5 | Critical |

Note the `consec` variable name is misleading in the source — it is actually a
count of currently-outstanding QTR periods (`Object.values(qtrS).filter(v=>v!==
null).length`), not a count of consecutive missed periods. Treat it as "2 or more
QTR periods currently flagged" when reasoning about the code, not literally
"consecutive."

`countDueMonths(fy)` / `countDueQTRs(fy)` compute how many monthly/quarterly
obligations have actually come due as of `today`, using per-period grace windows
(7 days standard, 3 days for Jul/Aug/Sep — see `grace()` closure, line 1873/1907).
This is what prevents a brand-new fiscal year grant from being flagged red before
its first invoice is even due.

### 5d. Grantee Score / Grantee Intelligence — `renderGI()`

**Function:** `renderGI(orgName, orgGrants, fyList, fyFilter)`, line 2103, invoked
from `showGI(orgName)` (line 2083). This is the composite per-organization score
shown on the "Grantee Intelligence" detail view.

Six weighted dimensions feed the composite (weights below apply when an SHSO
score has been entered; see the redistribution note):

| # | Dimension | Weight | Source lines | Summary |
|---|---|---|---|---|
| 1 | Financial Utilization | 25% | 2117–2138 | Average `actual/approved` ratio across the org's **past-FY** grants only (current FY excluded — spending isn't done yet), passed through a **tiered, non-linear** scorer: `≥85% → 1.0`, `≥70% → 0.80`, `≥50% → 0.50`, `>0% → 0.20`, `0% → 0.0`. No qualifying grants → neutral default `0.75`. |
| 2 | Invoice Compliance | 15% | 2140–2152 | On-time invoice rate, blended 75% new-GEARS / 25% legacy when the org has both. |
| 3 | QTR Compliance | 15% | 2154–2166 | Same blend pattern, for QTR submissions. |
| 4 | Program Consistency | 10% | 2168–2189 | 1 − (variance of per-FY utilization / 0.25), i.e. rewards stable spending pace year-over-year. Needs ≥2 FYs of data; otherwise neutral `0.5`. |
| 5 | Grant Completion | 20% | 2191–2217 | Fraction of the org's **past-FY** grants where all 12 mandatory invoices (Oct–Sep, EXT excluded) and QTR1–QTR4 have been submitted. No past-FY grants → neutral `0.75`. |
| 6 | SHSO Score | 15% | 2219–2222 | Manual 1–10 staff judgment from `localStorage`, normalized to 0–1 by `/10`. Key: `shso_score_<orgName with spaces→underscores>`. |

**Composite formula** (lines 2224–2232):

```js
if (shsoNorm === null) {
  // SHSO score not yet entered for this org — redistribute its 15% proportionally
  // across the other five dimensions (25+15+15+10+20 = 85 base → scale each by /0.85)
  composite = (finUtil*0.2941 + invRate*0.1765 + qtrRate*0.1765
             + consistScore*0.1176 + completionRate*0.2353) * 100;
} else {
  composite = (finUtil*0.25 + invRate*0.15 + qtrRate*0.15
             + consistScore*0.10 + completionRate*0.20 + shsoNorm*0.15) * 100;
}
composite = Math.round(composite);
```

The redistributed weights (0.2941, 0.1765, 0.1765, 0.1176, 0.2353) are each
dimension's original weight divided by 0.85 (the sum of the other five), so the
five remaining dimensions still sum to 100% of the score when SHSO has not yet
scored the org — the org is not penalized for a field the SHSO staff simply
haven't filled in yet.

**Grant Completion counts QTR1–QTR4 only (INV-5).** Look closely at line 2210:
`const QTRS = ["QTR1","QTR2","QTR3","QTR4"];` — QTR5 (the Final Report) is
deliberately excluded from the completion check, even though the on-screen QTR
calendar shows a QTR5/FR column (Section 5f). QTR5 is not a mandatory quarterly
submission on the same cadence as QTR1–4; requiring it here would silently
suppress the Grant Completion score (and therefore the composite Grantee Score)
for grants that are otherwise fully compliant but simply haven't filed a Final
Report yet — often because the grant period hasn't formally closed. This mirrors
INV-4/INV-5's broader theme: any place that counts "required" submissions must
use the same definition of "required" as the Signal calculation, or the two
figures will visibly disagree for the same grant.

Tiers derived from composite (lines 2235–2238):

| Composite | Tier |
|---|---|
| ≥ 85 | Tier 1 — Preferred Partner |
| ≥ 70 | Tier 2 — Meets Expectations |
| ≥ 55 | Tier 3 — Monitor Closely |
| < 55 | Tier 4 — At Risk |

**A second, unrelated scoring model exists in the report generator** (Section 7,
`rpOrgMetrics()`, line 2824) — it is not the same formula and does not share code
with `renderGI()`. It weights Invoice 40% / QTR 30% / Financial Utilization 30%
on a 1–10 scale, per fiscal year, with its own General Score blend (60/40 current
vs. prior FY, or a straight average across FYs) and its own SHSO-score blend
(`genScore*0.85 + shsoNorm*10*0.15`, line 2911). Do not assume the on-screen
Grantee Score and the number printed in a generated `.docx` report for the same
org will match — they are computed by two independent formulas. This is worth
flagging to the SHSO if it hasn't already been.

### 5e. Indirect Cost panel — `icPanel()`

**Function:** `icPanel(icRow)`, line 1715. Called from `showDetail()` (line 1422)
against the row `indirectData.find(r => str(r["Grant Number"]) === gn)` (line
1327).

**Gate:**

```js
function icPanel(icRow) {
  if (!icRow) return "";
  const charged = num(icRow["ICR Charged on Grant"]);
  const totalIC = num(icRow["Total Indirect Costs"]);
  if (charged <= 0 || totalIC <= 0) return "";   // line 1719
  ...
}
```

The panel renders only when **both** `ICR Charged on Grant > 0` **and**
`Total Indirect Costs > 0`. Neither condition alone is sufficient. The reasoning
(invariant **INV-9**): a grantee organization can have an indirect cost *rate*
entered on the portal's Indirect Costs form (e.g. 15%) without SHSO ever having
approved a corresponding dollar amount — the rate exists as a draft/proposed
value, not an approved cost. If the panel gated on rate alone, it would render a
fully-formatted Indirect Cost panel with a real-looking percentage and zero
dollars everywhere else, implying an approval that never happened. Confirmed on
two live grants: `EE-2026-St.Johnsb-GR2020` and `EE-2026-Woodstock-GR2023`, both
with a 15% rate entered and $0 approved amount.

Note `showDetail()` computes a separate `icApproved` boolean (line 1340) using a
different condition (`"Has Approved Rate"==="yes" || Approved ICR Rate > 0`) but
that value is not actually used to gate the panel — the real gate is the one
inside `icPanel()` itself at line 1719. If you are tracing why a panel is or
isn't showing, go to `icPanel()`, not the `icApproved` variable in `showDetail()`.

### 5f. Invoice and QTR calendars

**Invoice calendar** — `invCell(month, status, rows)`, line 1701, and its status
source `calcINVStatus(gInv, fy, legacy)`, line 1870.

- Submission check: an invoice is "submitted" for a given month if any invoice's
  `Invoice Number` splits on `-` into a part-array where `parts[2] === monthAbbrev`
  ("Oct", "Nov", ... per the `Invoice Number` format in Section 4.3), and its
  status is not "Invoice In Process".
- If submitted → ✅.
- If not submitted, the month falls into one of `null` (not yet due),
  `"WARNING"` (past due date, within 7 days / 3 days for Jul–Sep), `"ESCALATION"`
  (7–14 days past), or `"OVERDUE"` (14+ days past) — rendered as ⚠️ / ⁉️ / 🚩
  respectively (lines 1706–1709). Legacy grants never populate these statuses
  (`if (legacy) return;` inside the per-month loop, line 1881) — legacy periods
  simply show a submitted ✅ or an em-dash, no due-date pressure indicators.

**QTR calendar** — `qtrCell(q, status, rows)`, line 1693, and `calcQTRStatus()`,
line 1890. Same structure: split `QTR Number` on `-`, compare `parts[1]` against
`"QTR1"`..`"QTR4"` (QTR5/Final Report is rendered as a fifth column in the UI
table but is not passed through `calcQTRStatus` — the FY row template hardcodes
`["QTR1","QTR2","QTR3","QTR4","QTR5"]` at line 1438, and `qtrCell` falls back to
checking `rows` directly for a QTR5 submission with no due-date logic, since
`status["QTR5"]` is never populated). This is consistent with INV-5: QTR5 is
displayed for informational purposes but never treated as "due."

---

## 6. Rendering pipeline

The dashboard has three top-level view states, each a `<div>` toggled via inline
`style.display`, never removed from the DOM:

```
st-load      (line 748)  — loading spinner while data is being fetched/parsed
view-list    (line 783)  — grant directory table + filters + pagination
view-detail  (line 885)  — per-grant OR per-org (Grantee Intelligence) detail
```

**List flow:** `filter()` (line 1195) reads the search box, type/FY/signal/legacy
filter controls, and the global `showLegacy` toggle, filters `grants` into
`filtered`, sorts `filtered` in place per `sortCol`/`sortDir` (with a special case
for the synthetic `__signal` column, which calls `calcSignal()` per row rather
than sorting a stored field), then calls `renderTable()` (line 1241) and
`renderPagination()` (line 1288).

`renderTable()` slices `filtered` to the current page (`getPerPage()`, line 1235,
returns `Infinity` for the "All" option) and rebuilds `<tbody>` from scratch via
template-literal HTML strings — there is no virtual DOM or diffing; every filter
change fully re-renders the visible rows. Each row's click handler calls
`showDetail(gn)`.

`renderPagination()` computes page count from `filtered.length / per`, renders a
sliding window of up to 5 page buttons centered on the current page (lines
1305–1307), plus ← / → controls.

**Detail flow:** `showDetail(gn, sourceList)` (line 1314) looks up the grant,
builds a `navList` (either the passed `sourceList` — used when navigating from an
org's Grantee Intelligence view — or the current `filtered` list) so Prev/Next
navigation (`navGrant(dir)`, line 1975) can step through grants without returning
to the list, computes every derived value described in Section 5, and writes one
large template-literal string into `view-detail`'s `innerHTML`. Sub-renderers
(`finCell`, `monthlyTable`, `icPanel`, `qtrCell`/`invCell`, `supervisorPanel`) are
plain functions returning HTML strings, composed by string concatenation — not a
component tree.

`showGI(orgName)` (line 2083) is the analogous entry point for the org-level
Grantee Intelligence view, delegating to `renderGI()` (line 2103, Section 5d).
`renderGI` is also its own re-render target: the FY/Program filter chips call
`renderGI(...)` again with updated `giSelectedFYs`/`giSelectedPrograms` module
state rather than patching the DOM incrementally.

**Sorting model:** column header clicks (`th[data-col]` handlers, line 961) toggle
`sortDir` if the same column is clicked twice, otherwise reset to `"asc"` on the
newly clicked column; `sortNum` (whether to do numeric vs. string comparison) is
read from a `data-sort-num` attribute per header. All sorting happens inside
`filter()`, not as a separate pass — every filter or sort interaction fully
re-filters and re-sorts `grants` into `filtered`.

---

## 7. Report generation

Two independent export paths exist, both client-side, both producing a
downloadable file with no server round-trip.

### 7.1 PDF export — `exportPDF(gn)`, line 1938

Exports the currently-rendered `#view-detail` element as a PDF via `html2pdf.js`.
Before capture, it temporarily forces `background:#ffffff; color:#000000` on the
detail container (overriding dark mode, if active) and hides the print button
itself (`btn.style.display = "none"`, line 1961) so it doesn't appear in the
output; both are restored in the `.then()`/`.catch()` handlers regardless of
success or failure (lines 1963–1972). The `html2pdf().set(opt).from(el).save()`
call is at line 1963; options include `scale: 2` for higher-resolution capture
and `format: "letter"` page size (lines 1945–1952).

### 7.2 Word (.docx) portfolio report — `rpDownload()`, line 3094

This is a multi-organization, multi-fiscal-year report, distinct from the
single-grant PDF export. Entry point `rpDownload()` (line 3094):

1. Guards on `window.docx` being loaded (throws if the library failed to load —
   relevant to the CDN→vendor migration in Section 2.2, since a failed local
   `<script>` load now fails the same way a failed CDN load would).
2. Calls `rpBuildResults()` (line 2884) — groups `grants` by organization × FY
   (filtered by module-level `_rpTypes`/`_rpYears`, set elsewhere in the report
   panel UI, not shown in the excerpts reviewed here — search for `_rpTypes =`
   if you need the selection UI), computes per-FY metrics via `rpOrgMetrics()`
   (line 2824, Section 5d note on its independent scoring formula), and rolls
   per-FY scores into a general score with a 60/40 current-vs-prior-FY blend
   when 2+ FYs exist (line 2906).
3. Calls `rpBuildDocx(results)` (line 2937) to assemble a `docx.Document` with a
   cover page, a portfolio summary table, one page per organization per FY with a
   per-grant breakdown table (invoice %, QTR %, approved/expended $, utilization
   %) and compliance flags, and a final ranked appendix.
4. `window.docx.Packer.toBlob(doc)` converts the document to a `Blob`; the blob
   is downloaded via a synthetic `<a download>` click and the object URL is
   revoked immediately after (lines 3102–3106).

Filename pattern — `rpFilename()`, line 3087:
`SHSO_{TYPE-or-ALL}_FY{...}_REPORT_{YYYY-MM-DD}.docx`.

---

## 8. Known vendor data quirks the code defends against

| Quirk | Where handled | Mechanism |
|---|---|---|
| Grant numbers/org names carry trailing spaces from the portal export (e.g. `"Vergennes "`) | `getFinancialRows()` line 2050/2052/2053 | `.trim()` on both sides of the comparison. INV-6. Confirm any *new* join code added elsewhere also trims — it is not automatic. |
| Portal emits `DREQTR1-YYYY-...` (no dash) for some DRE quarterly reports | `normalizeQTR()`, line 1125 | `if (qn.startsWith("DRE") && !qn.startsWith("DRE-")) qn = "DRE-" + qn.slice(3);` — run once at ingest time over the whole `qtrs` array, on every load. |
| Amended grants shift their Financial Report `Document Name` to `<GrantNumber>-1` while `grants`/`invoices`/`qtrs` keep the base number | `getFinancialRows()`, line 2056 | `dn.startsWith(g + '-')` fallback. INV-11 (see Section 5a). |
| Two distinct EE organizations ("Bennington County Sheriff's Department" and "Town of Bennington") both truncate to `Organization = "Bennington"` in the current portal's Grant Summary export | **Not fixed in code** — flagged only in `architecture.md` INV-8 | Grantee Intelligence (`showGI`/`renderGI`) groups both orgs' grants, invoices, financials, and any SHSO Score under one "Bennington" card. Out of scope per the architecture doc pending EE Grantee Intelligence work — do not assume this is handled. |
| Grants with `Apv Match Total = $0.00` are valid, not missing data | `showDetail()`, line 1412 (`${apvMatch > 0 ? ... : ""}`) | Match row is hidden rather than showing a spurious zero block. INV-10. |
| A grant can carry an indirect-cost *rate* with no approved dollar amount | `icPanel()`, line 1719 | Gate requires both `charged > 0` and `totalIC > 0`. INV-9 (Section 5e). |

---

## 9. Browser storage

All persistent state outside the fetched data JSON lives in `localStorage`,
scoped to the browser origin the page is served from:

| Key | Type | Set at | Purpose |
|---|---|---|---|
| `shso_theme` | `"light"` \| `"dark"` | line 950/956 | Dark-mode preference |
| `shso_score_<orgName with spaces→underscores>` | numeric string, 1–10 | set at line 2493 (input handler, `showGI`/`renderGI` area) | Manual SHSO staff score per organization, read at line 2221 (`renderGI`) and line 2910 (`rpBuildResults`) |
| `shso_grants_data_url` | string (URL) | declared as `SAVED_URL_KEY`, line 899 | Legacy: last-used data source URL from the manual-upload flow. Relevance likely diminishes once the manifest-fetch loader (Section 3) replaces manual upload — confirm during that migration whether this key is still written anywhere, or is dead. |

**This is per-browser, per-device storage — not shared between users.** Two staff
members opening the same hosted `index.html` from two different machines (or even
two different browsers on the same machine) each maintain their own independent
set of SHSO scores and theme preference. There is no server, no shared database,
and no sync mechanism. Implications to flag for any multi-user deployment:

- A score entered by one staff member is invisible to another staff member
  viewing the same dashboard from their own machine/browser.
- Clearing browser data (cache/site data reset, browser reinstall, switching
  profiles) permanently deletes all SHSO scores for that browser, with no
  recovery path — there is no export/import of `localStorage` state in the
  reviewed code.
- If this dashboard is ever served to more than one person as the source of
  truth for SHSO scores, `localStorage` is not an adequate storage layer and
  should be treated as a known limitation, not a deferred nice-to-have. The
  Chrome-extension redesign in `context/architecture.md` addresses this with
  `chrome.storage.local`, which has the same fundamentally per-device
  limitation — extension state does not sync across machines either unless
  Chrome Sync is separately enabled and configured for extension storage, which
  the architecture doc's storage model does not assume.
