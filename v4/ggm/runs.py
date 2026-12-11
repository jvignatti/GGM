"""Run records, the append-only audit log and the run lock (D-32). No git, tool or session identifier
is recorded anywhere."""
import ctypes
import getpass
import json
import os
import socket
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import config
from .store import write_text_atomic

RUN: dict = {}
RECORD_FIELDS = ("id", "mode", "trigger", "user", "host", "started", "ended", "state", "pages", "pulled",
                 "blocked", "changes", "relinked", "org_fetches", "published", "staged", "error", "exit_code")


class Busy(Exception):
    """Another run holds the lock."""


def start_run(mode: str, trigger: str = "manual") -> dict:
    now = datetime.now(timezone.utc)
    while (config.RUNS_DIR / f"run-{now:%Y%m%dT%H%M%SZ}.json").exists():   # ids are per second: never reuse one
        time.sleep(0.2)
        now = datetime.now(timezone.utc)
    RUN.clear()
    RUN.update({"id": "run-" + now.strftime("%Y%m%dT%H%M%SZ"), "mode": mode, "trigger": trigger,
                "user": os.environ.get("GGM_REQUESTED_BY") or getpass.getuser(), "host": socket.gethostname(),
                "started": now.isoformat(),
                "ended": None, "state": "running", "pages": {}, "pulled": 0, "blocked": 0, "changes": 0,
                "relinked": 0, "org_fetches": 0, "published": None, "staged": False, "error": "",
                "exit_code": None})
    _write_record()
    return RUN


def count_page(kind: str) -> None:
    if RUN.get("id"):
        RUN["pages"][kind] = RUN["pages"].get(kind, 0) + 1


def _write_record() -> Path:
    path = config.RUNS_DIR / f"{RUN['id']}.json"
    write_text_atomic(path, json.dumps({k: RUN.get(k) for k in RECORD_FIELDS}, indent=2, default=str))
    return path


def finish_run(state: str, exit_code: int, error: str = "") -> Optional[Path]:
    """Rewrite the record (also after a failure) and append it to the audit log."""
    if not RUN.get("id"):
        return None
    RUN.update({"ended": datetime.now(timezone.utc).isoformat(), "state": state, "exit_code": exit_code,
                "error": error})
    path = _write_record()
    with (config.RUNS_DIR / "runs.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({k: RUN.get(k) for k in RECORD_FIELDS}, default=str) + "\n")
    return path


# ── Lock ─────────────────────────────────────────────────────────────────────
def pid_alive(pid: int) -> bool:
    if os.name == "nt":   # os.kill(pid, 0) would terminate the process on Windows
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5             # access denied: it exists
        code = ctypes.c_ulong()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel32.CloseHandle(handle)
        return bool(ok) and code.value == 259               # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def acquire_lock(mode: str, run_id: str) -> Optional[dict]:
    """Create data/run.lock atomically. Returns the stale lock it replaced (or None); raises Busy when a
    live process holds it."""
    config.LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps({"pid": os.getpid(), "mode": mode, "run_id": run_id,
                       "started": datetime.now(timezone.utc).isoformat()})
    stale = None
    for _ in range(2):
        try:
            fd = os.open(config.LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                held = json.loads(config.LOCK_FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                held = {}
            if isinstance(held.get("pid"), int) and pid_alive(held["pid"]):
                raise Busy(f"{held.get('mode', '?')} run {held.get('run_id', '?')} is in progress")
            try:   # no pid yet: another run created the file a moment ago and is still writing it
                fresh = not isinstance(held.get("pid"), int) and time.time() - config.LOCK_FILE.stat().st_mtime < 60
            except OSError:
                fresh = False
            if fresh:
                raise Busy("another run is taking the lock")
            stale = held
            config.LOCK_FILE.unlink(missing_ok=True)
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(body)
        return stale
    raise Busy("could not take the run lock")


def close_stale(stale: dict, by: str) -> None:
    """Record a stale lock: its run ended without finishing, so its record is closed as failed."""
    path = config.RUNS_DIR / f"{stale.get('run_id', '')}.json"
    print(f"[Run] replaced a stale lock from {stale.get('run_id', 'an unknown run')} (process gone)")
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if rec.get("state") != "running":
        return
    rec.update({"ended": datetime.now(timezone.utc).isoformat(), "state": "failed", "exit_code": 1,
                "error": f"process ended without finishing; stale lock replaced by {by}"})
    write_text_atomic(path, json.dumps(rec, indent=2, default=str))
    with (config.RUNS_DIR / "runs.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, default=str) + "\n")


def release_lock() -> None:
    try:
        held = json.loads(config.LOCK_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if held.get("pid") == os.getpid():
        config.LOCK_FILE.unlink(missing_ok=True)
