from ggm import gears


def test_mod_summary_blocks(m, fixture):
    d = m.parse_mod_summary(fixture("modsum_grant.html"))
    assert d["doc"] == "EDUC-2026-TestTown-00001-GR9001-1"
    assert len(d["blocks"]) == 3
    assert d["blocks"][0]["saved"] == "6/10/2025 8:40:08 AM"
    assert d["blocks"][0]["fields"][0] == {"name": "ddlOrganizationAOs", "value": "Alex Example",
                                           "f": 1, "r": 1, "s": 1, "p": 1}


def test_qtr_measures(m, fixture):
    d = m.fields_to_dict(m.parse_mod_summary(fixture("modsum_qtr_educ.html"))["blocks"])
    assert d["CurrentTotal"] == ["710", "54", "8"]
    assert d["Comment"] == "Teens and adults."


def test_status_history(m, fixture):
    h = m.parse_status_history(fixture("status_history.html"))
    assert h["doc"] == "EDUC-INV-Aug-2026-TestTown-00290"
    assert [s["status"] for s in h["steps"]][-1] == "Payment Processed"
    assert h["steps"][3] == {"seq": 4, "status": "Program Administrator In Review",
                             "at": "9/28/2026 2:55:39 PM", "person": "Test Admin", "notes": ""}


def test_attachments_count_only(m, fixture):
    assert m.count_attachments(fixture("attachments.html")) == {
        "doc": "EDUC-INV-Aug-2026-TestTown-00290", "count": 3}


def test_org_page(m, fixture):
    assert m.parse_org_page(fixture("org_page.html")) == {
        "name": "Town of Testville", "phone": "802-555-0100", "address": "PO Box 1",
        "address2": "", "city": "Testville", "zip": "05999"}


def test_insurance_dates(m, fixture):
    ins = m.parse_insurance(fixture("insurance.html"))
    assert ins["year"] == "2027"
    assert len(ins["policies"]) == 6
    assert {"type": "Auto", "amount": "1,000,000.00", "effective": "07/01/2026",
            "expires": "07/01/2027"} in ins["policies"]
    assert {"type": "WC", "amount": "500,000.00", "effective": "01/01/2026",
            "expires": "01/01/2027"} in ins["policies"]
    assert "COI" not in str(ins)


def test_insurance_vlct_box(m):
    box = '<input type="checkbox" data-igx-alias="Yes_VLCT"{}>'
    page = lambda inner: f'<html><body><select data-igx-alias="Year" data-igx-saved="2027"></select>{inner}</body></html>'
    assert m.parse_insurance(page(box.format(' checked=""')))["vlct"] is True
    assert m.parse_insurance(page(box.format("")))["vlct"] is False
    assert m.parse_insurance(page(""))["vlct"] is None      # page without the box: unknown, not exempt


def _landing_html(links):
    return "<html><body>" + "".join(f'<a href="{h}">{t}</a>' for t, h in links) + "</body></html>"


def test_form_links_per_program(m):
    F = "/DocumentFramework/DocumentForm?omnGUID={}&pgeGUID=p"
    ee = _landing_html([("Indirect Costs", F.format("ee-ic")), ("Scoring Sheet", F.format("ee-sc")),
                        ("Grant Agreement Signatures", F.format("sig")), ("MOU Agreement Signatures", F.format("msig")),
                        ("Enforcement Equipment Grant Agreement", F.format("equip")), ("Grant Agreement", F.format("ee-ga")),
                        ("Grant Agreement.pdf", "https://grants.vermont.gov/IGXUtility/GetFile?f=ABC")])
    got = m.parse_form_links(ee, "EE-2025-Winhall-00002-GR1931")
    assert got["agreement"].endswith("omnGUID=ee-ga&pgeGUID=p") and got["indirect_costs"].endswith("ee-ic&pgeGUID=p")
    assert got["agreement_pdf"] == "https://grants.vermont.gov/IGXUtility/GetFile?f=ABC"
    assert got["scoring_sheet"].startswith("https://grants.vermont.gov/DocumentFramework/DocumentForm?")
    dre = _landing_html([("Indirect Costs DRE", F.format("dre-ic")), ("DRE Grant Agreement", F.format("dre-ga")),
                         ("MOU Grant Agreement DRE", F.format("dre-mou"))])
    got = m.parse_form_links(dre, "DRE-2025-Chittenden-00002-GR1907")
    assert "dre-ic" in got["indirect_costs"] and "dre-ga" in got["agreement"] and "project_details" not in got
    trcc = _landing_html([("Project Details", F.format("pd")), ("MOU TRCC Grant Agreement", F.format("trcc-mou")),
                          ("Education Grant Agreement", F.format("educ-ga"))])
    got = m.parse_form_links(trcc, "TRCC-2025-VTRANS-00021-LU0239")   # LU = MOU: the MOU agreement
    assert "trcc-mou" in got["agreement"] and "pd" in got["project_details"]


# A landing page that rendered without its side panel parses to {} and must not wipe the links
# recorded earlier.
def test_unrendered_landing_page_keeps_prior_links(m, no_settle):
    import asyncio
    from test_fetch import FakePage
    docs = {}
    m.upsert_doc(docs, "g1", "grant", "EE-2026-X-00001-GR1", "Agreement Executed",
                 {"links": {"agreement_pdf": "https://old"}})
    doc = asyncio.run(m.fetch_document(FakePage({"documentGUID": "<html></html>"}), "EE-2026-X-00001-GR1",
                                       "https://grants.vermont.gov/DocumentFramework?documentGUID=g1", set()))
    assert "links" not in doc
    m.upsert_doc(docs, "g1", "grant", "EE-2026-X-00001-GR1", "Agreement Executed", doc)
    assert docs["g1"]["links"] == {"agreement_pdf": "https://old"}


# D-30: agreement files by type, by name only: GR -> Grant Agreement (+ Grant
# Amendment), MU -> MOU (+ MOU Amendment), LU -> internal, nothing expected. Never "the first file".
def test_agreement_files_by_type(m):
    G = "https://grants.vermont.gov/IGXUtility/GetFile?f={}"
    gr = _landing_html([("Budget.xlsx", G.format("b")), ("Grant Agreement.pdf", G.format("ga")),
                        ("Grant Amendment.pdf", G.format("am"))])
    got = m.parse_form_links(gr, "EE-2026-Town-00004-GR2030-1")
    assert got["agreement_pdf"].endswith("f=ga") and got["agreement_pdf_name"] == "Grant Agreement.pdf"
    assert [a["name"] for a in got["amendment_pdfs"]] == ["Grant Amendment.pdf"] and got["agreement_expected"]
    mu = _landing_html([("Letter.pdf", G.format("l")), ("MOU.pdf", G.format("mou")), ("MOU Amendment.pdf", G.format("ma"))])
    got = m.parse_form_links(mu, "EDUC-2026-VDH-00012-MU0459-1")
    assert got["agreement_pdf"].endswith("f=mou") and got["amendment_pdfs"][0]["url"].endswith("f=ma")
    only_other = _landing_html([("Budget.xlsx", G.format("b"))])
    got = m.parse_form_links(only_other, "EE-2026-Town-00004-GR2030")
    assert "agreement_pdf" not in got and got["agreement_expected"] is True   # not found: no guess
    lu = _landing_html([("Grant Agreement.pdf", G.format("x"))])
    got = m.parse_form_links(lu, "EE-2026-VTDMV-00017-LU0240")
    assert "agreement_pdf" not in got and got["agreement_expected"] is False


def test_has_links(m):
    assert not m.has_links({"agreement_expected": True})
    assert m.has_links({"agreement_expected": True, "scoring_sheet": "https://x"})


def test_refresh_parent_panels_links_from_gears_only(m, monkeypatch):
    import asyncio
    panel = ('<div class="auxNavSubWindow" data-aux-nav-parent-id="{pid}"><div class="auxNavScrollable">'
             '<div class="auxNavSubRow"><a aria-label="{num}: Progress Report Complete" href="/x"></a></div></div></div>')
    pid = m.SIDE_PANELS["qtrs"]
    store = {"g1": {"guid": "g1", "kind": "grant", "number": "EE-2026-Town-00001-GR1", "url": "u1",
                    "status": "Agreement Executed", "children": {"qtrs": []}},
             "g2": {"guid": "g2", "kind": "grant", "number": "EE-2026-Town-00002-GR2", "url": "u2",
                    "status": "Agreement Executed", "children": {"qtrs": []}},
             "q": {"guid": "q", "kind": "qtr", "number": "EE-QTR5-2026-Town-00100", "status": "Progress Report Complete",
                   "fields": {}}}
    pages = {"u1": "<html></html>", "u2": panel.format(pid=pid, num="EE-QTR5-2026-Town-00100")}
    async def landing(page, number, url): return pages[url]
    monkeypatch.setattr(gears, "landing", landing)
    assert m.unlinked_reports(store) == ["EE-QTR5-2026-Town-00100"]
    assert {g["guid"] for g in m.parent_candidates(store, "EE-QTR5-2026-Town-00100")} == {"g1", "g2"}
    r = asyncio.run(m.refresh_parent_panels(None, store, ["EE-QTR5-2026-Town-00100"]))
    assert r == {"read": 2, "linked": 1, "still_unlinked": []}
    assert store["g1"]["children"] == {"qtrs": []}          # empty panel: kept, not wiped
    assert store["g2"]["children"]["qtrs"][0]["number"] == "EE-QTR5-2026-Town-00100"


def test_mod_summary_keeps_the_fingerprint(m, fixture):
    """Who last saved each form and what a changed field held before: without the name GGM cannot tell
    a person's edit from a stamp left by viewing the form."""
    d = m.parse_mod_summary(fixture("modsum_invoice_ee.html"))
    b = d["blocks"][0]
    assert b["by"] == "Test Person"
    assert b["versions"] == ["1/1/0001 12:00:00 AM", "10/28/2026 10:20:23 PM"]
    assert all("was" not in f for f in b["fields"])   # blank Version A = the form's first save: nothing to keep
    html = fixture("modsum_invoice_ee.html").replace(
        "<td>GrantNumber</td>\n", "<td>GrantNumber</td>\n", 1)
    changed = m.parse_mod_summary(_with_version_a(html, "GrantNumber", "EE-2026-TestTown-00002-GR9001"))
    f = next(f for f in changed["blocks"][0]["fields"] if f["name"] == "GrantNumber")
    assert f["was"] == "EE-2026-TestTown-00002-GR9001" and f["value"] == "EE-2026-TestTown-00002-GR9002"


def _with_version_a(html, field, old):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    for tr in soup.select("div.panel table tbody tr"):
        tds = tr.find_all("td")
        if tds and tds[0].get_text(strip=True) == field:
            tds[1].string = old
            break
    return str(soup)
