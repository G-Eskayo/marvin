"""Test CLI for job_reservations.py."""
from __future__ import annotations
import json
import sys
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import job_reservations as jr  # noqa: E402


def test_status_cli_outputs_json(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(jr, "base_dir", lambda home=None: tmp_path / "reservations")

    jr.reserve("job1", 256 * 2**20, 60, home=tmp_path)

    rc = jr.main(["status"])
    assert rc == 0

    captured = capsys.readouterr()
    status = json.loads(captured.out)
    assert "leases" in status
    assert "job1" in status["leases"]
