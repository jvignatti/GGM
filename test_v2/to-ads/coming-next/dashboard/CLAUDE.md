# GGM Dashboard — agent entry point

Read these before changing anything in this folder, in order:

1. `context/project-overview.md` — what this is, and what is deliberately out of scope
2. `context/architecture.md` — structure, boundaries, and **ten invariants**
3. `context/code-standards.md` — how code here is written
4. `context/ai-workflow-rules.md` — how to make a change safely
5. `context/ui-context.md` — the visual system
6. `context/progress-tracker.md` — current state and what is blocked
7. `docs/CALCULATIONS.md` — every figure and its derivation

Update `context/progress-tracker.md` and `CHANGELOG.md` with every meaningful change.

---

## The rules that matter most

1. **Every path is relative to this folder.** `python check_paths.py` must exit 0
   before any handover. No drive letters, no home directories, no hostnames.

2. **No credential ever appears in this folder.** The scraper reads from the operating
   system keyring and aborts if the lookup fails. It never prompts, never falls back,
   never writes what it retrieved.

3. **Views do no arithmetic.** Every calculation lives in `js/calc.js`, and every one
   is documented in `docs/CALCULATIONS.md`.

4. **Budget is `Apv Total`, else the FR form's `Norm_Budget`. Never `Apv Program
   Total`** — that includes match funding. 48 EE grants have no `Apv Total` at all.

5. **Expenditure sums every matching financial row.** 60 grants hold more than one;
   taking the first under-reports all of them.

6. **The grant number is not a join key.** The portal changes it on signature and again
   on amendment. Joins are prefix-based and anchored on the separator.

7. **Merge, never replace.** A partial run adds rows and never shrinks a dataset.

8. **Report contradictions, never reconcile them.** Where the portal disagrees with
   itself, show both figures. Never substitute a different number for a missing one.

9. **A check that has never failed is not a check.** Break the logic deliberately and
   confirm the assertion fails before trusting it.

10. **Passing tests are not proof the page works.** Serve it and look, in both themes.
    Both suites passed while every page heading was invisible.

---

## Verify

```
python check_paths.py            # portability — must exit 0 to ship
node scripts/verify_calc.mjs     # 42 assertions against the real dataset
node scripts/verify_render.mjs   # every view renders
```
