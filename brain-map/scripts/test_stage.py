#!/usr/bin/env python3
"""Tests for stage.py, the stage view on/off toggle (#854).

Stage mode hides file paths and code layers, showing only "safe" node IDs. The toggle writes
stage.json atomically (atomic replace + fcntl.flock), never producing a torn file.

    ~/.agents/venv/bin/python -m pytest brain-map/scripts/test_stage.py -v
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import stage as st  # noqa: E402


def test_on_writes_stage_json_with_stage_true(tmp_path):
    out = tmp_path / "stage.json"
    r = subprocess.run([sys.executable, str(Path(st.__file__)), "on", "--out", str(out)],
                       capture_output=True, text=True, timeout=5)
    assert r.returncode == 0, r.stderr
    doc = json.loads(out.read_text())
    assert doc["stage"] is True
    assert doc["source"] == "manual"
    assert isinstance(doc["set_at"], (int, float))
    assert doc["set_at"] > 0


def test_off_writes_stage_json_with_stage_false(tmp_path):
    out = tmp_path / "stage.json"
    r = subprocess.run([sys.executable, str(Path(st.__file__)), "off", "--out", str(out)],
                       capture_output=True, text=True, timeout=5)
    assert r.returncode == 0, r.stderr
    doc = json.loads(out.read_text())
    assert doc["stage"] is False
    assert doc["source"] == "manual"
    assert isinstance(doc["set_at"], (int, float))


def test_on_then_off_overwrites_whole(tmp_path):
    out = tmp_path / "stage.json"
    # on
    subprocess.run([sys.executable, str(Path(st.__file__)), "on", "--out", str(out)],
                   check=True, capture_output=True)
    doc1 = json.loads(out.read_text())
    assert doc1["stage"] is True
    # off
    time.sleep(0.01)  # make sure set_at differs
    subprocess.run([sys.executable, str(Path(st.__file__)), "off", "--out", str(out)],
                   check=True, capture_output=True)
    doc2 = json.loads(out.read_text())
    assert doc2["stage"] is False
    assert doc1["set_at"] < doc2["set_at"]


def test_concurrent_writers_never_produce_a_torn_file(tmp_path):
    out = tmp_path / "stage.json"
    results = []

    def write_on():
        r = subprocess.run([sys.executable, str(Path(st.__file__)), "on", "--out", str(out)],
                           capture_output=True, text=True, timeout=5)
        results.append(("on", r.returncode == 0))

    def write_off():
        r = subprocess.run([sys.executable, str(Path(st.__file__)), "off", "--out", str(out)],
                           capture_output=True, text=True, timeout=5)
        results.append(("off", r.returncode == 0))

    threads = [
        threading.Thread(target=write_on),
        threading.Thread(target=write_off),
        threading.Thread(target=write_on),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert all(success for _, success in results), f"Some writes failed: {results}"
    # File must be valid JSON, never torn
    text = out.read_text()
    doc = json.loads(text)
    assert "stage" in doc and isinstance(doc["stage"], bool)
    assert doc["source"] == "manual"
    assert isinstance(doc["set_at"], (int, float))


def test_invalid_state_argument_fails(tmp_path):
    out = tmp_path / "stage.json"
    r = subprocess.run([sys.executable, str(Path(st.__file__)), "maybe", "--out", str(out)],
                       capture_output=True, text=True, timeout=5)
    assert r.returncode != 0


def test_no_write_permission_fails_loudly(tmp_path):
    out = tmp_path / "stage.json"
    # Make parent unwritable
    tmp_path.chmod(0o555)
    r = subprocess.run([sys.executable, str(Path(st.__file__)), "on", "--out", str(out)],
                       capture_output=True, text=True, timeout=5)
    # Restore permission for cleanup
    tmp_path.chmod(0o755)
    assert r.returncode != 0
