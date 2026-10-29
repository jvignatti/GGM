# GGM Grant Dashboard

Self-contained. Copy this folder anywhere on a Windows box — any drive, any user,
any path with spaces — and it runs. Nothing in it hardcodes a path.

**Needs:** Windows, Python 3.9+, internet on first setup.

---

## The flow

```
  FIRST TIME ONLY
  ---------------
     [ 1-SETUP.bat ]            installs packages + Chromium (~130 MB)
            |
            v
     [ set-password.bat ]       only if setup says credentials are missing
            |
  ==========|===============================================
  EVERY DAY |
            v
     +------+---------------------+
     |                            |
     v                            v
 [ 2-OPEN-DASHBOARD ]     [ 3-UPDATE-DATA ]
   look at the data        scrape the portal  (15-30 min)
     |                            |
     +----------> reload <--------+
                    |
                    v
            you are looking at
              the fresh data

  STUCK?  ->  [ CHECK.bat ]  names the problem and the fix
```

The two daily scripts are independent. Run them in any order, as often as you want.

---

## The five scripts

| Script | Does |
|---|---|
| `1-SETUP.bat` | `pip install -r scraper/requirements.txt`, then `playwright install chromium`, then runs the check |
| `set-password.bat` | Stores the portal login in the **Windows Credential Manager** — never in this folder |
| `2-OPEN-DASHBOARD.bat` | Runs `serve.py` on `127.0.0.1:8010` and opens the browser. Leave the console window open |
| `3-UPDATE-DATA.bat` | Runs `scraper/master_scrape_v2.py`. Drives a visible browser — don't touch it |
| `CHECK.bat` | Pass/fail on Python, packages, Chromium, credentials, inputs, dashboard files. Read-only |

---

## Three things that will bite you

**1. `index.html` cannot be double-clicked.** It loads its data with `fetch()`, and
browsers block `fetch()` on `file://`. No flag or setting changes that. Use
`2-OPEN-DASHBOARD.bat`. (Open it directly and the page says exactly this.)

**2. Don't delete anything in `scraper/`.** Seven files there cannot be
regenerated — two are hand-exported from the portal once or twice a year, two hold
the FY25 rows a normal run carries forward instead of re-scraping. Deleting them
throws no error; it silently produces a dataset missing a year. Listed in
`scraper/HOW-IT-WORKS.md`.

**3. Don't ship this folder via git.** `.gitignore` excludes the datasets, the
xlsx/csv inputs and the manifest, so a clone is *not* a runnable folder. Hand it
over as a copied folder or a zip.

---

## Troubleshooting

Run `CHECK.bat` first — it names most of these itself.

| Symptom | Fix |
|---|---|
| "Python is not installed, or is not on PATH" | Reinstall from python.org, tick **Add python.exe to PATH** |
| Setup fails during pip | No internet or a proxy is blocking it — the pip output says which |
| "Credentials not found. Run keyring setup first." | `set-password.bat` |
| Logs in, then every grant fails | Password changed or account locked. Log in manually in a browser, then `set-password.bat` |
| "This page was opened directly from disk" | You double-clicked `index.html`. Use `2-OPEN-DASHBOARD.bat` |
| Dashboard shows an old date | The last run didn't finish. Re-run `3-UPDATE-DATA.bat` |
| Fonts wrong, or PDF/Word export dead | `vendor/` is incomplete — copy the whole folder |

A failed run publishes nothing, so the dashboard keeps serving the last good
dataset. Re-running is always safe.

F12 → Network shows which of the page's two requests failed.

---

## Layout

```
START-HERE.md · READ ME FIRST.txt     this, and the short version
1-SETUP · set-password · CHECK        setup and diagnostics
2-OPEN-DASHBOARD · 3-UPDATE-DATA      daily use
serve.py                              local web server

index.html                            the dashboard
data-manifest.json                    points at the current dataset
grants_data_YYYY-MM-DD.json           the data (~7 MB); newest 5 kept
vendor/                               fonts + PDF/Word export libs, all local

scraper/
  master_scrape_v2.py                 the scraper
  check_setup.py · set_credentials.py · requirements.txt
  HOW-IT-WORKS.md                     internals, tuning, moving to a web server
  + the inputs the scraper cannot regenerate
```

**Internals, settings, and how to move this to a real web server:**
`scraper/HOW-IT-WORKS.md`

---

## `coming-next/` — preview, not for deployment

A copy of the next version: the rewritten scraper and the new modular dashboard,
included **for review only**. It changes nothing about how this folder runs.

With `2-OPEN-DASHBOARD.bat` running, it's at
`http://127.0.0.1:8010/coming-next/dashboard/index.html` — it ships its own data,
so it renders with no setup.

Start at `coming-next/README.md`. Deployment for it is still being worked out, so
ignore any deployment steps inside that folder.

---

This folder holds real Vermont grant financial data. No passwords — those live in
the Credential Manager, per machine — but treat the folder as sensitive and don't
put it anywhere publicly reachable without authorization in front of it.
