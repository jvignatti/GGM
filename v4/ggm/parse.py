"""Pure parsers over GEARS HTML, report guards and the sensitive-field filter. No I/O."""
import re
from typing import Optional

from bs4 import BeautifulSoup

from . import config


def document_key(s: str) -> str:
    """Canonical document number for every comparison or join (apply to both sides): GEARS writes DRE
    quarterly numbers without the dash in some reports ("DREQTR1-..." vs "DRE-QTR1-...")."""
    s = (s or "").strip()
    return re.sub(r"^DREQTR(\d)", r"DRE-QTR\1", s, flags=re.I)


def classify_kind(application_id: str) -> str:
    """invoice | qtr | grant. '-INV-' first: it is the more specific signal."""
    upper = (application_id or "").upper()
    if "-INV-" in upper:
        return "invoice"
    if "QTR" in upper:
        return "qtr"
    return "grant"


def guid_from_url(url: str) -> str:
    m = re.search(r"documentGUID=([0-9A-Fa-f-]{36})", url or "")
    return m.group(1).lower() if m else ""


def _absolute_url(href: str) -> str:
    """Portal anchors are relative ('../DocumentFramework?...' or '/Document...')."""
    href = href.strip()
    if href.startswith("http"):
        return href
    return config.BASE_URL + "/" + href.lstrip("./")


def normalise_number(value):
    """'$1,234.50' -> 1234.5, '($200.00)' -> -200.0, blank -> 0.0; non-numeric text is returned unchanged.
    Only for known-numeric fields: identifiers (ZIP, grant numbers) would lose leading zeros."""
    if value is None:
        return value
    s = str(value).strip()
    if s == "":
        return 0.0
    negative = s.startswith("(") and s.endswith(")")
    cleaned = s.strip("()").replace("$", "").replace(",", "").strip()
    if cleaned in ("", "-", "—"):
        return 0.0
    try:
        n = float(cleaned)
    except ValueError:
        return value
    return -n if negative else n


def _text(value) -> str:
    return " | ".join(value) if isinstance(value, list) else (value or "")


def _last_text(value) -> str:
    """A field repeated across a document's versions: its latest non-empty value."""
    vals = [str(v).strip() for v in (value if isinstance(value, list) else [value]) if str(v or "").strip()]
    return vals[-1] if vals else ""


# ── Sensitive filter: applied as each page is read, and again before publishing ──
# Never kept: names, titles and hourly rates on salary forms; UEI / EIN / FEIN / DUNS / vendor IDs.
# Case-sensitive on purpose: "EIN" must not match words like "Reimbursement".
SENSITIVE_NAME_RE = re.compile(r"UEI|EUI|FEIN|EIN(?![a-z])|DUNS|Duns|[Vv]endor")
SALARY_BLOCK_MARKER = "HourlyRate"   # in a block with this field only totals survive
# Personnel tables without a bare HourlyRate field (EDUC PersonName / PersonTitle, EE/DRE variants):
# dropped in every block. Aggregates (HourlyRateTotal, PersonnelTotalOP) stay.
SALARY_PERSON_RE = re.compile(r"^Person(Name|Title)|^HourlyRate(?!Total)")


def _keep_salary_field(name: str) -> bool:
    return "Total" in name or name.startswith("lbl")


def _is_sensitive_name(name: str) -> bool:
    return bool(SENSITIVE_NAME_RE.search(name) or SALARY_PERSON_RE.search(name))


def drop_sensitive(blocks: list[dict]) -> list[dict]:
    out = []
    for block in blocks:
        salary_block = any(f["name"] == SALARY_BLOCK_MARKER for f in block["fields"])
        fields = [f for f in block["fields"] if not _is_sensitive_name(f["name"])]
        if salary_block:
            fields = [f for f in fields if _keep_salary_field(f["name"])]
        out.append({**block, "fields": fields})
    return out


def scrub_sensitive(obj):
    """Drop every sensitive key at any depth: the last line of defence before publishing
    (the legacy FY19-24 file carries 'Federal UEI Number' on every grant)."""
    if isinstance(obj, dict):
        return {k: scrub_sensitive(v) for k, v in obj.items() if not _is_sensitive_name(str(k))}
    if isinstance(obj, list):
        return [scrub_sensitive(v) for v in obj]
    return obj


# ── Report guards ────────────────────────────────────────────────────────────
REPORT_DROP_COLUMNS = {"FAIN Report": {"UEI/DUNS Number", "STARS Vendor Number", "Vision Vendor ID"}}
# A renamed or missing column must stop the run, never be read as blank: an empty Status would
# trigger ~1,900 full reads, and an empty key would publish a dataset with no documents.
REQUIRED_COLUMNS = {
    "Application Status Report SHSO": ("Application ID", "Grantee", "Status", "Status Date"),
    "Status Report": ("Application ID", "Status"),
    "SHSO Financial Report": ("Document Name", "Grant Number"),
    "Supervisors Report": ("Document Name", "Funding Source"),
    "AOT RequisitionClaimsInvoices 2025": ("Invoice Number", "Status", "Document URL"),
    "AOT MonitoringReporting 2025": ("Report Number", "Status", "Document URL"),
}
REPORT_KEY_COLUMN = {"Application Status Report SHSO": "Application ID", "Status Report": "Application ID",
                     "AOT RequisitionClaimsInvoices 2025": "Invoice Number",
                     "AOT MonitoringReporting 2025": "Report Number"}
NONEMPTY_REPORTS = {"Application Status Report SHSO", "Status Report"}
REGISTER_HEADERS = ("Grant Number", "Organization", "Grant Name", "Status", "Sub Code", "Status Date")
# Vendor defect: the AOT MonitoringReporting grid's column titles are in a different order from its data.
# Relabel by position only when the titles arrive in exactly this known-wrong order.
VENDOR_HEADER_FIXES = {
    "AOT MonitoringReporting 2025": (
        ("Report Number", "Report Name", "Sub Code", "Organization", "Status", "Status Date"),
        ("Report Number", "Organization", "Report Name", "Status", "Sub Code", "Status Date"),
    ),
}


def check_aot_alignment(name: str, rows: list[dict]) -> None:
    """A status is never a 4-digit year, and an organization never starts like a document status."""
    for i, row in enumerate(rows, 1):
        status = str(row.get("Status", "")).strip()
        org = str(row.get("Organization", "")).strip()
        if re.fullmatch(r"\d{4}", status) or re.match(r"(Progress Report|Invoice|Payment)", org):
            raise ValueError(f"[{name}] column misalignment in row {i}: Status or Organization holds another "
                             f"column's value -- headers no longer match cells; refusing to map")


def correct_vendor_headers(name: str, rows: list[dict]) -> list[dict]:
    fix = VENDOR_HEADER_FIXES.get(name)
    if not fix or not rows:
        return rows
    wrong, right = fix
    if tuple(k for k in rows[0] if k != "Document URL") != wrong:
        return rows
    out = []
    for r in rows:
        fixed = {label: r[old] for old, label in zip(wrong, right)}
        fixed["Document URL"] = r.get("Document URL", "")
        out.append(fixed)
    return out


def drop_report_columns(name: str, rows: list[dict]) -> list[dict]:
    drop = REPORT_DROP_COLUMNS.get(name, set())
    return [{k: v for k, v in r.items() if k not in drop and not SENSITIVE_NAME_RE.search(k)}
            for r in rows]


def check_required_columns(name: str, headers: list[str], rows: list[dict]) -> None:
    if not rows and name in NONEMPTY_REPORTS:
        raise ValueError(f"[{name}] returned no rows -- refusing to treat GEARS as empty")
    if not rows:
        return
    for col in REQUIRED_COLUMNS.get(name, ()):
        if col not in headers:
            raise ValueError(f"[{name}] missing column '{col}' (got {headers!r}) -- the report changed")
    key = REPORT_KEY_COLUMN.get(name)
    if key and any(not str(r.get(key, "")).strip() for r in rows):
        raise ValueError(f"[{name}] blank '{key}' in some rows -- the report changed")


def check_register_headers(headers: list[str]) -> None:
    """The register parser reads cells by position, so its headers must be in order."""
    got = [h.lower() for h in headers[:len(REGISTER_HEADERS)]]
    if len(got) < len(REGISTER_HEADERS) or not all(
            g.startswith(want.lower()) for g, want in zip(got, REGISTER_HEADERS)):
        raise ValueError(f"register columns changed: expected {list(REGISTER_HEADERS)}, got {headers!r}")


def parse_kendo_grid(html: str) -> tuple[list[str], list[dict], int]:
    """(headers, rows, pager total) of a ReportBuilder grid. Each row keeps its documentGUID link as
    'Document URL'. Raises ValueError on anything missing or misaligned: never partial data."""
    soup = BeautifulSoup(html, "html.parser")
    grid = soup.select_one("div.k-grid")
    if grid is None:
        raise ValueError("parse_kendo_grid: no div.k-grid found in HTML")
    header_cells = grid.select("th")
    if not header_cells:
        raise ValueError("parse_kendo_grid: no header cells (th) found in div.k-grid")
    headers = [th.get_text(strip=True) for th in header_cells]
    table = grid.select_one("table.k-grid-table")
    if table is None:
        raise ValueError("parse_kendo_grid: no table.k-grid-table found in div.k-grid")

    rows: list[dict] = []
    for tr in table.find_all("tr"):
        cells = tr.find_all("td", recursive=False)
        if not cells:
            continue   # e.g. a "no records" banner
        values = [td.get_text(strip=True) for td in cells]
        link = tr.select_one("a[href*=documentGUID]")
        if len(values) != len(headers):
            raise ValueError(f"parse_kendo_grid: row has {len(values)} cells but there are {len(headers)} headers "
                             f"-- refusing to misalign data (headers={headers!r})")
        row = dict(zip(headers, values))
        row["Document URL"] = _absolute_url(link.get("href", "")) if link else ""
        rows.append(row)

    pager = soup.select_one("span.k-pager-info")
    if pager is None:
        raise ValueError("parse_kendo_grid: no span.k-pager-info found -- cannot determine total")
    pager_text = pager.get_text(strip=True)
    m = re.search(r"of\s+([\d,]+)\s+items", pager_text)
    if not m:
        raise ValueError(f"parse_kendo_grid: could not parse total out of pager text {pager_text!r}")
    return headers, rows, int(m.group(1).replace(",", ""))


def parse_register_page(html: str) -> list[dict]:
    """One page of the grant register (table#DocumentList, plain HTML). The Grant Number cell holds hidden
    spans (ObjectGUID, TooltipValue, OrgGuid) beside the visible anchor: they are read, then removed,
    before the number is read. Values are stripped only at the ends: some grant numbers contain a real
    internal space ("EDUC-2025-Vergennes -00016-...")."""
    soup = BeautifulSoup(html, "html.parser")
    table = soup.select_one("table#DocumentList")
    if table is None:
        raise ValueError("parse_register_page: no table#DocumentList found in HTML")
    check_register_headers([" ".join(th.get_text(" ", strip=True).split()) for th in table.find_all("th")])

    rows: list[dict] = []
    for tr in table.find_all("tr"):
        cells = tr.find_all("td", recursive=False)
        if len(cells) < 6:
            continue
        grant_td = cells[0]
        hidden_spans = grant_td.select("span[hidden]")
        document_guid = raw_tooltip = org_guid = ""
        for span in hidden_spans:
            span_name = span.get("name", "")
            text = span.get_text().strip()
            if span_name.endswith(".ObjectGUID"):
                document_guid = text
            elif span_name.endswith(".TooltipValue"):
                raw_tooltip = text
            elif span_name.endswith(".OrgGuid"):
                org_guid = text
        for span in hidden_spans:
            span.decompose()

        anchor = grant_td.select_one("a.documentIdentifier")
        if anchor is None:
            continue
        href = anchor.get("href", "")
        org_td = cells[1]
        org_anchor = org_td.select_one("a")
        organization = org_anchor.get_text().strip() if org_anchor is not None else org_td.get_text().strip()
        org_href = org_anchor.get("href", "") if org_anchor is not None else ""
        project_title = re.sub(r"^Project Title:\s*", "", raw_tooltip, flags=re.IGNORECASE)
        project_title = re.sub(r"\s+", " ", project_title).strip()
        rows.append({
            "Grant Number": anchor.get_text().strip(),
            "Organization": organization,
            "Grant Name": cells[2].get_text().strip(),
            "Status": cells[3].get_text().strip(),
            "Sub Code": cells[4].get_text().strip(),
            "Status Date": cells[5].get_text().strip(),
            "Landing Page": f"{config.BASE_URL}{href}" if href else "",
            "Document GUID": document_guid,
            "Org GUID": org_guid,
            "Project Title": project_title,
            "Org Page": f"{config.BASE_URL}{org_href}" if org_href else "",
        })
    return rows


# ── Document pages ───────────────────────────────────────────────────────────
# Session-scoped pages carry the open document's number in #docAuxNavTopperLink;
# every parser returns it as "doc" for the context check.
INSURANCE_POLICIES = {   # type -> (amount alias, effective alias, expiration alias)
    "Each_Occurence": ("Amount_Each_Occurence", "PolicyEffective_Each_Occurence", "PolicyExpiration_Each_Occurence"),
    "General_Aggregate": ("Amount_General_Aggregate", "PolicyEffective_General_Aggregate", "PolicyExpiration_General_Aggregate"),
    "Products": ("Amount_Products", "PolicyEffective_Products", "PolicyExpiration_Products"),
    "Personal": ("Amount_Personal", "PolicyEffective_Personal", "PolicyExpiration_Personal"),
    "Auto": ("Amount_Auto", "PolicyEffective_Auto", "PolicyExpiration_Auto"),
    "WC": ("AmountWC", "PolicyEffectiveWC", "PolicyExpiresWC"),
}
ORG_PAGE_FIELDS = {"name": "Org_Name", "phone": "Org_Phone", "address": "Org_Address",
                   "address2": "Org_Address2", "city": "Org_City", "zip": "Org_ZipCode"}


def _doc_number(soup: BeautifulSoup) -> str:
    top = soup.find(id="docAuxNavTopperLink")
    return top.get_text(strip=True) if top else ""


def _int(text: str) -> int:
    text = text.strip()
    return int(text) if text.isdigit() else 0


def parse_mod_summary(html: str) -> dict:
    """{"doc", "blocks": [{"saved", "by", "versions", "fields": [{"name","value","f","r","s","p"[,"was"]}]}]}:
    `value` is the current saved value (Version B); `saved` is when that form was last saved and `by` who saved
    it (GEARS' "Last modified by"); `versions` the two dates GEARS compares; `was` the Version A value, kept only
    when it is filled and differs (a blank Version A is the form's first save). The fingerprint of an edit."""
    soup = BeautifulSoup(html, "html.parser")
    blocks = []
    for panel in soup.select("div.panel"):
        table = panel.find("table")
        if table is None:
            continue
        on = panel.find("span", string=re.compile(r"^\s*On:"))
        saved = on.get_text(strip=True)[3:].strip() if on else ""
        by = panel.find("span", string=re.compile(r"^\s*Last modified by:"))
        heads = [th.get_text(" ", strip=True) for th in table.find_all("th")]
        versions = [re.sub(r"^Version [AB]\s*-\s*", "", h) for h in heads if re.match(r"Version [AB]\b", h)]
        fields = []
        for tr in table.select("tbody tr"):
            cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            if len(cells) < 8:
                continue
            fld = {"name": cells[0], "value": cells[2],
                   "f": _int(cells[4]), "r": _int(cells[5]), "s": _int(cells[6]), "p": _int(cells[7])}
            if cells[1] and cells[1] != cells[2]:
                fld["was"] = cells[1]
            fields.append(fld)
        blocks.append({"saved": saved, "by": by.get_text(strip=True).split(":", 1)[1].strip() if by else "",
                       "versions": versions, "fields": fields})
    return {"doc": _doc_number(soup), "blocks": blocks}


def fields_to_dict(blocks: list[dict]) -> dict:
    """{name: value}; a name repeated across rows becomes a list in row order (e.g. a QTR's CurrentTotal)."""
    rows: dict[str, list[tuple[int, str]]] = {}
    for block in blocks:
        for fld in block["fields"]:
            rows.setdefault(fld["name"], []).append((fld["r"], fld["value"]))
    out: dict = {}
    for name, vals in rows.items():
        out[name] = vals[0][1] if len(vals) == 1 else [v for _, v in sorted(vals, key=lambda x: x[0])]
    return out


def parse_status_history(html: str) -> dict:
    """{"doc", "steps": [{"seq","status","at","person","notes"}]} from table#DocumentProcessStepList."""
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", id="DocumentProcessStepList")
    steps = []
    if table is not None:
        for tr in table.select("tbody tr"):
            cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            if len(cells) < 3:
                continue
            steps.append({"seq": len(steps) + 1, "status": cells[0], "at": cells[1],
                          "person": cells[2], "notes": cells[3] if len(cells) > 3 else ""})
    return {"doc": _doc_number(soup), "steps": steps}


def count_attachments(html: str) -> dict:
    """{"doc", "count"}: data rows only; names and links are never read."""
    soup = BeautifulSoup(html, "html.parser")
    # an empty table shows one "No records" row spanning every column: not an attachment
    count = sum(1 for table in soup.find_all("table") for tr in table.select("tbody tr")
                if tr.find("td") and not (len(tr.find_all("td")) == 1 and tr.find("td").get("colspan")))
    return {"doc": _doc_number(soup), "count": count}


def parse_org_page(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    out = {}
    for key, elem_id in ORG_PAGE_FIELDS.items():
        el = soup.find(id=elem_id)
        out[key] = (el.get("value") or "").strip() if el else ""
    return out


def _alias_value(soup: BeautifulSoup, alias: str) -> str:
    el = soup.find(attrs={"data-igx-alias": alias})
    if el is None:
        return ""
    return (el.get("data-igx-saved") or el.get("value") or "").strip()


def _alias_checked(soup: BeautifulSoup, alias: str) -> Optional[bool]:
    el = soup.find(attrs={"data-igx-alias": alias})
    return None if el is None else el.has_attr("checked")


def parse_insurance(html: str) -> dict:
    """{"year", "vlct", "policies": [...]}. Only the policy fields and the Yes_VLCT box are read; upload
    inputs are never touched. `vlct` is None when the page has no such box."""
    soup = BeautifulSoup(html, "html.parser")
    policies = [{"type": ptype, "amount": _alias_value(soup, amount), "effective": _alias_value(soup, effective),
                 "expires": _alias_value(soup, expires)}
                for ptype, (amount, effective, expires) in INSURANCE_POLICIES.items()]
    return {"year": _alias_value(soup, "Year"), "vlct": _alias_checked(soup, "Yes_VLCT"), "policies": policies}


SIDE_PANELS = {"invoices": "5000008", "qtrs": "5000009"}   # SHSO Invoice / SHSO Progress Report


def parse_side_panel(html: str) -> dict:
    """The grant landing page's side panel: every invoice and QTR filed under the grant, the authoritative
    child -> grant link. {"invoices"|"qtrs": [{"number","status","period","url"}]}"""
    soup = BeautifulSoup(html, "html.parser")
    out = {}
    for key, parent_id in SIDE_PANELS.items():
        rows, period = [], ""
        box = soup.find("div", {"class": "auxNavSubWindow", "data-aux-nav-parent-id": parent_id})
        scroll = box.find("div", class_="auxNavScrollable") if box else None
        for child in (scroll.children if scroll else []):
            if not hasattr(child, "get") or "auxNavSubRow" not in " ".join(child.get("class", [])):
                continue
            link = child.find("a")
            if link is None:
                period = child.get_text(strip=True)
                continue
            aria = link.get("aria-label", "")
            num, status = aria.split(": ", 1) if ": " in aria else (aria, "")
            rows.append({"number": document_key(num), "status": status.strip(), "period": period,
                         "url": _absolute_url(link.get("href", ""))})
        out[key] = rows
    return out


# A grant's form pages have URLs that name the FORM, not the grant (GEARS shows whichever document the
# session opened last); the dashboard opens the landing page first, then the form. The signed agreement
# file (IGXUtility/GetFile) is addressable on its own. Labels differ by program; DRE suffixes "DRE".
FORM_LINK_RULES = {
    "project_details": re.compile(r"^(Project Details|Applicant Narrative\s*[:-]\s*Local Problem Identification( DRE)?)$", re.I),
    "indirect_costs": re.compile(r"^Indirect Costs\b", re.I),
    "scoring_sheet": re.compile(r"^Scoring Sheet(\s*-\s*DRE)?$", re.I),
}
AGREEMENT_TYPE_RE = re.compile(r"-(GR|LU|MU)\d+")


def parse_form_links(html: str, number: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    anchors = [(" ".join(a.get_text(" ").split()), a.get("href", "")) for a in soup.find_all("a", href=True)]
    absolute = lambda h: h if h.startswith("http") else config.BASE_URL + h
    out: dict = {}
    # Agreement files by type, by name only (D-30): GR -> "Grant Agreement" (+ "Grant Amendment"),
    # MU -> "MOU" (+ "MOU Amendment"); LU agreements are internal, none is looked for.
    files = [(t, h) for t, h in anchors if "GetFile" in h]
    kind = (AGREEMENT_TYPE_RE.search(number) or [None, None])[1]
    out["agreement_expected"] = kind in ("GR", "MU")
    amend = lambda t: re.search(r"amend", t, re.I)
    if kind == "GR":
        base = [(t, h) for t, h in files if re.search(r"grant\s*agreement", t, re.I) and not amend(t)]
        amends = [(t, h) for t, h in files if re.search(r"grant\s*amendment", t, re.I)]
    elif kind == "MU":
        base = [(t, h) for t, h in files if re.search(r"\bmou\b", t, re.I) and not amend(t)]
        amends = [(t, h) for t, h in files if re.search(r"\bmou\b", t, re.I) and amend(t)]
    else:
        base, amends = [], []
    if base:
        out["agreement_pdf"], out["agreement_pdf_name"] = absolute(base[0][1]), base[0][0]
    if amends:
        out["amendment_pdfs"] = [{"name": t, "url": absolute(h)} for t, h in amends]
    forms = [(t, h) for t, h in anchors if "DocumentFramework/DocumentForm?" in h]
    for key, rule in FORM_LINK_RULES.items():
        hit = next((h for t, h in forms if rule.search(t)), None)
        if hit:
            out[key] = absolute(hit)
    # the agreement form: MOU wording for LU/MU agreements, the plain one for GR; never "Signatures"
    mou = bool(re.search(r"-(LU|MU)\d+", number))
    cands = [(t, h) for t, h in forms if re.search(r"Grant Agreement\b", t, re.I) and "signature" not in t.lower()
             and (("mou" in t.lower()) == mou)]
    cands.sort(key=lambda th: (th[0].lower() != "grant agreement", "equipment" in th[0].lower(), len(th[0])))
    if cands:
        out["agreement"] = absolute(cands[0][1])
    return out


def has_links(links: dict) -> bool:
    """True when a landing-page parse found at least one link (not just flags)."""
    return any(isinstance(v, (str, list)) and v for k, v in links.items() if not k.endswith("_name"))
