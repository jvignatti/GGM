"""GGM dashboard server: serves this folder (v3/) on http://127.0.0.1:8765/ only.

Same as `py -m http.server 8765 --bind 127.0.0.1`, plus a `Cache-Control: no-cache` header so a browser
re-checks every page and data file each time and never keeps showing a version from before an update
(2026-12-04: a view kept running its old copy after Ctrl+F5). Unchanged files still come back as a quick
"not modified". Local only; nothing is sent anywhere. Started by serve.bat.
"""
import functools
import http.server
from pathlib import Path

PORT = 8765
ROOT = Path(__file__).resolve().parent


class NoCacheHandler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()


if __name__ == "__main__":
    handler = functools.partial(NoCacheHandler, directory=str(ROOT))
    with http.server.ThreadingHTTPServer(("127.0.0.1", PORT), handler) as httpd:
        print(f"Serving {ROOT} at http://127.0.0.1:{PORT}/ (no-cache; close this window to stop)")
        httpd.serve_forever()
