import asyncio
import json
from datetime import datetime

import pytest

NOW = datetime(2026, 11, 2, 10, 30)          # a Monday, inside the window
ASR = "Application Status Report SHSO"
INV_URL = "https://grants.vermont.gov/DocumentFramework?documentGUID=AAAAAAAA-0000-0000-0000-000000000009&sym=X"


def asr_row(app_id, status):
    return {"Grantee": "Town of Testville", "Application ID": app_id, "Status": status,
            "Days In Current Status": "1"}


@pytest.fixture
def env(m, tmp_path, monkeypatch):
    """Isolate every path the cycle touches and fake the browser-facing calls."""
    for name, rel in [("OUTPUT_DIR", ""), ("SNAPSHOT_DIR", "snapshots"), ("DOC_STORE", "doc_store.json"),
                      ("ORG_STORE", "org_store.json"), ("CHANGE_LOG", "change_log.jsonl"),
                      ("CYCLE_STATUS", "cycle_status.json"), ("API_DIR", "api")]:
        monkeypatch.setattr(m, name, tmp_path / rel if rel else tmp_path)
    calls = {"fetch": [], "stage_g": 0, "url_reports": []}
    state = {"asr": [asr_row("EE-INV-Jul-2026-T-00001", "Program Coordinator In Review"),
                     asr_row("EE-INV-Aug-2026-T-00002", "Payment Processed")],
             "fetch_raises": None}

    async def scrape_report(page, guid, name):
        if name == ASR:
            return state["asr"]
        if name.startswith("AOT"):
            calls["url_reports"].append(name)
            if "Requisition" in name:
                return [{"Invoice Number": "EE-INV-Sep-2026-T-00003", "Document URL": INV_URL}]
        return []

    async def run_stage_b(page):
        return []

    async def check_session(page):
        return None

    async def fetch_document(page, number, url, parts):
        if state["fetch_raises"]:
            raise state["fetch_raises"]
        calls["fetch"].append((number, sorted(parts)))
        return {"number": number, "url": url, "fields": {"x": "1"}, "blocks": [], "attachments": 0,
                "pulled_at": "t"}

    def run_stage_g(results):
        calls["stage_g"] += 1

    for fn in ("scrape_report", "run_stage_b", "check_session", "fetch_document", "run_stage_g"):
        monkeypatch.setattr(m, fn, locals()[fn])
    monkeypatch.setattr(m, "write_csv", lambda name, rows: None)
    m._write_snapshots({ASR: state["asr"], "Status Report": [], "SHSO Financial Report": [],
                        "Supervisors Report": [], "grant_register": []})
    return {"calls": calls, "state": state, "tmp": tmp_path}


def run(m):
    return asyncio.run(m.run_cycle(None, NOW))


def test_quiet_cycle_publishes_nothing_new(m, env):
    status = run(m)
    assert status["state"] == "quiet"
    assert env["calls"]["fetch"] == [] and env["calls"]["stage_g"] == 0
    assert env["calls"]["url_reports"] == []


def test_invoice_submitted_triggers_full_pull_only_for_that_invoice(m, env):
    env["state"]["asr"] = env["state"]["asr"] + [asr_row("EE-INV-Sep-2026-T-00003", "Program Coordinator In Review")]
    status = run(m)
    assert env["calls"]["fetch"] == [("EE-INV-Sep-2026-T-00003", ["full", "history"])]
    assert env["calls"]["url_reports"] == ["AOT RequisitionClaimsInvoices 2025"]
    assert env["calls"]["stage_g"] == 1
    assert status["state"] == "ok" and status["pulled"] == 1
    store = json.loads((env["tmp"] / "doc_store.json").read_text())
    assert store["aaaaaaaa-0000-0000-0000-000000000009"]["number"] == "EE-INV-Sep-2026-T-00003"
    assert (env["tmp"] / "change_log.jsonl").exists()


def test_session_expired_mid_cycle_no_publish(m, env):
    before = (env["tmp"] / "snapshots" / f"{ASR}.csv").read_text()
    env["state"]["asr"] = env["state"]["asr"] + [asr_row("EE-INV-Sep-2026-T-00003", "Program Coordinator In Review")]
    env["state"]["fetch_raises"] = m.SessionExpired("redirected to login")
    status = run(m)
    assert status["state"] == "session_expired"
    assert env["calls"]["stage_g"] == 0
    assert (env["tmp"] / "snapshots" / f"{ASR}.csv").read_text() == before
    assert not (env["tmp"] / "change_log.jsonl").exists()
    assert "last_success" not in status


def test_failed_fetch_goes_to_pending_and_is_retried(m, env, monkeypatch):
    env["state"]["asr"] = env["state"]["asr"] + [asr_row("EE-INV-Sep-2026-T-00003", "Program Coordinator In Review")]

    async def mismatch(page, number, url, parts):
        env["calls"]["fetch"].append((number, sorted(parts)))
        return None
    monkeypatch.setattr(m, "fetch_document", mismatch)
    status = run(m)
    assert status["pending"] == [{"id": "EE-INV-Sep-2026-T-00003", "kind": "invoice", "parts": ["full", "history"]}]
    env["calls"]["fetch"].clear()
    run(m)                                   # report unchanged now, but pending is retried
    assert env["calls"]["fetch"] == [("EE-INV-Sep-2026-T-00003", ["full", "history"])]


def test_no_snapshot_refuses_to_run(m, env):
    (env["tmp"] / "snapshots" / f"{ASR}.csv").unlink()
    with pytest.raises(RuntimeError, match="deep"):
        run(m)
    assert json.loads((env["tmp"] / "cycle_status.json").read_text())["state"] == "failed"


@pytest.mark.parametrize("when,expected", [
    (datetime(2026, 11, 7, 10, 0), False),     # Saturday
    (datetime(2026, 11, 2, 6, 59), False),
    (datetime(2026, 11, 2, 7, 0), True),
    (datetime(2026, 11, 2, 17, 0), True),
    (datetime(2026, 11, 2, 17, 1), False),
])
def test_run_window(m, when, expected):
    assert m.in_run_window(when) is expected


def test_cycle_status_mirrored_for_dashboard(m, tmp_path, monkeypatch):
    monkeypatch.setattr(m, "CYCLE_STATUS", tmp_path / "data" / "cycle_status.json")
    monkeypatch.setattr(m, "API_DIR", tmp_path / "api")
    m.write_cycle_status(state="quiet", last_success="t")
    assert json.loads((tmp_path / "api" / "cycle_status.json").read_text())["state"] == "quiet"


def test_slow_report_is_retried_once(m, monkeypatch):
    calls = []

    async def flaky(page, guid, name):
        calls.append(name)
        if name == "SHSO Financial Report" and calls.count(name) == 1:
            raise TimeoutError("pager did not appear")
        return [{"x": "1"}]

    async def no_register(page):
        return []
    monkeypatch.setattr(m, "scrape_report", flaky)
    monkeypatch.setattr(m, "run_stage_b", no_register)
    monkeypatch.setattr(m, "write_csv", lambda name, rows: None)
    reports = asyncio.run(m._cycle_reports(None))
    assert calls.count("SHSO Financial Report") == 2 and reports["SHSO Financial Report"] == [{"x": "1"}]
