import json

W = ("2026-10-31T13:00:00+00:00", "2026-10-31T13:30:00+00:00")
K = "Application ID"


def row(app_id, status, days="3", pd="Pat Example"):
    return {K: app_id, "Status": status, "Days In Current Status": days, "Project Director": pd}


def test_status_change_event(m):
    ev = m.change_events("Application Status Report SHSO",
                         [row("EE-INV-Jul-2026-T-00001", "Program Administrator In Review")],
                         [row("EE-INV-Jul-2026-T-00001", "Program Coordinator In Review")], K, W)
    assert ev == [{"source": "Application Status Report SHSO", "id": "EE-INV-Jul-2026-T-00001",
                   "kind": "invoice", "field": "Status", "old": "Program Coordinator In Review",
                   "new": "Program Administrator In Review", "from": W[0], "to": W[1]}]


def test_days_column_ignored(m):
    assert m.change_events("x", [row("G-1", "A", days="4")], [row("G-1", "A", days="3")], K, W) == []


def test_new_and_removed_rows(m):
    ev = m.change_events("x", [row("G-2", "A")], [row("G-1", "A")], K, W)
    assert {(e["id"], e["field"]) for e in ev} == {("G-2", "__new__"), ("G-1", "__removed__")}


def test_repeated_ids_compared_by_position(m):
    prior = [row("G-1", "Application in Process"), row("G-1", "Application Submitted")]
    current = prior + [row("G-1", "Application In Review")]
    ev = m.change_events("Status Report", current, prior, K, W)
    assert [(e["id"], e["field"]) for e in ev] == [("G-1#3", "__new__")]


def test_first_run_window_is_unknown(m, tmp_path, monkeypatch):
    monkeypatch.setattr(m, "CYCLE_STATUS", tmp_path / "cycle_status.json")
    assert m.last_cycle_at() is None
    (tmp_path / "cycle_status.json").write_text(json.dumps({"last_success": W[0]}))
    assert m.last_cycle_at() == W[0]


def test_append_only(m, tmp_path, monkeypatch):
    monkeypatch.setattr(m, "CHANGE_LOG", tmp_path / "change_log.jsonl")
    assert m.append_events([{"a": 1}]) == 1
    assert m.append_events([{"b": 2}, {"c": 3}]) == 2
    lines = (tmp_path / "change_log.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(x) for x in lines] == [{"a": 1}, {"b": 2}, {"c": 3}]


def test_signature_rename_paired(m):
    ev = m.change_events("x", [row("EE-2027-Berlin-00023-GR2182", "Agreement Executed")],
                         [row("EE-2027-Berlin-00023", "Review Complete")], K, W)
    ev = m.pair_renames(ev)
    assert [(e["field"], e["old"], e["new"]) for e in ev] == [
        ("__renamed__", "EE-2027-Berlin-00023", "EE-2027-Berlin-00023-GR2182")]


def test_amendment_rename_paired(m):
    ev = m.pair_renames(m.change_events("x", [row("EDUC-2026-T-00003-GR2007-1", "A")],
                                        [row("EDUC-2026-T-00003-GR2007", "A")], K, W))
    assert [(e["field"], e["id"]) for e in ev] == [("__renamed__", "EDUC-2026-T-00003-GR2007-1")]


def test_unrelated_new_and_removed_not_paired(m):
    ev = m.pair_renames(m.change_events("x", [row("G-2", "A")], [row("G-1", "A")], K, W))
    assert {e["field"] for e in ev} == {"__new__", "__removed__"}
