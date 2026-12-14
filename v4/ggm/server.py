"""GGM web server: the dashboard at /, the published data at /api/, run controls at /run/*, FY closeout at /closeout/*.

No third-party web framework. Binds 127.0.0.1 by default. Anything exposed beyond this machine must sit
behind an SSO proxy that guards every path: /api/ serves sensitive state financial data.

    python -m ggm serve [--host 127.0.0.1] [--port 8765]
"""
import argparse
import base64
import binascii
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import date
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import closeout
from .runs import pid_alive

V4 = Path(__file__).resolve().parents[1]
DASHBOARD = V4 / "dashboard"
API = V4 / "api"
DATA = V4 / "data"
RUNS = DATA / "runs"
LOCK = DATA / "run.lock"
STAGED = DATA / "staging" / "summary.json"
MODES = {"/run/start": ("update", "deep"), "/run/apply": ("apply",)}
HISTORY = 20
MAX_BODY = 4096
MAX_CLOSEOUT_BODY = 512 * 1024   # STARS amounts for every funding line of a year
MAX_UPLOAD_BODY = 6 * 1024 * 1024   # a 4 MB STARS file, base64-encoded
CLOSEOUT = re.compile(r"^/closeout/(\d{4})(/letters|/stars-file)?$")
RUN_ID = re.compile(r"^[\w.-]{1,100}$")

_spawn_lock = threading.Lock()
_closeout_lock = threading.Lock()   # one save or letter run at a time per server
_child = None  # the last run this server started, until it takes data/run.lock itself


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def active_lock():
    lock = read_json(LOCK)
    pid = lock.get("pid") if isinstance(lock, dict) else None
    return lock if isinstance(pid, int) and pid > 0 and pid_alive(pid) else None


def run_status():
    lock = active_lock()
    try:
        lines = (RUNS / "runs.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    runs = []
    for line in reversed(lines):
        if len(runs) == HISTORY:
            break
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            runs.append(rec)
    run_id = str((lock or {}).get("run_id") or "")
    if RUN_ID.match(run_id):
        current = read_json(RUNS / f"{run_id}.json")
        if isinstance(current, dict):
            runs.insert(0, current)
    return {"running": lock, "runs": runs, "staged": read_json(STAGED)}


def start_run(mode, requested_by):
    """Start `python -m ggm <mode>` detached; False when a run is already active."""
    global _child
    with _spawn_lock:
        if active_lock() or (_child is not None and _child.poll() is None):
            return False
        RUNS.mkdir(parents=True, exist_ok=True)
        out = RUNS / f"{time.strftime('%Y%m%d-%H%M%S')}-{mode}.out"
        env = {**os.environ, "GGM_REQUESTED_BY": requested_by}
        nt = os.name == "nt"
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS if nt else 0
        with open(out, "ab") as log:
            _child = subprocess.Popen(
                [sys.executable, "-m", "ggm", mode, "--trigger", "dashboard"],
                cwd=V4, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                creationflags=flags, start_new_session=not nt)
        return True


def clean_text(value, limit=200):
    return re.sub(r"[\x00-\x1f\x7f]", "", str(value))[:limit]


class Handler(SimpleHTTPRequestHandler):
    server_version = "GGM"
    sys_version = ""

    def end_headers(self):
        # browsers re-check every page and data file, so no one keeps a version from before an update
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def translate_path(self, path):
        path = unquote(urlsplit(path).path)
        root, rel = (API, path[len("/api/"):]) if path.startswith("/api/") else (DASHBOARD, path.lstrip("/"))
        root = root.resolve()
        target = (root / rel).resolve()
        if target != root and root not in target.parents:
            return str(DASHBOARD / "__outside__")  # does not exist: 404
        return str(target)

    def list_directory(self, path):
        self.send_error(404)
        return None

    def send_json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.host_allowed():
            return self.send_error(403)
        path = urlsplit(self.path).path
        if path == "/run/status":
            return self.send_json(200, run_status())
        if path.startswith("/run/"):
            return self.send_error(405 if path in MODES else 404)
        if path.startswith("/closeout/"):
            m = CLOSEOUT.match(path)
            return self.send_json(200, closeout.load(m.group(1))) if m and not m.group(2) else self.send_error(405 if m else 404)
        return super().do_GET()

    def do_HEAD(self):
        if not self.host_allowed():
            return self.send_error(403)
        return self.send_error(405) if urlsplit(self.path).path.startswith(("/run/", "/closeout/")) else super().do_HEAD()

    def do_POST(self):
        path = urlsplit(self.path).path
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        limit = MAX_UPLOAD_BODY if path.endswith("/stars-file") else MAX_CLOSEOUT_BODY if path.startswith("/closeout/") else MAX_BODY
        if not 0 <= length <= limit:
            self.close_connection = True
            return self.send_json(400, {"error": "bad body length"})
        raw = self.rfile.read(length)  # always drained: an unread body makes Windows reset the connection
        if CLOSEOUT.match(path):
            return self.closeout_post(CLOSEOUT.match(path), raw)
        if path not in MODES:
            return self.send_error(404 if path.startswith("/run/") else 405)
        refusal = self.csrf_refusal()
        if refusal:
            return self.send_json(refusal[0], {"error": refusal[1]})
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            return self.send_json(400, {"error": "body is not JSON"})
        if not isinstance(body, dict):
            return self.send_json(400, {"error": "body must be a JSON object"})
        mode = "apply" if path == "/run/apply" else body.get("mode")
        if mode not in MODES[path]:
            return self.send_json(400, {"error": "mode must be one of: " + ", ".join(MODES[path])})
        who = self.requested_by()
        if who is None:
            return self.send_json(403, {"error": "no signed-in user"})
        if not start_run(mode, who):
            return self.send_json(409, {"error": "a run is already in progress"})
        return self.send_json(202, {"started": mode})

    def closeout_post(self, m, raw):
        refusal = self.csrf_refusal()
        if refusal:
            return self.send_json(refusal[0], {"error": refusal[1]})
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            return self.send_json(400, {"error": "body is not JSON"})
        who = self.requested_by()
        if not isinstance(body, dict) or who is None:
            return self.send_json(400 if who else 403, {"error": "body must be a JSON object" if who else "no signed-in user"})
        fy = m.group(1)
        if m.group(2) == "/stars-file":   # read only: the amounts come back for review, nothing is stored
            try:
                data = base64.b64decode(str(body.get("data") or ""), validate=True)
            except binascii.Error:
                return self.send_json(400, {"error": "the file did not arrive intact"})
            try:
                return self.send_json(200, closeout.read_stars_file(clean_text(body.get("name") or ""), data, fy))
            except ValueError as exc:
                return self.send_json(400, {"error": str(exc)})
        try:
            with _closeout_lock:
                if not m.group(2):
                    return self.send_json(200, closeout.save(fy, body, who))
                programs = body.get("programs") if isinstance(body.get("programs"), list) else []
                when = date.fromisoformat(str(body.get("date"))) if body.get("date") else date.today()
                data, counts = closeout.letters(fy, programs, when, who)
        except closeout.Conflict as exc:
            return self.send_json(409, {"error": str(exc)})
        except ValueError as exc:
            return self.send_json(400, {"error": str(exc)})
        except (OSError, KeyError):
            return self.send_json(400, {"error": "no published dataset or letter template on this server"})
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition", f'attachment; filename="FY{fy} closeout letters.zip"')
        self.send_header("X-GGM-Letters", json.dumps(counts))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def csrf_refusal(self):
        if self.headers.get("X-GGM-Request") != "1":
            return 403, "missing X-GGM-Request header"
        if self.headers.get_content_type() != "application/json":
            return 415, "Content-Type must be application/json"
        if not self.host_allowed():
            return 403, "unexpected Host header"
        origin = self.headers.get("Origin")
        if origin and urlsplit(origin).netloc != self.headers.get("Host"):
            return 403, "cross-origin request"
        return None

    def host_allowed(self):
        """On a loopback bind, only loopback Host names: blocks DNS-rebinding pages from reading data or starting runs."""
        bind = self.server.server_address[0]
        if bind not in ("127.0.0.1", "localhost", "::1"):
            return True   # exposed bind: the agency's authenticating proxy owns the Host check (docs/SECURITY.md)
        return urlsplit("//" + (self.headers.get("Host") or "")).hostname in ("127.0.0.1", "localhost", "::1")

    def requested_by(self):
        """The SSO user from the header the proxy sets (GGM_USER_HEADER), else the client address."""
        header = os.environ.get("GGM_USER_HEADER")
        if header:
            return clean_text(self.headers.get(header) or "").strip() or None  # proxy configured but no identity: refuse
        return clean_text(self.client_address[0])

    def _no(self):
        self.send_error(405)

    do_PUT = do_DELETE = do_PATCH = _no


class Server(ThreadingHTTPServer):
    # on Windows SO_REUSEADDR lets a second server silently share the port: fail loudly instead
    allow_reuse_address = os.name != "nt"
    daemon_threads = True


def main(argv):
    p = argparse.ArgumentParser(prog="python -m ggm serve", description="Serve the GGM dashboard and run controls.")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    args = p.parse_args(argv)
    with Server((args.host, args.port), Handler) as httpd:
        print(f"GGM: http://{args.host}:{args.port}/ (Ctrl+C to stop)", file=sys.stderr, flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
