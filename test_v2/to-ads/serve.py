r"""
serve.py — serve this folder over HTTP and open the dashboard.

index.html loads its data with fetch(), and every browser blocks fetch() on
file:// URLs. That is a browser security rule, not a setting — so the dashboard
cannot be opened by double-clicking index.html, on any machine, ever. This script
is the whole workaround: a local web server plus a browser window.

Started by 2-OPEN-DASHBOARD.bat. Stop it with Ctrl+C or by closing the window.

Bound to 127.0.0.1 only, so nothing on the network can reach it.
"""

import http.server
import socketserver
import sys
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FIRST_PORT = 8010
PORT_ATTEMPTS = 20


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def send_head(self):
        # The scraper folders sit under the served root, so they would otherwise be
        # browsable at /scraper/ and /coming-next/scraper/. Nothing there is a
        # secret — the password lives in the Credential Manager, not on disk — but
        # no dashboard has a reason to read them, so they are closed off.
        # Matched per path segment, so a future /anything/scraper/ is covered too.
        segments = self.path.split("?", 1)[0].lower().strip("/").split("/")
        if "scraper" in segments:
            self.send_error(404, "Not found")
            return None
        return super().send_head()

    def end_headers(self):
        # The manifest is the pointer to the current dataset. If a browser caches
        # it, the dashboard keeps showing yesterday's financial figures with no
        # visible sign anything is stale.
        if self.path.endswith("data-manifest.json"):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):
        sys.stdout.write("    %s\n" % (fmt % args))


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    # Deliberately NOT setting allow_reuse_address. On Windows SO_REUSEADDR lets a
    # second socket bind a port another process is already listening on, and the two
    # servers then split the requests between them at random. An older copy of this
    # script would keep answering some of the page's requests with stale files.
    # Without it the second bind raises and the loop below moves to the next port.
    for port in range(FIRST_PORT, FIRST_PORT + PORT_ATTEMPTS):
        try:
            httpd = socketserver.TCPServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue        # port busy — an earlier copy of this window, usually
    else:
        sys.exit(f"No free port between {FIRST_PORT} and {FIRST_PORT + PORT_ATTEMPTS - 1}.")

    url = f"http://127.0.0.1:{port}/index.html"
    print("\n" + "=" * 62)
    print("  GGM Grant Dashboard")
    print(f"  {url}")
    print(f"  serving: {ROOT}")
    print("=" * 62)
    print("\n  Leave this window open. Close it (or press Ctrl+C) to stop.\n")

    # Opened from a thread so the browser request cannot arrive before the server
    # is accepting connections.
    threading.Timer(0.5, lambda: webbrowser.open(url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  Stopped.\n")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
