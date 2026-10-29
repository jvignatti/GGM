# Progress tracker

Current state of this folder. Updated with every meaningful change.

**Phase:** First version built and inspectable.
**Data:** `grants_data_2026-08-26.json` — 16,518 records, 11.9 MB.

---

## Built

| Unit | State |
|---|---|
| Handover guard (`check_paths.py`) | Done — verified against real and lookalike violations |
| Data layer (`js/data.js`) | Done — manifest, validated trust boundary, prefix joins, indexed |
| Calculation layer (`js/calc.js`) | Done — 42 assertions, mutation-tested |
| Charts (`js/chart.js`) | Done — SVG, axes, gridlines, bands, reference lines |
| Design system (`css/`) | Done — tokens, both themes, self-hosted fonts |
| Overview | Done |
| Grants list and detail | Done |
| Processing time | Done |
| Submission punctuality | Done |
| Needs attention | Done |
| History merge (`scripts/merge_history.py`) | Done — 4,990 invoice transitions merged |
| How it runs (pipeline reference) | Done — run loop and data flow, drawn |
| Documentation | `README`, `CHANGELOG`, `CALCULATIONS`, six context files |

---

## Not built

| Unit | Blocked by |
|---|---|
| Scraper in this folder | Needs the keyring sign-in rewrite (INV-1). It currently attaches to a human's browser session, which cannot work unattended on a server. |
| Grant-level status history | Needs an authenticated portal session. Script is ready (`hist_cdp.py grants`, 177 documents); the last attempt returned *session not authenticated*. |
| Budget change over time | No retained history. The scraper detects changes and overwrites the evidence; an append-only change log has to start accumulating first. |
| Write-back (scores, contact corrections) | Deferred by decision. When built it goes to a separate store the scraper never touches. |

---

## Open questions

- **Service account and MFA.** Credentials will come from the server keyring. The
  account must have **no multi-factor or verification step** — an unattended process
  cannot answer a login challenge. Needs confirming with whoever provisions it.
- **Amended grants keep a stale budget.** By decision, `Apv Total` wins where present,
  so 4 amended grants show a pre-amendment figure and 2 are flagged *above award* as a
  result. The disagreement is displayed on each grant. Revisit if the flags prove
  noisy.
- **`data/` access control.** The data file is a static asset. Authorization must cover
  the whole directory; protecting the page alone leaves the data downloadable.

---

## Known limitations

Written down so they are not rediscovered as bugs.

- Recent punctuality periods are right-censored and marked incomplete; reading
  improvement into them is wrong.
- Grant stages carry duration but no named actor, until grant history is collected.
- `Norm_AdjBudget` is populated on 1 of 1,099 reimbursement records and is not shown.
- 32 grants hold no financial rows at all.
- `check_paths.py` reports one violation per line; repeated runs converge on clean.

---

## Next

1. Log in to the portal, then run `hist_cdp.py grants` — grant stages gain person and
   timestamp, and the Processing view can show whose desk a grant waits on.
2. Rewrite the scraper's sign-in to read from the keyring (INV-1), then move it into
   `scripts/`.
3. Make the change feed append to a dated log instead of overwriting, so budget history
   starts accumulating. Every day this waits is a day that cannot be recovered.
