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


def _size(value) -> int:
    """A catalog size as non-negative bytes. A number, or a numeric string, counts; anything else (a hand-edited "12 GB",
    a list, a bool) is 0, so one bad row never blanks the whole summary (#1611 review)."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return 0
    if not isinstance(value, (int, float)) or value != value:     # NaN != NaN
        return 0
    return max(0, int(value))


def grouped_summary(records: list[dict]) -> dict:
    """Group items by kind, then by project, returning counts, sizes, and time ranges per group.

    Returns {kind: {project: {count, size_raw, size_stored, oldest_stored_at, newest_verified_at, items}}}.
    Items list is capped at 10 for drill-down (most recent by verified_at first); items outside the top 10 are omitted.
    Handles malformed/negative sizes gracefully (treat as 0), unicode project/kind names, and empty lists.
    """
    if not records:
        return {}

    groups = {}
    for rec in records:
        kind = rec.get("kind") or "unknown"
        project = rec.get("project") or "unset"

        if kind not in groups:
            groups[kind] = {}
        if project not in groups[kind]:
            groups[kind][project] = []
        groups[kind][project].append(rec)

    out = {}
    for kind, projects in groups.items():
        out[kind] = {}
        for project, items in projects.items():
            size_raw = sum(_size(item.get("size_raw")) for item in items)
            size_stored = sum(_size(item.get("size_stored")) for item in items)

            sorted_items = sorted(items, key=lambda x: x.get("verified_at") or "", reverse=True)
            oldest = min((x.get("stored_at") for x in items if x.get("stored_at")), default=None)
            newest = max((x.get("verified_at") for x in items if x.get("verified_at")), default=None)

            out[kind][project] = {
                "count": len(items),
                "size_raw": size_raw,
                "size_stored": size_stored,
                "oldest_stored_at": oldest,
                "newest_verified_at": newest,
                "items": sorted_items[:10],
            }

    return out
