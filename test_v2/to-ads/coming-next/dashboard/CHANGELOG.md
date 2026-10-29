# Changelog

Every change to this folder, in order, newest last. One entry per change, with
what changed, why, and how to verify it. Nothing lands here undocumented.

Dates are ISO. "Verify" is a command you can run yourself to confirm the claim.

---

## 2026-08-26

### Added — `check_paths.py`, the handoff guard

**What.** A script that scans every text file in this folder for machine-specific
paths: Windows user homes, drive letters, UNIX home directories, UNC shares and
localhost URLs. Exits 0 when clean, 1 when anything is found.

**Why.** This folder is unpacked and copied to a server by someone who did not
build it. Any path pointing at a specific machine breaks silently there. The rule
is that every path inside this folder is relative to this folder; this script is
what enforces the rule rather than trusting anyone to remember it.

**Verify.**

```
python check_paths.py          # expect: OK, exit 0
```

To confirm the guard actually detects violations rather than always passing,
create a file containing an absolute path, re-run, and expect exit 1.

**Known limitation.** Reports at most one violation per line; a line with two
different violations reveals the second only after the first is fixed. Any hit
blocks the handoff, so repeated runs converge on clean.

### Added — `README.md`, the deployment entry point

**What.** An IT-facing description of the system: what it is, what it requires, how
to deploy it, how the service account works, and the access-control requirement on
the data directory.

**Why.** The folder is inspected and deployed by someone who did not build it and
has no project context. Everything needed to stand it up has to be in the folder.

**Verify.** Read it cold and check that no step requires knowledge that is not
written down.

### Added — `context/architecture.md`

**What.** System shape, folder boundaries, per-run data flow, failure model, and ten
invariants the codebase must not violate.

**Why.** The invariants are the load-bearing part. Each records a rule that was
learned by breaking it — credentials in files, partial runs shrinking data, joining
on an identifier the vendor mutates, parallel fetches returning the wrong document's
history. Written down, they survive a change of maintainer; undocumented, they get
rediscovered expensively.

**Verify.**

```
python check_paths.py          # expect: OK, exit 0
```

### Fixed — `check_paths.py` UNC rule produced false positives

**What.** The UNC rule was `\[name]\` — a single backslash either side — so it fired on
`(20\d\d)` in our own regex and on `\n` escape sequences inside the data file. Two
false positives blocked a clean folder. Tightened to require two adjacent backslashes,
a hostname of at least two characters, and a share name.

**Why.** A guard that cries wolf gets ignored, and an ignored guard protects nothing.

**Verify.** Each rule was tested against a real violation and a lookalike:

| Input | Expected | Result |
|---|---|---|
| `(20\d\d)-` | pass | pass |
| `"a\nb"` (JSON escape) | pass | pass |
| `\FILESERVER\share` | BLOCK | BLOCK |
| `\vt-fs01\grants$` | BLOCK | BLOCK |
| `\a\b` (hostname too short) | pass | pass |

### Added — the dashboard

**What.** A complete rewrite, built from scratch rather than carried over:

```
index.html          shell only; no logic
css/tokens.css      every colour, space, size and radius
css/app.css         layout and components
js/util.js          parsing and formatting
js/data.js          loading, indexing, joins
js/calc.js          every calculation in the dashboard
js/ui.js            shared render helpers
js/views/*.js       five views
```

Five views: Overview, Grants (list and detail), Processing time, Submission
punctuality, Needs attention.

**Why.** Plain HTML with ES modules, no framework, no build step and no dependency
added — the folder runs from any static server. Calculations are isolated in one file
so that `docs/CALCULATIONS.md` can describe the dashboard completely and any figure
on screen traces to a single named function.

**Verify.**

```
node scripts/verify_calc.mjs      # 36 assertions against the real dataset
node scripts/verify_render.mjs    # every view rendered headlessly
python check_paths.py             # portability
```

### Added — `scripts/merge_history.py`

**What.** Folds document status history from CSV into the published data file as a
top-level `invoice_history` array. Merged 4,990 transitions across 788 documents.

**Why.** The dashboard reads exactly one file, so everything it displays is traceable
to one artefact. Raw transitions are stored rather than pre-computed durations, keeping
the arithmetic auditable against the portal record.

**Verify.** `python scripts/merge_history.py` is idempotent; re-running reports the same
counts. Grant-level history is skipped cleanly when its CSV is absent.

### Added — verification of the calculation layer

**What.** 36 assertions run against the real data file, plus a headless render of every
view including four real grants chosen for awkwardness (amended, closed, multi-row
enforcement, missing contacts) and an unknown grant number.

**Why.** This code computes money, and it was rewritten from scratch rather than
carried over. The rewrite was checked against the previous analysis rather than
trusted: independent implementations in Python and JavaScript agree exactly —
784 invoices scored, median lag 56 days, 13 negative lags, Hartford 175.5 days,
"Application In Review" 19,964 days.

**Verify.** The suite was mutation-tested — deliberately breaking each rule to confirm
the checks fail:

| Mutation | Caught by |
|---|---|
| Fiscal-year rule removed | 2 checks (negative lags rose to 255/784) |
| Only the first financial row summed | 2 checks |
| Terminal stages no longer excluded | 1 check |

The terminal-stage check initially did **not** fail, because it tested the constant
against itself — emptying the set made it pass trivially. Rewritten to assert against
the literal stage name, then re-mutated to confirm it fails.

### Added — `docs/CALCULATIONS.md`

**What.** Every calculation, its source fields, its rule, and what it excludes.
Includes the statistics used and why, and a closing section on what the dashboard
cannot tell you.

**Why.** Required for handover: no number appears on screen without a written
derivation a stranger can follow.

### Changed — budget rule now falls back to the reimbursement form

**What.** `budgetOf()` uses `Apv Total` where the grant record carries one, and the
Financial Reimbursement form's `Norm_Budget` where it does not. `Apv Program Total` is
still never used.

**Why.** All 48 current EE grants have **no `Apv Total` at all**. Under the previous
rule every one reported a $0 award against real expenditure, hiding roughly $6.7M —
about 40% of the programme. Reported programme award moves from $9.86M to $16.58M.

**Evidence that the fallback is the same figure, not a different one.** On the 65
grants carrying both, FR `Norm_Budget` equals `Apv Total` exactly on 61 (93.8%). All
four exceptions are amended grants where `Apv Total` predates the amendment.

For EE grants the FR budget equals `Apv Program Total`, which looks alarming but is
not: **0 of 48 EE grants record any match**, so federal share and programme total are
legitimately the same number there.

**Verify.**

```
node scripts/verify_calc.mjs
```

Four new assertions cover it, including one that every budget traces to `Apv Total` or
the FR form and nothing else. Mutation-tested: changing the fallback to
`Apv Program Total` fails that check.

An earlier version of this check tested a proxy — whether the budget *happened to
equal* the programme total — and produced a false positive on EE grants for the reason
above. Rewritten to test the rule itself.

### Fixed — page heading hidden behind the top bar

**What.** `paint()` called `scrollIntoView({block:"start"})`, which aligns content with
the viewport top and tucked the first 52px under the sticky header. Every page title
was invisible. Replaced with `window.scrollTo({top:0})`.

**Why.** Found by screenshotting the running page; HTTP checks and headless render
tests both passed while the title was unreadable on screen.

### Changed — full visual design pass

**What.** Dark branded top bar with live counters; grouped sidebar navigation;
categorical colour per grant type (DRE/EDUC/EE/TRCC); self-hosted Lexend, Source Sans 3
and JetBrains Mono; findings that lead with their figure; collapsible method notes;
and real SVG charts with labelled axes, gridlines, fiscal-year bands and reference
lines, replacing div-based bars.

**Why.** The first pass was legible but flat, and its charts had no scale — a bar
without an axis is decoration. Fonts are self-hosted so the page renders identically on
a server with no outbound internet.

**Verify.** Rendered in Chromium at 1440×950 in both themes; no console errors or
warnings. Charts carry axis ticks, so a value can be read off rather than guessed.

### Fixed — chart scale distorted by three-invoice periods

**What.** Periods with fewer than 5 scored invoices (`MIN_PERIOD_N`) are excluded from
charts and averages, and reported as omitted.

**Why.** Three 2023 periods hold two invoices each with medians near 500 days. Charted,
they pushed the axis to 500 and compressed every real value into the bottom third. The
axis maximum drops from 497 to 208 — 2.4× more space for the actual signal.

### Fixed — charts centred instead of filling their card

**What.** Removed the fixed `height` attribute from the SVGs, keeping the `viewBox`.

**Why.** With both a fixed height and `width:100%`, `preserveAspectRatio` fits to
height and centres horizontally, leaving dead space either side.

### Added — the remaining foundation documents

**What.** `CLAUDE.md` as the agent entry point, plus five context documents:
`project-overview.md`, `code-standards.md`, `ai-workflow-rules.md`, `ui-context.md`
and `progress-tracker.md`. `architecture.md` already existed.

**Why.** The folder is handed to people who did not build it, and worked on later by
people — or agents — with no memory of this session. The reasoning behind each rule has
to survive in the folder or it gets rediscovered expensively. `ui-context.md` records
the design decisions and why each was made; `progress-tracker.md` records what is
blocked and by what.

Two rules earned their place from mistakes made building this:

- *A check that has never failed is not a check.* One assertion tested a constant
  against itself and passed trivially when the logic was broken.
- *Passing tests are not proof the page works.* Both suites passed while every page
  heading sat invisible behind the top bar.

**Verify.**

```
python check_paths.py            # exit 0
node scripts/verify_calc.mjs     # 42 assertions
node scripts/verify_render.mjs   # every view
```

### Added — "How it runs" view

**What.** A reference page under **Reference → How it runs** showing what the scraper
does on each run and how data reaches this page. Two hand-drawn SVG diagrams:

- **The run loop** — read the status report, ask whether anything changed, stop
  outright if not, otherwise route by change type and fetch only those documents, then
  merge → verify → publish (gated) → advance the snapshot. Numbered marks anchor to the
  rules that govern each step.
- **How data reaches this page** — five portal sources feeding normalise → merge → the
  published files, and the dashboard reading the manifest first and then the dated file
  it names.

Plus the six governing rules with the reason each exists, the stage table with current
state, and the record counts in the published file.

**Why.** Whoever deploys this needs to know what runs, in what order, and what stops
it. The stop branch is the point of the design and deserves to be seen rather than
described: a proven run scanned 1,712 documents, found 11 needing attention and skipped
1,701.

Drawn as SVG rather than with a diagramming library — two diagrams that change rarely
do not justify a dependency in a folder that has none.

**Verify.**

```
node scripts/verify_render.mjs   # now covers this view too
```

The render check had a hardcoded view list and would not have tested a new view at all;
`pipeline` was added to it in the same change.

**Three defects found by looking at it**, none of which any check would have caught:
the "Merge" and "This dashboard" boxes touched, implying a direct link that does not
exist (data passes through the file); a rule mark sat on top of an arrow; and
`data-manifest.json` had no arrow despite being what the dashboard reads first. The
five source arrows also pointed into empty space — replaced with a bus that converges
on the target.
