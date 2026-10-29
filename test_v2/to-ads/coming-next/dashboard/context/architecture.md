# Architecture

How this system is put together, and the rules it must never break.

---

## Shape

Two halves that share one file and nothing else.

```
  GEARS portal  ──scrape──>  scripts/  ──writes──>  data/*.json  ──reads──>  index.html
   (read-only)                                      (the contract)
```

The scraper never knows the dashboard exists. The dashboard never knows the scraper
exists. The data file is the entire interface between them. Either can be replaced
without touching the other, provided the file keeps its shape.

| Layer | Technology | Role |
|---|---|---|
| Source | GEARS grant portal | System of record. Read-only to us. |
| Scraper | Python + a real browser | Reads the portal, writes the data file |
| Data | One JSON file per run | The contract between halves |
| Dashboard | Plain HTML, CSS, ES modules | Renders the data file |
| Serving | Any static HTTP server | No application server; no server-side rendering |

There is no database, no build step, no framework, and no runtime dependency on any
external service.

---

## Boundaries

| Folder | Owns | Must not |
|---|---|---|
| `scripts/` | Reading the portal, writing `data/` | Contain credentials; render anything |
| `data/` | The published dataset | Be edited by hand |
| `index.html`, `js/`, `css/` | Rendering | Fetch from anywhere but `data/` |
| `docs/` | Explaining every calculation | Contain code |
| `context/` | Design decisions | Contain data |

---

## Invariants

Hard rules. Each was learned by breaking it. A change that violates one of these is
wrong even if it passes every test.

### INV-1 — No credential appears in this folder, ever

The service account's credentials are read at runtime from the operating system
keyring. They are never written to a file, never passed on a command line, never
logged, and never committed. If the keyring lookup fails the scraper aborts and
says so. It must never prompt interactively, never fall back to a default, and never
write what it retrieved to disk.

### INV-2 — Every path is relative to this folder

No drive letters, no home directories, no absolute paths, no hardcoded hostnames.
The folder is unpacked and copied to machines nobody has seen. `check_paths.py`
enforces this and must pass before any handover.

### INV-3 — Merge, never replace

Every writer unions its output onto what already exists, keyed on a stable
identifier. A partial run must add rows, never shrink a dataset. A run that fails
halfway must leave the previous data intact.

*This was violated twice in one night and cost data both times.*

### INV-4 — Publishing is gated

The data file is written on every run, but the manifest that tells the dashboard
which file to read is updated **only** when every stage that ran succeeded. A failed
run therefore leaves the dashboard showing the last good dataset with an obviously
stale timestamp — which is how an operator notices a failure. Silently publishing
partial data is worse than publishing nothing.

### INV-5 — The change snapshot advances only after a successful publish

The scraper decides what to fetch by comparing against the previous run's snapshot.
If the snapshot advances after a failed run, the changes that run never processed
are skipped forever. Advance it last, or not at all.

### INV-6 — Status history is fetched one document at a time

The portal's status-history page carries no document identifier. It resolves against
whichever document the session currently has open. Two concurrent workers would
interleave *set-context* and *read-history* and silently return one document's
history labelled as another's — wrong data, no error. This one fetch cannot be
parallelised, and every fetched page is validated against the document that was
requested before it is recorded.

### INV-7 — No hardcoded vendor field mappings

The portal renames and re-labels its own fields, and the same figure is labelled
differently per grant type. Read the rendered column labels and map from those. When
an expected label is missing, fail loudly. **Never fall back to a different figure** —
a wrong number that looks right is the most expensive failure this system can produce.

### INV-8 — Financial figures sum every matching row

A grant may have several financial rows, one per programme area. Taking the first
match silently under-reports. Always collect all matching rows and sum them.

### INV-9 — The grant number is not a join key

The portal changes a grant's number when the grant is signed, and changes it again
when it is amended. The document's GUID is stable across both and is the only safe
key. Joining on the grant number has broken five separate things.

### INV-10 — The dashboard never writes

It renders the data file and links back to the portal. It does not edit, submit, or
persist anything. Any future need to record human judgement must go to a separate
store that the scraper never touches — the two must never mix.

---

## Data flow, per run

```
read status report  ->  diff against last snapshot
                        |
                        nothing changed?  -> stop, fetch nothing
                        |
                        route by what changed:
                          contacts        -> no fetch; the report already carries it
                          invoice         -> fetch invoice documents
                          progress report -> fetch report documents
                          grant status    -> fetch grant documents
                        |
                     fetch only those documents
                        -> merge (INV-3)
                        -> verify
                        -> publish, gated (INV-4)
                        -> advance snapshot (INV-5)
```

Fetching only what changed is what makes a 90-minute cadence affordable: a typical
run finds a handful of changed documents among well over a thousand.

---

## Failure model

| Failure | Behaviour |
|---|---|
| Keyring lookup fails | Abort before any network call; report clearly |
| Sign-in rejected | Abort; do not retry in a loop; report clearly |
| Session lost mid-run | Stop after a small number of consecutive failures; keep completed work |
| A document 404s | Record the failure, continue, report the count |
| Any stage fails | Write data, do **not** update the manifest (INV-4), do **not** advance the snapshot (INV-5) |

The consistent principle: fail loudly and leave the last good state in place. A
stale dashboard is a visible problem. A silently wrong dashboard is not.
