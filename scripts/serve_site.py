"""
A static file server that behaves like GitHub Pages where mapso's WASM pages care:

- `Access-Control-Allow-Origin: *` on every response. A marimo-studio WASM view runs its
  notebook in a worker started from a data: URL, whose origin is opaque, so even the
  view's own public/ files are a cross-origin fetch to it.
- single `Range: bytes=a-b` requests answered with 206, which DuckDB's range reads need
  (scripts/check_pyodide_range_reads.py).

`zensical serve` does neither, and neither does `python -m http.server`.

    uv run python scripts/serve_site.py site/ [--port 8000]
"""

from __future__ import annotations

import argparse
import functools
import http.server
import os
import re
import socket
import sys
import threading
import webbrowser
from pathlib import Path


class PagesLikeHandler(http.server.SimpleHTTPRequestHandler):
    """SimpleHTTPRequestHandler + CORS + single-range support, counting bytes sent."""

    served = {"bytes": 0, "requests": 0}  # range responses, for check_pyodide_range_reads

    def log_message(self, *args) -> None:
        pass

    def handle(self) -> None:
        # a browser that drops a request mid-response (a cancelled fetch: shinylive's
        # service worker and MapLibre both do it while loading) is routine, not an error:
        # without this every one prints a BrokenPipeError traceback
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def end_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Accept-Ranges", "bytes")
        super().end_headers()

    def do_GET(self) -> None:
        path = self.translate_path(self.path)
        match = re.match(r"bytes=(\d+)-(\d*)$", self.headers.get("Range") or "")
        if not match or not os.path.isfile(path):
            return super().do_GET()
        size = os.path.getsize(path)
        start = int(match[1])
        end = min(int(match[2]) if match[2] else size - 1, size - 1)
        if start >= size:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.end_headers()
            return
        with open(path, "rb") as f:
            f.seek(start)
            data = f.read(end - start + 1)
        type(self).served["bytes"] += len(data)
        type(self).served["requests"] += 1
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(path))
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def free_port(preferred: int) -> int:
    """`preferred` if nothing listens on it, else any free port."""
    for port in (preferred, 0):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return sock.getsockname()[1]
    raise OSError("no free port")


class PagesLikeServer(http.server.ThreadingHTTPServer):
    # socketserver's default listen backlog is 5. A page load is a burst of parallel
    # requests (a Studio view asks this server for ~60 files, ~40 of them script chunks
    # within 200 ms), and HTTP/1.0 opens a connection per file, so a burst can arrive
    # faster than the accept loop takes connections: past 5 pending, macOS resets the rest
    # ("Connection reset by peer"). At Chrome's 6 parallel requests that was ~1 request in
    # 500 - and a reset script chunk kills the view ("Failed to fetch dynamically imported
    # module"). With 128 (macOS's default somaxconn) none failed in the same test.
    request_queue_size = 128


def start(directory: Path, port: int = 0, handler: type = PagesLikeHandler) -> http.server.ThreadingHTTPServer:
    """Serve `directory` on 127.0.0.1:`port` (0: any free one) in a background thread."""
    server = PagesLikeServer(
        ("127.0.0.1", port), functools.partial(handler, directory=str(directory)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def serve_forever(directory: Path, port: int, open_path: str = "") -> None:
    """Serve until Ctrl-C, opening `open_path` in the browser."""
    server = start(directory, port)
    url = f"http://127.0.0.1:{server.server_address[1]}/{open_path}"
    print(f"serving {directory} at {url}  (Ctrl-C to stop)", flush=True)
    webbrowser.open(url)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        server.shutdown()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("directory", type=Path)
    parser.add_argument("--port", type=int, default=8000, help="default 8000, or a free one if taken")
    args = parser.parse_args()
    serve_forever(args.directory, free_port(args.port))
    return 0


if __name__ == "__main__":
    sys.exit(main())
