# AI workflow rules

For anyone — human or agent — making changes to this folder.

## Before changing anything

1. Read `context/architecture.md`, particularly the invariants. Each records something
   learned by breaking it.
2. Read the section of `docs/CALCULATIONS.md` covering what you are touching.
3. Run the three checks and confirm they pass *before* you start, so you know any
   failure afterwards is yours.

## Scope

- **One change at a time.** Describe it, make it, verify it, record it.
- **Do not refactor code you are not changing.** A tidy-up bundled with a fix makes the
  fix impossible to review and impossible to revert.
- **Do not add speculative structure.** No file for a feature that is not being built,
  no configuration for a value that never changes, no abstraction for a single case.
  The second case justifies the abstraction; the first does not.
- **Build today's requirement.** "Probably", "later" and "in case" are notes, not
  requirements.

## Never simplify away

Scope shrinks; safety does not.

- Validation at trust boundaries — anything the manifest or the portal supplies
- Error handling that prevents data loss
- The invariants in `architecture.md`
- Accessibility basics

## Changing a calculation

Calculations decide money. They get more care than layout.

1. State the current rule and why it exists — the comment above the function says.
2. State what evidence says it is wrong. **Evidence, not intuition.** Query the real
   dataset and quote counts.
3. Ask before changing it. A financial rule is the owner's decision, not the
   implementer's.
4. Add an assertion to `scripts/verify_calc.mjs` covering the new rule.
5. **Mutation-test it**: break the logic deliberately, confirm the assertion fails,
   restore. An assertion that cannot fail is not protecting anything.
6. Update `docs/CALCULATIONS.md` in the same change.

## Verification before claiming done

Run all three. Quote the output; do not summarise it.

```
python check_paths.py          # portability
node scripts/verify_calc.mjs   # calculations
node scripts/verify_render.mjs # every view renders
```

**Passing tests are not proof the page works.** Both suites passed while every page
heading was invisible behind the top bar. Serve the folder and look at it, in both
themes, before saying it works.

## Documentation

Every change gets a `CHANGELOG.md` entry with:

- **What** changed
- **Why** — the reason, not the restated diff
- **Verify** — a command the reader can run to check the claim

If a change alters what a number means, `docs/CALCULATIONS.md` changes in the same
commit. Documentation that lags the code is worse than none, because it is believed.

## Protected

Do not modify without explicit instruction:

| File | Why |
|---|---|
| `check_paths.py` | The handover guard. Weakening it silently defeats its purpose. |
| `data/` | Generated. Hand-editing breaks the guarantee that figures come from the portal. |
| The invariants in `architecture.md` | Each cost something to learn. |

## Handing over

`check_paths.py` must exit 0. If it does not, nothing ships until it does.
