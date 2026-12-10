#!/usr/bin/env python3
"""One reader per fact (marvin#1499): the ticket queue and the rework checker read the shared GitHub state, not GitHub.

On 2026-12-01 ticket_queue.py and rework_status.py made about 420 of 2,750 GitHub calls in 30 minutes, on both Macs,
re-listing issues and PRs the primary had already read. The primary's webhook server already keeps what GitHub says in
github-feed.json (marvin#954, stamped like every per-Mac copy, marvin#1223): each registered repo's open PRs and its
board (open and recent closed issues), rewritten when the change watch sees GitHub change, with `alive_at` moved after
each quiet round. This module answers those two callers from it.

    open_issues(repo)       every open issue, shaped like gh_etag_cache's list (number, title, labels, dates, body)
    prs(repo, state)        "open" or "merged" PRs: number, body, headRefName (what ticket_evidence reads)
    SharedStateError        nothing could answer; a GhListError, so it reads as "unknown", never as "no tickets"

Where an answer comes from, in order:
  1. The feed on this Mac, if `alive_at` is within FEED_TOLERANCE_S: the producer's own file, the box's 2-minute copy,
     or a standby's mirror of the producer's file (step 3).
  2. A write-back record from an earlier direct read (step 4) that is still within its window.
  3. A standby (not the Mac that writes the feed) whose copy is stale or missing asks the producer for its file over
     ssh, once, under a lock, and keeps it as the mirror; callers waiting on the lock use the mirror. A producer that
     doesn't answer, or answers with a stale or broken file, is not asked again for PEER_RETRY_S.
  4. Still nothing (the producer offline, a repo the feed doesn't carry): ONE direct read per (repo, list), under a
     lock, logged to LOG_PATH with why, and written back for FALLBACK_TOLERANCE_S so every caller in that window reuses
     it. With the producer offline this is the standby being its own producer (marvin#458), not each caller polling. A
     failed read is written back too, for FAIL_RETRY_S, so the callers queued behind it get the same error instead of
     ten more reads. The direct issue read is part 2's ETag list (gh_etag_cache), so an unchanged list is still a free 304.

The hourly scan (ticket_pipeline's own dispatch) does not come through here: it claims tickets, and reads GitHub itself.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import brief_fallback  # noqa: E402
import gh_etag_cache  # noqa: E402
import machine_profile  # noqa: E402
import stamped  # noqa: E402

UTC = timezone.utc
FEED_PATH = Path.home() / ".claude" / "logs" / "github-feed.json"     # dashboard/electron/main/github_feed.js FEED_PATH
REMOTE_FEED_PATH = "$HOME/.claude/logs/github-feed.json"              # the same file on the producer
STATE_DIR = Path.home() / ".claude" / "cache" / "shared-github-state"  # mirror, write-back records, locks
LOG_PATH = Path.home() / ".claude" / "logs" / "shared-state-reads.jsonl"
LOG_MAX_BYTES = 512 * 1024

# The feed's own freshness bar for a reader that isn't the producer (github_feed.js FALLBACK_STALE_MS): the change watch
# moves alive_at at least once a minute while GitHub answers, so five minutes is several missed rounds.
FEED_TOLERANCE_S = 5 * 60
# How long one direct read answers for. Open lists change with every label; merged PRs only when a PR merges, and a
# merged PR's ticket is closed by it anyway, so its list can wait longer.
FALLBACK_TOLERANCE_S = {"open issues": 3 * 60, "open PRs": 3 * 60, "merged PRs": 10 * 60}
FAIL_RETRY_S = 60       # a failed read stands for this long (the gh gate's own burst cooldown is 60 s)
PEER_RETRY_S = 2 * 60   # a producer that didn't answer is not asked again for this long
LOCK_WAIT_S = 90        # the dashboard gives ticket_queue.py 120 s; a reader stuck longer than this is not waited on
FEED_KINDS = ("open issues", "open PRs", "merged PRs")
PR_STATES = {"open": "open PRs", "merged": "merged PRs"}
LOG_PREFIX = "[shared-state]"


class SharedStateError(gh_etag_cache.GhListError):
    """Neither the shared state nor the one direct read could answer. Carries the read's returncode/stderr."""


def _now() -> datetime:
    return datetime.now(UTC)


def _say(msg: str) -> None:
    print(f"{LOG_PREFIX} {msg}", file=sys.stderr)


# --- who produces the feed ---

def _who_am_i() -> str:
    return machine_profile.registry_id()


def _registry() -> dict:
    return machine_profile._load_registry()


def _this_mac_is_producer() -> bool:
    """The webhook server writes the feed on a desktop-kind Mac (device_identity.isPrimaryHost). Unknown = standby:
    a standby only ever asks the producer once per PEER_RETRY_S, so guessing wrong costs one failed ssh."""
    try:
        return ((_registry() or {}).get(_who_am_i()) or {}).get("kind") == "desktop"
    except Exception:  # noqa: BLE001
        return False


def _real_peer_feed_text() -> str | None:
    """The producer's github-feed.json over ssh, or None. The producer is the registry's first desktop
    (device_identity.primaryDeviceId), never the box that only copies it."""
    reg = _registry() or {}
    primary = next((d for d, info in reg.items() if (info or {}).get("kind") == "desktop"), None)
    host = (reg.get(primary) or {}).get("tailscale_hostname") if primary else None
    if not host:
        return None
    return brief_fallback.read_remote(REMOTE_FEED_PATH, host=host)


_peer_feed_text = _real_peer_feed_text   # tests stub this (conftest): no test may ssh anywhere


# --- the direct reads ---

def _real_direct_open_issues(repo: str) -> list[dict]:
    return gh_etag_cache.cached_issue_list(repo, state="open", limit=1000)


def _real_direct_prs(repo: str, state: str) -> list[dict]:
    import gh_env
    cmd = ["gh", "pr", "list", "-R", repo, "--state", state, "--limit", "200", "--json", "number,body,headRefName"]
    try:
        r = gh_env.run(cmd, check=False)
    except gh_env.GhError as e:
        raise gh_etag_cache.GhListError(f"gh pr list {repo} --state {state}: {e}") from None
    if r.returncode != 0:
        err = (r.stderr or "").strip()
        said = err.splitlines()[-1] if err else f"exit {r.returncode}"
        raise gh_etag_cache.GhListError(f"gh pr list {repo} --state {state} failed: {said}", r.returncode, err)
    try:
        out = json.loads(r.stdout)
    except ValueError as e:
        raise gh_etag_cache.GhListError(f"gh pr list {repo} --state {state}: the answer isn't JSON ({e})") from None
    if not isinstance(out, list):
        raise gh_etag_cache.GhListError(f"gh pr list {repo} --state {state}: expected a list, got {type(out).__name__}")
    return out


_direct_open_issues = _real_direct_open_issues
_direct_prs = _real_direct_prs


# --- the feed ---

_parsed: dict[str, tuple[tuple, dict | None]] = {}   # path -> ((mtime_ns, size), parsed feed); the feed is ~2.5 MB


def _load_feed(path: Path) -> dict | None:
    try:
        st = path.stat()
    except OSError:
        return None
    key = (st.st_mtime_ns, st.st_size)
    hit = _parsed.get(str(path))
    if hit and hit[0] == key:
        return hit[1]
    try:
        data = json.loads(path.read_text(errors="replace"))
    except (OSError, ValueError):
        data = None
    if not (isinstance(data, dict) and isinstance(data.get("repos"), dict)):
        data = None
    _parsed[str(path)] = (key, data)
    return data


def _feed_age(data: dict) -> tuple[bool, str]:
    """(fresh, why not). Fresh = alive_at within FEED_TOLERANCE_S. A feed with no alive_at is never fresh, and one dated
    more than the tolerance ahead of this clock isn't trusted (it would look fresh until that date)."""
    now = _now()
    alive = stamped._time(data.get("alive_at"))
    if alive is None:
        return False, "the shared state has never said it is current"
    ahead = (alive - now).total_seconds()
    if ahead > FEED_TOLERANCE_S:
        return False, f"the shared state is dated {int(ahead // 60)} min in the future"
    c = stamped.from_data({"alive_at": data.get("alive_at"), "host": data.get("host") or "?"}, now=now,
                          default_tolerance_s=FEED_TOLERANCE_S)
    if c.stale:
        return False, f"shared state stale ({(c.age_s or 0) // 60} min old)"
    return True, ""


def _mirror_path() -> Path:
    return Path(STATE_DIR) / "github-feed-from-producer.json"


def _fresh_feed() -> tuple[dict | None, str]:
    """The freshest fresh feed on this Mac (its own file or the mirror), or (None, why)."""
    why = "no shared state on this Mac"
    best = None
    best_alive = None
    for path in (Path(FEED_PATH), _mirror_path()):
        data = _load_feed(path)
        if data is None:
            continue
        fresh, reason = _feed_age(data)
        if not fresh:
            why = reason
            continue
        alive = stamped._time(data.get("alive_at"))
        if best is None or alive > best_alive:
            best, best_alive = data, alive
    return (best, "") if best is not None else (None, why)


def _number(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _from_feed(data: dict, repo: str, kind: str) -> list[dict] | None:
    """`kind` for `repo` out of a feed, or None when it isn't there or isn't well formed (never a partial list)."""
    repos = data.get("repos")
    if not isinstance(repos, dict) or repo not in repos:
        return None
    entry = repos[repo]
    if not isinstance(entry, dict):
        return None
    if kind == "open issues":
        board = entry.get("board")
        value = board.get("value") if isinstance(board, dict) else None
        issues = value.get("issues") if isinstance(value, dict) else None
        if not isinstance(issues, list) or not all(isinstance(i, dict) and _number(i.get("number")) for i in issues):
            return None
        return [{"number": i["number"], "title": i.get("title") or "",
                 "labels": [{"name": l.get("name", "")} if isinstance(l, dict) else {"name": str(l)} for l in i.get("labels") or []],
                 "createdAt": i.get("createdAt"), "updatedAt": i.get("updatedAt"), "body": i.get("body") or ""}
                for i in issues if i.get("state") == "OPEN"]
    if kind == "open PRs":
        prs = entry.get("prs")
        value = prs.get("value") if isinstance(prs, dict) else None
        if not isinstance(value, list) or not all(isinstance(p, dict) and _number(p.get("number")) for p in value):
            return None
        return [{"number": p["number"], "body": p.get("body") or "", "headRefName": p.get("headRefName") or ""} for p in value]
    if kind == "merged PRs":
        merged_prs = entry.get("merged_prs")
        value = merged_prs.get("value") if isinstance(merged_prs, dict) else None
        if not isinstance(value, list) or not all(isinstance(p, dict) and _number(p.get("number")) for p in value):
            return None
        # Check if the per-entry timestamp is stale (merged-PR outage since last fetch)
        if isinstance(merged_prs, dict) and _number(merged_prs.get("at")):
            age_ms = (_now().timestamp() * 1000) - merged_prs["at"]
            if age_ms > FALLBACK_TOLERANCE_S["merged PRs"] * 1000:
                return None  # Stale merged list; fall back to direct read
        return [{"number": p["number"], "body": p.get("body") or "", "headRefName": p.get("headRefName") or ""} for p in value]
    return None


# --- write-back records, locks, the log ---

def _slug(key: str) -> str:
    return hashlib.sha1(key.encode()).hexdigest()[:20]


def _record_path(key: str) -> Path:
    return Path(STATE_DIR) / f"{_slug(key)}.json"


def _atomic_write(path: Path, text: str) -> None:
    """Temp file in the same folder + os.replace. Never raises: a cache that can't be written is only logged."""
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
        tmp = None
    except OSError as e:
        _say(f"couldn't save {path.name} ({e})")
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _write_record(key: str, tolerance_s: int, **body) -> None:
    _atomic_write(_record_path(key), json.dumps({"key": key, "generated_at": _now().isoformat(), "tolerance_s": tolerance_s, **body}))


def _read_record(key: str) -> dict | None:
    """A fresh record for exactly this key ({"items": [...]} or {"error": {...}}), or None."""
    try:
        data = json.loads(_record_path(key).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("key") != key:
        return None
    if not (isinstance(data.get("items"), list) or isinstance(data.get("error"), dict)):
        return None
    c = stamped.from_data(data, now=_now())
    if c.missing or c.stale or c.age_s is None or c.future:
        return None
    return data


def _raise_recorded(data: dict) -> None:
    err = data["error"]
    raise SharedStateError(str(err.get("message") or "unreadable"), err.get("returncode"), str(err.get("stderr") or ""))


@contextmanager
def _locked(name: str):
    """An exclusive flock per fact, shared by every process and thread on this Mac. A lock that can't be made at all
    (unwritable folder) doesn't stop the read; one held past LOCK_WAIT_S is unknown, not a second reader."""
    path = Path(STATE_DIR) / f"{_slug(name)}.lock"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = open(path, "a")
    except OSError as e:
        _say(f"couldn't make the lock for {name} ({e}); reading without it")
        yield
        return
    try:
        deadline = time.monotonic() + LOCK_WAIT_S
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise SharedStateError(f"another reader of {name} has been at it for over {LOCK_WAIT_S}s") from None
                time.sleep(0.05)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        fd.close()


def _log(entry: dict) -> None:
    """One line per direct read. Bounded: past LOG_MAX_BYTES the older half is dropped. Never raises."""
    try:
        path = Path(LOG_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        if path.stat().st_size > LOG_MAX_BYTES:
            lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
            _atomic_write(path, "".join(lines[len(lines) // 2:]))
    except OSError:
        pass


# --- the steps ---

def _from_peer(repo: str, kind: str) -> tuple[list[dict] | None, str]:
    """Step 3: the producer's copy, fetched at most once per PEER_RETRY_S by everyone on this Mac."""
    tried_key = "peer-feed-tried"
    if _read_record(tried_key):
        return None, "the producer didn't answer just now"
    with _locked("peer-feed"):
        data, _ = _fresh_feed()   # someone else fetched it while we waited
        if data is not None:
            got = _from_feed(data, repo, kind)
            return (got, "") if got is not None else (None, f"{repo} is not in the shared state")
        if _read_record(tried_key):
            return None, "the producer didn't answer just now"
        try:
            text = _peer_feed_text()
        except Exception as e:  # noqa: BLE001
            text, why = None, f"the producer didn't answer ({type(e).__name__})"
        else:
            why = "the producer didn't answer"
        data = None
        if text:
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict) and isinstance(parsed.get("repos"), dict):
                fresh, reason = _feed_age(parsed)
                if fresh:
                    data = parsed
                    _atomic_write(_mirror_path(), text)
                else:
                    why = f"the producer's copy: {reason}"
            else:
                why = "the producer's copy is unreadable"
        if data is None:
            _write_record(tried_key, PEER_RETRY_S, items=[], why=why)
            return None, why
    got = _from_feed(data, repo, kind)
    return (got, "") if got is not None else (None, f"{repo} is not in the shared state")


def _direct_read(repo: str, kind: str, state: str | None) -> list[dict]:
    return _direct_open_issues(repo) if kind == "open issues" else _direct_prs(repo, state)


def _one_direct_read(repo: str, kind: str, state: str | None, why: str) -> list[dict]:
    """Step 4: one read per (repo, list) per window, whatever the number of callers; its answer (or its failure) is
    written back for the rest."""
    key = f"{kind}|{repo}"
    with _locked(key):
        rec = _read_record(key)
        if rec:   # the caller ahead of us in the lock read it
            if "error" in rec:
                _raise_recorded(rec)
            return rec["items"]
        started = time.monotonic()
        entry = {"t": _now().isoformat(), "repo": repo, "list": kind, "why": why, "pid": os.getpid()}
        try:
            items = _direct_read(repo, kind, state)
        except Exception as e:  # noqa: BLE001 — whatever it is, the answer is "unknown", never an empty list
            rc = getattr(e, "returncode", None)
            stderr = str(getattr(e, "stderr", "") or "")
            msg = str(e) if isinstance(e, gh_etag_cache.GhListError) else f"{type(e).__name__}: {e}"
            _write_record(key, FAIL_RETRY_S, error={"message": msg[:500], "returncode": rc, "stderr": stderr[-500:]})
            _log({**entry, "ok": False, "error": msg[:200], "ms": int((time.monotonic() - started) * 1000)})
            _say(f"{repo} {kind}: {why}; the direct read failed: {msg[:200]}")
            raise SharedStateError(msg, rc, stderr) from None
        _write_record(key, FALLBACK_TOLERANCE_S[kind], items=items)
        _log({**entry, "ok": True, "count": len(items), "ms": int((time.monotonic() - started) * 1000)})
        _say(f"{repo} {kind}: {why}; one direct read ({len(items)})")
        return items


def _answer(repo: str, kind: str, state: str | None = None) -> list[dict]:
    if kind in FEED_KINDS:
        data, why = _fresh_feed()
        if data is not None:
            got = _from_feed(data, repo, kind)
            if got is not None:
                return got
            why, local_fresh = f"{repo} is not in the shared state", True
        else:
            local_fresh = False
    else:
        why, local_fresh = f"{kind} aren't in the shared state", True
    rec = _read_record(f"{kind}|{repo}")
    if rec:
        if "error" in rec:
            _raise_recorded(rec)
        return rec["items"]
    if not local_fresh and not _this_mac_is_producer():
        got, peer_why = _from_peer(repo, kind)
        if got is not None:
            return got
        why = f"{why}; {peer_why}"
    return _one_direct_read(repo, kind, state, why)


def open_issues(repo: str) -> list[dict]:
    """Every open issue in `repo` (PRs left out). Raises SharedStateError when nothing could answer."""
    return _answer(repo, "open issues")


def prs(repo: str, state: str) -> list[dict]:
    """`state` ("open" or "merged") PRs in `repo`: number, body, headRefName. Raises SharedStateError when nothing
    could answer."""
    if state not in PR_STATES:
        raise ValueError(f"unknown PR state {state!r}")
    return _answer(repo, PR_STATES[state], state)
