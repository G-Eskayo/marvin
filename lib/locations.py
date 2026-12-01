"""The location catalog: one record per stored item saying where its real copy is and how it's stored (marvin#1437,
storage plan section 2). One SQLite file per machine, `~/.claude/storage/locations.<device>.sqlite`, because physical
paths differ per machine. The cold drive carries its own copy (`<drive>/.marvin/locations.sqlite`), so a drive
plugged into another Mac still says what's on it, and a lost local catalog is rebuilt from it (plan M15).

Written by the cold drive mover (cold_store.Drive). Every write replaces the whole record: there's no partial
update, so a record never mixes two moves.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

FIELDS = ("id", "kind", "project", "ticket", "tier", "machine", "location", "origin", "form", "size_raw",
          "size_stored", "checksum", "replacement_cost", "source_of_truth", "last_used", "use_count", "next_needed",
          "pinned", "stored_at", "verified_at")
_INT = {"size_raw", "size_stored", "use_count", "pinned"}
SCHEMA = ("CREATE TABLE IF NOT EXISTS items (" +
          ", ".join(f"{f} {'INTEGER' if f in _INT else 'TEXT'}" + (" PRIMARY KEY" if f == "id" else "")
                    for f in FIELDS) + ")")


def default_path(device: str) -> Path:
    return Path.home() / ".claude" / "storage" / f"locations.{device}.sqlite"


class Catalog:
    def __init__(self, path: Path):
        self.path = Path(path)

    def _conn(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute(SCHEMA)
        return c

    def exists(self) -> bool:
        return self.path.is_file()

    def put(self, rec: dict) -> None:
        row = {f: rec.get(f) for f in FIELDS}
        row["pinned"] = int(bool(row["pinned"]))
        row["use_count"] = int(row["use_count"] or 0)
        with self._conn() as c:
            c.execute(f"INSERT OR REPLACE INTO items ({', '.join(FIELDS)}) VALUES ({', '.join('?' * len(FIELDS))})",
                      [row[f] for f in FIELDS])
        c.close()

    def get(self, item_id: str) -> dict | None:
        if not self.exists():
            return None
        with self._conn() as c:
            r = c.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        c.close()
        return dict(r) if r else None

    def all(self) -> list[dict]:
        if not self.exists():
            return []
        with self._conn() as c:
            rows = [dict(r) for r in c.execute("SELECT * FROM items ORDER BY id")]
        c.close()
        return rows

    def copy_to(self, dst: Path) -> None:
        """A consistent copy at dst (SQLite's backup API, then one rename), so a reader never sees half a file."""
        dst = Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".tmp")
        tmp.unlink(missing_ok=True)
        src = self._conn()
        out = sqlite3.connect(tmp)
        try:
            src.backup(out)
        finally:
            out.close()
            src.close()
        os.replace(tmp, dst)

    def merge_from(self, other: "Catalog") -> int:
        """Add every record `other` has and this one lacks. Returns how many were added."""
        mine = {r["id"] for r in self.all()}
        added = 0
        for rec in other.all():
            if rec["id"] not in mine:
                self.put(rec)
                added += 1
        return added
