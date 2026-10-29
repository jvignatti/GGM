# GGM Dashboard

A read-only web dashboard for Vermont SHSO grant management, plus the scraper that
feeds it. Everything needed to run the system is inside this folder.

This file is written for whoever deploys and inspects this folder. It assumes no
prior knowledge of the project.

---

## What this is

Vermont's SHSO grant portal (GEARS) can show one document at a time. It cannot show
a grant's budget as it changes, cannot aggregate spending across a programme, and
cannot show how long anything took. Answering an ordinary question — *is this
grantee spending on schedule?* — means opening dozens of pages and copying figures
by hand.

This dashboard replaces that. A scraper reads the portal a few times a day and
writes one data file; the dashboard renders it as a single page with every figure
traceable back to the portal record it came from.

**It is read-only.** It never writes to the portal, never submits a form, never
changes a grant. It reads and displays.

---

## Layout

```
dashboard/
├── README.md            this file
├── CHANGELOG.md         every change to this folder, with verification steps
├── check_paths.py       handoff guard - fails if any path is machine-specific
├── index.html           the dashboard itself
├── context/             design and architecture documents
├── docs/                how every number on screen is calculated
├── data/                the data file the dashboard reads
└── scripts/             the scraper that produces the data file
```

---

## Requirements

| Need | Why |
|---|---|
| Python 3.11+ | Runs the scraper |
| A static web server | Serves `index.html` and `data/` over HTTP |
| Chrome or Chromium | The scraper drives a real browser; the portal needs one |
| A GEARS service account | The scraper signs in as itself, unattended |

The dashboard is plain HTML, CSS and JavaScript. There is no build step, no package
install, and no framework. Serving this folder over HTTP is enough to run it.

---

## The service account

The scraper signs in to the portal using a dedicated account. **Its credentials are
never stored in this folder.** They are read at runtime from the operating system's
credential store (keyring). If the lookup fails, the scraper stops and reports the
failure; it never prompts, never falls back to a default, and never writes the
credential anywhere.

Two conditions must hold for unattended operation:

1. The account has read access to the SHSO grant documents.
2. **The account has no multi-factor or verification step.** An unattended process
   cannot answer a login challenge. If the account is enrolled in MFA, every
   scheduled run will fail at sign-in. This must be waived for the service account
   before scheduling begins.

---

## Deploying

1. Copy this folder to the server.
2. Serve it over HTTP. The dashboard is `index.html`; `data/` must be reachable from
   the same origin.
3. Store the service account credentials in the server's keyring.
4. Schedule the scraper (see `scripts/`). It is designed to run every 90 minutes,
   six times a day.

### Access control

`data/` holds Vermont subrecipient financial records. **Authorization must be
enforced on the whole directory, not only on the dashboard page.** The data file is
a static asset: anyone who can reach its URL can download it, whether or not they
can open the dashboard. Protecting `index.html` alone leaves the data exposed.

---

## Running the scraper

The scraper is designed to be cheap to run often. On each run it compares the
portal's status report against the last run and fetches only what changed. A typical
run finds a handful of changed documents out of well over a thousand and skips the
rest, which is what makes a 90-minute cadence practical.

If nothing changed, it stops without fetching anything.

---

## Verifying this folder before deployment

```
python check_paths.py
```

Exit code 0 means every path in this folder is relative and the folder will work
wherever it is unpacked. Exit code 1 lists what must be fixed first.

---

## Where the numbers come from

Every calculation the dashboard performs — how spending is summed, how timeliness is
scored, which figures are excluded and why — is documented in `docs/`. No number
appears on screen without a written explanation of how it was derived.
