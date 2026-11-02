"""Final-review findings (2026-11-01), each pinned by a test that failed first."""
import asyncio
import json

import pytest

from test_cycle import ASR, asr_row, env, run  # noqa: F401  (fixture re-used)
from test_stage_g import inputs


# ── #1 legacy UEIs reached the published dataset ─────────────────────────────
def test_published_dataset_has_no_sensitive_keys(m, fixture, tmp_path, monkeypatch):
    monkeypatch.setattr(m, "API_DIR", tmp_path)
    args = inputs(m, fixture)
    args["legacy"] = {"grants": [{"Grant Number": "OLD-1", "Federal UEI Number": "X1",
                                  "nested": {"VendorNumber": "V"}}]}
    ds = m.build_dataset(**args)
    m.publish_dataset(ds, {})
    text = (tmp_path / json.loads((tmp_path / "manifest.json").read_text())["current"]).read_text()
    assert "Federal UEI Number" not in text and "VendorNumber" not in text
    assert "OLD-1" in text


# ── #2 a renamed/missing report column must fail loudly ──────────────────────
def test_missing_required_column_fails(m):
    rows = [{"Grantee": "T", "Application ID": "G-1", "Statuz": "A", "Status Date": "x"}]
    with pytest.raises(ValueError, match="missing column 'Status'"):
        m.check_required_columns(ASR, list(rows[0]), rows)


def test_blank_key_values_fail(m):
    rows = [{"Grantee": "T", "Application ID": "", "Status": "A", "Status Date": "x"}]
    with pytest.raises(ValueError, match="blank"):
        m.check_required_columns(ASR, list(rows[0]), rows)


def test_register_header_order_checked(m):
    good = ["Grant Number", "Organization", "Grant Name", "Status", "Sub Code", "Status Date"]
    m.check_register_headers(good + ["Extra"])
    with pytest.raises(ValueError, match="register"):
        m.check_register_headers(["Grant Number", "Organization", "Status", "Grant Name", "Sub Code", "Status Date"])


# ── #3 a pending grant must get its URL back ─────────────────────────────────
def test_pending_grant_gets_url_from_register(m):
    register = [{"Grant Number": "G-1", "Document GUID": "AAAA", "Landing Page": "https://x/landing"}]
    work = m.plan_pulls([asr_row("G-1", "Review Complete")], set(), {}, {}, register,
                        [{"id": "G-1", "kind": "grant", "parts": ["history"]}])
    assert work[0]["url"] == "https://x/landing" and work[0]["guid"] == "aaaa"


def test_pending_invoice_gets_url_from_store(m):
    store = {"bbbb": {"number": "EE-INV-Jul-2026-T-00001", "url": "https://x/inv"}}
    work = m.plan_pulls([asr_row("EE-INV-Jul-2026-T-00001", "Program Coordinator In Review")], set(), {},
                        store, [], [{"id": "EE-INV-Jul-2026-T-00001", "kind": "invoice", "parts": ["full"]}])
    assert work[0]["url"] == "https://x/inv" and work[0]["guid"] == "bbbb"


# ── #4 login redirect during report navigation = session expired ─────────────
class RedirectPage:
    url = "about:blank"

    async def goto(self, url, timeout=None):
        self.url = "https://grants.vermont.gov/IGXLogin?ReturnUrl=x"


def test_report_navigation_detects_login(m, monkeypatch):
    monkeypatch.setattr(m, "NAV_PAUSE", 0)
    with pytest.raises(m.SessionExpired):
        asyncio.run(m._scrape_report_raw(RedirectPage(), "guid", ASR))


def test_register_navigation_detects_login(m, monkeypatch):
    monkeypatch.setattr(m, "NAV_PAUSE", 0)
    with pytest.raises(m.SessionExpired):
        asyncio.run(m.run_stage_b(RedirectPage()))


# ── #5 deep-pass resume must refresh documents whose status moved ────────────
def test_resume_refreshes_moved_status(m):
    store = {}
    m.upsert_doc(store, "aaaa", "invoice", "INV-1", "Program Coordinator In Review",
                 {"fields": {}, "history": [], "pulled_at": "t"})
    m.upsert_doc(store, "bbbb", "invoice", "INV-2", "Payment Processed",
                 {"fields": {}, "history": [], "pulled_at": "t"})
    docs = [{"id": "INV-1", "kind": "invoice", "status": "Payment Processed", "url": "u1", "guid": "aaaa"},
            {"id": "INV-2", "kind": "invoice", "status": "Payment Processed", "url": "u2", "guid": "bbbb"}]
    todo = m.deep_todo(docs, store)
    assert [d["id"] for d in todo] == ["INV-1"]


# ── #6 history must come with a step backwards and with submission ───────────
@pytest.mark.parametrize("prior,status", [
    ("Program Coordinator In Review", "Invoice Modifications Required"),
    ("Invoice in Process", "Program Coordinator In Review"),
])
def test_history_pulled_with_regression_and_submission(m, prior, status):
    rec = {"status": prior, "has_full": True, "has_history": False, "following": False, "frozen": False}
    assert "history" in m.decide_pull("invoice", rec, status)


# ── #7 every report and the contacts drop sensitive columns ──────────────────
def test_any_report_drops_sensitive_columns(m):
    rows = [{"Document Name": "D", "Federal UEI Number": "U", "Vendor ID": "V", "Hours": "3"}]
    assert m.drop_report_columns("Supervisors Report", rows) == [{"Document Name": "D", "Hours": "3"}]


def test_contacts_are_an_allow_list(m, fixture):
    args = inputs(m, fixture)
    args["status_rows"][3]["Federal UEI Number"] = "U"
    args["status_rows"][3]["Mystery"] = "M"
    g = m.build_dataset(**args)["grants"][0]
    assert g["contacts"] == {"Project Director": "Pat Example", "PD Email": "pat@example.org"}
