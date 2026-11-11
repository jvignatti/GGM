import asyncio
import json

import pytest

ASR = "Application Status Report SHSO"


def url(n):
    return f"https://grants.vermont.gov/DocumentFramework?documentGUID=AAAAAAAA-0000-0000-0000-00000000000{n}&sym=X"


@pytest.fixture
def env(m, tmp_path, monkeypatch):
    for name, rel in [("OUTPUT_DIR", ""), ("SNAPSHOT_DIR", "snapshots"), ("DOC_STORE", "doc_store.json"),
                      ("ORG_STORE", "org_store.json"), ("CHANGE_LOG", "change_log.jsonl"),
                      ("CYCLE_STATUS", "cycle_status.json"), ("API_DIR", "api")]:
        monkeypatch.setattr(m, name, tmp_path / rel if rel else tmp_path)
    calls = {"fetch": [], "stage_g": 0, "annual": [], "orgs": []}
    state = {"raise_after": None}
    invoices = [{"Invoice Number": f"EE-INV-Jul-2026-T-0000{i}", "Status": "Payment Processed",
                 "Organization": "Town", "Document URL": url(i)} for i in (1, 2, 3)]

    async def scrape_report(page, guid, name):
        if "Requisition" in name:
            return invoices
        if name in {n for _, n in m.ANNUAL_REPORTS}:
            calls["annual"].append(name)
        return []

    async def run_stage_b(page):
        return [{"Grant Number": "G-1", "Document GUID": "GGGGGGGG-0000-0000-0000-000000000001",
                 "Landing Page": "https://x/DocumentFramework?documentGUID=GGGGGGGG-0000-0000-0000-000000000001",
                 "Status": "Agreement Executed", "Org GUID": "OOOO"}]

    async def check_session(page):
        return None

    async def fetch_document(page, number, u, parts):
        if state["raise_after"] is not None and len(calls["fetch"]) >= state["raise_after"]:
            raise m.SessionExpired("login")
        calls["fetch"].append(number)
        doc = {"number": number, "url": u, "fields": {}, "blocks": [], "attachments": 0,
               "history": [{"seq": 1}], "pulled_at": "t"}
        if m.classify_kind(number) == "grant":
            doc["children"] = {"invoices": [], "qtrs": []}
        return doc

    async def fetch_org(page, g):
        calls["orgs"].append(g)
        return {"org": {}, "insurance": {}, "checked_at": "2026-10-31T00:00:00+00:00"}

    def run_stage_g(results):
        calls["stage_g"] += 1

    for fn in ("scrape_report", "run_stage_b", "check_session", "fetch_document", "fetch_org", "run_stage_g"):
        monkeypatch.setattr(m, fn, locals()[fn])
    monkeypatch.setattr(m, "write_csv", lambda name, rows: None)
    return {"calls": calls, "state": state, "tmp": tmp_path}


def test_resume_skips_stored(m, env):
    store = {}
    for i in (1, 2):
        m.upsert_doc(store, f"aaaaaaaa-0000-0000-0000-00000000000{i}", "invoice",
                     f"EE-INV-Jul-2026-T-0000{i}", "Payment Processed",
                     {"fields": {}, "history": [{"seq": 1}], "pulled_at": "t"})
    m.upsert_doc(store, "gggggggg-0000-0000-0000-000000000001", "grant", "G-1", "Agreement Executed",
                 {"fields": {}, "history": [{"seq": 1}], "children": {"invoices": [], "qtrs": []}, "pulled_at": "t"})
    m.save_store(m.DOC_STORE, store)
    result = asyncio.run(m.run_deep(None))
    assert env["calls"]["fetch"] == ["EE-INV-Jul-2026-T-00003"]
    assert result["complete"] is True
    assert (env["tmp"] / "snapshots" / f"{ASR}.csv").exists()
    assert env["calls"]["orgs"] == ["oooo"]
    assert len(env["calls"]["annual"]) == 4
    assert json.loads((env["tmp"] / "cycle_status.json").read_text())["state"] == "ok"


def test_limited_trial_saves_progress_but_no_snapshot(m, env):
    result = asyncio.run(m.run_deep(None, limit=2))
    assert len(env["calls"]["fetch"]) == 2
    assert result["complete"] is False
    assert len(m.load_store(m.DOC_STORE)) == 2
    assert not (env["tmp"] / "snapshots").exists()


def test_session_loss_keeps_what_was_pulled(m, env):
    env["state"]["raise_after"] = 2
    with pytest.raises(m.SessionExpired):
        asyncio.run(m.run_deep(None))
    assert len(m.load_store(m.DOC_STORE)) == 2
    env["state"]["raise_after"] = None
    env["calls"]["fetch"].clear()
    asyncio.run(m.run_deep(None))
    assert len(env["calls"]["fetch"]) == 2          # only the two not yet stored


def test_blocked_documents_do_not_stop_completion(m, env, monkeypatch):
    async def fetch_document(page, number, u, parts):
        env["calls"]["fetch"].append(number)
        doc = {"number": number, "url": u, "attachments": 0, "history": [{"seq": 1}], "pulled_at": "t"}
        if number.endswith("00002"):
            doc["detail_blocked"] = {"reason": "gears_modsum_error", "error_id": "e", "at": "2026-11-03T00:00:00+00:00"}
        else:
            doc.update(fields={}, blocks=[])
        return doc
    monkeypatch.setattr(m, "fetch_document", fetch_document)
    result = asyncio.run(m.run_deep(None))
    assert result["complete"] is True
    assert result["blocked"] == ["EE-INV-Jul-2026-T-00002"]
    assert (env["tmp"] / "snapshots" / f"{ASR}.csv").exists()
