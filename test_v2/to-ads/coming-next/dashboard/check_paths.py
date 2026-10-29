"""Handoff guard: fail if anything in this folder leaks a machine-specific path.

Run from inside the dashboard folder before every handoff:

    python check_paths.py

Exit 0 = safe to zip and send. Exit 1 = do not ship.

Reports at most one hit per line (first matching rule wins), so a line with two
different violations surfaces the second only after the first is fixed. Any hit
blocks the handoff, so re-running until clean catches everything.

Every path inside this folder must be relative to the folder itself, so the
folder can be unpacked and copied anywhere without editing. Absolute paths,
drive letters and home directories are the failure this checks for.
"""
import re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKIP_DIRS = {".git", "__pycache__", "node_modules", "vendor"}
SKIP_NAMES = {Path(__file__).name}
TEXT = {".py", ".js", ".html", ".css", ".md", ".json", ".txt", ".yml", ".yaml", ".cfg", ".ini"}

# Each rule is (label, compiled pattern). Ordered most-specific first so the
# report names the real problem rather than a generic one.
RULES = [
    ("windows user home", re.compile(r"[A-Za-z]:[\/]+Users[\/]+[^\/\s\"']+", re.I)),
    ("drive letter path",  re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\/]{1,2}[A-Za-z0-9_.\-]")),
    ("unix home",          re.compile(r"/home/[^/\s\"']+|/Users/[^/\s\"']+")),
    ("UNC share",          re.compile(r"\\\\[A-Za-z0-9_.-]{2,}\\[A-Za-z0-9_.$-]+")),
    ("localhost URL",      re.compile(r"https?://(127\.0\.0\.1|localhost)(:\d+)?")),
]

def main() -> int:
    hits = []
    for f in sorted(HERE.rglob("*")):
        if not f.is_file() or f.suffix.lower() not in TEXT:
            continue
        if f.name in SKIP_NAMES or SKIP_DIRS & set(p.name for p in f.parents):
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            print(f"  !! unreadable: {f.relative_to(HERE)} ({e})")
            return 1
        for n, line in enumerate(text.splitlines(), 1):
            for label, pat in RULES:
                m = pat.search(line)
                if m:
                    hits.append((f.relative_to(HERE), n, label, m.group(0)[:60]))
                    break

    if hits:
        print(f"BLOCKED -- {len(hits)} machine-specific path(s). Do not ship.\n")
        for rel, n, label, snip in hits:
            print(f"  {str(rel)}:{n}  [{label}]  {snip}")
        return 1
    print("OK -- no absolute paths, drive letters, home directories or localhost URLs.")
    print("Folder is portable. Safe to hand over.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
