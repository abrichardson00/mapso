"""
A static file server answering single `Range: bytes=a-b` requests with 206 (as GitHub
Pages does), counting the bytes it sends per path - for the URL tile set tests.

Run as its own PROCESS (`RangeServer`): DuckDB holds the GIL while it binds a query, so a
server thread in the test process cannot answer the HEAD that binding sends, and httpfs
times out.

    python tests/range_server.py DIR [--no-ranges]   # prints the port, serves until killed

GET /__sent returns the per-path byte counts as JSON; GET /__clear resets them.
`--no-ranges` ignores Range headers (200 + the whole file), like a minimal server.
"""

from __future__ import annotations

import functools
import http.server
import json
import os
import re
import subprocess
import sys
import urllib.request


class Handler(http.server.SimpleHTTPRequestHandler):
    ranges = True
    sent: dict = {}

    def log_message(self, *args) -> None:
        pass

    def end_headers(self) -> None:
        self.send_header("Accept-Ranges", "bytes" if self.ranges else "none")
        super().end_headers()

    def _json(self, value) -> None:
        body = json.dumps(value).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/__sent":
            return self._json(Handler.sent)
        if self.path == "/__clear":
            Handler.sent.clear()
            return self._json({})
        path = self.translate_path(self.path)
        if not os.path.isfile(path):
            return super().do_GET()
        match = re.match(r"bytes=(\d+)-(\d*)$", self.headers.get("Range") or "")
        ranged = bool(match) and self.ranges
        size = os.path.getsize(path)
        start, end = (int(match[1]), min(int(match[2] or size - 1), size - 1)) if ranged else (0, size - 1)
        with open(path, "rb") as f:
            f.seek(start)
            data = f.read(end - start + 1)
        Handler.sent[self.path] = Handler.sent.get(self.path, 0) + len(data)
        self.send_response(206 if ranged else 200)
        if ranged:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Server(http.server.ThreadingHTTPServer):
    request_queue_size = 128  # httpfs opens connections in parallel


class RangeServer:
    """`with RangeServer(dir) as srv:` - srv.url, srv.sent(), srv.clear()."""

    def __init__(self, directory, ranges: bool = True):
        args = [sys.executable, __file__, str(directory)] + ([] if ranges else ["--no-ranges"])
        self._proc = subprocess.Popen(args, stdout=subprocess.PIPE, text=True)
        self.url = f"http://127.0.0.1:{int(self._proc.stdout.readline())}"

    def _get(self, path: str) -> dict:
        with urllib.request.urlopen(self.url + path) as r:
            return json.load(r)

    def sent(self) -> dict:
        return self._get("/__sent")

    def clear(self) -> None:
        self._get("/__clear")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._proc.kill()
        self._proc.wait()


def main() -> None:
    Handler.ranges = "--no-ranges" not in sys.argv
    server = Server(("127.0.0.1", 0), functools.partial(Handler, directory=sys.argv[1]))
    print(server.server_address[1], flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
