"""GEARS' own Modification Summary error (vendor issue, docs/GEARS-MODSUM-ERROR-*):
the document is kept with what IS readable, marked detail-blocked, never frozen,
retried weekly, and no longer stops the deep pass from completing."""
import asyncio
from datetime import datetime, timedelta, timezone

from test_fetch import LANDING, FakePage, _routes, no_settle  # noqa: F401

ERROR_URL = "https://grants.vermont.gov/ErrorHandler?aspxerrorpath=/DocumentFramework/DocumentModificationSummary"
ERROR_HTML = ("<html><body><h1>Error Processing Request</h1><p>An error has occurred, please contact support.</p>"
              '<strong>Error ID: </strong><span id="errID">22cba3bd-81c1-4a7f-a068-861b8c5c1437</span>'
              "</body></html>")   # same shape as the live page (2026-11-08)
NUM = "EE-INV-Jul-2026-TestTown-00099"


class ErrorPage(FakePage):
    async def goto(self, url, timeout=None):
        await super().goto(url, timeout)
        if url.endswith("/DocumentFramework/DocumentModificationSummary"):
            self.url = ERROR_URL


def _page(fixture):
    routes = _routes(fixture, NUM)
    routes = {"ErrorHandler": ERROR_HTML, **routes}
    return ErrorPage(routes)


def test_modsum_error_keeps_history_and_marks_blocked(m, fixture, no_settle):
    doc = asyncio.run(m.fetch_document(_page(fixture), NUM, LANDING, {"full", "history"}))
    assert doc is not None
    assert "fields" not in doc
    assert len(doc["history"]) == 6 and doc["attachments"] == 3
    assert doc["detail_blocked"]["reason"] == "gears_modsum_error"
    assert doc["detail_blocked"]["error_id"] == "22cba3bd-81c1-4a7f-a068-861b8c5c1437"


def test_blocked_record_never_freezes_and_clears_when_fixed(m):
    store = {}
    g = "aaaaaaaa-0000-0000-0000-000000000001"
    m.upsert_doc(store, g, "invoice", NUM, "Payment Processed",
                 {"history": [{"seq": 1}], "attachments": 1, "pulled_at": "t",
                  "detail_blocked": {"reason": "gears_modsum_error", "error_id": "x", "at": "t"}})
    rec = store[g]
    assert rec["detail_blocked"]["reason"] == "gears_modsum_error"
    assert rec["has_history"] and not rec["has_full"]
    assert rec["frozen"] is False
    m.upsert_doc(store, g, "invoice", NUM, "Payment Processed",
                 {"fields": {"a": 1}, "blocks": [], "history": [{"seq": 1}], "pulled_at": "t2"})
    assert "detail_blocked" not in rec and rec["has_full"] and rec["frozen"] is True


def _doc(guid, status="Payment Processed"):
    return {"id": NUM, "kind": "invoice", "status": status, "url": "u", "guid": guid}


def test_deep_todo_retries_blocked_weekly(m):
    now = datetime(2026, 11, 10, tzinfo=timezone.utc)
    g = "aaaaaaaa-0000-0000-0000-000000000001"
    # D-34 (2026-12-04): a blocked document is retried on every run, even one tried hours ago
    fresh = {"status": "Payment Processed", "has_full": False, "has_history": True,
             "detail_blocked": {"at": (now - timedelta(hours=3)).isoformat()}}
    assert len(m.deep_todo([_doc(g)], {g: fresh}, now)) == 1
    old = {**fresh, "detail_blocked": {"at": (now - timedelta(days=8)).isoformat()}}
    assert len(m.deep_todo([_doc(g)], {g: old}, now)) == 1
    moved = {**fresh, "status": "Accounts Payable Processing"}
    assert len(m.deep_todo([_doc(g)], {g: moved}, now)) == 1


def test_blocked_retry_picks_oldest_due(m):
    now = datetime(2026, 11, 10, tzinfo=timezone.utc)
    store = {f"g{i}": {"kind": "invoice", "number": f"N{i}", "status": "Payment Processed", "url": f"u{i}",
                       "detail_blocked": {"at": (now - timedelta(days=d)).isoformat()}}
             for i, d in enumerate([9, 3, 20, 8])}
    picks = m.blocked_due(store, now, limit=2)
    assert [p["id"] for p in picks] == ["N2", "N0"]


def test_blocked_retry_every_run(m):
    # D-34 (2026-12-04): tried this morning, still retried this afternoon (GEARS clears documents during the day)
    now = datetime(2026, 12, 4, 21, 0, tzinfo=timezone.utc)
    store = {"a": {"kind": "invoice", "number": "A", "status": "Payment Processed", "url": "u",
                   "detail_blocked": {"at": (now - timedelta(hours=14)).isoformat()}},
             "b": {"kind": "invoice", "number": "B", "status": "Payment Processed", "url": "u",
                   "detail_blocked": {"at": (now - timedelta(minutes=30)).isoformat()}}}
    assert [d["id"] for d in m.blocked_due(store, now)] == ["A", "B"]
