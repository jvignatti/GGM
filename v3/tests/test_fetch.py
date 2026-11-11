import asyncio

import pytest

LANDING = "https://grants.vermont.gov/DocumentFramework?documentGUID=11111111-2222-3333-4444-555555555555"


class FakePage:
    """Serves fixture HTML by URL substring; records every goto."""

    def __init__(self, routes, login_after=None):
        self.routes = routes
        self.url = "about:blank"
        self.visits = []
        self.login_after = login_after

    async def goto(self, url, timeout=None):
        self.visits.append(url)
        if self.login_after is not None and len(self.visits) > self.login_after:
            self.url = "https://grants.vermont.gov/IGXLogin?ReturnUrl=x"
        else:
            self.url = url

    async def content(self):
        for key, html in self.routes.items():
            if key in self.url:
                return html
        return "<html></html>"


@pytest.fixture
def no_settle(m, monkeypatch):
    monkeypatch.setattr(m, "DOC_SETTLE", 0)


def _routes(fixture, number):
    def named(html):
        return html.replace("EDUC-INV-Aug-2026-TestTown-00290", number).replace(
            "EE-INV-Jul-2026-TestTown-00099", number)
    return {
        "DocumentStatusHistory": named(fixture("status_history.html")),
        "DocumentModificationSummary": named(fixture("modsum_invoice_ee.html")),
        "DocumentAttachments": named(fixture("attachments.html")),
        "documentGUID": "<html>landing</html>",
    }


def test_full_and_history(m, fixture, no_settle):
    page = FakePage(_routes(fixture, "EE-INV-Jul-2026-TestTown-00099"))
    doc = asyncio.run(m.fetch_document(page, "EE-INV-Jul-2026-TestTown-00099", LANDING, {"full", "history"}))
    assert doc["attachments"] == 3
    assert len(doc["history"]) == 6
    assert doc["fields"]["AdjBgtSalariesDUI"] == "($200.00)"
    assert "EUINumber" not in doc["fields"]
    assert doc["blocks"][0]["saved"] == "9/16/2026 1:50:19 PM"


def test_history_only_skips_form_pages(m, fixture, no_settle):
    page = FakePage(_routes(fixture, "EE-INV-Jul-2026-TestTown-00099"))
    doc = asyncio.run(m.fetch_document(page, "EE-INV-Jul-2026-TestTown-00099", LANDING, {"history"}))
    assert "fields" not in doc and len(doc["history"]) == 6
    assert not any("ModificationSummary" in v or "Attachments" in v for v in page.visits)


def test_mismatch_discarded_after_retry(m, fixture, no_settle):
    page = FakePage(_routes(fixture, "SOME-OTHER-DOCUMENT"))
    doc = asyncio.run(m.fetch_document(page, "EE-INV-Jul-2026-TestTown-00099", LANDING, {"full", "history"}))
    assert doc is None
    assert page.visits.count(LANDING) == 2


def test_login_redirect_raises(m, fixture, no_settle):
    page = FakePage(_routes(fixture, "EE-INV-Jul-2026-TestTown-00099"), login_after=1)
    with pytest.raises(m.SessionExpired):
        asyncio.run(m.fetch_document(page, "EE-INV-Jul-2026-TestTown-00099", LANDING, {"full"}))


def test_fetch_org(m, fixture, no_settle):
    page = FakePage({"Organization/Index": fixture("org_page.html"),
                     "OrganizationDetails": fixture("insurance.html")})
    org = asyncio.run(m.fetch_org(page, "6eabca77-0000-0000-0000-000000000000"))
    assert org["org"]["city"] == "Testville"
    assert org["insurance"]["year"] == "2027"
    assert any("keyID=6eabca77-0000-0000-0000-000000000000" in v for v in page.visits)


def test_page_timeout_is_a_failed_document_not_a_crash(m, fixture, no_settle):
    from playwright.async_api import TimeoutError as PlaywrightTimeout

    class HangingPage(FakePage):
        async def goto(self, url, timeout=None):
            self.visits.append(url)
            raise PlaywrightTimeout("Page.goto: Timeout 25000ms exceeded.")

    page = HangingPage({})
    doc = asyncio.run(m.fetch_document(page, "EE-INV-Jul-2026-TestTown-00099", LANDING, {"full", "history"}))
    assert doc is None
    assert page.visits.count(LANDING) == 2
