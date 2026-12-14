"""FY closeout: GEARS Financial Report totals against STARS paid amounts, per funding line (EA), and the letters.

GEARS totals come from the published dataset (SHSO Financial Report rows). STARS amounts are typed in the
dashboard and kept in data/closeout/FY<yyyy>.json, with an append-only audit log beside it. One letter per
grant, stating the STARS totals of all its funding lines: STARS is the money actually paid, GEARS the
administrative record. A grant missing any STARS amount gets no letter (never a guessed figure).
"""
import bisect
import csv
import html
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, timezone
from typing import Optional

from . import config, store
from .rules import amount

TEMPLATE = config.PACKAGE_DIR / "templates" / "closeout-letter.docx"
PROGRAMS = ("EDUC", "EE", "DRE", "TRCC")
CENT = 0.005            # amounts equal to the cent match
MAX_AMOUNT = 1e9
MAX_LINES = 5000
FY_RE = re.compile(r"^\d{4}$")
TEXT_NODE = re.compile(r"(<w:t(?:\s[^>]*)?>)(.*?)(</w:t>)", re.S)   # not <w:tab/>, <w:tbl>, <w:tc>
LEFTOVER = re.compile(r"\{[^{}]{1,60}\}|####")
GRANT_RE = re.compile(r"^(.*-(?:GR|LU|MU)\d+)(?:-\d+)?$")   # ...-GR1997-1 is the same grant as ...-GR1997


class Conflict(Exception):
    """Someone saved this FY after the caller loaded it."""


def _dir():
    return config.LIVE_DATA / "closeout"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def published_dataset() -> dict:
    manifest = json.loads((config.LIVE_API / "manifest.json").read_text(encoding="utf-8"))
    return json.loads((config.LIVE_API / manifest["current"]).read_text(encoding="utf-8"))


def funding_lines(dataset: dict, fy: str, programs=PROGRAMS) -> list[dict]:
    """The FY's Financial Report lines, one per Document Name + EA (every matching row summed, INV-1)."""
    lines = {}
    for row in dataset.get("financial", []):
        doc = str(row.get("Document Name") or "").strip()
        parts = doc.split("-")
        if len(parts) < 2 or parts[1] != fy or parts[0] not in programs:
            continue
        ea = str(row.get("EA") or "").strip()
        key = f"{doc}|{ea}"
        line = lines.setdefault(key, {
            "key": key, "program": parts[0], "document": doc, "ea": ea,
            "grant_number": str(row.get("Grant Number") or "").strip(),
            "organization": str(row.get("Organization") or "").strip(),
            "title": str(row.get("Project Title") or "").strip(),
            "gears_fed": 0.0, "gears_match": 0.0})
        line["gears_fed"] += amount(row.get("Total Monthly")) or 0.0
        line["gears_match"] += amount(row.get("Total Monthly Match")) or 0.0
    return sorted(lines.values(), key=lambda x: (x["program"], x["organization"], x["document"], x["ea"]))


def load(fy: str) -> dict:
    try:
        return json.loads((_dir() / f"FY{fy}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"fy": fy, "signer": {"name": "", "title": ""}, "stars": {}, "updated_at": None, "updated_by": None}


def _clean(value, limit: int) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", "", str(value or "")).strip()[:limit]


def _money_value(value) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not abs(value) < MAX_AMOUNT:
        raise ValueError("amounts must be numbers (or null for not entered)")
    return round(float(value), 2)


def save(fy: str, body: dict, who: str) -> dict:
    """Merge the posted STARS amounts / signer into the FY file. `body.base` must be the updated_at the caller
    loaded, so two people editing the same FY never silently overwrite each other."""
    state = load(fy)
    if body.get("base") != state.get("updated_at"):
        raise Conflict(f"FY{fy} was saved by {state.get('updated_by') or 'someone'} after you opened it: reload")
    stars = body.get("stars") or {}
    if not isinstance(stars, dict) or len(stars) > MAX_LINES:
        raise ValueError("stars must be an object of funding lines")
    now, changes = _now(), []
    for key, entry in stars.items():
        key = _clean(key, 200)
        if "|" not in key or not isinstance(entry, dict):
            raise ValueError("each STARS entry is keyed 'Document Name|EA' and holds fed / match")
        old = state["stars"].get(key, {})
        new = {f: _money_value(entry.get(f)) for f in ("fed", "match")}
        for f in ("fed", "match"):
            if old.get(f) != new[f]:
                changes.append({"key": key, "field": f, "old": old.get(f), "new": new[f]})
        if new["fed"] is None and new["match"] is None:
            state["stars"].pop(key, None)
        elif any(old.get(f) != new[f] for f in ("fed", "match")):
            state["stars"][key] = {**new, "by": who, "at": now}
    signer = body.get("signer")
    if isinstance(signer, dict):
        new_signer = {f: _clean(signer.get(f), 120) for f in ("name", "title")}
        if new_signer != state.get("signer"):
            changes.append({"key": "signer", "field": "signer", "old": state.get("signer"), "new": new_signer})
            state["signer"] = new_signer
    if changes:
        state.update(updated_at=now, updated_by=who)
        _dir().mkdir(parents=True, exist_ok=True)
        store.write_text_atomic(_dir() / f"FY{fy}.json", json.dumps(state, indent=1))
        entry = {"at": now, "by": who, "action": "save", "changes": changes}
        if body.get("source"):
            entry["source"] = _clean(body["source"], 200)   # e.g. the uploaded STARS file's name
        _log(fy, entry)
    return state


STARS_HEADERS = {"document name": "doc", "ea": "ea", "stars fed total": "fed", "stars match": "match"}
MAX_FILE = 4 * 1024 * 1024
MAX_UNZIPPED = 40 * 1024 * 1024   # an .xlsx is a zip: refuse one that inflates past this
_M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def _xlsx_rows(data: bytes) -> list[dict]:
    """The first sheet of a workbook as [{column letter: text}], read with the standard library. Formula cells
    give their saved value. Only the sheet and its shared strings are read (not comments or authors)."""
    z = zipfile.ZipFile(io.BytesIO(data))
    if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
        raise ValueError("the workbook is too large")
    names = set(z.namelist())
    shared = []
    if "xl/sharedStrings.xml" in names:
        shared = ["".join(t.text or "" for t in si.iter(_M + "t")) for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(_M + "si")]
    sheet = ET.fromstring(z.read("xl/workbook.xml")).find(f"{_M}sheets/{_M}sheet")
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    target = next(r.get("Target") for r in rels if r.get("Id") == sheet.get(_R + "id"))
    rows = []
    for row in ET.fromstring(z.read(target.lstrip("/") if target.startswith("/") else "xl/" + target)).iter(_M + "row"):
        cells = {}
        for c in row.findall(_M + "c"):
            v, kind = c.find(_M + "v"), c.get("t")
            if kind == "s" and v is not None:
                text = shared[int(v.text)]
            elif kind == "inlineStr":
                text = "".join(t.text or "" for t in c.iter(_M + "t"))
            else:
                text = v.text if v is not None else ""
            cells[re.match(r"[A-Z]+", c.get("r")).group(0)] = text or ""
        rows.append(cells)
    return rows


def _csv_rows(data: bytes) -> list[dict]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252")
    return [dict(enumerate(r)) for r in csv.reader(io.StringIO(text))]


def read_stars_file(name: str, data: bytes, fy: str) -> dict:
    """STARS amounts from an uploaded workbook or CSV with the columns Document Name, EA, STARS Fed Total and
    STARS Match: {values: {"Document Name|EA": {fed?, match?}}, rows, skipped: [{row, reason}]}. A blank cell is
    not entered (never 0) and is left out; rows of another FY, repeated lines and non-numbers are skipped."""
    if len(data) > MAX_FILE:
        raise ValueError("the file is larger than 4 MB")
    try:
        rows = _xlsx_rows(data) if str(name).lower().endswith(".xlsx") else _csv_rows(data)
    except (zipfile.BadZipFile, ET.ParseError, KeyError, StopIteration, AttributeError):
        raise ValueError("the file could not be read as an Excel workbook (.xlsx) or CSV") from None
    norm = lambda s: re.sub(r"\s+", " ", str(s)).strip().lower()
    head = next((i for i, r in enumerate(rows) if set(STARS_HEADERS) <= {norm(v) for v in r.values()}), None)
    if head is None:
        raise ValueError("the file needs the columns Document Name, EA, STARS Fed Total and STARS Match")
    col = {STARS_HEADERS[norm(v)]: k for k, v in rows[head].items() if norm(v) in STARS_HEADERS}
    values, skipped, seen = {}, [], {}
    for n, r in enumerate(rows[head + 1:], start=head + 2):
        doc, ea = str(r.get(col["doc"], "")).strip(), str(r.get(col["ea"], "")).strip()
        if not doc and not ea:
            continue
        if doc.split("-")[1:2] != [fy]:
            skipped.append({"row": n, "reason": f"{doc or '(no document name)'}: not FY{fy}"})
            continue
        entry = {}
        for f in ("fed", "match"):
            raw = str(r.get(col[f], "")).strip()
            if raw:
                v = amount(raw)
                if v is None or not abs(v) < MAX_AMOUNT:
                    skipped.append({"row": n, "reason": f"{doc} {ea}: '{raw[:20]}' is not an amount"})
                    entry = None
                    break
                entry[f] = round(v, 2)
        if entry is None:
            continue
        key = f"{doc}|{ea}"
        if key in seen:
            skipped.append({"row": n, "reason": f"{doc} {ea}: also on row {seen[key]}, neither row loaded"})
            values.pop(key, None)
            continue
        seen[key] = n
        if entry:
            values[key] = entry
    return {"values": values, "rows": len(seen), "skipped": skipped}


def _log(fy: str, entry: dict) -> None:
    with open(_dir() / f"FY{fy}.log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def compare(line: dict, entry: Optional[dict]) -> dict:
    """Both sides and the differences (GEARS minus STARS); status missing / differs / ok."""
    fed, match = (entry or {}).get("fed"), (entry or {}).get("match")
    out = {"stars_fed": fed, "stars_match": match,
           "diff_fed": None if fed is None else round(line["gears_fed"] - fed, 2),
           "diff_match": None if match is None else round(line["gears_match"] - match, 2)}
    if fed is None or match is None:
        out["status"] = "missing STARS"
    elif abs(out["diff_fed"]) >= CENT or abs(out["diff_match"]) >= CENT:
        out["status"] = "differs"
    else:
        out["status"] = "ok"
    return out


def fill(template: bytes, values: dict, years: list) -> bytes:
    """The template with every {placeholder} replaced. Word splits text into runs at will, so tokens are
    matched across runs; the value takes the formatting of the run where the token starts. `####` takes
    `years` in order of appearance. Any placeholder left unfilled is an error, never a letter."""
    src = zipfile.ZipFile(io.BytesIO(template))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            data = src.read(info)
            if re.fullmatch(r"word/(document|header\d*|footer\d*)\.xml", info.filename):
                data = _fill_part(data.decode("utf-8"), values, list(years)).encode("utf-8")
            dst.writestr(info, data)
    return out.getvalue()


def _fill_part(xml: str, values: dict, years: list) -> str:
    nodes = list(TEXT_NODE.finditer(xml))
    texts = [html.unescape(n.group(2)) for n in nodes]
    joined = "".join(texts)
    if "{" not in joined and "####" not in joined:
        return xml
    hits = sorted((m.start(), m.end(), values[tok]) for tok in values for m in re.finditer(re.escape(tok), joined))
    year_hits = [(m.start(), m.end()) for m in re.finditer("####", joined)]
    hits += [(s, e, str(years[min(i, len(years) - 1)])) for i, (s, e) in enumerate(year_hits)]
    starts, pos = [], 0
    for t in texts:
        starts.append(pos)
        pos += len(t)
    filled = [k for k, t in enumerate(texts) if t]
    filled_starts = [starts[k] for k in filled]

    def at(p):   # (node, offset) of character p in the original text; right-to-left edits keep it valid
        k = filled[bisect.bisect_right(filled_starts, p) - 1]
        return k, p - starts[k]
    touched, done_from = set(), len(joined) + 1
    for s, e, repl in sorted(hits, reverse=True):
        if e > done_from:
            continue   # overlaps a token already replaced
        done_from = s
        (si, so), (ei, eo) = at(s), at(e - 1)
        eo += 1
        if ei == si:
            texts[si] = texts[si][:so] + repl + texts[si][eo:]
        else:   # the value goes where the token starts; text after it stays in its own run
            texts[ei] = texts[ei][eo:]
            for k in range(si + 1, ei):
                texts[k] = ""
            texts[si] = texts[si][:so] + repl
        touched.update(range(si, ei + 1))
    left = LEFTOVER.findall("".join(texts))
    if left:
        raise ValueError("the letter template has placeholders GGM does not fill: " + ", ".join(sorted(set(left))))
    parts, last = [], 0
    for k, n in enumerate(nodes):
        parts.append(xml[last:n.start()])
        tag = n.group(1)
        if k in touched and "xml:space" not in tag:
            tag = tag[:-1] + ' xml:space="preserve">'
        parts.append(tag + html.escape(texts[k], quote=False) + n.group(3))
        last = n.end()
    parts.append(xml[last:])
    return "".join(parts)


def _money(v: float) -> str:
    return f"{v:,.2f}"


def _filename(text: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text).strip()


def by_grant(lines: list[dict]) -> dict:
    """Funding lines grouped by grant. An amendment suffix (-1) is the same grant, so it never gets two letters."""
    out = {}
    for line in lines:
        m = GRANT_RE.match(line["document"])
        out.setdefault(m.group(1) if m else line["document"], []).append(line)
    return out


def grant_status(compared: list) -> str:
    """missing STARS if any funding line lacks an amount; differs if any line differs; else ok."""
    statuses = {c["status"] for c in compared}
    return "missing STARS" if "missing STARS" in statuses else "differs" if "differs" in statuses else "ok"


def _cell(v) -> str:
    return "" if v is None else f"{v:.2f}"


def letters(fy: str, programs: list, letter_date: date, who: str, dataset: Optional[dict] = None) -> tuple[bytes, dict]:
    """A zip of one letter per grant whose funding lines all have both STARS amounts (the letter states their
    totals and lists every EA), plus a summary CSV of every funding line and each multi-source grant's total."""
    state = load(fy)
    signer = state.get("signer") or {}
    if not signer.get("name") or not signer.get("title"):
        raise ValueError("enter and save the signer's name and title first")
    programs = [p for p in PROGRAMS if p in programs]
    if not programs:
        raise ValueError("pick at least one program")
    grants = by_grant(funding_lines(dataset if dataset is not None else published_dataset(), fy, programs))
    template = TEMPLATE.read_bytes()
    yy, start = fy[-2:], int(fy) - 1
    when = f"{letter_date:%B} {letter_date.day}, {letter_date.year}"
    summary, buf = io.StringIO(), io.BytesIO()
    w = csv.writer(summary)
    w.writerow(["Program", "Document Name", "Organization", "EA", "GEARS Total Reimbursed", "STARS Fed Total", "Difference Fed",
                "GEARS Total Match", "STARS Match", "Difference Match", "Status", "Letter"])
    counts = {"grants": len(grants), "lines": sum(len(v) for v in grants.values()), "letters": 0, "ok": 0, "differs": 0, "missing STARS": 0}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for lines in grants.values():
            compared = [compare(line, state["stars"].get(line["key"])) for line in lines]
            status = grant_status(compared)
            counts[status] += 1
            head = max(lines, key=lambda x: (len(x["document"]), x["document"]))   # the latest name, e.g. ...-GR1997-1
            name = ""
            if status != "missing STARS":
                fed, match = (round(sum(c[f] for c in compared), 2) for f in ("stars_fed", "stars_match"))
                name = _filename(f"FY{yy} Closeout Letter {head['document']}.docx")
                values = {"{today’s date}": when, "{today's date}": when, "{Document Name}": head["document"],
                          "{EA}": ", ".join(x["ea"] for x in lines), "{Grant Number}": head["grant_number"],
                          "{Project Title}": head["title"], "{Organization}": head["organization"],
                          "{STARS Fed Total}": _money(fed), "{STARS Match}": _money(match),
                          "{XX}": yy, "{##}": yy, "{Name enter at GGM}": signer["name"], "{Title enter at GGM}": signer["title"]}
                zf.writestr(name, fill(template, values, [start, int(fy)]))
                counts["letters"] += 1
            for line, c in zip(lines, compared):
                w.writerow([line["program"], line["document"], line["organization"], line["ea"], _cell(line["gears_fed"]),
                            _cell(c["stars_fed"]), _cell(c["diff_fed"]), _cell(line["gears_match"]), _cell(c["stars_match"]),
                            _cell(c["diff_match"]), c["status"], name])
            if len(lines) > 1:
                gf, gm = round(sum(x["gears_fed"] for x in lines), 2), round(sum(x["gears_match"] for x in lines), 2)
                sf, sm = (None if any(c[f] is None for c in compared) else round(sum(c[f] for c in compared), 2)
                          for f in ("stars_fed", "stars_match"))
                w.writerow([head["program"], head["document"], head["organization"], f"Grant total ({len(lines)} sources)", _cell(gf),
                            _cell(sf), _cell(None if sf is None else round(gf - sf, 2)), _cell(gm), _cell(sm),
                            _cell(None if sm is None else round(gm - sm, 2)), status, name])
        zf.writestr(f"FY{yy} closeout summary.csv", "﻿" + summary.getvalue())
    _dir().mkdir(parents=True, exist_ok=True)
    _log(fy, {"at": _now(), "by": who, "action": "letters", "programs": programs, "date": letter_date.isoformat(), **counts})
    return buf.getvalue(), counts
