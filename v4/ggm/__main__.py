"""python -m ggm <command>. Exit codes: 0 ok, 1 failed or usage error, 2 sign-in needed, 3 busy (another run holds the lock)."""
import argparse
import asyncio
import sys
from datetime import datetime, timezone

from . import build, deep, gears, runs, seed, store, update

NO_BASE = "no base: import a seed (seed-import) or run deep then apply"


def _tracked(mode: str, trigger: str, job, lock: bool = True) -> int:
    """Run one command with a run record; every command but build takes the lock."""
    rec = runs.start_run(mode, trigger)
    if lock:
        try:
            stale = runs.acquire_lock(mode, rec["id"])
        except runs.Busy as exc:
            print(f"[Run] busy: {exc}")
            runs.finish_run("busy", 3, str(exc))
            return 3
        if stale:
            runs.close_stale(stale, rec["id"])
    state, code, error = "failed", 1, ""
    try:
        state, code, error = job()
    except gears.SessionExpired as exc:
        state, code, error = "login_needed", 2, str(exc)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    finally:
        if error:
            print(f"[Run] {state}: {error}")
        path = runs.finish_run(state, code, error)
        if lock:
            runs.release_lock()
        print(f"[Run] record: {path.name if path else '-'}")
    return code


def _update() -> tuple:
    if not update.has_base():
        return "failed", 1, NO_BASE
    now = datetime.now(timezone.utc)
    result: dict = {}

    async def go():
        async with gears.open_session() as page:
            result.update(await update.run_cycle(page, now))
    try:
        asyncio.run(go())
    except gears.SessionExpired as exc:   # sign-in failed before the run began: the dashboard chip shows it
        store.write_cycle_status(state="session_expired", last_attempt=now.isoformat(), message=str(exc),
                                 run_id=runs.RUN.get("id", ""))
        raise
    if result.get("state") == "session_expired":
        return "login_needed", 2, result.get("message", "")
    print(f"[Update] {result.get('state')}: pulled={result.get('pulled')} events={result.get('events')} "
          f"pending={len(result.get('pending', []))}")
    return "ok", 0, ""


def _deep(limit, forms=True) -> tuple:
    runs.RUN["staged"] = True

    async def go():
        async with gears.open_session() as page:
            return await deep.deep_staged(page, runs.RUN["id"], limit, forms)
    result = asyncio.run(go())
    if not result["complete"]:
        print("[Deep] staged pass incomplete: run deep again to finish it before apply")
    return "ok", 0, ""


def _apply() -> tuple:
    runs.RUN["published"] = deep.apply_staged(runs.RUN["id"])
    return "ok", 0, ""


def _build() -> tuple:
    result = build.build_and_publish({})
    return ("ok", 0, "") if result["published"] else ("failed", 1, f"build not published: {result['failed']}")


def _seed_import(path: str, replace: bool) -> tuple:
    runs.RUN["published"] = seed.import_seed(path, replace, runs.RUN["id"])
    return "ok", 0, ""


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["serve"]:
        from . import server
        return server.main(argv[1:])

    p = argparse.ArgumentParser(prog="python -m ggm", description="GGM pipeline")
    sub = p.add_subparsers(dest="command", required=True)
    trig = argparse.ArgumentParser(add_help=False)
    trig.add_argument("--trigger", choices=("schedule", "dashboard", "manual"), default="manual")
    sub.add_parser("update", parents=[trig], help="read every change in GEARS, then build and publish")
    d = sub.add_parser("deep", parents=[trig], help="full re-read into data/staging (never publishes)")
    d.add_argument("--limit", type=int, default=None, help="read at most N documents (testing)")
    d.add_argument("--no-forms", action="store_true", help="open no GEARS form (opening one can record a save)")
    sub.add_parser("apply", parents=[trig], help="publish the staged deep run")
    sub.add_parser("build", parents=[trig], help="offline rebuild + publish from the current stores")
    e = sub.add_parser("seed-export", help="zip everything an update needs to continue")
    e.add_argument("zip")
    i = sub.add_parser("seed-import", parents=[trig], help="load a seed zip and publish its dataset")
    i.add_argument("zip")
    i.add_argument("--replace", action="store_true", help="overwrite existing live stores")
    try:
        args = p.parse_args(argv)
    except SystemExit as e:   # argparse exits 2 on a usage error; 2 means sign-in needed here
        return 1 if e.code == 2 else (e.code or 0)

    if args.command == "update":
        return _tracked("update", args.trigger, _update)
    if args.command == "deep":
        return _tracked("deep", args.trigger, lambda: _deep(args.limit, not args.no_forms))
    if args.command == "apply":
        return _tracked("apply", args.trigger, _apply)
    if args.command == "build":
        return _tracked("build", args.trigger, _build, lock=False)
    if args.command == "seed-import":
        return _tracked("seed-import", args.trigger, lambda: _seed_import(args.zip, args.replace))
    try:
        info = seed.export_seed(args.zip)
    except Exception as exc:
        print(f"[Seed] failed: {type(exc).__name__}: {exc}")
        return 1
    print(f"[Seed] wrote {args.zip}: {info['counts']}, dataset {info['dataset']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
