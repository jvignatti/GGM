"""Seed export / import: everything an update run needs to continue, in one zip. Never includes run
records, the browser profile, staging or backups."""
import json
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from . import build, config, store

SEED_JSON = "seed.json"


def _data_files() -> list[Path]:
    """Live data files that belong in a seed, as paths under data/."""
    live = config.LIVE_DATA
    names = ["doc_store.json", "org_store.json", "cycle_status.json", "change_log.jsonl"]
    names += [f"{n}.csv" for n in config.report_names()]
    files = [live / n for n in names if (live / n).is_file()]
    for folder in ("snapshots", "legacy", "closeout"):   # closeout: the STARS amounts people typed in
        if (live / folder).is_dir():
            files += sorted(p for p in (live / folder).rglob("*") if p.is_file())
    return files


def export_seed(zip_path: Path) -> dict:
    zip_path = Path(zip_path)
    if not config.DOC_STORE.exists():
        raise RuntimeError("no live stores to export")
    manifest = json.loads((config.LIVE_API / "manifest.json").read_text(encoding="utf-8"))
    dataset = manifest["current"]
    if not (config.LIVE_API / dataset).is_file():
        raise RuntimeError("the published dataset named by manifest.json is missing")
    counts = {"documents": len(store.load_store(config.DOC_STORE)), "organizations": len(store.load_store(config.ORG_STORE))}
    seed = {"created": datetime.now(timezone.utc).isoformat(), "counts": counts, "dataset": dataset}
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = zip_path.with_name(f".{zip_path.name}.tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in _data_files():
            zf.write(path, "data/" + path.relative_to(config.LIVE_DATA).as_posix())
        zf.write(config.LIVE_API / dataset, f"api/{dataset}")
        zf.write(config.LIVE_API / "manifest.json", "api/manifest.json")
        zf.writestr(SEED_JSON, json.dumps(seed, indent=2))
    tmp.replace(zip_path)
    return seed


def _safe_target(name: str) -> Path:
    """Where a zip member may go: only under data/ (never runs, profile, staging, backup)."""
    p = PurePosixPath(name)
    # a backslash or drive letter is path syntax on Windows: it could leave data/
    if "\\" in name or ":" in name or p.is_absolute() or ".." in p.parts or len(p.parts) < 2 \
            or p.parts[0] != "data" or p.parts[1] in ("runs", "browser-profile", "staging", "backup", "run.lock"):
        raise RuntimeError(f"seed rejected: unexpected member {name!r}")
    return config.LIVE_DATA.joinpath(*p.parts[1:])


def import_seed(zip_path: Path, replace: bool, run_id: str) -> str:
    """Extract a seed into the live data folder and publish its dataset. Returns the published file."""
    if config.DOC_STORE.exists() and not replace:
        raise RuntimeError("live stores exist: pass --replace to overwrite them")
    with zipfile.ZipFile(zip_path) as zf:
        try:
            seed = json.loads(zf.read(SEED_JSON))
        except (KeyError, ValueError):
            raise RuntimeError("seed rejected: no valid seed.json") from None
        dataset_name = str(seed.get("dataset") or "")
        members = set(zf.namelist())
        if not build.DATED_FILE_RE.match(dataset_name) or f"api/{dataset_name}" not in members \
                or "data/doc_store.json" not in members or not isinstance(seed.get("counts"), dict):
            raise RuntimeError("seed rejected: seed.json does not match the zip contents")
        if len(json.loads(zf.read("data/doc_store.json"))) != seed["counts"].get("documents"):
            raise RuntimeError("seed rejected: its document store does not match the count in seed.json")
        dataset = json.loads(zf.read(f"api/{dataset_name}"))
        if dataset.get("schema") != build.SCHEMA_VERSION:
            raise RuntimeError(f"seed rejected: dataset schema {dataset.get('schema')} is not {build.SCHEMA_VERSION}")
        targets = [(m, _safe_target(m)) for m in members
                   if m not in (SEED_JSON, f"api/{dataset_name}", "api/manifest.json") and not m.endswith("/")]
        if replace and config.DOC_STORE.exists():
            backup = config.BACKUP_DIR / run_id
            for _, target in targets:
                if target.is_file():
                    dest = backup / target.relative_to(config.LIVE_DATA)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, dest)
        for member, target in targets:
            store.write_bytes_atomic(target, zf.read(member))
    result = build.publish_dataset(dataset, {})
    store.write_cycle_status(run_id=run_id)
    return result["file"]
