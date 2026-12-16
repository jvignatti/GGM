"""Business rules: when a document is read again, due dates, holds, insurance, compliance lists, money.
GGM only reports these; it changes nothing in GEARS."""
import re
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from .parse import _text, document_key, normalise_number

# ── Pull rules: when a document is opened again ──────────────────────────────
# Invoice / QTR: with the grantee (rank 0) -> nothing to read; reaches SHSO (0 -> 1+) -> read once;
# forward steps -> status only; any step backwards -> read again and keep following until done;
# done -> one Status History read, then frozen.
# Grant: any status change -> Status History; new, executed or renamed -> Status History + the document.
DONE_STATES = {
    "grant": {"Agreement Executed", "Application Denied", "Amendment Request Cancelled"},
    "invoice": {"Payment Processed"},
    "qtr": {"Progress Report Complete"},
}
STATUS_RANK = {
    "invoice": {
        "invoice in process": 0,
        "invoice modifications required": 0,
        "invoice submitted": 1,
        "invoice modifications submitted": 1,
        "program coordinator in review": 2,
        "program administrator in review": 3,
        "accounts payable processing": 4,
        "payment processed": 5,
    },
    "qtr": {
        "progress report in process": 0,
        "progress report modifications required": 0,
        "progress report submitted": 1,
        "progress report modifications submitted": 1,
        "progress report in review": 2,
        "progress report complete": 3,
    },
}


def _rank(kind: str, status: str) -> int:
    try:
        return STATUS_RANK[kind][status.strip().lower()]
    except KeyError:
        raise ValueError(f"unknown {kind} status {status!r} -- add it to STATUS_RANK") from None


def _is_done(kind: str, status: str) -> bool:
    return status.strip().lower() in {s.lower() for s in DONE_STATES[kind]}


def decide_pull(kind: str, prior: Optional[dict], status: str, renamed: bool = False) -> set[str]:
    """Which parts to read for a document whose report row is new or changed: a subset of {"full", "history"}."""
    if kind == "grant":
        if prior is None or renamed:
            return {"history", "full"}
        if prior.get("status", "").strip().lower() == status.strip().lower():
            return set()
        return {"history", "full"} if status.strip() == "Agreement Executed" else {"history"}

    rank = _rank(kind, status)
    both = {"full", "history"}   # history with every full read: held / waiting days need it
    if prior is None:
        return both if rank >= 1 else set()
    if prior.get("frozen"):
        return set()
    prior_status = prior.get("status", "")
    if prior_status.strip().lower() == status.strip().lower():
        return set()
    prior_rank = _rank(kind, prior_status)
    if _is_done(kind, status):
        return both   # final amounts: an earlier full read may hold draft figures (seen live)
    if rank < prior_rank or prior.get("following"):
        return both
    if prior_rank == 0 and rank >= 1:
        return both
    return set()


def mark_following(record: dict, kind: str, status: str) -> None:
    """Call before the record's status is updated: a step backwards starts following; done stops it."""
    if kind == "grant":
        return
    if _is_done(kind, status):
        record["following"] = False
    elif record.get("status") and _rank(kind, status) < _rank(kind, record["status"]):
        record["following"] = True


# ── Blocked documents (D-34): retried on every run until GEARS reads them ─────
BLOCKED_RETRY_DAYS = 0


def _blocked_retry_due(rec: dict, now: datetime) -> bool:
    try:
        at = datetime.fromisoformat(rec["detail_blocked"].get("at", ""))
    except (ValueError, TypeError, KeyError, AttributeError):
        return True
    return (now - at).days >= BLOCKED_RETRY_DAYS


def blocked_due(store: dict, now: datetime, limit: Optional[int] = None) -> list[dict]:
    """Detail-blocked documents to retry this run, oldest first. Denied applications are never retried."""
    due = [(r["detail_blocked"].get("at", ""), g, r) for g, r in store.items()
           if r.get("detail_blocked") and _blocked_retry_due(r, now)
           and r.get("status", "").strip() != "Application Denied"]
    return [{"id": r.get("number", ""), "kind": r.get("kind", ""), "status": r.get("status", ""),
             "parts": ["full", "history"], "guid": g, "url": r.get("url", "")}
            for _, g, r in sorted(due, key=lambda t: t[0])[:limit]]


# ── Organizations: insurance re-check (D-33) ─────────────────────────────────
INSURANCE_ALL_DAYS = 30   # every organization re-read once a month
INSURANCE_TIERS = (7, 15, 30, 45)


def org_needs_no_refresh(rec: dict, statuses: list[str]) -> bool:
    """An organization insured through VLCT, or one whose every application was denied, is not re-read.
    A new, non-denied application makes a denied-only organization eligible again."""
    if (rec.get("insurance") or {}).get("vlct"):
        return True
    return bool(statuses) and all(s.strip() == "Application Denied" for s in statuses)


def _checked_at(rec: dict) -> Optional[datetime]:
    try:
        t = datetime.fromisoformat(rec.get("checked_at", ""))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def orgs_due(orgs: dict, statuses: dict, now: datetime) -> list[str]:
    """A policy expiring within the notice window (45 days) or expired: re-read once a day; every
    organization once a month. Denied-only organizations are not re-read; VLCT ones monthly only."""
    now_utc, today, window = now.astimezone(timezone.utc), now.astimezone().date(), max(INSURANCE_TIERS)
    due = []
    for g, rec in orgs.items():
        st = statuses.get(g, [])
        if st and all(x.strip() == "Application Denied" for x in st):
            continue
        checked = _checked_at(rec)
        if checked is None or (now_utc - checked).days >= INSURANCE_ALL_DAYS:
            due.append(g)
            continue
        if (rec.get("insurance") or {}).get("vlct"):
            continue
        near = False
        for pol in (rec.get("insurance") or {}).get("policies", []):
            exp = parse_portal_date(pol.get("expires", ""))
            if exp and (exp - today).days <= window:
                near = True
        if near and checked.astimezone().date() != today:
            due.append(g)
    return due


# ── Due dates ────────────────────────────────────────────────────────────────
# Invoices: due the 7th of the month after the period; QTRs: the 7th of the month after the quarter.
# Nothing is due before the agreement is executed; periods that ended before execution are due 30 days
# after it. An amendment freezes everything from 'Amendment Request In Process' to its execution; what
# fell due inside it is due on the first 7th after. A document sent back is due the next day.
MONTHS = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], start=1)}
QUARTER_END_MONTH = {1: 12, 2: 3, 3: 6, 4: 9, 5: 9}   # federal FY; Q5 = final, treated as Q4
PORTAL_DATE_FORMATS = ("%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y", "%m/%d/%y", "%b %d %Y %I:%M%p")
CATCH_UP_DAYS = 30


def parse_portal_date(text: str) -> Optional[date]:
    text = " ".join((text or "").split())
    for fmt in PORTAL_DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _month_end(year: int, month: int) -> date:
    return date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)


def _seventh_after(d: date) -> date:
    return date(d.year + d.month // 12, d.month % 12 + 1, 7)


def _next_seventh_on_or_after(d: date) -> date:
    return d.replace(day=7) if d.day <= 7 else _seventh_after(d)


def period_end(number: str) -> Optional[date]:
    """Last day of the period a document reports on, from its number. The year is the FISCAL year
    (Oct-Sep), so Oct-Dec fall in the previous calendar year."""
    number = document_key(number)
    inv = re.search(r"-INV-([A-Z][a-z]{2})-(\d{4})-", number)
    if inv and inv.group(1) in MONTHS:
        fy, month = int(inv.group(2)), MONTHS[inv.group(1)]
        return _month_end(fy - 1 if month >= 10 else fy, month)
    qtr = re.search(r"-QTR(\d)-(\d{4})-", number)
    if qtr:
        q, fy = int(qtr.group(1)), int(qtr.group(2))
        month = QUARTER_END_MONTH.get(q)
        if month:
            return _month_end(fy - 1 if month == 12 else fy, month)
    return None


def _due(period_close: date, executed_at: Optional[date], freezes: list) -> Optional[date]:
    if executed_at is None:
        return None
    due = executed_at + timedelta(days=CATCH_UP_DAYS) if period_close < executed_at \
        else _seventh_after(period_close)
    for start, end in freezes:
        if start <= due and (end is None or due <= end):
            if end is None:
                return None
            due = _next_seventh_on_or_after(end)
    return due


def invoice_due(period_end_: date, executed_at: Optional[date], freezes: list) -> Optional[date]:
    return _due(period_end_, executed_at, freezes)


def qtr_due(quarter_end: date, executed_at: Optional[date], freezes: list) -> Optional[date]:
    return _due(quarter_end, executed_at, freezes)


def _step_date(step: dict) -> Optional[date]:
    return parse_portal_date(step.get("at", ""))


def freezes_from_history(steps: list[dict]) -> list[tuple]:
    freezes, start = [], None
    for step in steps:
        if step["status"] == "Amendment Request In Process" and start is None:
            start = _step_date(step)
        elif step["status"] == "Agreement Executed" and start is not None:
            freezes.append((start, _step_date(step)))
            start = None
    if start is not None:
        freezes.append((start, None))
    return freezes


def first_execution(steps: list[dict]) -> Optional[date]:
    return next((_step_date(s) for s in steps if s["status"] == "Agreement Executed"), None)


def cycle_times(steps: list[dict]) -> dict:
    def first(status):
        return next((_step_date(s) for s in steps if s["status"] == status), None)
    started, submitted = first("Application in Process"), first("Application Submitted")
    executed = first("Agreement Executed")
    return {"started": started.isoformat() if started else None,
            "submitted": submitted.isoformat() if submitted else None,
            "executed": executed.isoformat() if executed else None,
            "days_submit_to_execute": (executed - submitted).days if executed and submitted else None}


def held_days(steps: list[dict], today: date) -> int:
    """Days since the last 'Modifications Required' with no resubmission after it."""
    sent = None
    for step in steps:
        if "Modifications Required" in step["status"]:
            sent = _step_date(step)
        elif "Submitted" in step["status"]:
            sent = None
    return (today - sent).days if sent else 0


def insurance_tier(expires: date, today: date) -> Optional[str]:
    days = (expires - today).days
    if days < 0:
        return "expired"
    return next((str(t) for t in INSURANCE_TIERS if days <= t), None)


def is_awaiting_payment(status: str) -> bool:
    """The number is final at Program Administrator In Review; paid at Payment Processed."""
    try:
        return 3 <= _rank("invoice", status) < 5
    except ValueError:
        return False


def _grant_key(program: str, org_token: str, fy: str) -> tuple:
    return (program, org_token.strip().lower(), fy)


def _doc_grant_key(number: str) -> Optional[tuple]:
    parts = document_key(number).split("-")
    if len(parts) >= 5 and parts[1] == "INV" and (parts[2] in MONTHS or parts[2] == "Ext"):
        return _grant_key(parts[0], parts[4], parts[3])   # the year is the fiscal year (see period_end)
    if len(parts) >= 4 and parts[1].startswith("QTR"):
        return _grant_key(parts[0], parts[3], parts[2])
    return None


def _item_fy(number: str) -> Optional[str]:
    """The fiscal year a compliance item belongs to, from its document or grant number."""
    for p in document_key(number).split("-")[1:4]:
        if p.isdigit() and len(p) == 4:
            return p
    return None


# ── Parent links (D-27): a report's grant comes only from GEARS ──────────────
def unlinked_reports(store: dict) -> list[str]:
    """Invoice/QTR numbers in the store with no grant link from GEARS."""
    in_panels = {document_key(c["number"]) for r in store.values() if r.get("kind") == "grant"
                 for lst in (r.get("children") or {}).values() for c in lst}
    out = []
    for r in store.values():
        if r.get("kind") not in ("invoice", "qtr") or r.get("status", "").strip() == "Application Denied":
            continue
        num = document_key(r.get("number", ""))
        f = r.get("fields") or {}
        if num and num not in in_panels and not _text(f.get("GrantNumber") or f.get("lblGrantNumber")).strip():
            out.append(num)
    return out


def parent_candidates(store: dict, number: str) -> list[dict]:
    """Grants a report could belong to: same program-org-FY (TRCC files EDUC invoices)."""
    k = _doc_grant_key(number)
    if not k:
        return []
    keys = [k] + ([("TRCC",) + k[1:]] if k[0] == "EDUC" else [])
    out = []
    for r in store.values():
        p = r.get("number", "").split("-")
        if r.get("kind") == "grant" and r.get("url") and len(p) >= 3 and _grant_key(p[0], p[2], p[1]) in keys \
                and r.get("status", "").strip() != "Application Denied":
            out.append(r)
    return out


def build_compliance(grants: list[dict], invoices: list[dict], qtrs: list[dict], orgs: list[dict],
                     today: date) -> dict:
    """Annotates documents in place (due, awaiting_payment, held_days, cycle) and returns the
    Compliance Center lists."""
    # every number a grant has had (signature and amendments change it) resolves to that grant
    by_num = {}
    for g in grants:
        for n in [*g.get("number_history", []), g["number"]]:
            by_num[document_key(n)] = g
        g["cycle"] = cycle_times(g.get("history", []))
    out = {"late": [], "sent_back": [], "waiting_shso": [], "delinquent": [], "insurance": [], "parent_unknown": []}
    covered = set()   # (grant number, "Feb" | "QTR3") that have a document in GEARS, whatever its status
    # Documents GEARS links to no grant are never guessed (D-27): listed for review with their candidate
    # grants; those grants' matching period is "needs review", not late.
    unresolved: set = set()
    key_grants: dict = {}
    for g in grants:
        if len(g["number"].split("-")) >= 3:
            p_ = g["number"].split("-")
            key_grants.setdefault(_grant_key(p_[0], p_[2], p_[1]), []).append(g)

    def item(kind, doc, reason, since, due=None, days=None, **extra):
        # `key` identifies the item across builds (dashboard acknowledgements); `fy` = its fiscal year
        return {"kind": kind, "guid": doc.get("guid", ""), "number": doc["number"],
                "org": doc.get("organization", ""), "reason": reason,
                "since": since.isoformat() if since else None,
                "due": due.isoformat() if due else None, "days": days,
                "key": extra.pop("key", None) or f"{kind}|{doc.get('guid', '') or doc['number']}",
                "fy": extra.pop("fy", None) or _item_fy(doc["number"]), **extra}

    for kind, docs, due_fn, review_ranks in (("invoice", invoices, invoice_due, range(1, 5)),
                                             ("qtr", qtrs, qtr_due, range(1, 3))):
        for d in docs:
            grant = by_num.get(document_key((d.get("parent_grant") or "").split("|")[0]))
            history = grant.get("history", []) if grant else []
            token = (document_key(d["number"]).split("-") + ["", ""])[1 if kind == "qtr" else 2]
            if grant is not None:
                covered.add((grant["number"], token))
            else:
                k = _doc_grant_key(d["number"])
                cands = (key_grants.get(k, []) + (key_grants.get(("TRCC",) + k[1:], []) if k[0] == "EDUC" else [])) if k else []
                for c in cands:
                    unresolved.add((c["number"], token))
                out["parent_unknown"].append(item(kind, d, "no parent grant in GEARS", None,
                                                  candidates=[c["number"] for c in cands]))
            close = period_end(d["number"])
            due = due_fn(close, first_execution(history), freezes_from_history(history)) if close else None
            d["due"] = due.isoformat() if due else None
            last = d.get("history") or []
            since = _step_date(last[-1]) if last else parse_portal_date(d.get("status_date", ""))
            try:
                rank = _rank(kind, d["status"])
            except ValueError:
                continue
            if kind == "invoice":
                d["awaiting_payment"] = is_awaiting_payment(d["status"])
            if "Modifications Required" in d["status"]:
                sent = since or today
                days = held_days(last, today) if last else (today - sent).days
                d["held_days"] = days
                out["sent_back"].append(item(kind, d, d["status"], sent, sent + timedelta(days=1), days))
            elif rank == 0 and due and today > due:
                out["late"].append(item(kind, d, "not submitted", since, due, (today - due).days))
            elif rank in review_ranks:
                out["waiting_shso"].append(item(kind, d, d["status"], since, None,
                                                (today - since).days if since else None))
    # Required documents never created in GEARS are late too once past due. Ext invoices are optional.
    for g in grants:
        if g.get("status") == "Application Denied":
            continue
        history = g.get("history", [])
        executed, freezes = first_execution(history), freezes_from_history(history)
        parts = g["number"].split("-")
        if executed is None or len(parts) < 3 or not parts[1].isdigit():
            continue
        fy = int(parts[1])
        periods = [(m, _month_end(fy - 1 if MONTHS[m] >= 10 else fy, MONTHS[m]), invoice_due, "invoice", f"{m} invoice")
                   for m in ("Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep")]
        periods += [(f"QTR{q}", _month_end(fy - 1 if QUARTER_END_MONTH[q] == 12 else fy, QUARTER_END_MONTH[q]), qtr_due, "qtr",
                     "final report (QTR5)" if q == 5 else f"QTR{q} report") for q in (1, 2, 3, 4, 5)]
        for token, close, due_fn, kind, label in periods:
            if (g["number"], token) in covered or (g["number"], token) in unresolved:
                continue
            due = due_fn(close, executed, freezes)
            if due and today > due:
                out["late"].append(item(kind, {"guid": "", "number": f"{g['number']} · {label}",
                                               "organization": g.get("organization", "")},
                                        "not in GEARS", None, due, (today - due).days,
                                        key=f"missing|{g.get('guid') or g['number']}|{token}", fy=str(fy),
                                        grant=g["number"], period=token))
    for g in grants:
        if g.get("status") == "Delinquent":
            out["delinquent"].append(item("grant", g, "Delinquent", parse_portal_date(g.get("status_date", "")),
                                          contacts=g.get("contacts", {})))
    for o in orgs:
        if (o.get("insurance") or {}).get("vlct"):   # insured through VLCT: no policy notices
            continue
        for p in (o.get("insurance") or {}).get("policies", []):
            expires = parse_portal_date(p.get("expires", ""))
            tier = insurance_tier(expires, today) if expires else None
            if tier:
                days = (expires - today).days
                reason = (f"{p['type']} expired {-days} days ago" if tier == "expired"
                          else f"{p['type']} expires in {days} days ({tier}-day notice)")
                out["insurance"].append({"kind": "org", "guid": o.get("guid", ""), "number": "",
                                         "org": o.get("name", ""), "reason": reason, "tier": tier,
                                         "since": None, "due": expires.isoformat(), "days": days,
                                         "key": f"insurance|{o.get('guid', '')}|{p['type']}|{expires.isoformat()}",
                                         "fy": None})
    return out


# ── Money ────────────────────────────────────────────────────────────────────
# Every figure comes from the grant's own GEARS records, never estimated (D-26):
#   award           agreement cumulative total (latest version), else the program's approved federal
#                   total, else the FAIN report's funding lines. Federal only: never the program total.
#   match_committed approved match on the agreement; total_project approved federal + match (D-29)
#   claimed         federal share on the grant's SUBMITTED invoices (D-28)
#   match_provided  match the grantee reported on those invoices; match_required what they say is due
# The SHSO Financial Report is a cross-check only: it double-counts some funding lines. When sources
# disagree the grant carries a flag with both figures; nothing is picked.
MONEY_FIELDS = {   # program -> (approved federal total, approved match, total project)
    "EE": ("lblApvProgramTotal", "lblOPDUIMatch", "lblApvProgramTotalMatch"),
    "EDUC": ("lblApvTotal", "lblApvMatchTotal", "lblApvProgramTotal"),
    "TRCC": ("lblApvTotal", "lblApvMatchTotal", "lblApvProgramTotal"),
    "DRE": ("lblDREApvTotal", None, None),
}
MATCH_PROVIDED = {"EE": ("CashMatch", "InKindMatch"), "EDUC": ("HardMatch", "SoftMatch"),
                  "TRCC": ("HardMatch", "SoftMatch")}
MATCH_REQUIRED = {"EE": "MatchAmt", "EDUC": "ReqMatch", "TRCC": "ReqMatch"}
NOT_SUBMITTED_RE = re.compile(r"in process|modifications required", re.I)
INV_MONTHS = ["Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Ext"]
MONEY_TOLERANCE = 1.00   # dollars: a smaller gap is rounding between GEARS screens; this much or more is flagged
FIN_MONTHS = ["October", "November", "December", "January", "February", "March",
              "April", "May", "June", "July", "August", "September"]
# DRE prefixes its invoice cells (lblBgtSalariesDRE, monCPESalariesDRE, lblCPEFedShare); one pattern serves all.
BUCKET_RE = re.compile(r"^(?:lbl|mon)?(AdjBgt|Bgt|CPE|PE|Bal)([A-Z].*)$")
BUCKET_KEYS = {"Bgt": "bgt", "AdjBgt": "adj", "PE": "prior", "CPE": "current", "Bal": "balance"}


def invoice_buckets(fields: dict) -> dict:
    """Financial Reimbursement budget buckets: {category: {bgt, adj, prior, current, balance}}."""
    buckets: dict = {}
    for name, value in fields.items():
        m_ = BUCKET_RE.match(name)
        if not m_ or isinstance(value, list) or str(value).strip() == "":
            continue   # a blank cell is no value, not $0
        number = normalise_number(value)
        if isinstance(number, float):
            buckets.setdefault(m_.group(2), {})[BUCKET_KEYS[m_.group(1)]] = number
    return buckets


def amount(value) -> Optional[float]:
    """The latest version of a field, '$1,234.50' -> 1234.5. None when blank or not a number -- never 0."""
    if isinstance(value, list):
        value = value[-1] if value else None
    if value is None or str(value).strip() == "":
        return None
    n = normalise_number(value)
    return n if isinstance(n, float) else None


def _bucket_current(buckets: dict, *names: str) -> Optional[float]:
    vals = [(buckets.get(n) or {}).get("current") for n in names]
    vals = [v for v in vals if v is not None]
    return sum(vals) if vals else None


def _claim(buckets: dict) -> Optional[float]:
    """Federal share only (D-28): a total can include match, so an invoice without a federal-share
    figure is unreadable, never estimated from its total."""
    return (buckets.get("FedShare") or {}).get("current")


def _fr_duplicates(rows: list[dict]) -> list[list[str]]:
    """Financial Report rows of one grant whose monthly figures are identical (non-zero)."""
    seen: dict = {}
    for r in rows:
        sig = tuple(round(amount(r.get(f"Monthly {m}")) or 0, 2) for m in FIN_MONTHS + ["Extra"])
        if any(sig):
            seen.setdefault(sig, []).append(str(r.get("EA", "")).strip())
    return [eas for eas in seen.values() if len(eas) > 1]


def _off(a: float, b: float) -> bool:
    """Compared in whole cents: float noise must not decide a gap of exactly MONEY_TOLERANCE."""
    return round(abs(a - b), 2) >= MONEY_TOLERANCE


def grant_money(g: dict, invoices: list[dict], fr_rows: list[dict], fain_rows: list[dict]) -> dict:
    """fr_rows: ALL Financial Report rows of the grant (summed, never the first)."""
    f, prog = g.get("fields") or {}, g.get("program", "")
    fed_f, match_f, total_f = MONEY_FIELDS.get(prog, (None, None, None))
    fed_field = amount(f.get(fed_f)) if fed_f else None
    cum = amount(f.get("AllFundsTotalCumulative"))
    fain = sum(amount(r.get(f"Amount {n}")) or 0 for r in fain_rows for n in "1234")
    if cum and cum > 0:
        award, award_source = cum, "agreement (cumulative total)"
    elif fed_field and fed_field > 0:
        award, award_source = fed_field, "agreement (approved federal total)"
    elif fain > 0:
        award, award_source = fain, "FAIN report"
    else:
        award, award_source = None, ""
    match_committed = amount(f.get(match_f)) if match_f else None
    total_project = amount(f.get(total_f)) if total_f else None

    submitted = [i for i in invoices if not NOT_SUBMITTED_RE.search(i.get("status", ""))]
    unreadable = [i["number"] for i in submitted if _claim(i.get("buckets") or {}) is None]
    by_month = {m: 0.0 for m in INV_MONTHS}
    claimed = provided = required = 0.0
    for i in submitted:
        b = i.get("buckets") or {}
        c = _claim(b)
        if c is None:
            continue
        claimed += c
        mon = (document_key(i["number"]).split("-") + ["", ""])[2]
        if mon in by_month:
            by_month[mon] += c
        provided += _bucket_current(b, *MATCH_PROVIDED.get(prog, ())) or 0
        required += _bucket_current(b, MATCH_REQUIRED.get(prog, "")) or 0
    fr_spent = sum(amount(r.get("Total Monthly")) or 0 for r in fr_rows) if fr_rows else None
    fr_match = sum(amount(r.get("Total Monthly Match")) or 0 for r in fr_rows) if fr_rows else None

    flags = []
    if unreadable:
        flags.append({"code": "invoices_unreadable", "text": f"{len(unreadable)} submitted invoice(s) unreadable "
                      f"(GEARS error or no federal-share figure): the readable {len(submitted) - len(unreadable)} "
                      f"claim ${claimed:,.2f}; the full claimed amount is not known from invoices",
                      "numbers": unreadable, "known_invoices": round(claimed, 2)})
    if submitted and not unreadable and fr_spent is not None and _off(claimed, fr_spent):
        flags.append({"code": "fr_mismatch", "text": f"Financial Report ${fr_spent:,.2f} vs invoices ${claimed:,.2f}",
                      "fr": round(fr_spent, 2), "invoices": round(claimed, 2)})
    if not submitted and fr_spent:
        flags.append({"code": "fr_without_invoices", "text": f"Financial Report shows ${fr_spent:,.2f} but no "
                      f"submitted invoice is linked to this grant", "fr": round(fr_spent, 2)})
    for eas in _fr_duplicates(fr_rows):
        flags.append({"code": "fr_duplicate_rows", "text": f"Financial Report lists identical amounts under "
                      f"{' and '.join(eas)}", "eas": eas})
    if prog in MATCH_PROVIDED and submitted and not unreadable and fr_match is not None \
            and _off(provided, fr_match):
        flags.append({"code": "match_fr_mismatch", "text": f"Match: Financial Report ${fr_match:,.2f} vs "
                      f"invoices ${provided:,.2f}", "fr": round(fr_match, 2), "invoices": round(provided, 2)})
    if None not in (fed_field, match_committed, total_project) \
            and _off(fed_field + match_committed, total_project):
        flags.append({"code": "fields_inconsistent", "text": f"Agreement: federal ${fed_field:,.2f} + match "
                      f"${match_committed:,.2f} is not the total project ${total_project:,.2f}"})

    # invoices when they can all be read (none submitted = nothing claimed); the Financial Report only when
    # GEARS blocks some of them; unknown (None) when blocked and the report has no row -- never 0 (D-26/D-28)
    if not unreadable:
        claimed_v, source, provided_v = claimed, "invoices", provided
    elif fr_rows:
        claimed_v, source, provided_v = fr_spent, "financial report", fr_match
    else:
        claimed_v, source, provided_v = None, "", None
    from_invoices = not unreadable
    r2 = lambda v: round(v, 2) if v is not None else None
    return {
        "award": r2(award), "award_source": award_source,
        "match_committed": r2(match_committed), "total_project": r2(total_project),
        "claimed": r2(claimed_v), "claimed_source": source,
        "claimed_by_month": {m: round(v, 2) for m, v in by_month.items()} if from_invoices else None,
        "match_provided": r2(provided_v) if prog in MATCH_PROVIDED else None,
        "match_required": r2(required) if prog in MATCH_REQUIRED and from_invoices else None,
        "invoices_submitted": len(submitted),
        "claimed_known_invoices": round(claimed, 2), "invoices_unreadable": len(unreadable),
        "financial_report": {"spent": r2(fr_spent), "match": r2(fr_match)} if fr_rows else None,
        "flags": flags,
    }
