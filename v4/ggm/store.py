"""Local stores: document and organization stores, report CSVs, snapshots, change log, cycle status.
Every write is atomic (temp file + rename): a crash never leaves a half-written file."""
import csv
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from . import config
from .parse import classify_kind, document_key
from .rules import DONE_STATES

CHANGES_WINDOW_DAYS = 90
RENAME_SUFFIX_RE = re.compile(r"^-(?:(?:GR|LU|MU)\d+(?:-\d+)?|\d+)$")
IGNORED_CHANGE_COLUMNS = {"Days In Current Status", "Days in Status", "Document URL"}
FETCHED_PARTS = ("fields", "blocks", "attachments", "history", "children", "links")


def write_bytes_atomic(path: Path, data: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def write_text_atomic(path: Path, text: str) -> None:
    write_bytes_atomic(path, text.encode("utf-8"))


def write_csv_file(path: Path, rows: list[dict]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else [])
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp, path)
    return path


def write_csv(name: str, rows: list[dict]) -> Path:
    return write_csv_file(config.DATA_DIR / f"{name}.csv", rows)


def read_csv_rows(path) -> list[dict]:
    """CSV -> list of dicts (BOM-tolerant). A missing file is 0 rows, reported."""
    path = Path(path)
    if not path.exists():
        print(f"[Build] WARNING: {path.name} not found -- treating as 0 rows")
        return []
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


# ── Document / organization stores ───────────────────────────────────────────
# Keyed on Document GUID: the grant number mutates on signature and on amendment, the GUID never does.
# Merge, never replace: a re-read overwrites only the parts it read, and a store is never written
# smaller than the one on disk.
def load_store(path: Path) -> dict:
    if not Path(path).exists():
        return {}
    with Path(path).open("r", encoding="utf-8") as f:
        return json.load(f)


def save_store(path: Path, store: dict) -> None:
    path = Path(path)
    on_disk = load_store(path)
    if len(store) < len(on_disk):
        raise ValueError(f"{path.name}: store would shrink from {len(on_disk)} to {len(store)} records")
    write_text_atomic(path, json.dumps(store, ensure_ascii=False))


def upsert_doc(store: dict, guid: str, kind: str, number: str, status: str, fetched: Optional[dict]) -> dict:
    """Create or update one document record. Keys this function does not own (e.g. `following`) are kept."""
    key = guid.strip().lower()
    rec = store.setdefault(key, {"guid": key, "kind": kind, "number_history": []})
    number = number.strip()
    if not rec["number_history"] or rec["number_history"][-1] != number:
        rec["number_history"].append(number)
    rec["number"] = number
    status = status.strip()
    if rec.get("status") != status:
        rec["status_seen_at"] = datetime.now(timezone.utc).isoformat()
    rec["status"] = status
    if fetched:
        for part in FETCHED_PARTS:
            if part in fetched:
                # an empty side panel (rendered late) must not wipe the invoice/QTR links stored before
                if part == "children" and not any((fetched[part] or {}).values()) and any((rec.get(part) or {}).values()):
                    continue
                rec[part] = fetched[part]
        if "fields" in fetched:
            rec["has_full"] = True
            rec["full_pulled_at"] = fetched.get("pulled_at")
        if "history" in fetched:
            rec["has_history"] = True
            rec["history_pulled_at"] = fetched.get("pulled_at")
        if fetched.get("url"):
            rec["url"] = fetched["url"]
        if "fields" in fetched:
            rec.pop("detail_blocked", None)
        elif fetched.get("detail_blocked"):
            rec["detail_blocked"] = fetched["detail_blocked"]
    rec.setdefault("has_full", False)
    rec.setdefault("has_history", False)
    # Grants never freeze (an executed grant can still be amended); a detail-blocked document never
    # freezes: it must be read again once GEARS is fixed.
    rec["frozen"] = (kind != "grant" and status in DONE_STATES[kind] and rec["has_history"]
                     and not rec.get("detail_blocked"))
    return rec


# ── Snapshots: the previous run's reports, the baseline the next run diffs against ──
def read_snapshot(name: str) -> Optional[list[dict]]:
    path = config.SNAPSHOT_DIR / f"{name}.csv"
    return read_csv_rows(path) if path.exists() else None


def write_snapshots(reports: dict[str, list[dict]]) -> None:
    for name, rows in reports.items():
        write_csv_file(config.SNAPSHOT_DIR / f"{name}.csv", rows)


# ── Change log: append-only record of every field that moved ─────────────────
# GEARS gives no change timestamps: each change is dated by the window between the last successful
# run and the run that saw it.
def _keyed(rows: list[dict], key: str) -> dict[str, dict]:
    """Rows keyed on `key`; an id that repeats gets '#<n>' from its second occurrence, by position."""
    seen: dict[str, int] = {}
    out = {}
    for r in rows:
        base = document_key(str(r.get(key, "")))
        if not base:
            continue
        seen[base] = seen.get(base, 0) + 1
        out[base if seen[base] == 1 else f"{base}#{seen[base]}"] = r
    return out


def change_events(source: str, current_rows: list[dict], prior_rows: list[dict],
                  key: str, window: tuple[str, str]) -> list[dict]:
    cur, old = _keyed(current_rows, key), _keyed(prior_rows, key)
    frm, to = window

    def event(doc_id, field, before, after):
        return {"source": source, "id": doc_id, "kind": classify_kind(doc_id.split("#")[0]),
                "field": field, "old": before, "new": after, "from": frm, "to": to}

    events = []
    for doc_id, r in cur.items():
        p = old.get(doc_id)
        if p is None:
            events.append(event(doc_id, "__new__", "", ""))
            continue
        for field in [k for k in r if k not in IGNORED_CHANGE_COLUMNS]:
            a, b = str(p.get(field, "")).strip(), str(r.get(field, "")).strip()
            if a != b:
                events.append(event(doc_id, field, a, b))
    events += [event(doc_id, "__removed__", "", "") for doc_id in old if doc_id not in cur]
    return events


def pair_renames(events: list[dict]) -> list[dict]:
    """A grant number grows on signature ('…-00023' -> '…-00023-GR2182') and on amendment ('…-GR2007' ->
    '…-GR2007-1'); the reports carry no GUID, so the diff sees a removed and a new row. Pair each removed
    id with the single new id that extends it by such a suffix, as one '__renamed__' event."""
    removed = [e for e in events if e["field"] == "__removed__"]
    new = [e for e in events if e["field"] == "__new__"]
    paired: set[int] = set()
    renames = []
    for r in removed:
        hits = [n for n in new if id(n) not in paired
                and n["id"].startswith(r["id"]) and RENAME_SUFFIX_RE.match(n["id"][len(r["id"]):])]
        if len(hits) == 1:
            n = hits[0]
            paired |= {id(r), id(n)}
            renames.append({**n, "field": "__renamed__", "old": r["id"], "new": n["id"]})
    return [e for e in events if id(e) not in paired] + renames


def append_events(events: list[dict]) -> int:
    if not events:
        return 0
    config.CHANGE_LOG.parent.mkdir(parents=True, exist_ok=True)
    with config.CHANGE_LOG.open("a", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    return len(events)


def recent_changes(now: datetime) -> list[dict]:
    if not config.CHANGE_LOG.exists():
        return []
    cutoff = (now - timedelta(days=CHANGES_WINDOW_DAYS)).isoformat()
    out = []
    with config.CHANGE_LOG.open("r", encoding="utf-8") as f:
        for line in f:   # a blank or half-written line is skipped, not fatal
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and e.get("to", "") >= cutoff:
                out.append(e)
    return out


# ── Cycle status: the last run's state, mirrored into api/ for the dashboard's data chip ──
def read_cycle_status() -> dict:
    try:
        return json.loads(config.CYCLE_STATUS.read_text(encoding="utf-8"))
    except (OSError, ValueError):   # missing, empty or corrupt: replaced, not fatal
        return {}


def last_cycle_at() -> Optional[str]:
    return read_cycle_status().get("last_success")


def write_cycle_status(**fields) -> dict:
    status = read_cycle_status()
    status.update(fields)
    text = json.dumps(status, indent=2)
    for path in (config.CYCLE_STATUS, config.API_DIR / "cycle_status.json"):   # holds no grant data
        write_text_atomic(path, text)
    return status
