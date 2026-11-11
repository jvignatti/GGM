"""The grant landing page's side panel (SHSO Invoice 5000008 / SHSO Progress Report
5000009) is the authoritative invoice/QTR -> grant link (the v2 'middle table').
It survives the GEARS Modification Summary error, which wipes GrantNumber."""
import asyncio

from test_fetch import FakePage, _routes, no_settle  # noqa: F401
from test_stage_g import inputs

GRANT = "EE-2026-TestTown-00002-GR9002"
GLANDING = "https://grants.vermont.gov/DocumentFramework?documentGUID=GGGGGGGG-0000-0000-0000-000000000001"


def test_parse_side_panel(m, fixture):
    kids = m.parse_side_panel(fixture("landing_grant.html"))
    assert [k["number"] for k in kids["invoices"]] == ["EE-INV-Jul-2026-TestTown-00099", "EE-INV-Aug-2026-TestTown-00100"]
    assert kids["invoices"][1] == {"number": "EE-INV-Aug-2026-TestTown-00100", "status": "Invoice in Process",
                                   "period": "EE August Invoice",
                                   "url": "https://grants.vermont.gov/DocumentFramework/Index?documentGUID=AAAAAAAA-0000-0000-0000-000000000010&sym=X"}
    assert kids["qtrs"][0]["number"] == "DRE-QTR3-2026-TestTown-00071"   # v2 fix: 'DREQTR' -> 'DRE-QTR'
    assert kids["qtrs"][0]["period"] == "Quarter 3"


def test_page_without_panel_has_no_children(m):
    assert m.parse_side_panel("<html><body>invoice landing</body></html>") == {"invoices": [], "qtrs": []}


def test_fetch_grant_keeps_children(m, fixture, no_settle):
    routes = _routes(fixture, GRANT)
    routes["documentGUID"] = fixture("landing_grant.html")
    doc = asyncio.run(m.fetch_document(FakePage(routes), GRANT, GLANDING, {"history"}))
    assert len(doc["children"]["invoices"]) == 2


def test_parent_grant_comes_from_side_panel(m, fixture):
    data = inputs(m, fixture)
    g = data["store"]["gggggggg-0000-0000-0000-000000000001"]
    m.upsert_doc(data["store"], g["guid"], "grant", GRANT, "Agreement Executed",
                 {"children": m.parse_side_panel(fixture("landing_grant.html")), "pulled_at": "t"})
    ds = m.build_dataset(**data)
    aug = next(i for i in ds["invoices"] if i["number"] == "EE-INV-Aug-2026-TestTown-00100")
    assert aug["parent_grant"] == GRANT and aug["parent_source"] == "grant side panel"


def test_parent_grant_falls_back_to_fields(m, fixture):
    ds = m.build_dataset(**inputs(m, fixture))
    jul = next(i for i in ds["invoices"] if i["number"] == "EE-INV-Jul-2026-TestTown-00099")
    assert jul["parent_grant"] == GRANT and jul["parent_source"] == "document fields"


def test_deep_rereads_grants_missing_children(m):
    g = "gggggggg-0000-0000-0000-000000000001"
    d = {"id": GRANT, "kind": "grant", "status": "Agreement Executed", "url": "u", "guid": g}
    rec = {"status": "Agreement Executed", "has_full": True, "has_history": True}
    assert len(m.deep_todo([d], {g: rec})) == 1
    assert m.deep_todo([d], {g: {**rec, "children": {"invoices": [], "qtrs": []}}}) == []
