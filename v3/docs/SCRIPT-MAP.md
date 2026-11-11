# How the GGM script works — map, 2026-10-31

How the script works **today**, how it will work **after the rebuild**, and where
every piece of information comes from in GEARS. Requirements and decisions:
`API-SPEC-2026-10-28.md`. Diagrams are Mermaid and render in VS Code and GitHub.

---

## 1. Today — what `master_scrape_v3.py` actually does

```mermaid
flowchart TD
    OP([Operator logs in by hand<br/>session_manual.py, CDP :9222]) --> ATTACH[Script attaches to that browser<br/>never logs in itself]

    ATTACH --> A[Stage A · 7 report grids<br/>serial, one at a time]
    ATTACH --> B[Stage B · Application Search<br/>177 grants + GUIDs + URLs]
    ATTACH --> D[Stage D · every grant landing page<br/>budget + indirect cost]

    A --> C2[Stage C2 · compare Application Status Report<br/>with last snapshot → change_plan.json]
    B --> C[Stage C · compare register<br/>GUID kept, number changed = amendment]

    C2 -. plan written, but nothing reads it yet .-> X((unused))

    subgraph OLD["⚠ Still from the OLD pipeline (SHSO/scripts/)"]
      GS[Grant Summary.csv<br/>hand-exported]
      IC[Indirect Cost.csv<br/>hand-exported]
      GI[Grants_Invoices.csv]
      GQ[Grants_QTR.csv]
      FR[Financial_Reimbursement_Detail.csv<br/>from _probe/fr_cdp.py]
      LEG[old_gears_data.json<br/>FY19–FY24 legacy]
    end

    A --> G
    B --> G
    D --> G
    OLD --> G[Stage G · normalise → merge → publish<br/>offline, gated]
    G --> OUT[(v3/grants_data_DATE.json<br/>+ data-manifest.json)]
    OUT --> DASH[v3 dashboard]
```

### Stage by stage, today

| Stage | Reads from GEARS | Writes | State |
|---|---|---|---|
| **A** | 7 ReportBuilder grids: AOT Monitoring/Reporting, AOT Requisitions/Claims/Invoices, SHSO Financial Report, Application Status Report, Status Report, **Organization Details Report** ⚠, Supervisors Report | one CSV each in `v3/data/` | works |
| **B** | Application Search (CustomSearch, 4 pages) | `grant_register.csv` | works |
| **C** | nothing (offline) | `register_changes.json` | works |
| **C2** | — | — | **removed 2026-11-11** (the cycle diffs the reports against `data/snapshots/`; AUDIT-2026-11-11 E10) |
| **D** | — | — | **removed 2026-11-11** (the Modification Summary carries every budget field) |
| **E** | — | — | dropped (the reports carry the URLs) |
| **F** | invoice FR forms | — | **not in the script**: lives in `_probe/fr_cdp.py` |
| **G** | nothing (offline) | the published dataset | works, **but depends on the old pipeline's files** |

---

## 2. After the rebuild — one script, two modes

### Mode 1 · First deep pass (once, ~7 hours, overnight)

Everything in GEARS, once. This becomes the starting memory.

```mermaid
flowchart LR
    S[Login<br/>keyring] --> R[All reports]
    R --> L[Application Search<br/>+ AOT searches<br/>= every document's URL]
    L --> G1[177 grants<br/>Status History + Modification Summary<br/>+ attachment count]
    L --> I1[~1,130 invoices<br/>FR form + Status History<br/>+ attachment count]
    L --> Q1[~400 QTRs<br/>form + Status History]
    L --> O1[~70 organizations<br/>name/address + insurance dates]
    G1 & I1 & Q1 & O1 --> F1[Sensitive-field filter<br/>drops names/rates, UEI, EIN, vendor IDs]
    F1 --> P1[(Publish dataset<br/>+ save snapshots)]
```

### Mode 2 · The 30-minute cycle (07:00–17:00, Mon–Fri)

```mermaid
flowchart TD
    T([Every 30 min]) --> SESS{Session alive?}
    SESS -- no --> STALE[Write status: session expired<br/>dashboard shows banner] --> END([wait for next cycle])
    SESS -- yes --> REP[Read main reports ~1 min<br/>Application Status Report · Status Report<br/>SHSO Financial Report · Supervisors Report<br/>+ Application Search]
    REP --> DIFF{Anything different<br/>from last snapshot?}
    DIFF -- no --> LOG[Log quiet cycle<br/>update 'last updated'] --> END
    DIFF -- yes --> RULES[Apply pull rules per document<br/>see section 3]
    RULES --> URLS[Changed invoices → Requisitions/Claims/Invoices search<br/>Changed QTRs → Monitoring/Reporting search]
    URLS --> PULL[Open only those documents<br/>one at a time, name-checked]
    PULL --> NEWORG{New grantee?}
    NEWORG -- yes --> ORG[Organization page + insurance]
    NEWORG -- no --> MERGE
    ORG --> MERGE[Filter sensitive fields →<br/>merge, never replace]
    MERGE --> CL[Append change_log.jsonl<br/>id · field · old → new · time window]
    CL --> PUB[Publish, only if every step succeeded]
    PUB --> SNAP[Advance snapshots<br/>only after publish succeeds] --> END
```

A quiet cycle costs **about a minute**. Each document that needs opening adds
**about 13 seconds**.

---

## 3. Pull rules — when a document is opened again

The status in the Application Status Report decides everything.

### Invoice

```mermaid
stateDiagram-v2
    [*] --> InProcess: Invoice in Process
    InProcess --> Submitted: OPEN — read FR form, comments, attachments
    Submitted --> PC: Program Coordinator In Review (status only)
    PC --> ModReq: sent back (status only, start 'held by grantee' days)
    ModReq --> Submitted: resubmitted — OPEN again
    PC --> PA: PC → PA = final numbers (status only)
    PA --> AP: Accounts Payable (status only)
    PA --> PC: any step backwards — OPEN again, keep following
    AP --> Paid: Payment Processed — OPEN Status History once
    Paid --> [*]: frozen forever
```

### QTR

`In Process` (nothing) → `Submitted` (**open**) → `In Review` (status only) →
`Modifications Required` (status only, count days) → resubmitted (**open**) →
`Complete` (**open Status History once**, then frozen).

### Grant

| Event | What the script does |
|---|---|
| Any status change | Open its **Status History** (life cycle, time + person) |
| `Agreement Executed` / amendment executed | **Plus** the Modification Summary: budget, agreement amounts |
| Number changed, GUID unchanged | Amendment. Same as above |
| `Delinquent` | Status only, flagged with contacts |
| Start of fiscal-year review | Score Sheet Reports, **once** |

### Organization

Opened when a new grantee appears. Insurance dates are re-read on a schedule, so
the 45 / 30 / 15 / 7-day warnings stay correct.

---

## 4. Source map — every GEARS page and what we take from it

| GEARS source | Kind | What GGM takes | When | One at a time? |
|---|---|---|---|---|
| **Application Status Report** | report | current status of every grant, invoice, QTR; contacts (AO/PD/FO) | every cycle | serial (reports) |
| **Status Report** | report | every step of every grant, days per step | every cycle | serial |
| **SHSO Financial Report** | report | monthly spend per grant | every cycle | serial |
| **Supervisors Report** | report | EE + DRE activity per invoice per funding source | every cycle | serial |
| **Application Search** | search grid | grant list, Document GUID, landing page, org link | every cycle | serial |
| **AOT Requisitions/Claims/Invoices** | report | invoice URLs | only when an invoice changed | serial |
| **AOT Monitoring/Reporting** | report | QTR URLs | only when a QTR changed | serial |
| **Score Sheet Reports** ×3 | report | score, requested vs approved per category | once per review cycle | serial |
| **FAIN Report** | report | fund source code, description, FAIN, CFDA, amount (**vendor IDs dropped**) | once per fiscal year + on new grants | serial |
| **Modification Summary** | page | the whole document: budget, goals, scoring, agreements, FR buckets, QTR numbers + comments | per pull rules | **yes** (session-scoped) |
| **Status History** | page | every step, exact time, person, notes | per pull rules | **yes** (session-scoped) |
| **Attachment Repository** | page | **count only**, never names or files | with each full pull | **yes** (session-scoped) |
| **Organization page** | page | name, phone, address, city, zip | new grantee | no (own URL) |
| **Insurance Information AOT** | page | policy amounts + effective / expiration dates | new grantee + schedule | no (own URL) |
| ~~Organization Details Report~~ | report | **never pulled**: FEIN, DUNS, vendor IDs (operator merges by hand) | — | — |

---

## 5. What's coming — build order

1. **Self-sufficient script.** Remove the Organization Details Report. Generate
   the invoice and QTR lists from the AOT reports. Stop reading anything from the
   old pipeline's folder. Make every path relative.
2. **Sensitive-field filter**, applied as each page is read.
3. **Document readers**: Modification Summary, Status History, attachment count,
   organization page, insurance. Fold `fr_cdp.py` and `hist_cdp.py` in.
4. **Pull rules + change log + timestamps**, wired to `change_plan.json`.
5. **First deep pass** (Mode 1), run overnight once.
6. **30-minute cycle** (Mode 2): session check, status file, then a Windows
   scheduled task for 07:00–17:00 weekdays.
7. **Business rules**: due dates (the 7th, 30-day catch-up after execution,
   amendment freeze, next-day due for sent-back items), insurance tiers, cycle
   times.
8. **New dashboard, built from scratch**: Reporting views + Compliance Center +
   drill-down, Year/Program filters, last-updated + stale/expired notices.

## 6. What's missing or still unknown

| Gap | Why it matters | How it gets closed |
|---|---|---|
| Stage G reads 4 files + FR detail from the old pipeline | v3 silently goes stale if v2 stops running | Build step 1 |
| `Grant Summary.csv` / `Indirect Cost.csv` are hand-exported | a human-kept input, against the "no work list" rule | replaced by the Modification Summary (budget + IC) |
| Absolute paths (`C:\Users\JC\...`) in the script | breaks on the server | Build step 1 |
| Organization Details Report still in Stage A | sensitive data being saved | Build step 1 |
| 34 invoices timed out of the August FR catch-up | gaps in invoice detail | first deep pass covers them |
| 282 new + 19 changed documents since Aug 25 | data is two months behind | first deep pass |
| `awaiting_payment` uses the wrong rule (D-18) | wrong "awaiting payment" totals | Build step 7 (PA or later) |
| Insurance re-check frequency not decided | warnings depend on fresh dates | decide in the build plan (proposal: once a week) |
| County lookup table (city/zip → county) | needed for the map | small static file, built once |
| Server login with the service account | needed for the later server move | after the laptop proof of concept |
| Modification Summary version compare (Version A/B radios) | could give the amendment diff directly | **not explored**; reading only, never submitting |
