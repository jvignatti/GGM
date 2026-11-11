# GGM v3

Single home for the whole system: the scrapers, the data they produce, and the
dashboard that reads it. Previous versions kept these in three unrelated places
(`scripts/` outside the repo, `index.html` at the repo root, `test_v2/` for the
served build), which is why a data file could be four months stale without
anything noticing.

**Status (2026-11-11):** deep pass complete (160 documents detail-blocked by a GEARS vendor error, kept with their history); baseline written, cycles run by hand; one merged dashboard (`index.html` + `views/`), audited 2026-11-11 (`docs/AUDIT-2026-11-11.md`: 149 tests, 54/54 dashboard checks). **Read `docs/STATE-2026-11-03.md` first**: decisions, pending work, safety rules. Serve the dashboard **from this folder**: `py -m http.server 8765 --bind 127.0.0.1`.

## Layout

```
v3/
├── README.md            this file
├── docs/                reference + audit trail
│   ├── SCRAPER-AUDIT-2026-08-25.md   live-portal audit, F-1..F-51 / D-1..D-8
│   ├── PIPELINE-DESIGN.md            cadence, one-script/one-login design
│   ├── BUILD-PLAN.md                 stages A-G, what each must do
│   ├── PORTAL-DOM-MAP.md             verified DOM contracts for grants.vermont.gov
│   └── DATA-SOURCES.md               every input, whether it is used, and by what
├── scripts/
│   └── master_scrape_v3.py           the single pipeline script (Stage A in progress)
└── data/                (empty) generated data — git-ignored, never committed
```

## Ground rules carried into v3

1. **Data is never committed.** `.gitignore` at the repo root blocks
   `grants_data*.json`, `*.xlsx`, `*.csv` and the probe dumps. The dataset holds
   subrecipient financials, contact details, FEIN/DUNS and vendor identifiers.
2. **One change at a time.** Nothing in the existing pipeline is modified until
   the change has been described, agreed, and can be reverted on its own.
3. **The portal is read-only.** Audit sessions navigate and read. They do not
   submit forms, save, or download. Login is performed by the user.
4. **Every finding and decision is written down** in `docs/` before it is acted
   on — see the audit document's Decisions section.

## Where the work stands

Confirmed on live data 2026-08-25, in `docs/SCRAPER-AUDIT-2026-08-25.md`:

- The current-GEARS grant list and all budget figures are **stale since
  2026-04-23** and no step of the pipeline regenerates them (F-2, F-13).
- **7 executed FY2026 amendments** exist in no grant list and no budget source,
  so their spend is measured against a missing budget (F-12).
- The portal's search grid publishes grant number, landing-page URL, document
  GUID, org GUID and project title for **all 177 documents** — an exact match
  against the Excel export, plus five fields the export drops (F-16, F-19, F-20).
  The hand-maintained grant list can therefore be generated.
- The Grant Number **changes identity** when a grant is signed and again when it
  is amended, which breaks it as a join key (F-22, F-23).

Nothing above has been implemented yet.
