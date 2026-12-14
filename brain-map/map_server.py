#!/usr/bin/env python3
"""
map_server.py — HTTP server for the brain-map wallpaper on local LAN only.

This server binds to 127.0.0.1 and serves the brain-map/ directory (index.html, vendor/*,
tree-data.json, etc.) over HTTP. It runs as a launchd agent (com.marvin.map-server.plist)
and is reachable only on this machine's loopback or the local LAN it may bridge to.

    map_server.py serve [--port N]   start serving (launchd job runs this)

Built to satisfy the DesktopLive requirement that the page loads from HTTP not file://,
so a down server shows a fallback frame instead of blanking the wallpaper (#176).
"""
from __future__ import annotations

import argparse
import functools
import http.server
import sys
from pathlib import Path


DEFAULT_PORT = 8488
BIND = "127.0.0.1"

# Files and directories that are safe to serve to the page.
ALLOWED_PATHS = {
    "index.html",
    "vendor",
    "activity.jsonl",
    "tree-data.json",
    "work.json",
}


class Handler(http.server.SimpleHTTPRequestHandler):
    """Static files only: GET and HEAD, no directory listings, no cache.

    Validates Host header to prevent DNS rebinding and restricts served files
    to only those needed by the page.
    """
    server_version = "map-server"
    sys_version = ""

    def _get_host_port(self) -> tuple[str, int] | None:
        """Parse Host header into (hostname, port) or None if invalid."""
        host_header = self.headers.get("Host", "")
        if not host_header:
            return None
        if ":" in host_header:
            try:
                hostname, port_str = host_header.rsplit(":", 1)
                port = int(port_str)
                return (hostname, port)
            except (ValueError, IndexError):
                return None
        return (host_header, 80)

    def _is_host_allowed(self) -> bool:
        """Check if the Host header matches a safe value."""
        host_info = self._get_host_port()
        if not host_info:
            return False
        hostname, _ = host_info
        server_port = self.server.server_address[1]
        # Accept 127.0.0.1:<port> or localhost:<port> only.
        host_header = self.headers.get("Host", "")
        return host_header in (f"127.0.0.1:{server_port}", f"localhost:{server_port}")

    def _is_path_allowed(self, path: str) -> bool:
        """Is the file this request would really serve on the allowlist? Judged on what translate_path makes of it
        (query and fragment dropped, %-escapes undone, ".." normalised), resolved, inside the served folder: the raw
        path is never trusted ("/index.html?wallpaper=1" is the page; "/vendor/../map_server.py" is not vendor)."""
        try:
            root = Path(self.directory).resolve()
            rel = Path(self.translate_path(path)).resolve().relative_to(root)
        except (ValueError, OSError):
            return False
        return not rel.parts or rel.parts[0] in ALLOWED_PATHS

    def do_GET(self):
        """Serve GET requests only if Host header and path are allowed."""
        if not self._is_host_allowed():
            self.send_error(403, "Forbidden")
            return
        if not self._is_path_allowed(self.path):
            self.send_error(404)
            return
        super().do_GET()

    def do_HEAD(self):
        """Serve HEAD requests only if Host header and path are allowed."""
        if not self._is_host_allowed():
            self.send_error(403, "Forbidden")
            return
        if not self._is_path_allowed(self.path):
            self.send_error(404)
            return
        super().do_HEAD()

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def list_directory(self, path):
        # Folder without index.html is a 404, never a listing.
        self.send_error(404)
        return None

    def log_message(self, format, *args):
        # Silence per-request logs to prevent unbounded log growth.
        # Errors are already reported via send_error, so there's nothing
        # new to surface here. The plist captures stderr if needed.
        pass


def make_server(directory: Path, port: int) -> http.server.ThreadingHTTPServer:
    """Create a ThreadingHTTPServer bound to 127.0.0.1 on the given port."""
    handler = functools.partial(Handler, directory=str(directory))
    return http.server.ThreadingHTTPServer((BIND, port), handler)


def serve(port: int) -> int:
    """Start serving the brain-map directory on the given port."""
    directory = Path(__file__).resolve().parent
    srv = make_server(directory, port)
    print(f"map-server: serving {directory} on http://{BIND}:{port}/", file=sys.stderr)
    try:
        srv.serve_forever()
    finally:
        srv.server_close()
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="map_server", description=__doc__.split("\n\n")[0])
    ap.add_argument("command", choices=["serve"])
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    a = ap.parse_args(argv)

    if a.command == "serve":
        return serve(a.port)

    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
