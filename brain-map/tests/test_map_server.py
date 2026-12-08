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
