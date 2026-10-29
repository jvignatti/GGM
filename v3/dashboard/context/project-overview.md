# Project overview

## What this is

A read-only dashboard for the Vermont Highway Safety Office's grant programme, plus
the scraper that feeds it.

The grant portal shows one document at a time. It cannot show a grant's budget as it
changes, cannot aggregate spending across a programme, and cannot show how long
anything took. Answering an ordinary question — *is this grantee spending on schedule?
who is slow to invoice? where do grants get stuck?* — means opening dozens of pages and
copying figures by hand.

This replaces that with one page where every figure is aggregated, every number is
traceable to its source, and every row links back to the portal record it came from.

## Who uses it

Highway safety office staff administering roughly 114 active grants across four
programme types, plus an archive of 482 closed grants.

They are not analysts. The dashboard answers questions in the form they are asked, and
states plainly where it cannot.

## Goals

1. **Replace repetitive portal navigation with one readable view.** A question that
   took twenty page-loads takes one screen.
2. **Show change over time**, which the portal cannot do at all.
3. **Make every figure checkable.** No number appears without a written derivation.
4. **Deploy as static files.** No database, no build step, no runtime service.

## What it does

**Overview** — programme totals and the findings that follow from them.

**Grants** — every grant, searchable and sortable, each opening to a full record:
budget against expenditure, monthly spend, indirect cost, contacts, invoices with
submission timeliness, progress reports.

**Processing time** — where work sits. Grant execution and invoice processing measured
separately, because they behave nothing alike: a grant takes most of a year, an invoice
clears in days.

**Submission punctuality** — how promptly each grantee submits, and whether that is
improving. Computed retroactively from records already held, so the series reaches back
as far as the data does.

**Needs attention** — four checks against the current dataset, each stating the rule
that produced it. Prompts to check the portal, not conclusions.

## In scope

- Reading the portal and publishing one data file
- Rendering that file as a static page
- Documenting every calculation
- Running unattended on a server several times a day

## Out of scope

Stated explicitly, because these are the things that would otherwise creep in.

- **Writing to the portal.** The dashboard renders and links; it never submits.
- **Editing data in the dashboard.** Human corrections — organisation scores, contact
  changes the portal cannot hold — are wanted, but deferred. When built they go to a
  separate store the scraper never touches; the two must never mix.
- **Authentication.** Access control belongs to the server, not this page.
- **A database.** One JSON file is the contract.
- **A build step or framework.** Plain HTML, CSS and ES modules.
- **Budget change over time.** The scraper detects changes but has not been retaining
  them, so there is no history to plot. Punctuality is the only change-over-time
  measure currently available.

## Success criteria

Verifiable, not aspirational:

1. `python check_paths.py` exits 0 — the folder runs wherever it is unpacked.
2. `node scripts/verify_calc.mjs` passes every assertion against the real dataset.
3. `node scripts/verify_render.mjs` renders every view without error.
4. The page loads over HTTP with no console errors in light and dark themes.
5. Every figure on screen traces to a named function in `js/calc.js` and a section of
   `docs/CALCULATIONS.md`.
6. A person who has never seen the project can deploy it from `README.md` alone.
