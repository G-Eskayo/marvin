"""MARVIN's external cold-storage drive: is it usable right now? (part of marvin#1420)

The drive is one APFS container with two encrypted volumes: the cold-data volume (no cap) and a Time Machine volume
with a quota. Both share the container's free space, so the space the cold volume can really use is the container's
free space minus whatever Time Machine may still grow into under its quota.

Which drive, and which Mac owns it, is the owner's fact, so it lives in the instance: `config/cold-drive.json`
  {"host": "<registry id>", "cold": {"name": ..., "uuid": ...},
   "time_machine": {"name": ..., "uuid": ..., "quota_bytes": ...}}
Volumes are found by UUID, never by mount path: macOS mounts a volume at "<name> 1" when the name clashes.

"Usable" means the program that will move data onto it can list and write it. macOS grants removable-volume access
per program (2026-11-30: MARVIN's venv Python may, /bin/sh may not), so the probe runs in this process, under the
same interpreter the mover uses, rather than shelling out.
"""
from __future__ import annotations

import json
import os
import plistlib
import subprocess
from pathlib import Path

CHECK_ID, LABEL = "drive:cold", "Cold drive"
YELLOW_UNDER_FRACTION = 0.15   # of the container: time to look at what's on it
RED_UNDER_BYTES = 100 * 10**9  # moves stop well before the drive is full (plan M3)
PROBE_NAME = ".marvin-health-probe"
# The probe spins the disk up. The sweep runs every 15 minutes and Time Machine already wakes the drive hourly, so a
# passing probe is trusted for an hour; a failing one is retried every sweep, so a fix shows at once.
PROBE_TRUST_S = 3600


def state_path() -> Path:
    return Path.home() / ".claude" / "logs" / "cold-drive-probe.json"


def _recent_pass(path: Path, mount: str, now) -> bool:
    from datetime import datetime
    try:
        st = json.loads(path.read_text())
        at = datetime.fromisoformat(st["passed_at"])
        return st.get("mount") == mount and 0 <= (now - at).total_seconds() < PROBE_TRUST_S
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _record_pass(path: Path, mount: str, now) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"passed_at": now.isoformat(), "mount": mount}))
        tmp.replace(path)
    except OSError:
        pass  # only costs an extra probe next sweep


def _forget_pass(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def config_path() -> Path:
    import instance
    return instance.path("config", "cold-drive.json")


def load_config(path: Path | None = None) -> dict | None:
    try:
        return json.loads((path or config_path()).read_text())
    except (OSError, ValueError):
        return None


def diskutil_info(uuid: str) -> dict | None:
    """diskutil's view of one volume, or None when no attached disk has that UUID."""
    try:
        out = subprocess.run(["/usr/sbin/diskutil", "info", "-plist", uuid], capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    try:
        return plistlib.loads(out.stdout)
    except Exception:  # noqa: BLE001 (any unreadable answer is "not found", never a crash)
        return None


def probe(mount: str) -> None:
    """List the volume and write, read back and delete one small file. Raises OSError when any step fails."""
    os.listdir(mount)
    p = os.path.join(mount, PROBE_NAME)
    try:
        with open(p, "w") as f:
            f.write("ok")
        with open(p) as f:
            if f.read() != "ok":
                raise OSError(5, "read back something other than what was written", p)
    finally:
        try:
            os.remove(p)
        except FileNotFoundError:
            pass


def _tb(n: int) -> str:
    return f"{n / 10**12:.1f} TB" if n >= 10**12 else f"{n / 10**9:.0f} GB"


def _result(severity: str, detail: str, value=None) -> dict:
    from datetime import datetime, timezone
    r = {"id": CHECK_ID, "label": LABEL, "severity": severity, "detail": detail,
         "checked_at": datetime.now(timezone.utc).isoformat(), "value": value}
    if severity == "unknown":
        r["measured"] = False
    return r


def usable_free(cold: dict, tm: dict | None, tm_quota: int | None) -> int | None:
    free = cold.get("APFSContainerFree")
    if not isinstance(free, int):
        return None
    if tm_quota:
        used = (tm or {}).get("CapacityInUse")
        used = used if isinstance(used, int) else 0  # TM volume missing: its whole quota is still spoken for
        free -= max(0, tm_quota - used)
    return max(0, free)


def check(config: dict | None = "load", here: str | None = None, info=diskutil_info, probe=probe,
          state_file: Path | None = None, now=None) -> dict | None:
    """The health card, or None on a Mac that doesn't own a cold drive."""
    from datetime import datetime, timezone
    now = now or datetime.now(timezone.utc)
    state = state_file or state_path()
    if config == "load":
        config = load_config()
    if not config or not (config.get("cold") or {}).get("uuid"):
        return None
    if here is None:
        import machine_profile
        here = machine_profile.registry_id()
    if config.get("host") != here:
        return None

    name = config["cold"].get("name") or "the cold volume"
    cold = info(config["cold"]["uuid"])
    if cold is None:
        return _result("red", f"{name} is not connected. Everything on the internal disk keeps working; "
                              "items stored on the drive are unavailable until it's plugged back in.")
    if cold.get("Locked"):
        return _result("red", f"{name} is plugged in but locked: its passphrase isn't in the keychain, so it didn't "
                              "unlock on its own. Unlock it in Finder and tick \"Remember this password in my keychain\".")
    mount = cold.get("MountPoint") or ""
    if not mount:
        return _result("red", f"{name} is plugged in and unlocked but not mounted. Mount it in Disk Utility.")
    if cold.get("Writable") is False:
        return _result("red", f"{name} is mounted read-only, so nothing can be moved onto it.")
    try:
        if not _recent_pass(state, mount, now):
            probe(mount)
            _record_pass(state, mount, now)
    except PermissionError:
        _forget_pass(state)
        return _result("red", f"{name} is mounted, but macOS refused this program permission to open it "
                              "(the removable-volume privacy setting).")
    except OSError as e:
        _forget_pass(state)
        return _result("red", f"{name} is mounted but couldn't be read and written: {e.strerror or e}.")

    tm_cfg = config.get("time_machine") or {}
    tm = info(tm_cfg["uuid"]) if tm_cfg.get("uuid") else None
    free = usable_free(cold, tm, tm_cfg.get("quota_bytes"))
    size = cold.get("APFSContainerSize")
    if free is None or not isinstance(size, int) or size <= 0:
        return _result("unknown", "couldn't measure: diskutil gave no free-space figure for the drive")

    detail = f"connected, {_tb(free)} free for cold data"
    if free < RED_UNDER_BYTES:
        return _result("red", f"{detail}. Moves onto it stop until space is cleared.", value=free)
    if free < size * YELLOW_UNDER_FRACTION:
        return _result("yellow", f"{detail}, under {YELLOW_UNDER_FRACTION:.0%} of the drive.", value=free)
    return _result("green", detail, value=free)


def ledger_record(config: dict | None = "load", here: str | None = None, info=diskutil_info) -> dict | None:
    """The daily disk ledger's view of the drive, from diskutil alone (it never spins the disk up), in KB like the
    rest of the ledger. None on a Mac that doesn't own a cold drive; {"connected": False} when it's unplugged or
    locked, so a gap in the history shows as a gap rather than as zero. A figure diskutil doesn't give is left out."""
    if config == "load":
        config = load_config()
    if not config or not (config.get("cold") or {}).get("uuid"):
        return None
    if here is None:
        import machine_profile
        here = machine_profile.registry_id()
    if config.get("host") != here:
        return None
    cold = info(config["cold"]["uuid"])
    if cold is None or cold.get("Locked") or not cold.get("MountPoint"):
        return {"connected": False}
    tm_cfg = config.get("time_machine") or {}
    tm = info(tm_cfg["uuid"]) if tm_cfg.get("uuid") else None
    rec: dict = {"connected": True}
    for key, value in (("cold_used_kb", cold.get("CapacityInUse")),
                       ("tm_used_kb", (tm or {}).get("CapacityInUse")),
                       ("free_kb", usable_free(cold, tm, tm_cfg.get("quota_bytes"))),
                       ("size_kb", cold.get("APFSContainerSize"))):
        if isinstance(value, int):
            rec[key] = value // 1024
    return rec


if __name__ == "__main__":
    print(json.dumps(check(), indent=2))
