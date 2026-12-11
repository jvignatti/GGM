"""Shared fixtures. Fixture HTML is SYNTHETIC: the DOM shape of the GEARS pages with fake values only.
Real portal data must never be committed."""
import sys
import types
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent))

from ggm import build, config, deep, gears, parse, rules, runs, seed, store, update  # noqa: E402

MODULES = (config, parse, rules, store, runs, gears, build, update, deep, seed)
# paths are read from `config` at call time; a copy taken here could point a test at the live folders
PATHS = {"DATA_DIR", "API_DIR", "DOC_STORE", "ORG_STORE", "CHANGE_LOG", "CYCLE_STATUS", "SNAPSHOT_DIR", "LEGACY_JSON",
         "LIVE_DATA", "LIVE_API", "RUNS_DIR", "LOCK_FILE", "STAGING", "BACKUP_DIR", "PROFILE_DIR"}


@pytest.fixture
def m():
    """Read-only view of every public name in the package, for tests of pure functions. Patch the real
    module (gears, build, store, ...) to change behaviour."""
    ns = {}
    for mod in MODULES:
        ns.update({k: v for k, v in vars(mod).items() if not k.startswith("__") and k not in PATHS})
    return types.SimpleNamespace(**ns)


@pytest.fixture
def fixture():
    def read(name: str) -> str:
        return (TESTS / "fixtures" / name).read_text(encoding="utf-8")
    return read


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    """Point every path the package writes at tmp_path: data = tmp_path, api = tmp_path/api."""
    for name, rel in [("LIVE_DATA", ""), ("LIVE_API", "api"), ("RUNS_DIR", "runs"), ("LOCK_FILE", "run.lock"),
                      ("STAGING", "staging"), ("BACKUP_DIR", "backup"), ("PROFILE_DIR", "browser-profile")]:
        monkeypatch.setattr(config, name, tmp_path / rel if rel else tmp_path)
    config.set_dirs(tmp_path, tmp_path / "api")
    runs.RUN.clear()
    yield tmp_path
    runs.RUN.clear()
    monkeypatch.undo()
    config.set_dirs(config.LIVE_DATA, config.LIVE_API)


@pytest.fixture
def no_settle(monkeypatch):
    monkeypatch.setattr(config, "DOC_SETTLE", 0)
    monkeypatch.setattr(config, "NAV_PAUSE", 0)
