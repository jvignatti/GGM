# GGM decision register

Every rule that changes what GGM reads, computes, shows or publishes is recorded here before it is
built: number, date, who decided, the evidence, and where it lives in the code. Code comments cite
the number. D-1 to D-25 are in `API-SPEC-2026-10-28.md`; this register continues from D-26.

Status: **Approved** (decided by the operator) · **Pending** (proposed, not yet decided).

---

## D-26 · Never invent figures or values
- **Date / by:** 2026-12-02, JC · **Approved**
- **Rule:** a figure, date, link or parent grant is shown only when GEARS records it. When the data does
  not say it clearly, it is flagged for review with the facts that are known, never filled with a guess.
- **Evidence:** Overview invented a 7th-of-month due date (G-08); funding sources were spread pro-rata
  on amendments (G-02); reports were assigned to grants by number and by elimination (G-05).
- **Code:** `grant_money`, `build_compliance`, `GGM.rules.apply` (settings.js), overview.html.

## D-27 · Reports are linked to grants only through GEARS
- **Date / by:** 2026-12-02, JC · **Approved**
- **Rule:** an invoice or QTR belongs to a grant only when the grant's side panel lists it or the document
  carries the grant number (any number the grant has had). Unlinked reports are listed as "parent unknown"
  with their candidate grants; their period is not called late. A run re-reads the candidate grants' side
  panels when a report has no link.
- **Evidence:** 30 reports (27 QTR5) had no link because the grant page was read before they were created
  (e.g. Hardwick GR2013: page read 2026-11-08, QTR5 created 2026-11-24). Re-reading 32 grant pages linked
  all 30 (2026-12-02 16:21).
- **Code:** `build_compliance`, `unlinked_reports`, `parent_candidates`, `refresh_parent_panels`.

## D-28 · Spent = federal share on the grant's submitted invoices
- **Date / by:** 2026-12-02, JC · **Approved**
- **Rule:** claimed/spent comes from the grant's submitted invoices (not In Process / Modifications
  Required). The SHSO Financial Report is a cross-check; its figure is used only where GEARS blocks the
  invoices, labelled. Disagreements are flagged with both figures.
- **Evidence:** GR2030: Financial Report $240,214.17 (402 line under NH26402-122 and -123, each at 2x) vs
  12 paid invoices $120,327.87. Same doubling on GR2000, GR2014, GR2022-1. 88 of 100 grants agree exactly.
- **Code:** `grant_money` (`claimed`, `flags`).

## D-29 · Match is its own amount and KPI
- **Date / by:** 2026-12-02, JC · **Approved**
- **Rule:** show match committed (agreement), match provided (what the grantee reported on invoices) and
  total project (federal + match). Match is never added to the federal award or to spent.
- **Evidence:** EE match provided = CashMatch + InKindMatch (= Financial Report match on 47 of 48 EE
  grants); EE MatchAmt = required 25 % of the claim; EDUC/TRCC provided = HardMatch + SoftMatch. Agreement
  federal + match = total project on 146 grants (Bennington GR1992 flagged).
- **Code:** `MONEY_FIELDS`, `MATCH_PROVIDED`, `MATCH_REQUIRED`, `grant_money`.

## D-30 · Agreement files by agreement type, by name only
- **Date / by:** 2026-12-02, JC · **Approved**
- **Rule:** GR → "Grant Agreement" (+ "Grant Amendment"); MU → "MOU" (+ "MOU Amendment"); LU agreements are
  internal, no GEARS document expected. Never "the first file on the page".
- **Evidence:** operator instruction; the old rule could label any attachment as the agreement (G-11).
- **Code:** `parse_form_links`, `_verified_links`.

## D-31 · One script, run on demand, the same way every time
- **Date / by:** 2026-12-02, JC · **Approved**
- **Rule:** `master_scrape_v3.py` is the single entry point. With no base it builds one (first full run);
  afterwards every run checks GEARS for all changes and re-checks every inconsistency. No Windows scheduled
  task on this computer. No separate one-off commands for steps that belong in the run.
- **Evidence:** operator instruction; `--link-parents` was added as a separate command (to be folded in).

## D-32 · Run log and traceability live in the project folder
- **Date / by:** 2026-12-02, JC · **Approved** (revised 2026-12-04)
- **Rule:** every run writes a record: operator, start/end, GEARS pages read by type, documents pulled,
  links changed, inconsistencies found, published file, result. Each published dataset carries its run id.
  No commit is required to run or publish, and no git, tool or session identifier is recorded anywhere
  (operator's golden rule: no commits dependency, no fingerprint).
- **Location:** `v3/data/runs/` (git-ignored with the rest of `data/`: it names documents and organizations).

## D-33 · Insurance re-check: every organization monthly, near expiry daily
- **Date / by:** 2026-12-02 / revised 2026-12-04, JC · **Approved**
- **Rule:** inside the one run: every organization is re-read once a month (just in case); an organization
  with a policy expiring in 45 days or fewer, or expired, is re-read once a day. A new organization is read
  once when it first appears. Denied-only and VLCT organizations follow the 2026-11-30 rules. (Replaces the
  Friday rule proposed 2026-12-02.)
- **Replaces:** one organization per run when its last check is 7 or more days old (`_refresh_orgs`).

## D-34 · Blocked documents are retried until GEARS unblocks them
- **Date / by:** 2026-12-02, JC · **Approved** (frequency set 2026-12-04: every run)
- **Rule:** a document whose Modification Summary GEARS errors on is retried until it reads; it is never
  dropped. Denied applications are never retried (confirmed 2026-12-04).
- **Frequency (2026-12-04, JC "fix the issues"):** every blocked document is retried on every run
  (`BLOCKED_RETRY_DAYS = 0`). The weekly wait showed documents GEARS had already cleared as blocked:
  TRCC-INV-Jun-2026-VDH-00230 failed at 02:01, read fine by evening, and would have waited until Dec 11.
  Cost: about 10 s per blocked document per run.

## D-35 · GEARS login completed on the operator's instruction
- **Date / by:** 2026-12-02, JC · **Approved**
- **Rule:** the login may be completed on the operator's instruction (credentials pre-filled from the
  operator's keyring, Log In clicked). Any extra verification step GEARS asks for is done by the operator;
  when one is needed, the run records it and the dashboard shows a notice (D-36). Replaces the launcher's
  "the human clicks Log In" rule (`session_launch.py`).
- **Evidence:** operator instruction 2026-12-02; first used 2026-12-02 16:20.

## D-36 · Dashboard notice when GEARS asks for extra verification
- **Date / by:** 2026-12-04, JC · **Approved** (not built yet)
- **Rule:** when a login needs an extra verification step, the run records it and the dashboard shows a
  notice so the operator completes it.

---

## Build status (2026-12-04)
- **Built:** D-26..D-30, D-31 (no options = first full run or the update run; separate commands kept as
  maintenance options), D-32 (`v3/data/runs/<run id>.json` + `runs.log`, dataset `run_id`), D-33, D-35.
- **D-34 set 2026-12-04:** every blocked document is retried on every run (weekly wait dropped the same day; no
  per-run cap). First check 2026-12-04: 41 retried, all 41 still blocked by the GEARS error (FY2025 VDH,
  Milton, RCPS invoices mostly). The update run now saves progress every 25 documents.
- **Pending:** D-36 dashboard
  notice for an extra verification step (not built: the run cannot yet tell a verification page apart
  from a login page).
- **Operator decisions still open** (review 2026-12-04): due date from invoice number vs recorded period;
  Grantee Score handling of $0-spent past grants; default fiscal year; Signal "clean bonus".
