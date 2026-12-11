import json
import zipfile

import pytest

from ggm import __main__ as cli
from ggm import build, config, seed, store


def _live(dirs):
    store.save_store(config.DOC_STORE, {"a": {"number": "EE-2026-T-00001"}, "b": {"number": "EE-2026-T-00002"}})
    store.save_store(config.ORG_STORE, {"o": {}})
    store.write_csv("Application Status Report SHSO", [{"Application ID": "EE-2026-T-00001"}])
    store.write_snapshots({"Application Status Report SHSO": [{"Application ID": "EE-2026-T-00001"}]})
    store.append_events([{"id": "x", "to": "2026-12-01"}])
    (dirs / "legacy").mkdir()
    (dirs / "legacy" / "old_gears_data.json").write_text("{}")
    (dirs / "runs").mkdir()
    (dirs / "runs" / "run-1.json").write_text("{}")
    (dirs / "staging").mkdir()
    (dirs / "staging" / "doc_store.json").write_text("{}")
    build.publish_dataset({"schema": 2, "generated": "g", "grants": []}, {})


def test_round_trip(dirs, tmp_path_factory):
    _live(dirs)
    zpath = tmp_path_factory.mktemp("out") / "seed.zip"
    info = seed.export_seed(zpath)
    assert info["counts"] == {"documents": 2, "organizations": 1}
    names = zipfile.ZipFile(zpath).namelist()
    assert "seed.json" in names and f"api/{info['dataset']}" in names and "data/snapshots/Application Status Report SHSO.csv" in names
    assert not any(n.startswith(("data/runs", "data/staging", "data/backup", "data/browser-profile")) for n in names)

    for p in ("doc_store.json", "org_store.json", "change_log.jsonl"):
        (dirs / p).unlink()
    published = seed.import_seed(zpath, False, "run-20261205T120000Z")
    assert len(store.load_store(config.DOC_STORE)) == 2
    assert (dirs / "change_log.jsonl").exists()
    assert json.loads((dirs / "api" / "manifest.json").read_text())["current"] == published


def test_import_refuses_existing_stores_without_replace(dirs, tmp_path_factory):
    _live(dirs)
    zpath = tmp_path_factory.mktemp("out") / "seed.zip"
    seed.export_seed(zpath)
    with pytest.raises(RuntimeError, match="--replace"):
        seed.import_seed(zpath, False, "run-1")
    seed.import_seed(zpath, True, "run-20261205T120000Z")
    assert (dirs / "backup" / "run-20261205T120000Z" / "doc_store.json").exists()


def test_import_rejects_unsafe_or_mismatched_zip(dirs, tmp_path_factory):
    out = tmp_path_factory.mktemp("out")
    bad = out / "bad.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("seed.json", json.dumps({"dataset": "ggm_data_2026-12-05_120000.json", "counts": {"documents": 0}}))
        zf.writestr("api/ggm_data_2026-12-05_120000.json", json.dumps({"schema": 2}))
        zf.writestr("data/doc_store.json", "{}")
        zf.writestr("data/../../evil.txt", "x")
    with pytest.raises(RuntimeError, match="unexpected member"):
        seed.import_seed(bad, False, "run-1")
    assert not config.DOC_STORE.exists()
    for member in (r"data/..\..\evil.txt", r"data/C:\evil.txt"):
        with pytest.raises(RuntimeError, match="unexpected member"):
            seed._safe_target(member)
    no_seed = out / "noseed.zip"
    with zipfile.ZipFile(no_seed, "w") as zf:
        zf.writestr("data/doc_store.json", "{}")
    with pytest.raises(RuntimeError, match="seed.json"):
        seed.import_seed(no_seed, False, "run-1")


def test_seed_import_command_records_a_run(dirs, tmp_path_factory):
    _live(dirs)
    zpath = tmp_path_factory.mktemp("out") / "seed.zip"
    assert cli.main(["seed-export", str(zpath)]) == 0
    assert cli.main(["seed-import", str(zpath), "--replace"]) == 0
    rec = json.loads((dirs / "runs" / "runs.jsonl").read_text().splitlines()[-1])
    assert rec["mode"] == "seed-import" and rec["state"] == "ok" and rec["published"]
