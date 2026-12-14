#!/usr/bin/env python3
"""
test_map_server.py — Unit tests for map_server.py HTTP server.

Tests the HTTP handler and server without network. Run:
  python -m pytest brain-map/tests/test_map_server.py -v
"""
from __future__ import annotations
import json
import tempfile
import threading
import time
from pathlib import Path
from urllib.request import urlopen
from urllib.error import URLError

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import map_server as ms


def test_handler_no_directory_listing(tmp_path):
    """Handler should not list directories without index.html."""
    # Create a subdirectory without index.html to test directory listing rejection
    subdir = tmp_path / "subdir"
    subdir.mkdir()

    srv = ms.make_server(tmp_path, 0)  # port 0 = OS picks a free port
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        time.sleep(0.1)
        try:
            urlopen(f"http://127.0.0.1:{port}/subdir/")
            assert False, "Should have raised URLError for directory listing attempt"
        except URLError as e:
            assert e.code == 404, f"Expected 404, got {e.code}"
    finally:
        srv.shutdown()
        srv.server_close()


def test_handler_serves_html(tmp_path):
    """Handler should serve HTML files."""
    index_file = tmp_path / "index.html"
    index_file.write_text("<html>hello</html>")

    srv = ms.make_server(tmp_path, 0)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        time.sleep(0.1)
        response = urlopen(f"http://127.0.0.1:{port}/index.html")
        assert response.code == 200
        assert response.read() == b"<html>hello</html>"
    finally:
        srv.shutdown()
        srv.server_close()


def test_handler_serves_json(tmp_path):
    """Handler should serve allowed JSON files like tree-data.json."""
    data = {"key": "value"}
    data_file = tmp_path / "tree-data.json"
    data_file.write_text(json.dumps(data))

    srv = ms.make_server(tmp_path, 0)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        time.sleep(0.1)
        response = urlopen(f"http://127.0.0.1:{port}/tree-data.json")
        assert response.code == 200
        assert json.loads(response.read()) == data
    finally:
        srv.shutdown()
        srv.server_close()


def test_handler_serves_nested_files(tmp_path):
    """Handler should serve files in subdirectories."""
    vendor_dir = tmp_path / "vendor"
    vendor_dir.mkdir()
    js_file = vendor_dir / "motion.js"
    js_file.write_text("// motion.js")

    srv = ms.make_server(tmp_path, 0)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        time.sleep(0.1)
        response = urlopen(f"http://127.0.0.1:{port}/vendor/motion.js")
        assert response.code == 200
        assert response.read() == b"// motion.js"
    finally:
        srv.shutdown()
        srv.server_close()


def test_handler_adds_no_cache_header(tmp_path):
    """Handler should set Cache-Control: no-cache."""
    index_file = tmp_path / "index.html"
    index_file.write_text("<html>test</html>")

    srv = ms.make_server(tmp_path, 0)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        time.sleep(0.1)
        response = urlopen(f"http://127.0.0.1:{port}/index.html")
        assert response.headers.get("Cache-Control") == "no-cache"
    finally:
        srv.shutdown()
        srv.server_close()


def test_handler_adds_x_content_type_options(tmp_path):
    """Handler should set X-Content-Type-Options: nosniff."""
    index_file = tmp_path / "index.html"
    index_file.write_text("<html>test</html>")

    srv = ms.make_server(tmp_path, 0)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        time.sleep(0.1)
        response = urlopen(f"http://127.0.0.1:{port}/index.html")
        assert response.headers.get("X-Content-Type-Options") == "nosniff"
    finally:
        srv.shutdown()
        srv.server_close()


def test_handler_404_for_missing_file(tmp_path):
    """Handler should return 404 for missing files."""
    srv = ms.make_server(tmp_path, 0)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        time.sleep(0.1)
        try:
            urlopen(f"http://127.0.0.1:{port}/missing.html")
            assert False, "Should have raised URLError"
        except URLError as e:
            assert e.code == 404
    finally:
        srv.shutdown()
        srv.server_close()


def test_default_port_is_correct_value():
    """DEFAULT_PORT should be 8488 (the designated port for this service)."""
    assert ms.DEFAULT_PORT == 8488, f"Expected DEFAULT_PORT to be 8488, got {ms.DEFAULT_PORT}"


def test_serve_binds_to_loopback():
    """serve() should bind to 127.0.0.1 by default."""
    with tempfile.TemporaryDirectory() as tmp_path:
        tmp_path = Path(tmp_path)
        (tmp_path / "index.html").write_text("<html>test</html>")

        # make_server should bind to 127.0.0.1
        srv = ms.make_server(tmp_path, 0)
        assert srv.server_address[0] == "127.0.0.1", f"Expected to bind to 127.0.0.1, got {srv.server_address[0]}"
        srv.server_close()


def test_handler_does_not_log_per_request(tmp_path, capsys):
    """Handler should not log per-request messages to avoid unbounded log growth."""
    index_file = tmp_path / "index.html"
    index_file.write_text("<html>test</html>")

    srv = ms.make_server(tmp_path, 0)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        time.sleep(0.1)
        # Make a successful request
        urlopen(f"http://127.0.0.1:{port}/index.html")
        time.sleep(0.1)
        # Capture stderr; should be empty (no per-request logging)
        captured = capsys.readouterr()
        assert captured.err == "", f"Handler should not log per-request messages, but got: {captured.err}"
    finally:
        srv.shutdown()
        srv.server_close()


def test_handler_rejects_wrong_host_header(tmp_path):
    """Handler should reject requests with Host header not matching 127.0.0.1:<port>."""
    index_file = tmp_path / "index.html"
    index_file.write_text("<html>test</html>")

    srv = ms.make_server(tmp_path, 0)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        time.sleep(0.1)
        # Build a request with wrong Host header to simulate DNS rebinding attack
        import urllib.request
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/index.html",
            headers={"Host": "example.com"}
        )
        try:
            urlopen(req)
            assert False, "Should have rejected request with wrong Host header"
        except URLError as e:
            assert e.code == 403, f"Expected 403 Forbidden, got {e.code}"
    finally:
        srv.shutdown()
        srv.server_close()


def test_handler_rejects_disallowed_paths(tmp_path):
    """Handler should reject requests for files outside the allowed set."""
    index_file = tmp_path / "index.html"
    index_file.write_text("<html>test</html>")

    # Create a file that should not be served
    (tmp_path / "map_server.py").write_text("# private source code")
    (tmp_path / "install.sh").write_text("#!/bin/bash\n# install script")

    srv = ms.make_server(tmp_path, 0)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        time.sleep(0.1)
        # Try to request map_server.py
        try:
            urlopen(f"http://127.0.0.1:{port}/map_server.py")
            assert False, "Should have rejected request for map_server.py"
        except URLError as e:
            assert e.code == 404, f"Expected 404 for disallowed path, got {e.code}"

        # Try to request install.sh
        try:
            urlopen(f"http://127.0.0.1:{port}/install.sh")
            assert False, "Should have rejected request for install.sh"
        except URLError as e:
            assert e.code == 404, f"Expected 404 for disallowed path, got {e.code}"
    finally:
        srv.shutdown()
        srv.server_close()


def test_handler_allows_vendor_files(tmp_path):
    """Handler should serve files from vendor/ directory."""
    vendor_dir = tmp_path / "vendor"
    vendor_dir.mkdir()
    (vendor_dir / "lib.js").write_text("// library code")

    srv = ms.make_server(tmp_path, 0)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        time.sleep(0.1)
        response = urlopen(f"http://127.0.0.1:{port}/vendor/lib.js")
        assert response.code == 200
        assert response.read() == b"// library code"
    finally:
        srv.shutdown()
        srv.server_close()


def test_handler_allows_sidecar_data(tmp_path):
    """Handler should serve sidecar data files (activity.jsonl, tree-data.json, work.json)."""
    (tmp_path / "activity.jsonl").write_text('{"event": "test"}\n')
    (tmp_path / "tree-data.json").write_text('{"tree": "data"}')
    (tmp_path / "work.json").write_text('{"work": "items"}')

    srv = ms.make_server(tmp_path, 0)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        time.sleep(0.1)

        # Test activity.jsonl
        response = urlopen(f"http://127.0.0.1:{port}/activity.jsonl")
        assert response.code == 200
        assert response.read() == b'{"event": "test"}\n'

        # Test tree-data.json
        response = urlopen(f"http://127.0.0.1:{port}/tree-data.json")
        assert response.code == 200
        assert json.loads(response.read()) == {"tree": "data"}

        # Test work.json
        response = urlopen(f"http://127.0.0.1:{port}/work.json")
        assert response.code == 200
        assert json.loads(response.read()) == {"work": "items"}
    finally:
        srv.shutdown()
        srv.server_close()


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])


# ── review round 2: query strings, traversal, and what the handler really serves ──────────────────────────────────

import http.client  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture
def site(tmp_path):
    (tmp_path / "index.html").write_text("<html>map</html>")
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor" / "motion.js").write_text("motion")
    (tmp_path / "tree-data.json").write_text("{}")
    (tmp_path / "map_server.py").write_text("SECRET SOURCE")
    (tmp_path / "install.sh").write_text("SECRET INSTALL")
    outside = tmp_path.parent / f"{tmp_path.name}-outside.txt"
    outside.write_text("OUTSIDE")
    srv = ms.make_server(tmp_path, 0)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def get(raw_path, method="GET", host=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.putrequest(method, raw_path, skip_host=True)
        c.putheader("Host", host or f"127.0.0.1:{port}")
        c.endheaders()
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body
    yield get
    srv.shutdown()
    srv.server_close()
    outside.unlink(missing_ok=True)


@pytest.mark.parametrize("path", ["/index.html?wallpaper=1", "/?wallpaper=1", "/index.html?a=1&b=2", "/index.html#top"])
def test_the_page_loads_with_the_query_desktoplive_sends(site, path):
    """Review finding: DesktopLive asks for /index.html?wallpaper=1 and always got a 404 (the error page, no map)."""
    assert site(path) == (200, b"<html>map</html>")


def test_vendor_and_data_files_load_with_a_query_too(site):
    assert site("/vendor/motion.js?v=12") == (200, b"motion")
    assert site("/tree-data.json?t=1") == (200, b"{}")


@pytest.mark.parametrize("path", [
    "/vendor/../map_server.py", "/vendor/%2e%2e/map_server.py", "/vendor/%2E%2E/install.sh", "/vendor/..%2finstall.sh",
    "/tree-data.json/../map_server.py", "/vendor/./../install.sh", "/map_server.py", "/install.sh",
    "/map_server.py?x=index.html", "/vendor/../../" + "x", "//map_server.py", "/%2e%2e/%2e%2e/etc/passwd",
])
def test_nothing_outside_the_allowlist_is_served_however_the_path_is_spelled(site, path):
    status, body = site(path)
    assert status == 404 and b"SECRET" not in body and b"OUTSIDE" not in body, path


def test_head_obeys_the_same_rules(site):
    assert site("/index.html?wallpaper=1", method="HEAD")[0] == 200
    assert site("/vendor/../map_server.py", method="HEAD")[0] == 404


def test_a_foreign_host_is_refused_before_anything_else(site):
    assert site("/index.html", host="evil.example:80")[0] == 403
    assert site("/index.html", host="evil.example:80", method="HEAD")[0] == 403
    assert site("/vendor/../map_server.py", host="localhost:1")[0] == 403


def test_main_serve_uses_the_port_and_returns_what_serve_returns(monkeypatch):
    seen = []
    monkeypatch.setattr(ms, "serve", lambda port: seen.append(port) or 0)
    assert ms.main(["serve", "--port", "9999"]) == 0 and seen == [9999]
    assert ms.main(["serve"]) == 0 and seen[-1] == ms.DEFAULT_PORT


def test_a_symlink_out_of_the_folder_is_not_served_even_under_vendor(tmp_path):
    """translate_path keeps '..' in, but a link inside vendor/ can still point anywhere: judge the resolved file."""
    (tmp_path / "vendor").mkdir()
    secret = tmp_path.parent / f"{tmp_path.name}-secret.txt"
    secret.write_text("SECRET LINKED")
    (tmp_path / "vendor" / "link.js").symlink_to(secret)
    srv = ms.make_server(tmp_path, 0)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.request("GET", "/vendor/link.js")
        r = c.getresponse()
        assert r.status == 404 and b"SECRET" not in r.read()
    finally:
        srv.shutdown()
        srv.server_close()
        secret.unlink()


@pytest.mark.parametrize("host_line", [None, b"Host: 127.0.0.1", b"Host: localhost", b"Host: 127.0.0.1:notaport",
                                       b"Host: 127.0.0.1:1:2", b"Host: evil.example"])
def test_a_missing_or_wrong_host_is_refused(tmp_path, host_line):
    import socket
    (tmp_path / "index.html").write_text("<html>map</html>")
    srv = ms.make_server(tmp_path, 0)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
            lines = [b"GET /index.html HTTP/1.0"] + ([host_line] if host_line else [])
            sock.sendall(b"\r\n".join(lines) + b"\r\n\r\n")
            reply = b""
            while chunk := sock.recv(4096):
                reply += chunk
        assert reply.split(b" ", 2)[1] == b"403" and b"<html>map</html>" not in reply
    finally:
        srv.shutdown()
        srv.server_close()


def test_serve_closes_the_server_and_returns_0(monkeypatch, tmp_path):
    closed = []

    class Fake:
        def serve_forever(self):
            return None

        def server_close(self):
            closed.append(True)
    monkeypatch.setattr(ms, "make_server", lambda d, p: Fake())
    assert ms.serve(1234) == 0 and closed == [True]
