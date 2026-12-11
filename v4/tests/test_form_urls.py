"""D-38: each grant's own form addresses, captured once per grant by the deep run."""
import asyncio

from ggm import deep, gears

LANDING = "https://grants.vermont.gov/DocumentFramework?documentGUID=11111111-2222-3333-4444-555555555555"
SHARED = "https://grants.vermont.gov/DocumentFramework/DocumentForm?omnGUID=aaaa&pgeGUID={pge}"
PGE = {"project_details": "11111111-0000-0000-0000-000000000001", "scoring_sheet": "11111111-0000-0000-0000-000000000003"}


class FormPage:
    """A grant landing page whose sidebar click opens the form with an opgGUID; `shows` is the grant GEARS renders."""
    def __init__(self, shows, opg=True):
        self.url, self.shows, self.opg, self.clicks = "about:blank", shows, opg, []

    async def goto(self, url, timeout=None):
        self.url = url

    async def content(self):
        return "<html>landing</html>"

    async def click(self, selector, timeout=None):
        self.clicks.append(selector)
        pge = selector.split("pgeGUID=")[1].rstrip('"]')
        self.url = SHARED.format(pge=pge) + ("&opgGUID=99999999-0000-0000-0000-00000000000" + pge[-1] if self.opg else "")

    async def wait_for_load_state(self, state, timeout=None):
        pass

    async def evaluate(self, script):
        return self.shows


def links():
    return {k: SHARED.format(pge=v) for k, v in PGE.items()}


def test_capture_keeps_only_addresses_that_show_this_grant(no_settle):
    got = asyncio.run(gears.capture_form_urls(FormPage("EDUC-2027-TEST-00001-MU0001"), "EDUC-2027-TEST-00001-MU0001", LANDING, links()))
    assert set(got) == {"project_details", "scoring_sheet"} and all("opgGUID=" in u for u in got.values())
    # GEARS shows another grant: nothing is kept (never a link to the wrong grant)
    assert asyncio.run(gears.capture_form_urls(FormPage("EDUC-2027-OTHER-00002-MU0002"), "EDUC-2027-TEST-00001-MU0001", LANDING, links())) == {}
    # no opgGUID in the address: nothing is kept
    assert asyncio.run(gears.capture_form_urls(FormPage("EDUC-2027-TEST-00001-MU0001", opg=False), "EDUC-2027-TEST-00001-MU0001", LANDING, links())) == {}


def test_deep_captures_once_per_grant_and_never_for_denied(dirs, monkeypatch):
    calls = []

    async def fake_capture(page, number, url, wanted):
        calls.append((number, sorted(wanted)))
        return {k: v + "&opgGUID=x" for k, v in wanted.items()}
    monkeypatch.setattr(gears, "capture_form_urls", fake_capture)
    store = {
        "a": {"kind": "grant", "number": "G-A", "url": LANDING, "status": "Agreement Executed", "links": links(),
              "form_urls": {"project_details": "kept"}},
        "b": {"kind": "grant", "number": "G-B", "url": LANDING, "status": "Application Denied", "links": links()},
        "c": {"kind": "grant", "number": "G-C", "url": LANDING, "status": "Review Complete", "links": links(),
              "form_urls": {k: "done" for k in PGE}},
        "d": {"kind": "invoice", "number": "INV", "url": LANDING, "links": links()},
    }
    assert asyncio.run(deep.capture_forms(None, store)) == 1
    assert calls == [("G-A", ["scoring_sheet"])]                       # only the missing form, only grant A
    assert store["a"]["form_urls"]["project_details"] == "kept" and store["a"]["form_urls"]["scoring_sheet"].endswith("opgGUID=x")


def test_a_slow_landing_page_skips_the_form_and_captures_are_saved_on_failure(dirs, monkeypatch, no_settle):
    from playwright.async_api import TimeoutError as PlaywrightTimeout

    class SlowPage(FormPage):
        async def goto(self, url, timeout=None):
            raise PlaywrightTimeout("slow GEARS")
    assert asyncio.run(gears.capture_form_urls(SlowPage("X"), "X", LANDING, links())) == {}

    from ggm import config, store
    done = []

    async def capture_then_fail(page, number, url, wanted):
        if done:
            raise RuntimeError("browser closed")
        done.append(number)
        return {"scoring_sheet": "own&opgGUID=1"}
    monkeypatch.setattr(gears, "capture_form_urls", capture_then_fail)
    ds = {k: {"kind": "grant", "number": k, "url": LANDING, "status": "Review Complete", "links": links()} for k in ("g1", "g2")}
    try:
        asyncio.run(deep.capture_forms(None, ds))
    except RuntimeError:
        pass
    saved = store.load_store(config.DOC_STORE)
    assert saved["g1"]["form_urls"] == {"scoring_sheet": "own&opgGUID=1"}   # kept although the run failed
