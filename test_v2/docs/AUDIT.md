# Security and Logic Audit — GGM Grant Dashboard v2

**Date:** 2026-07-29
**Scope:** `test_v2/index.html`, `test_v2/vendor/`, deployment posture, and
`C:\Users\JC\Desktop\SOV\SHSO\scripts\master_scrape_v2.py`
**Method:** Manual code review plus quantified analysis against the live dataset
(596 grants, 6,284 invoices, 738 financial rows, 11,202 records total).
**Reviewed against:** `context/architecture.md` invariants INV-1..INV-11 and the
seven critical rules in `CLAUDE.md`.

---

## Overall assessment

The calculation logic is in better condition than a codebase of this size and
history would suggest. The invariants that were explicitly documented after being
found in production — multi-row financial summation, the amendment join, the
indirect-cost gate, QTR normalization — are all correctly implemented, and I
verified each against real data rather than by inspection alone. The XSS surface is
substantially escaped: 43 `esc()` applications across 15 `innerHTML` sites.

Two findings are material and should be resolved before this is presented as
authoritative: a **budget field that reports match money as federal award for 48
grants**, and **two different Grantee Score formulas** that disagree between the
screen and the exported Word report.

The dominant risk is not in the code. It is that a dataset which currently requires
a portal login is about to be placed on a public web server, where the data file is
a directly downloadable static asset. That is addressed in SEC-1.

### Summary

| ID | Severity | Title | Effort |
|---|---|---|---|
| SEC-1 | **Critical** | Dataset is downloadable without authentication | Small (IT) |
| LOG-1 | **High** | Two different Grantee Score formulas produce conflicting scores | Medium |
| LOG-2 | **High** | Approved budget falls back to match-inclusive field for 48 grants | Small |
| SEC-2 | Medium | `docs/` folder is publicly served alongside the data | Trivial |
| SEC-3 | Medium | Scraper credentials retrievable from the logged-in Windows account | Small |
| OPS-1 | Medium | Scraper crashes when its output is piped or redirected | Trivial |
| SEC-4 | Low | One unescaped portal field interpolated into HTML | Trivial |
| SEC-5 | Low | CSP cannot drop `'unsafe-inline'` without refactor | Large |
| LOG-3 | Low | SHSO score localStorage key does not sanitize special characters | Small |
| LOG-4 | Informational | Dead variable `icApproved` | Trivial |
| DOC-1 | Informational | `architecture.md` defines INV-9 twice | Trivial |
| DOC-2 | Informational | Scraper docstring says 7 reports; 8 are defined | Trivial |
| DOC-3 | Informational | Documented "4 financial rows" understates actual maximum of 5 | Trivial |
| LOG-5 | Informational | Dead variable `SECTIONS` in scraper | Trivial |

---

## SEC-1 — Dataset is downloadable without authentication

- **Severity:** Critical
- **Location:** Deployment architecture; `test_v2/grants_data_2026-07-01.json` (7.9 MB)
- **Status:** Not exploitable today (local only). Becomes exploitable the moment the site is public.

### Evidence

The dashboard is static files. The dataset is served as a plain JSON asset from the
same directory as `index.html`. Confirmed by direct request against a local server
replicating the deployment:

```
GET /grants_data_2026-07-01.json   ->  HTTP 200  application/json  7,953,058 bytes
```

The response contains all 596 grants with award amounts, expenditures, indirect cost
detail, and the names of Project Directors, Financial Officers, and Authorizing
Officials.

### Attack scenario

Any unauthenticated user — or a search-engine crawler — requests the JSON URL
directly. No JavaScript executes, so no client-side login check is involved. They
receive the complete dataset. Adding SSO to `index.html` does not change this: the
page-level gate runs only after the server has already handed over whatever file was
requested.

### Remediation

Authentication must be enforced **server-side across the entire directory**, before
any file is served. Full specification, platform-specific options, and an acceptance
test are in `docs/SSO-INTEGRATION.md` §2.

**Go-live gate:** the site must not be publicly reachable until a request for the
JSON from an unauthenticated session returns 401, 403, or a redirect.

---

## LOG-1 — Two different Grantee Score formulas produce conflicting scores

- **Severity:** High
- **Location:** `index.html:2182` (`renderGI`) and `index.html:2816` (`rpOrgMetrics`)
- **Confidence:** Confirmed — both functions read in full

### Evidence

The score shown on screen and the score printed in the exported Word report are
computed by two independent formulas that share no weighting, no dimensions, and not
even a scale.

**On screen** — `renderGI`, line 2182, produces a 0–100 value:

```js
composite = (finUtil*0.25 + invRate*0.15 + qtrRate*0.15
           + consistScore*0.10 + completionRate*0.20 + shsoNorm*0.15) * 100;
```

When no manual SHSO score exists, line 2180 redistributes that 15% proportionally:

```js
composite = (finUtil*0.2941 + invRate*0.1765 + qtrRate*0.1765
           + consistScore*0.1176 + completionRate*0.2353) * 100;
```

**In the .docx report** — `rpOrgMetrics`, line 2816, produces a 1–10 value:

```js
const gFyScore = Math.round(Math.max(1, Math.min(10,
  (gInvRate*10*0.40) + (gQtrRate*10*0.30) + (gFinS*0.30)
)) * 10) / 10;
```

| Dimension | On-screen weight | Report weight |
|---|---|---|
| Financial utilization | 25% | 30% |
| Invoice submission | 15% | **40%** |
| QTR submission | 15% | 30% |
| Consistency | 10% | **absent** |
| Grant completion | 20% | **absent** |
| Manual SHSO score | 15% | **absent** |
| Scale | 0–100 | 1–10 |

### Impact

The report weights invoice submission nearly three times as heavily as the dashboard
does, and discards three dimensions entirely — including the manual SHSO judgment a
programme manager deliberately entered. The two numbers will disagree for essentially
any organization, and the divergence is largest exactly where it matters most: an org
with strong compliance but weak completion history scores well in the report and
poorly on screen.

This matters because the `.docx` is the artifact that leaves the building.

### Remediation

Decide which formula is authoritative, then make the other call it. The cleanest fix
is to extract the on-screen calculation into a single function returning the
component rates, and have `rpOrgMetrics` consume it and rescale 0–100 to 1–10 for
presentation. **This changes printed scores, so it needs your sign-off on which
formula wins — I have not altered either.**

---

## LOG-2 — Approved budget falls back to the match-inclusive field for 48 grants

- **Severity:** High
- **Location:** `index.html:1276`, and repeated at lines 2080, 2127, 2377, 2395, 2795
- **Rule affected:** `CLAUDE.md` rule 3
- **Confidence:** Confirmed against live data

### Evidence

`CLAUDE.md` rule 3 states: *"Approved budget = `Apv Total` (federal award only).
`Apv Program Total` includes match and must not be used as the budget figure."*

The implementation:

```js
const apvTotal = num(grant["Apv Total"] || grant["Apv Program Total"]);
```

The `||` means that whenever `Apv Total` is empty or zero, the code uses precisely the
field the rule forbids. Measured against the live dataset:

- **48 of 596 grants** have `Apv Total` empty while `Apv Program Total` is populated.
- All 48 are FY2025 EE grants.
- Largest affected: `EE-2025-Chittenden-00005-GR1910-1`, displaying **$874,604.00** —
  a figure that includes match money, presented as the federal award.
- A further 36 grants have both fields populated and different, where the `||`
  correctly prefers `Apv Total`.

The same pattern appears in six places, so the inflated figure propagates into the
Grantee Intelligence table and the Word report, not just the detail view.

### Impact

For those 48 grants every derived figure is wrong in the same direction: approved
budget is overstated, remaining balance is overstated, and utilization percentage is
understated — making spending look slower than it is.

### Remediation

The honest fix is not simply to delete the fallback, because these grants have no
federal-only figure in the export at all — removing it would display $0 and look
broken. Recommended:

```js
const apvFederal = num(grant["Apv Total"]);
const apvTotal   = apvFederal || num(grant["Apv Program Total"]);
const apvIsMatchInclusive = !apvFederal && apvTotal > 0;
```

Then label the figure in the UI when `apvIsMatchInclusive` is true (for example
"Approved Budget (incl. match)"), so the number is never silently misrepresented.
Longer term, `Apv Total` should be populated for FY25 EE grants at the source.

**Not fixed** — this touches displayed financial figures and needs your decision.

---

## SEC-2 — `docs/` folder is publicly served alongside the data

- **Severity:** Medium
- **Location:** `test_v2/docs/`

Confirmed served: `GET /docs/...` returns 200 on the deployment layout. That folder
contains this audit, the SSO specification (which enumerates exactly what is not yet
protected), and the technical documents describing the data model.

**Remediation:** exclude `docs/` from the served directory, or place it behind the
same authorization rule as everything else. Also disable directory listing and
confirm no `.git` directory is reachable.

---

## SEC-3 — Scraper credentials retrievable from the logged-in Windows account

- **Severity:** Medium
- **Location:** `master_scrape_v2.py:28,40` — `import keyring`, `SERVICE_NAME = "grants.vermont.gov"`

Portal credentials are stored in Windows Credential Manager and read at runtime. This
is a reasonable design and materially better than credentials in source. However, any
process running as that Windows user can retrieve the password in plaintext with a
two-line script, and `context/architecture.md` INV-7 ("never stores credentials")
describes the *extension* design, not this script — the distinction is not currently
documented anywhere.

**Remediation:** document the distinction; ensure the scraper runs under an account
used only for this purpose; confirm the portal account holds read-only permissions.

---

## OPS-1 — Scraper crashes when its output is piped or redirected

- **Severity:** Medium
- **Location:** `master_scrape_v2.py` — 12 distinct non-ASCII characters used in `print()` (`✓`, `⚠`, `→`, `·`, …)
- **Confidence:** Confirmed by reproduction

Reproduced during testing:

```
UnicodeEncodeError: 'charmap' codec can't encode character '\u2713'
  in position 4: character maps to <undefined>
```

Python on Windows defaults stdout to cp1252 when output is not a terminal. The script
runs fine interactively but **crashes when redirected to a log file or captured by a
scheduler** — precisely the conditions of an automated run. Note the failure can occur
*after* files are written, leaving a partially completed run reported as a failure.

**Remediation:** set `PYTHONIOENCODING=utf-8` in the scheduled task, or add at the top
of `main()`:

```python
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
```

---

## SEC-4 — One unescaped portal field interpolated into HTML

- **Severity:** Low (defense in depth — not currently exploitable)
- **Location:** `index.html`, financial panel subtitle

```js
${finRow ? "SHSO Financial Report · " + str(finRow["EA"] || "") : "Financial data not loaded"}
```

`str()` performs no HTML escaping, unlike `esc()` used at the other 43 sites.

**Why it is Low, measured rather than assumed:** all 271 distinct `EA` values in the
live dataset are structured accounting codes (`NH25164-101`), and **zero contain
`<`, `>`, `"`, or `&`**. Exploitation would require the vendor portal to emit markup
in an accounting-code field.

I also verified the neighbouring candidates and they are safe: `frFmt()` (line 1527)
coerces through `num()`; `checkRow()` (line 1682) interpolates only internal literal
labels; `amendmentLabel()` (line 1769) returns a regex-extracted integer; `lbtn()` and
`heroLink()` both apply `esc()` and gate on `startsWith("http")`, which excludes
`javascript:`.

**Remediation:** change `str(finRow["EA"] || "")` to `esc(str(finRow["EA"] || ""))`.
One-line, no behavioral change.

---

## SEC-5 — CSP cannot drop `'unsafe-inline'` without refactor

- **Severity:** Low
- **Location:** `index.html` throughout — inline `<script>`, inline `<style>`, inline `style=` attributes, inline `onclick=` handlers

Now that all assets are same-origin, a restrictive CSP is achievable except for
`'unsafe-inline'`, which the current structure requires. The recommended policy and an
honest account of what a refactor would involve are in `docs/SSO-INTEGRATION.md` §7.
Not worth doing as part of this work.

---

## LOG-3 — SHSO score localStorage key does not sanitize special characters

- **Severity:** Low (previously tracked as ORG-1)
- **Location:** `index.html:2172` — `const lsKey = "shso_score_" + orgName.replace(/\s+/g,"_")`

Only whitespace is replaced. `&`, `/`, `'`, `.` and `,` pass into the key unmodified.

**Measured, and lower risk than previously assumed:** across the 61 distinct
organizations in the live dataset there are **zero key collisions**. 13 organizations
produce keys containing special characters, for example:

```
shso_score_Addison_County_Court_Diversion_&_Community_Justice_Projects_d/b/a/_...
shso_score_Bennington_County_Sheriff's_Department
```

These keys are ugly but stable and unique. The real exposure is future data: two
organizations differing only in punctuation would silently share one score.

**Remediation:** hash the organization name (as `architecture.md` already specifies
for the extension: SHA-1, first 8 characters). Note this changes existing keys, so any
scores already entered would need migrating or re-entering.

**Separately:** INV-8 records that two distinct organizations both appear as
"Bennington" in the Grant Summary export. That is a genuine collision, but it
originates in the vendor data, not in this key logic, and remains deferred.

---

## LOG-4 — Dead variable `icApproved`

- **Severity:** Informational
- **Location:** `index.html:1284`

```js
const icApproved = icRow && (str(icRow["Has Approved Rate"]).toLowerCase()==="yes" || num(icRow["Approved ICR Rate"]) > 0);
```

Assigned and never read. Note this expression uses `||`, which would be the *wrong*
gate under INV-9. **The actual gate is correct** — `icPanel()` line 1663:

```js
if (charged <= 0 || totalIC <= 0) return "";
```

That requires both a charged rate and an approved dollar amount, satisfying `CLAUDE.md`
rule 4 and INV-9. The dead variable is a trap for the next reader, not a defect.

**Remediation:** delete line 1284.

---

## Documentation defects

| ID | Location | Issue |
|---|---|---|
| DOC-1 | `context/architecture.md:165` and `:179` | **INV-9 is defined twice** — once for the IC panel gate, once for the amendment `startsWith` join. `CLAUDE.md` refers to the latter as INV-11. Renumber the second to INV-11. |
| DOC-2 | `master_scrape_v2.py` docstring | Claims "Export 7 Excel reports"; the `REPORTS` list defines **8**. |
| DOC-3 | `context/architecture.md:121` | States EE grants have "typically 4 rows". Measured: 60 grants have multiple financial rows and the **actual maximum is 5** (`EE-2026-Manchester-00012-GR2014`, `EE-2026-WindhamCSD-00004-GR2030`). The code sums all rows so behavior is correct; only the documentation is understated. |
| LOG-5 | `master_scrape_v2.py:488` | `SECTIONS` is assigned and never read. Dead. |

---

## Invariant compliance

Verified against code and, where measurable, against live data.

| Rule | Verdict | Evidence |
|---|---|---|
| INV-1 — sum ALL financial rows, never `.find()` | **Pass** | `getFinancialRows()` line 2001 / `getFinancialSummary()` line 2012. 60 grants have >1 row; max 5. No `.find()` on the financial array anywhere. |
| INV-3 — timed-out grants carry forward (`None` sentinel) | **Pass** | Scraper Step 2 carry-forward logic |
| INV-4 — exclude "Invoice In Process" | **Pass** | Applied in the signal calculation and independently re-applied in report aggregation (line 2791) |
| INV-5 — QTR5 excluded from Grant Completion | **Pass** | Quarter lists are `['QTR1','QTR2','QTR3','QTR4']` (lines 2783, 2794, 2806) |
| INV-6 — `.trim()` both sides of joins | **Pass** | Zero grant numbers in the live dataset currently need trimming; the defensive trim remains correct. Note `EDUC-2026-Vergennes -00008-GR2000` carries an *internal* space, which trim does not and need not affect. |
| INV-7 — never store credentials | **N/A to dashboard** | Dashboard holds none. Scraper uses keyring — see SEC-3. |
| INV-8 — duplicate "Bennington" org | **Known, deferred** | Vendor data defect |
| INV-9 — IC panel requires rate AND amount | **Pass** | `icPanel()` line 1663 |
| INV-10 — `$0` match is valid | **Pass** | Match row hidden when `apvMatch === 0` |
| INV-11 — amendment `startsWith` fallback | **Pass** | `getFinancialRows()` line 2001; guarded by the `gn + '-'` prefix so it cannot match an unrelated longer grant number |
| CLAUDE rule 3 — `Apv Total` only | **Fail** | See LOG-2 — 48 grants |
| CLAUDE rule 4 — IC panel gate | **Pass** | See LOG-4 |
| CLAUDE rule 5 — trim on joins | **Pass** | See INV-6 |
| CLAUDE rule 6 — stores never mixed | **Pass** | Dashboard reads JSON; `localStorage` holds only theme and manual scores |

---

## What was fixed during this work

For completeness, the following were resolved before this audit rather than reported:

| Item | Resolution |
|---|---|
| `xlsx@0.18.5` — CVE-2023-30533 (prototype pollution), CVE-2024-22363 (ReDoS) | **Removed entirely.** The library was referenced only by nine unreachable upload functions, deleted with them. Not an upgrade — the patched SheetJS is no longer distributed via npm/cdnjs. |
| Four external runtime requests (Google Fonts, cdnjs ×2, jsdelivr) | Vendored to `vendor/`. Zero external requests remain; a strict CSP is now possible. |
| Dashboard broke without internet (`index.html:3098`) | Resolved by vendoring. |
| Header showed today's date regardless of data age | Now shows the scrape timestamp from the manifest, so stale data cannot look fresh. |
| Manifest could name an arbitrary fetch target | Validated against `/^[A-Za-z0-9._-]+\.json$/`. Verified rejecting path traversal, absolute URLs, and query strings. |
| Half-written data file could be served | Scraper stages to a temp name and uses `os.replace`, writing the manifest last. |

---

## Recommended order of work

1. **SEC-1** — server-side authorization. Blocks go-live. (IT)
2. **LOG-2** — budget field. Affects 48 grants' displayed financials. Needs your decision.
3. **LOG-1** — reconcile the two score formulas. Needs your decision on which is authoritative.
4. **SEC-2**, **OPS-1** — both trivial.
5. **SEC-4**, **LOG-3**, **LOG-4**, **DOC-1..3**, **LOG-5** — cleanups.
