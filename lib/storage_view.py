"""Storage system status snapshot for the dashboard (storage plan section 10, step 3).

This is the thin assembler module that queries the cold drive subsystem and formats
the JSON the dashboard needs. Every dependency call is wrapped so an unreadable/missing
one degrades to "unknown"/omitted, never raising. The small CLI (like dispatch_concurrency)
prints it as JSON for the dashboard to exec.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def snapshot(machine: str | None = None) -> dict:
    """The JSON the dashboard needs: local catalog grouped summary, cold-drive health, dispatch guard status,
    and catalog diff when the drive is connected.

    Every call wrapped so missing/unreadable state doesn't crash: unreadable parts are omitted or marked "unknown".
    """
    if machine is None:
        try:
            sys.path.insert(0, str(HERE))
            import machine_profile
            machine = machine_profile.registry_id()
        except Exception:
            machine = "unknown"

    out = {"machine": machine, "timestamp": _timestamp()}

    try:
        sys.path.insert(0, str(HERE))
        import locations
        catalog = locations.Catalog(locations.default_path(machine))
        records = catalog.all()
        out["catalog"] = {
            "grouped": locations.grouped_summary(records),
            "total_count": len(records),
        }
    except Exception as e:
        out["catalog"] = {"error": str(e)[:200]}

    try:
        import cold_drive
        from cold_store import drive_root, Drive
        root = drive_root()
        if root:
            out["cold_drive"] = {"connected": True}
            try:
                drive = Drive(root=root, machine=machine)
                health = cold_drive.check()
                out["cold_drive"]["health"] = health
            except Exception as e:
                out["cold_drive"]["health"] = {"error": str(e)[:200]}

            try:
                drive = Drive(root=root, machine=machine)
                diff = drive.compare_catalogs()
                out["cold_drive"]["catalog_diff"] = diff
            except Exception as e:
                out["cold_drive"]["catalog_diff"] = {"error": str(e)[:200]}
        else:
            out["cold_drive"] = {"connected": False}
    except Exception as e:
        out["cold_drive"] = {"error": str(e)[:200]}

    try:
        import shutil
        sys.path.insert(0, str(HERE))
        import dispatch_concurrency
        dc = dispatch_concurrency.load()
        guard = dc.get("guards", {})
        min_disk_gb = guard.get("min_disk_gb", 0)
        machine_slots = dc.get("machine_slots", {})

        stat = shutil.disk_usage(Path.home())
        available_gb = stat.free / 1e9

        machine_configured = machine in machine_slots
        if machine_configured:
            limit = dispatch_concurrency.effective_limit(dc, machine)
            try:
                import dispatch_status
                state = dispatch_status.read()
                slots_in_use = len([t for t in state.get("tasks", {}).values() if t.get("machine") == machine])
            except Exception:
                slots_in_use = 0
            has_slots = slots_in_use < limit and available_gb >= min_disk_gb
        else:
            has_slots = False

        out["dispatch_guard"] = {
            "min_disk_gb": min_disk_gb,
            "available_gb": available_gb,
            "has_slots": has_slots,
        }
    except Exception as e:
        out["dispatch_guard"] = {"error": str(e)[:200]}

    return out


def write_where_things_are(drive_root: Path, catalog_records: list[dict]) -> None:
    """Write a human-readable Markdown summary to <drive_root>/_WHERE-THINGS-ARE.md.

    Shows items grouped by kind/project with sizes and dates. Atomic write (tmp+rename).
    """
    import locations
    drive_root = Path(drive_root)

    # Only what is on the drive: an item restored to the SSD stays in the catalog with tier "ssd" (#1611 review)
    on_drive = [r for r in catalog_records if isinstance(r, dict) and (r.get("tier") or "hdd") == "hdd"]
    grouped = locations.grouped_summary(on_drive)
    lines = ["# Where Things Are\n"]
    lines.append(f"This cold storage drive holds items grouped by kind and project.\n")
    lines.append(f"Last updated: {_timestamp()}\n\n")

    for kind in sorted(grouped):
        lines.append(f"## {kind}\n")
        for project in sorted(grouped[kind]):
            group = grouped[kind][project]
            raw_gb = group["size_raw"] / 1e9
            stored_gb = group["size_stored"] / 1e9
            count = group["count"]
            oldest = group.get("oldest_stored_at") or "unknown"
            newest = group.get("newest_verified_at") or "unknown"
            lines.append(f"### {project} ({count} items)\n")
            lines.append(f"- Raw: {raw_gb:.2f} GB\n")
            lines.append(f"- Stored: {stored_gb:.2f} GB\n")
            lines.append(f"- Oldest: {oldest}\n")
            lines.append(f"- Newest: {newest}\n\n")

    path = drive_root / "_WHERE-THINGS-ARE.md"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("".join(lines))
    os.replace(tmp, path)


def _timestamp() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


if __name__ == "__main__":
    machine = sys.argv[1] if len(sys.argv) > 1 else None
    result = snapshot(machine)
    print(json.dumps(result, indent=2))
