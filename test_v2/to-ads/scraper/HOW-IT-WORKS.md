# How it works

Internals for whoever has to change, debug, or redeploy this. For day-to-day use
see `START-HERE.md` one folder up.

---

## Why the folder is portable

`master_scrape_v2.py` contains **no absolute paths**. Everything resolves from
`Path(__file__).parent`, and the one line that used to assume a machine layout is
now folder-relative:

```python
SCRIPTS_DIR = Path(__file__).parent      # <folder>/scraper
DEPLOY_DIR  = SCRIPTS_DIR.parent         # <folder>          — was: .parent / "GGM" / "GGM" / "test_v2"
```

Every `.bat` opens with `cd /d "%~dp0"` — its own directory. Nothing anywhere names
a drive letter, a user name, or a machine name. Rename the folder, move it to `D:\`,
put it on a share: it still works.

`CHECK.bat` prints the resolved deploy target. If that ever shows a path outside
this folder, `DEPLOY_DIR` was edited.

---

## How the dashboard finds its data

On load `index.html` makes exactly two requests, both relative to its own location:

1. `GET ./data-manifest.json`
2. `GET ./` + whatever `current` names in that manifest

```json
{
  "current": "grants_data_2026-08-14.json",
  "generated": "2026-08-14T09:56:10.044991",
  "records": 11054
}
```

Three consequences:

- **No path is hardcoded.** Both URLs are relative, so the same folder works on a
  laptop, a share, or behind a reverse proxy with nothing edited.
- **The data filename appears nowhere in `index.html`.** Dashboard and dataset are
  replaced independently.
- **The filename carries its date**, so every refresh is a new URL and no browser or
  CDN can serve stale financial figures. The manifest itself is sent and fetched
  `no-store`.

### Publish safety

Step 3 of the scraper writes the dated file under a `.tmp` name, moves it into place
with an atomic `os.replace`, and writes the manifest **last** — so a reader can never
fetch a manifest pointing at a half-written 8 MB file. Nothing is ever copied or
renamed by hand.

It keeps the newest `KEEP_VERSIONS` (5) datasets and deletes older ones. **Rollback**
= edit `current` in the manifest to name an earlier file.

---

## `serve.py`

`index.html` loads its data with `fetch()`, which every browser blocks on `file://`.
That is a browser security rule — no flag, no setting, no version of the file gets
around it. Hence a local server rather than a double-click.

- Binds **`127.0.0.1` only** — unreachable from the network.
- First free port from 8010 upward (a leftover window doesn't block a restart).
- `Cache-Control: no-store` on `data-manifest.json`.
- **404s anything under `/scraper/`** — the pipeline sits under the served root and
  has no reason to be browsable.

---

## Settings worth knowing

At the top of `master_scrape_v2.py`:

| Setting | Default | Notes |
|---|---|---|
| `RUN_MODE` | `"LIST"` | `LIST` = 58 current FY26 grants, FY25 carried forward from the CSVs. `FULL` = all ~114 from `list_to_work_allhistoric.xlsx`, much slower |
| `DEPLOY_DIR` | `SCRIPTS_DIR.parent` | Where the dashboard is served from |
| `KEEP_VERSIONS` | `5` | Dated datasets retained |
| `HEADLESS` | `False` | The portal behaves badly headless — leave it visible |
| `CONCURRENCY` | `4` | Tabs during the grant scrape |

⚠ **`LIST` mode assumes FY25 rows already exist in `Grants_Invoices.csv` and
`Grants_QTR.csv`.** If those are ever emptied or deleted, run `FULL` once or FY25
silently disappears from the dataset.

---

## Files the scraper cannot regenerate

Deleting any of these produces **no error** — just a quietly smaller dataset.

| File | Where it comes from |
|---|---|
| `Grant Summary.csv` | Exported from the portal by hand, 1–2×/year |
| `Indirect Cost.csv` | Same |
| `Grants_Invoices.csv` | Holds the FY25 rows a `LIST` run carries forward |
| `Grants_QTR.csv` | Same |
| `old_gears_data.json` | Legacy FY19–FY24 data. Read-only, never modified |
| `list_to_work.xlsx` | The 58 FY26 grants + landing page URLs (`LIST` mode) |
| `list_to_work_allhistoric.xlsx` | ~114 FY25+FY26 grants (`FULL` mode) |

`SHSO Financial Report.xlsx` and `Supervisors Report.xlsx` are seed copies — Step 1
overwrites them on every run. They ship only so a first run with a failed export
still merges something.

---

## What a run actually does

```
STEP 1  log in, export 8 xlsx reports from the portal        (sync Playwright)
STEP 2  scrape each grant's invoices + QTRs -> 2 CSVs        (async, 4 tabs, 2 retries)
        grants that fail after retries carry forward their previous rows
STEP 3  merge everything -> grants_data.json
        + merge old_gears_data.json (legacy; new GEARS wins on conflict)
        + publish: dated file + manifest into DEPLOY_DIR
```

Credentials come from the Windows Credential Manager via `keyring`, service name
`grants.vermont.gov`. **No password is ever written into this folder** — that is what
keeps the folder safe to copy or hand to someone else.

---

## Moving to a real web server

Copy `index.html`, `data-manifest.json`, the current `grants_data_*.json` and
`vendor/` into the served directory. Then point `DEPLOY_DIR` at it — one line,
nothing else in the scraper or in `index.html` changes. If the directory doesn't
exist the scraper warns and skips publishing rather than failing the run.

**Do not serve `scraper/`.**

### Recommended server config

| Setting | Value | Why |
|---|---|---|
| Directory listing | Disabled | Stops enumeration of the data files |
| `Cache-Control` on `data-manifest.json` | `no-store` | The pointer must always be fresh |
| `Cache-Control` on `grants_data_*.json` | `private, max-age=3600` | Safe — the filename changes each refresh |
| `X-Robots-Tag` | `noindex, nofollow` | Keeps the dataset out of search engines |
| gzip / brotli on `.json` | Enabled | The dataset compresses very well |

⚠ The dataset is a **static asset**. Page-level SSO does not protect it — the server
must enforce authorization on the whole directory. See `test_v2/docs/SSO-INTEGRATION.md`
and `test_v2/docs/AUDIT.md` in the source repo.

---

## Git does not ship this folder

`.gitignore` excludes `grants_data*.json`, `old_gears_data*.json`,
`data-manifest.json`, `*.xlsx`, `*.csv`. Git tracks the code and docs only, so
**a clone is not a runnable folder.** Hand it over as a copied folder or a zip.

---

## Source

Built from `SHSO/scripts/master_scrape_v2.py` (untouched there — it still deploys to
`test_v2/`). Deeper reference in the repo: `test_v2/docs/SCRAPER-TECHNICAL.md`,
`DASHBOARD-TECHNICAL.md`, `DEPLOYMENT.md`.
