# v3 Pipeline Design

Decided with the user on 2026-08-25. Supersedes the multi-script arrangement
(`master_scrape_v2.py` + `grants_full_scrape.py` + `scrape_financial.py`).

---

## 1. Operating target

| | |
|---|---|
| Cadence | **3–4 times per day, Monday–Friday** |
| Goal | behave like an API — the dashboard always shows current data |
| Deliverable | one script, one run, producing the JSON that feeds the dashboard |

The annual grant cycle is a *process*, but **the events inside it are not batched**:
final signature timing varies per grantee (some sign quickly, others are delayed),
amendments land individually, and FY2027 grants receive their `GR`/`LU`/`MU`
numbers as each is executed. The pipeline therefore cannot assume an annual
cadence for anything — it detects on every run and acts only when something moved.

## 2. D-6 · One script, not one entry point

**User decision, 2026-08-25.** `scrape_financial.py` was a test. Everything
compacts into a single script that harvests the metadata and writes the JSON.

Recorded tradeoff: the merged file is roughly 1,900 lines against `master_scrape_v2.py`'s
current 648. Accepted deliberately — the user does not want multiple scripts to
keep in sync. Mitigation is organisational, not structural: hard section banners
per stage, each stage a named function with its own artifact, no cross-stage
globals beyond the config block.

## 3. D-7 · One browser, one login  ⚠ has a blocker

**Observed:** the current pipeline **logs in twice** — `run_exports()` launches a
browser, logs in at `BASE_URL`, runs the 8 reports and closes it; then
`run_scrape_async()` launches a second browser and logs in again at `LOGIN_URL`.

**User requirement:**
- **Step 1 (exports) must stay strictly sequential — one form at a time.** The
  vendor misbehaves when multiple forms/exports are driven at once. No workarounds
  are to be attempted here.
- After the last report, **keep the browser open** and start Step 2 in it.

**⚠ Blocker:** Step 1 uses the Playwright **sync** API; Step 2 uses the **async**
API. A browser launched under `sync_playwright()` cannot be handed to
`async_playwright()`. They are separate drivers.

**Resolution:** convert Step 1 to the async API but execute it **serially** — one
page, `await` each report in order. Behaviour on the vendor side is identical to
today (strictly one form at a time), and the browser and session then carry
straight into Step 2, which raises concurrency on the same context.

```
launch browser (async)  ->  login ONCE
  Stage A  exports         1 page, serial          <- vendor constraint
  Stage B  register        1 page, ~5 loads        <- the change detector
  Stage C  budget/IC       only if Stage B saw a change
  Stage D  invoices + QTR  CONCURRENCY pages
  Stage E  FR forms        CONCURRENCY pages, incremental
close browser
  Stage F  normalise -> canonical schema           offline
  Stage G  merge -> grants_data.json -> publish    offline
```

One context serves every stage; it needs `accept_downloads=True` for Stage A,
which is harmless for the rest.

## 4. Tuning targets (to be measured, not assumed)

```
PAGE_TIMEOUT = 25_000     # down from 45_000
NAV_PAUSE    = 3.0        # unchanged
CONCURRENCY  = 5          # up from 4
```

At `CONCURRENCY=5` with `NAV_PAUSE=3.0` the ceiling is ~1.7 page-loads/sec, which
is modest. Two things to watch once running:

- **Lower `PAGE_TIMEOUT` trades hard failures for retries.** The existing retry
  path (2 attempts, then carry forward the previous row) means a timeout degrades
  into *stale data that looks fresh* rather than an error. At 3–4 runs/day the next
  run recovers it, but the carry-forward must be reported per run, not silent.
- **Stage A is exempt from `CONCURRENCY`** by the vendor constraint above. It stays
  serial regardless of the setting.

## 5. Incremental rules

| Stage | Refetch when |
|---|---|
| C — budget/IC | the register diff shows a new GUID, a rename (= amendment), or a status change |
| E — FR forms | invoice not in prior output, **or** type-mapped PC signature date empty, **or** invoice status moved backwards |

PC signature date alias by type: `PCSigDate` (EDUC/TRCC/EE), `lblPCSigDate` (DRE).
See F-42.

## 6. Open item — publish gating (carried, not yet agreed)

Today a partial run still publishes: an export that fails is only printed, the
merge reads whatever stale file is on disk, and `publish()` writes a **new dated
file and manifest regardless** (F-7). The dashboard then shows old numbers under
today's date, with nothing on screen indicating it.

At 3–4 runs per day this matters more, not less: a silent failure at 09:00 is
served as current until 13:00. Proposal is to record per-stage success and skip
only the *publish* step when a stage that ran did not succeed, leaving the previous
good dataset in place. Not yet agreed — carried into implementation for a decision.
