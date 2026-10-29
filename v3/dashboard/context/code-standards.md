# Code standards

How code in this folder is written. These are rules, not preferences.

## General

- **No dependencies.** No framework, no bundler, no package manager, no CDN. The
  folder is copied to a server and runs. Adding a dependency needs a reason that a few
  lines of code cannot meet.
- **No build step.** What is in the folder is what runs. There is nothing to compile,
  so there is nothing to get out of sync.
- **Comments explain why, never what.** The code says what it does. A comment earns its
  place by recording a reason that would otherwise be rediscovered expensively —
  usually a portal quirk, always with the consequence of getting it wrong.

## Layering

```
util.js    parsing and formatting     depends on nothing
data.js    loading, indexing, joins   depends on util
calc.js    every calculation          depends on util, data
chart.js   SVG charts                 depends on util
ui.js      render helpers             depends on util
views/*    layout                     depends on all of the above
main.js    boot and routing           depends on views
```

Dependencies point one way. A view never imports another view.

**Views do no arithmetic.** Every calculation lives in `calc.js` and nowhere else. This
is what lets `docs/CALCULATIONS.md` describe the dashboard completely, and what lets a
figure on screen be traced to one named function.

**Views never touch the dataset directly.** They call accessors in `data.js`. That
indirection is the single place a join key can change, and the single place a future
overlay of human corrections would merge in.

## JavaScript

- ES modules, `import`/`export`. No globals.
- `const` by default; `let` only where reassignment is real.
- Every portal value crosses `str()` or `num()` exactly once, at the boundary. Nothing
  downstream ever sees a raw portal string.
- `num()` returns `0`, never `NaN`. These values are summed, and one `NaN` silently
  turns a grant total into `NaN`.
- Functions that can have no answer return `null`, never `0`. A missing measurement is
  not a zero measurement.
- Optional chaining and `??` for absent data. Never `||` where `0` is a valid value.

## Rendering

- Views return HTML strings; `main.js` mounts them.
- **Every portal-sourced string passes through `esc()`.** No exceptions, including
  values that "cannot" contain markup.
- Compose from `ui.js` helpers rather than writing markup by hand, so a table looks the
  same everywhere.

## CSS

- Every colour, size, space and radius comes from `css/tokens.css`. No raw hex, no
  arbitrary pixel value, anywhere else.
- Class names describe role, not appearance: `.badge-risk`, never `.badge-red`.
- Dark mode redefines token *roles*. A colour must never have its only definition
  inside a media query.

## Paths

**Every path is relative to this folder.** No drive letters, no home directories, no
absolute paths, no hardcoded hostnames. `check_paths.py` enforces it and must pass
before any handover.

## Python

- Standard library only, unless a scraper genuinely needs otherwise.
- Scripts state their inputs, outputs and exit codes in a module docstring.
- Exit 0 on success, non-zero on failure, with a message naming what to fix.
- Writers merge; they never replace. A partial run adds rows, never shrinks a dataset.
- Write through a temporary file and rename, so an interrupted write cannot truncate.

## Verification

Non-trivial logic leaves a runnable check behind. No test framework, no fixtures —
assertions against the real dataset, because the failures worth catching are the ones
real data produces.

**A check that has never failed is not yet a check.** Verify a new assertion by
deliberately breaking the logic it covers and confirming it fails. A check that tests a
constant against itself passes trivially and protects nothing.

## Error handling

- Fail loudly, with a message naming the fix.
- Distinguish *cannot reach*, *not authorised*, *not valid* and *empty* — each has a
  different remedy, and a generic error hides which.
- Where the source contradicts itself, report the contradiction. Never reconcile
  silently, and never substitute a different figure for a missing one.
