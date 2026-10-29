"""Fold document status history into the published data file.

The dashboard reads exactly one file. Status history arrives from the scraper as a
separate CSV, so it is merged in here rather than fetched separately by the browser:
one request, one contract, and every number on screen traceable to one artefact.

Adds a top-level "invoice_history" array to the data file:

    {"inv": "<invoice number>", "seq": 1, "status": "...",
     "datetime": "8/17/2026 1:09:07 PM", "person": "..."}

Raw transitions are stored rather than pre-computed durations, so the dashboard's
arithmetic stays auditable against the portal record.

Run from inside the dashboard folder:

    python scripts/merge_history.py

Reads   data/Invoice_Status_History.csv   (optional; skipped when absent)
        data/Grant_Status_History.csv     (optional; skipped when absent)
Writes  the file named by data/data-manifest.json

MERGE, NEVER REPLACE (INV-3): history is added alongside existing keys. Nothing
already in the file is removed, and re-running is safe.
"""
import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent   # the dashboard folder
DATA = HERE / "data"
MANIFEST = DATA / "data-manifest.json"

SOURCES = [
    ("invoice_history", DATA / "Invoice_Status_History.csv", "Invoice Number"),
    ("grant_history",   DATA / "Grant_Status_History.csv",   "Grant Number"),
]


def read_history(path: Path, id_col: str) -> list[dict]:
    """Rows as {inv, seq, status, datetime, person}, ordered by document then seq."""
    if not path.exists():
        return []
    out = []
    with path.open(newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            doc = (r.get(id_col) or "").strip()
            if not doc:
                continue
            try:
                seq = int(r.get("Seq") or 0)
            except ValueError:
                seq = 0
            out.append({
                "inv": doc,
                "seq": seq,
                "status": (r.get("Status") or "").strip(),
                "datetime": (r.get("DateTime") or "").strip(),
                "person": (r.get("Person") or "").strip(),
            })
    out.sort(key=lambda x: (x["inv"], x["seq"]))
    return out


def main() -> int:
    if not MANIFEST.exists():
        print(f"ERROR: {MANIFEST.relative_to(HERE)} not found. Nothing to merge into.")
        return 1

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    name = str(manifest.get("current", "")).strip()
    target = DATA / name
    if not target.exists():
        print(f"ERROR: manifest names {name!r} but data/{name} does not exist.")
        return 1

    data = json.loads(target.read_text(encoding="utf-8"))

    total = 0
    for key, path, id_col in SOURCES:
        rows = read_history(path, id_col)
        if not rows:
            print(f"  skip  {key:<16} {path.name} not present")
            continue
        data[key] = rows                       # replaces this key only; INV-3
        docs = len({r['inv'] for r in rows})
        total += len(rows)
        print(f"  merge {key:<16} {len(rows):>6,} transitions across {docs:,} documents")

    if not total:
        print("  nothing merged; data file unchanged")
        return 0

    # Write via a temporary file so an interrupted write cannot truncate the dataset.
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)

    manifest["records"] = sum(len(v) for v in data.values() if isinstance(v, list))
    MANIFEST.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    size_mb = target.stat().st_size / 1_000_000
    print(f"  WROTE data/{name}  ({size_mb:.1f} MB, {manifest['records']:,} records)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
