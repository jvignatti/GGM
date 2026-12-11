import json
import os
import subprocess
import sys

import pytest

from ggm import __main__ as cli
from ggm import config, runs


def _dead_pid() -> int:
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def test_run_record_lifecycle(dirs, monkeypatch):
    monkeypatch.setenv("GGM_REQUESTED_BY", "dashboard-user")
    rec = runs.start_run("update", "schedule")
    path = dirs / "runs" / f"{rec['id']}.json"
    first = json.loads(path.read_text())
    assert first["state"] == "running" and first["ended"] is None and first["trigger"] == "schedule"
    assert first["user"] == "dashboard-user" and first["host"]
    runs.count_page("report")
    runs.count_page("report")
    runs.RUN.update(pulled=3, changes=5)
    runs.finish_run("ok", 0)
    done = json.loads(path.read_text())
    assert set(done) == set(runs.RECORD_FIELDS)
    assert done["state"] == "ok" and done["exit_code"] == 0 and done["pages"] == {"report": 2}
    assert done["pulled"] == 3 and done["ended"]
    log = [json.loads(x) for x in (dirs / "runs" / "runs.jsonl").read_text().splitlines()]
    assert [r["id"] for r in log] == [rec["id"]]


def test_lock_busy_when_held_by_a_live_process(dirs):
    config.LOCK_FILE.write_text(json.dumps({"pid": os.getpid(), "mode": "deep", "run_id": "run-x", "started": "t"}))
    with pytest.raises(runs.Busy):
        runs.acquire_lock("update", "run-y")
    assert json.loads(config.LOCK_FILE.read_text())["run_id"] == "run-x"


def test_stale_lock_is_replaced_and_recorded(dirs):
    stale_id = "run-20261201T000000Z"
    (dirs / "runs").mkdir()
    (dirs / "runs" / f"{stale_id}.json").write_text(json.dumps({"id": stale_id, "state": "running"}))
    config.LOCK_FILE.write_text(json.dumps({"pid": _dead_pid(), "mode": "deep", "run_id": stale_id, "started": "t"}))
    stale = runs.acquire_lock("update", "run-new")
    assert stale["run_id"] == stale_id
    held = json.loads(config.LOCK_FILE.read_text())
    assert held["pid"] == os.getpid() and held["run_id"] == "run-new"
    runs.close_stale(stale, "run-new")
    assert json.loads((dirs / "runs" / f"{stale_id}.json").read_text())["state"] == "failed"
    runs.release_lock()
    assert not config.LOCK_FILE.exists()


def test_busy_command_exits_3_with_a_busy_record(dirs):
    config.LOCK_FILE.write_text(json.dumps({"pid": os.getpid(), "mode": "deep", "run_id": "run-x", "started": "t"}))
    assert cli.main(["update"]) == 3
    rec = json.loads((dirs / "runs" / "runs.jsonl").read_text().splitlines()[-1])
    assert rec["state"] == "busy" and rec["exit_code"] == 3


def test_update_without_base_exits_1(dirs, capsys):
    assert cli.main(["update", "--trigger", "manual"]) == 1
    assert cli.NO_BASE in capsys.readouterr().out
    rec = json.loads((dirs / "runs" / "runs.jsonl").read_text().splitlines()[-1])
    assert rec["state"] == "failed" and rec["error"] == cli.NO_BASE
    assert not config.LOCK_FILE.exists()


def test_sign_in_needed_exits_2(dirs, monkeypatch):
    def needs_login():
        raise cli.gears.LoginNeeded("no GEARS credentials in the OS keyring")
    assert cli._tracked("update", "manual", needs_login) == 2
    rec = json.loads((dirs / "runs" / "runs.jsonl").read_text().splitlines()[-1])
    assert rec["state"] == "login_needed" and "credentials" in rec["error"]


def test_usage_error_exits_1(capsys):
    assert cli.main(["no-such-command"]) == 1
    assert cli.main(["deep", "--limit", "x"]) == 1


def test_lock_being_written_is_busy_not_stale(dirs):
    config.LOCK_FILE.write_text("")   # created by another run that has not written its pid yet
    with pytest.raises(runs.Busy):
        runs.acquire_lock("update", "run-y")
    assert config.LOCK_FILE.exists()
