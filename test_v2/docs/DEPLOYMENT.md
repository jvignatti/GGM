# Deployment and Operations — GGM Grant Dashboard

**Last updated:** 2026-07-29

---

## 1. The one thing to know first

**The dashboard must be served over HTTP or HTTPS. Double-clicking `index.html` will
not work.**

The page loads its data with `fetch()`, and browsers block `fetch()` on `file://`
URLs for security reasons. There is no workaround and no configuration that changes
this — it is a browser rule, not an application setting. Opening the file directly
produces a clear error message explaining exactly this.

---

## 2. Running it locally

From the folder containing `index.html`:

```bash
python -m http.server 8000
```

Then open <http://localhost:8000>. Stop the server with Ctrl+C.

That is the entire local setup. There is no build step, no npm install, and no
dependencies to fetch — the third-party libraries and fonts are already vendored
into `vendor/`.

---

## 3. Folder contents

```
index.html                     the dashboard — one self-contained file
data-manifest.json             names the current data file
grants_data_YYYY-MM-DD.json    the dataset (~8 MB), one per scraper run
vendor/                        html2pdf, docx, and fonts — all local
  fonts.css
  fonts/                       16 woff2 files
docs/                          documentation (see section 7 — exclude from the server)
```

---

## 4. How data loading works

On load, `index.html` performs exactly two requests, both relative to its own
location:

1. `GET ./data-manifest.json`
2. `GET ./<whatever manifest.current names>`

The manifest looks like:

```json
{
  "current": "grants_data_2026-07-01.json",
  "generated": "2026-07-01T19:29:20.307215",
  "records": 11202
}
```

### Why it is built this way

- **No path is hardcoded.** The URLs are relative, so the same folder works
  unchanged on a laptop, on IIS, or behind a reverse proxy. Nothing needs editing
  when the site moves.
- **The data filename is not in `index.html` at all.** The dashboard and the data
  can therefore be updated independently — replacing one never requires touching
  the other.
- **The filename is dated, so every refresh is a new URL.** This is what prevents a
  browser or CDN from serving yesterday's financial figures from cache. A fixed
  filename would make stale data invisible to the user.

The manifest is fetched with `cache: "no-store"`, so the pointer itself is never
cached.

---

## 5. Refreshing the data

Run the scraper:

```bash
py master_scrape_v2.py
```

Step 3 publishes automatically — it writes the dated JSON and the manifest straight
into the deploy folder. **No file is ever copied or renamed by hand.**

Two safety properties are built into the publish step:

- The data file is staged under a temporary name and moved into place with an atomic
  rename, and the manifest is written **last**. A user therefore can never fetch a
  manifest pointing at a half-written 8 MB file.
- The five most recent dated files are kept and older ones deleted, so the folder
  does not grow without bound. Rolling back means editing `current` in the manifest
  to name an earlier file.

### Pointing the scraper at a different folder

One line, at the top of `master_scrape_v2.py`:

```python
DEPLOY_DIR = SCRIPTS_DIR.parent / "GGM" / "GGM" / "test_v2"
```

Change it to the served directory. Nothing else in the scraper or in `index.html`
needs to change. If the folder does not exist the script warns and skips publishing
rather than failing the run.

Related settings nearby: `KEEP_VERSIONS` (default 5) and `RUN_MODE` (`FULL` or
`LIST` — see `SCRAPER-TECHNICAL.md`).

---

## 6. Server deployment

Copy `index.html`, `data-manifest.json`, the current `grants_data_*.json`, and
`vendor/` to the served directory — or point `DEPLOY_DIR` at it and let the scraper
publish there directly.


### Recommended server configuration

| Setting | Value | Reason |
|---|---|---|
| Directory listing | Disabled | Prevents enumeration of data files |
| `Cache-Control` on `data-manifest.json` | `no-store` | The pointer must always be fresh |
| `Cache-Control` on `grants_data_*.json` | `private, max-age=3600` | Safe — the filename changes each refresh |
| `X-Robots-Tag` | `noindex, nofollow` | Keeps the dataset out of search engines |
| Compression (gzip/brotli) | Enabled for `.json` | The dataset compresses very well |


---

## 7. Do not publish the `DOCUMENTATION/` folder

This folder contains the security audit and the SSO specification, which together
describe exactly what is and is not yet protected. Exclude it from the served
directory, or place it behind the same authorization rule as everything else.

---

## 8. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| "This page was opened directly from disk" | Opened via `file://` | Serve it over HTTP — section 2 |
| "Data manifest could not be read" | `data-manifest.json` missing or not served | Confirm it sits beside `index.html`; check the server can read it |
| "Data manifest is invalid" | `current` is not a plain `.json` filename | Inspect the manifest; re-run the scraper to regenerate it |
| "Data file contains no grants" | Scraper produced an empty dataset | The scraper run failed — check its output before trusting anything |
| Dashboard shows an old date | Manifest not refreshed, or cached | Confirm the scraper's publish step ran; set `Cache-Control: no-store` on the manifest |
| Fonts render as a fallback | `vendor/fonts/` missing | Copy the whole `vendor/` folder, not just the `.js` files |
| PDF or Word export does nothing | `vendor/*.js` missing | Same — the export libraries are local now, not CDN |

Browser DevTools (F12) → Network tab shows exactly which of the two requests failed and why.
