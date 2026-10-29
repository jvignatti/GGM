# Coming next — for review

> **Not deployable. Do not follow any deployment steps you find in here.**
> This is a preview of the next version, included so it can be looked at and
> argued with. Deployment is still being worked out separately.
>
> `dashboard/README.md` carries a "Deploying" section from when that folder was
> written standalone. **It is out of date in this context — ignore it.**

The thing in daily use is the folder above this one. Nothing here replaces it yet.

---

## What's in here

```
dashboard/     the new index — modular, its own data, runnable
scraper/       master_scrape_v3.py + the audit and design docs behind it
```

---

## Looking at it

The server started by `2-OPEN-DASHBOARD.bat` (one folder up) already serves this.
With it running, open:

```
http://127.0.0.1:8010/coming-next/dashboard/index.html
```

It ships its own dataset — 16,518 records generated 2026-08-26, against 11,054 in
the current one — so it renders without any setup.

`scraper/` is deliberately **not** reachable over that server, same as the current
scraper folder. Read those files from disk.

---

## The script: what changes

`master_scrape_v3.py` replaces the Python-plus-Excel pipeline. Four differences
that matter for review:

**1. It never logs in.** It attaches over CDP to a browser the operator has already
signed into (`127.0.0.1:9222`) and aborts if no session is there. The current v2
script signs in itself using stored credentials. The service account has a
verification step that must never be scripted, and this is the answer to that —
but it also means **v3 cannot run unattended the way v2 can**. That trade is the
main thing to have an opinion about.

**2. It fetches only what changed.** It diffs the Application Status Report and
stops if nothing moved; otherwise it routes by change type — an invoice change
pulls the AOT invoices report, a contacts-only change pulls *nothing* because the
report already carries the value. Proven live on 2026-08-26: **1,712 documents
scanned, 11 needed attention, 1,701 skipped.** That is what makes a 3–4×/day
cadence practical where v2 is a 15–30 minute full sweep.

**3. Excel is gone.** Every report is scraped from the rendered HTML grid instead
of exported. This also fixes a real corruption: Excel export strips the leading
zero from Vermont ZIP codes (`05641` → `5641`).

**4. No hardcoded vendor field names.** It reads the portal's rendered column
labels and fails loudly when one is missing, rather than falling back to a
different figure. The current script hardcodes aliases that differ per grant type —
`lblApvTotal` for EDUC, `lblApvProgramTotal` for EE, `lblFedTotalApr` for DRE — and
reading the wrong one returns the *requested* figure instead of the approved one,
silently.

### Stage status

| Stage | Does | Status |
|---|---|---|
| A | Scrapes 7 ReportBuilder grids + CustomSearch. Excel eliminated | ✅ |
| B | Register — 177 documents with landing URL, Document GUID, org GUID | ✅ |
| C | Register diff on Document GUID; a GUID whose grant number changed **is** an amendment | ✅ |
| C2 | Change feed — the primary driver | ✅ |
| D | Budgets + IC, label-driven | ✅ |
| E | *eliminated* — the AOT reports already carry document links | — |
| F | FR forms. Exists as a probe; **not folded in, not driven by C2** | ⚠ |
| G | Normalise → merge → publish behind a success gate | ✅ |

Full evidence in `scraper/docs/SCRAPER-AUDIT-2026-08-25.md` (F-1…F-72, D-1…D-18);
handoff summary in `scraper/docs/STATE-2026-08-26.md`.

---

## The index: what changes

One 168 KB HTML file becomes `index.html` + 2 stylesheets + 6 modules + 6 views
(~138 KB of JS/CSS, no build step, no framework, ES modules loaded natively).

Six sections instead of one long page:

| Section | Group | What it answers |
|---|---|---|
| Overview | Programme | Where the programme stands |
| Grants | Programme | The grant table |
| Processing | Analysis | How long things actually take |
| Punctuality | Analysis | Submission lag against period end |
| Attention | Action | What needs doing now |
| How it runs | Reference | The pipeline itself, drawn |

Also new: light/dark theme, an archive chip separating closed grants from current
totals, and `docs/CALCULATIONS.md` — every number on screen with a written
derivation.

`Processing` and `Punctuality` are the two that did not exist before in any form.
Punctuality scores retroactively from data on disk, so its numbers move as history
fills in — worth understanding before trusting a trend.

---

## Known-open — read before forming a view

- **Stage F is not built.** FR forms are where current budgets actually live; the
  landing page never reflects an amendment.
- **`awaiting_payment` is keyed wrongly** — uses "has a PC signature"; should be
  status ≥ *Program Administrator In Review* (D-18).
- **34 invoices** timed out of the FR catch-up and are not in the shipped dataset.
- **GUID migration not done.** The grant number mutates on signature and again on
  amendment, and has already broken five separate joins. Everything should key on
  Document GUID before the FY2027 cohort signs — 63 documents changing identity at
  once.
- **No IC staleness indicator** — the vendor's per-grant `Last Saved` is not
  surfaced, so an approved rate and a four-month-old one look identical.

---

## What this folder does not answer

How it gets deployed, how the CDP session is kept alive on a service machine, and
whether v3 runs beside v2 or replaces it. Open.

Portability was checked — `dashboard/check_paths.py` passes on this copy, so no
path in it points at a specific machine.
