import asyncio
import json
from datetime import datetime, timezone

import pytest

from ggm import build, gears, store, update

NOW = datetime(2026, 11, 2, 10, 30, tzinfo=timezone.utc)
ASR = "Application Status Report SHSO"
INV_URL = "https://grants.vermont.gov/DocumentFramework?documentGUID=AAAAAAAA-0000-0000-0000-000000000009&sym=X"


def asr_row(app_id, status):
    return {"Grantee": "Town of Testville", "Application ID": app_id, "Status": status,
            "Days In Current Status": "1"}


@pytest.fixture
def env(m, dirs, monkeypatch):
    """Isolate every path the update touches and fake the browser-facing calls."""
    calls = {"fetch": [], "build": 0, "url_reports": []}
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

    async def read_register(page):
        return []

    async def check_session(page):
        return None

    async def fetch_document(page, number, url, parts):
        if state["fetch_raises"]:
            raise state["fetch_raises"]
        calls["fetch"].append((number, sorted(parts)))
        return {"number": number, "url": url, "fields": {"x": "1"}, "blocks": [], "attachments": 0,
                "pulled_at": "t"}

    def build_and_publish(checks):
        calls["build"] += 1

    for fn in ("scrape_report", "read_register", "check_session", "fetch_document"):
        monkeypatch.setattr(gears, fn, locals()[fn])
    monkeypatch.setattr(build, "build_and_publish", build_and_publish)
    monkeypatch.setattr(store, "write_csv", lambda name, rows: None)
    store.write_snapshots({ASR: state["asr"], "Status Report": [], "SHSO Financial Report": [],
                          "Supervisors Report": [], "grant_register": []})
    return {"calls": calls, "state": state, "tmp": dirs}


def run(m):
    return asyncio.run(update.run_cycle(None, NOW))


def test_quiet_cycle_publishes_nothing_new(m, env):
    status = run(m)
    assert status["state"] == "quiet"
    assert env["calls"]["fetch"] == [] and env["calls"]["build"] == 0
    assert env["calls"]["url_reports"] == []


def test_invoice_submitted_triggers_full_pull_only_for_that_invoice(m, env):
    env["state"]["asr"] = env["state"]["asr"] + [asr_row("EE-INV-Sep-2026-T-00003", "Program Coordinator In Review")]
    status = run(m)
    assert env["calls"]["fetch"] == [("EE-INV-Sep-2026-T-00003", ["full", "history"])]
    assert env["calls"]["url_reports"] == ["AOT RequisitionClaimsInvoices 2025"]
    assert env["calls"]["build"] == 1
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
    assert env["calls"]["build"] == 0
    assert (env["tmp"] / "snapshots" / f"{ASR}.csv").read_text() == before
    assert not (env["tmp"] / "change_log.jsonl").exists()
    assert "last_success" not in status


def test_failed_fetch_goes_to_pending_and_is_retried(m, env, monkeypatch):
    env["state"]["asr"] = env["state"]["asr"] + [asr_row("EE-INV-Sep-2026-T-00003", "Program Coordinator In Review")]

    async def mismatch(page, number, url, parts):
        env["calls"]["fetch"].append((number, sorted(parts)))
        return None
    monkeypatch.setattr(gears, "fetch_document", mismatch)
    status = run(m)
    assert status["pending"] == [{"id": "EE-INV-Sep-2026-T-00003", "kind": "invoice", "parts": ["full", "history"]}]
    env["calls"]["fetch"].clear()
    run(m)                                   # report unchanged now, but pending is retried
    assert env["calls"]["fetch"] == [("EE-INV-Sep-2026-T-00003", ["full", "history"])]


def test_no_base_refuses_to_run(m, env):
    (env["tmp"] / "snapshots" / f"{ASR}.csv").unlink()
    with pytest.raises(RuntimeError, match="no base"):
        run(m)
    assert json.loads((env["tmp"] / "cycle_status.json").read_text())["state"] == "failed"


def test_cycle_status_mirrored_for_dashboard(m, dirs):
    store.write_cycle_status(state="quiet", last_success="t")
    assert json.loads((dirs / "api" / "cycle_status.json").read_text())["state"] == "quiet"


def test_slow_report_is_retried_once(m, dirs, monkeypatch):
    calls = []

    async def flaky(page, guid, name):
        calls.append(name)
        if name == "SHSO Financial Report" and calls.count(name) == 1:
            raise TimeoutError("pager did not appear")
        return [{"x": "1"}]

    async def no_register(page):
        return []
    monkeypatch.setattr(gears, "scrape_report", flaky)
    monkeypatch.setattr(gears, "read_register", no_register)
    monkeypatch.setattr(store, "write_csv", lambda name, rows: None)
    reports = asyncio.run(gears.read_cycle_reports(None))
    assert calls.count("SHSO Financial Report") == 2 and reports["SHSO Financial Report"] == [{"x": "1"}]
