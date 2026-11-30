#!/usr/bin/env python3
"""Stage toggle for the brain-map: on/off staging mode (#854, CONTEXT.md "Stage view").

Stage is whether the map shows only "safe" node IDs (names and direct children of root), hiding
file paths and code layers. When on (stage.json `{"stage": true, ...}`), all text in the template
(labels, tooltips, tray items, code layer) renders through `safeLabel(id)`, which returns the
node's name if its id is in SAFE_IDS, else "[hidden]". File paths are never shown. The code layer
itself is blocked entirely. This is for demos and recordings where the codebase structure is a
spoiler or sensitive.

    stage.py on|off     write stage.json beside the map (the page reads it on activity poll)
                        on:  stage.json {"stage": true, "source": "manual", "set_at": <epoch>}
                        off: stage.json {"stage": false, "source": "manual", "set_at": <epoch>}

Mirroring work_view.py's write() (atomic replace + fcntl.flock single-writer guard) so concurrent
calls never produce a torn file.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT_PATH = HERE.parent / "stage.json"


def write(out: Path, doc: dict) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, out)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Toggle stage view on/off, write stage.json.")
    ap.add_argument("state", choices=["on", "off"], help="Stage mode: on or off")
    ap.add_argument("--out", type=Path, default=OUT_PATH)
    args = ap.parse_args(argv)

    lock_path = args.out.with_name(f".{args.out.name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        write(args.out, {
            "stage": args.state == "on",
            "source": "manual",
            "set_at": time.time(),
        })
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
