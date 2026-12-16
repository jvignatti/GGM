import asyncio
import json
from datetime import datetime, timezone

import pytest

from ggm import config, deep, gears, store

ASR = "Application Status Report SHSO"
OLD = "2026-01-01T00:00:00+00:00"
HIST = [{"seq": 1, "status": "Agreement Executed", "at": "1/5/2026 9:00:00 AM", "person": "P", "notes": ""}]


def url(n):
    return f"https://grants.vermont.gov/DocumentFramework?documentGUID=AAAAAAAA-0000-0000-0000-00000000000{n}&sym=X"


@pytest.fixture
def env(m, dirs, monkeypatch):
    calls = {"fetch": [], "annual": [], "orgs": []}
    state = {"raise_after": None}
    invoices = [{"Invoice Number": f"EE-INV-Jul-2026-T-0000{i}", "Status": "Payment Processed",
                 "Organization": "Town", "Document URL": url(i)} for i in (1, 2, 3)]

    async def scrape_report(page, guid, name):
        if "Requisition" in name:
            return invoices
        if name in {n for _, n in m.ANNUAL_REPORTS}:
            calls["annual"].append(name)
        if name == ASR:
            return [{"Grantee": "Town", "Application ID": "G-1", "Status": "Agreement Executed", "Status Date": "x"}]
        return []

    async def read_register(page):
        rows = [{"Grant Number": "G-1", "Document GUID": "GGGGGGGG-0000-0000-0000-000000000001",
                 "Landing Page": "https://x/DocumentFramework?documentGUID=GGGGGGGG-0000-0000-0000-000000000001",
                 "Status": "Agreement Executed", "Org GUID": "OOOO"}]
        store.write_csv(config.REGISTER_NAME, rows)
        return rows

    async def check_session(page):
        return None

    async def fetch_document(page, number, u, parts):
        if state["raise_after"] is not None and len(calls["fetch"]) >= state["raise_after"]:
            raise gears.SessionExpired("login")
        calls["fetch"].append(number)
        doc = {"number": number, "url": u, "fields": {"GrantNumber": "G-1"}, "blocks": [], "attachments": 0,
               "history": HIST, "pulled_at": datetime.now(timezone.utc).isoformat()}
        if m.classify_kind(number) == "grant":
            doc["children"] = {"invoices": [], "qtrs": []}
        return doc

    async def fetch_org(page, g):
        calls["orgs"].append(g)
        return {"org": {}, "insurance": {}, "checked_at": "2026-10-31T00:00:00+00:00"}

    for fn in ("scrape_report", "read_register", "check_session", "fetch_document", "fetch_org"):
        monkeypatch.setattr(gears, fn, locals()[fn])
    return {"calls": calls, "state": state, "tmp": dirs}


def _stored(m, pulled_at):
    docs = {}
    for i in (1, 2):
        m.upsert_doc(docs, f"aaaaaaaa-0000-0000-0000-00000000000{i}", "invoice",
                     f"EE-INV-Jul-2026-T-0000{i}", "Payment Processed",
                     {"fields": {}, "history": HIST, "pulled_at": pulled_at})
    m.upsert_doc(docs, "gggggggg-0000-0000-0000-000000000001", "grant", "G-1", "Agreement Executed",
                 {"fields": {}, "history": HIST, "children": {"invoices": [], "qtrs": []},
                  "pulled_at": pulled_at})
    return docs


# ── run_deep against the folders config points at ───────────────────────────
def test_resume_skips_stored(m, env):
    store.save_store(config.DOC_STORE, _stored(m, OLD))
    result = asyncio.run(deep.run_deep(None))
    assert env["calls"]["fetch"] == ["EE-INV-Jul-2026-T-00003"]
    assert result["complete"] is True
    assert (env["tmp"] / "snapshots" / f"{ASR}.csv").exists()
    assert env["calls"]["orgs"] == ["oooo"]
    assert len(env["calls"]["annual"]) == 4
    assert json.loads((env["tmp"] / "cycle_status.json").read_text())["state"] == "ok"


def test_limited_trial_saves_progress_but_no_snapshot(m, env):
    result = asyncio.run(deep.run_deep(None, limit=2))
    assert len(env["calls"]["fetch"]) == 2
    assert result["complete"] is False
    assert len(store.load_store(config.DOC_STORE)) == 2
    assert not (env["tmp"] / "snapshots").exists()


def test_no_forms_completes_without_opening_a_form(m, env, monkeypatch):
    """Opening a GEARS form can stamp a save under the viewer: --no-forms finishes the pass without them."""
    opened = []

    async def capture_forms(page, doc_store):
        opened.append(1)
    monkeypatch.setattr(deep, "capture_forms", capture_forms)
    assert asyncio.run(deep.deep_staged(None, "run-20261205T120000Z", forms=False))["complete"] is True
    assert opened == []
    assert asyncio.run(deep.deep_staged(None, "run-20261205T130000Z"))["complete"] is True
    assert opened == [1]


def test_session_loss_keeps_what_was_pulled(m, env):
    env["state"]["raise_after"] = 2
    with pytest.raises(gears.SessionExpired):
        asyncio.run(deep.run_deep(None))
    assert len(store.load_store(config.DOC_STORE)) == 2
    env["state"]["raise_after"] = None
    env["calls"]["fetch"].clear()
    asyncio.run(deep.run_deep(None))
    assert len(env["calls"]["fetch"]) == 2          # only the two not yet stored


def test_blocked_documents_do_not_stop_completion(m, env, monkeypatch):
    async def fetch_document(page, number, u, parts):
        env["calls"]["fetch"].append(number)
        doc = {"number": number, "url": u, "attachments": 0, "history": HIST, "pulled_at": "t"}
        if number.endswith("00002"):
            doc["detail_blocked"] = {"reason": "gears_modsum_error", "error_id": "e", "at": "2026-11-03T00:00:00+00:00"}
        else:
            doc.update(fields={}, blocks=[])
        if number == "G-1":
            doc["children"] = {"invoices": [], "qtrs": []}
        return doc
    monkeypatch.setattr(gears, "fetch_document", fetch_document)
    result = asyncio.run(deep.run_deep(None))
    assert result["complete"] is True
    assert result["blocked"] == ["EE-INV-Jul-2026-T-00002"]
    assert (env["tmp"] / "snapshots" / f"{ASR}.csv").exists()


# ── staging: the deep command never touches the live stores; apply publishes ──
def _live_base(m):
    store.save_store(config.DOC_STORE, _stored(m, OLD))
    store.write_snapshots({ASR: [{"Application ID": "G-1", "Status": "Agreement Executed"}]})
    return config.DOC_STORE.read_bytes(), (config.SNAPSHOT_DIR / f"{ASR}.csv").read_bytes()


def test_deep_rereads_everything_into_staging_only(m, env):
    live_docs, live_snap = _live_base(m)
    result = asyncio.run(deep.deep_staged(None, "run-20261205T120000Z"))
    assert result["complete"] is True
    assert sorted(env["calls"]["fetch"]) == ["EE-INV-Jul-2026-T-00001", "EE-INV-Jul-2026-T-00002",
                                             "EE-INV-Jul-2026-T-00003", "G-1"]   # a full re-read
    assert config.DOC_STORE.read_bytes() == live_docs                        # live stores untouched
    assert (config.SNAPSHOT_DIR / f"{ASR}.csv").read_bytes() == live_snap
    assert not (env["tmp"] / "api" / "manifest.json").exists()               # nothing published
    assert config.DATA_DIR == env["tmp"]                                     # config back on live
    summary = json.loads((env["tmp"] / "staging" / "summary.json").read_text())
    assert summary["complete"] is True and summary["read"] == 4
    assert (env["tmp"] / "staging" / "api" / summary["dataset"]).exists()
    assert len(store.load_store(env["tmp"] / "staging" / "doc_store.json")) == 4


def test_interrupted_deep_resumes_the_same_pass(m, env):
    _live_base(m)
    env["state"]["raise_after"] = 2
    with pytest.raises(gears.SessionExpired):
        asyncio.run(deep.deep_staged(None, "run-20261205T120000Z"))
    assert json.loads((env["tmp"] / "staging" / "summary.json").read_text())["complete"] is False
    env["state"]["raise_after"] = None
    env["calls"]["fetch"].clear()
    asyncio.run(deep.deep_staged(None, "run-20261205T130000Z"))
    assert len(env["calls"]["fetch"]) == 2          # the two read before the session loss are not read again


def test_apply_refuses_incomplete_staging(m, env):
    _live_base(m)
    asyncio.run(deep.deep_staged(None, "run-20261205T120000Z", limit=1))
    with pytest.raises(RuntimeError, match="incomplete"):
        deep.apply_staged("run-20261205T130000Z")
    assert (env["tmp"] / "staging" / "summary.json").exists()


def test_apply_refuses_when_nothing_staged(m, env):
    with pytest.raises(RuntimeError, match="nothing staged"):
        deep.apply_staged("run-20261205T130000Z")


def test_apply_moves_staged_stores_and_publishes(m, env):
    live_docs, _ = _live_base(m)
    asyncio.run(deep.deep_staged(None, "run-20261205T120000Z"))
    published = deep.apply_staged("run-20261205T130000Z")
    manifest = json.loads((env["tmp"] / "api" / "manifest.json").read_text())
    assert manifest["current"] == published
    assert (env["tmp"] / "backup" / "run-20261205T130000Z" / "doc_store.json").read_bytes() == live_docs
    assert len(store.load_store(config.DOC_STORE)) == 4
    assert json.loads((env["tmp"] / "api" / "cycle_status.json").read_text())["run_id"] == "run-20261205T130000Z"
    assert not (env["tmp"] / "staging").exists()


def test_staged_diff_compares_candidate_with_live(dirs):
    live = {"grants": [{"guid": "a", "x": 1}, {"guid": "b", "x": 1}], "compliance": {"late": [1, 2]}}
    new = {"grants": [{"guid": "b", "x": 2}, {"guid": "c", "x": 1}], "compliance": {"late": [1]}}
    (dirs / "api").mkdir()
    (dirs / "api" / "live.json").write_text(json.dumps(live))
    (dirs / "api" / "manifest.json").write_text(json.dumps({"current": "live.json"}))
    (dirs / "staging" / "api").mkdir(parents=True)
    (dirs / "staging" / "api" / "new.json").write_text(json.dumps(new))
    diff = deep.staged_diff("new.json")
    assert diff["grants"] == {"live": 2, "staged": 2, "added": 1, "removed": 1, "changed": 1}
    assert diff["invoices"]["staged"] == 0
    assert diff["needs attention: late"] == {"live": 2, "staged": 1}
    assert deep.staged_diff(None) == {}
