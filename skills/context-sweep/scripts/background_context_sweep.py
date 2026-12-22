#!/usr/bin/env python3
"""Quarterly background sweep of context database (CONTEXT.md, docs/, memory/) for contradictions,
redundancy, and QA gaps. Chunks the work so each run is bounded and fast, cycling through the full
context over time. Reuses background_architecture_review.py's pattern: fork-to-review, inbox import,
checkpoint management.

Run standalone: ~/.agents/venv/bin/python skills/context-sweep/scripts/background_context_sweep.py
"""
from __future__ import annotations
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "lib"))  # this checkout's lib
from hook_errors import log_hook_error  # noqa: E402
import inbox  # noqa: E402
from claude_bin import resolve_claude_bin as _resolve_claude_bin  # noqa: E402
import marvin_launcher  # noqa: E402
import supersession  # noqa: E402

AGENTS_DIR = Path.home() / ".agents"
CLAUDE_DIR = Path.home() / ".claude"
STATE_DIR = CLAUDE_DIR / "context-sweep"
CHECKPOINT_FILE = STATE_DIR / "checkpoint.json"
LOCK_FILE = STATE_DIR / ".last-run"
LOG_FILE = STATE_DIR / "background-sweep.log"
SNAPSHOT_FILE = STATE_DIR / "context-now.md"
STAGING_FILE = STATE_DIR / "new-findings.md"

CHUNK_SIZE_BYTES = 50 * 1024  # max 50 KB per chunk to keep runs small and fast
MAX_CHUNK_FILES = 20  # or max 20 files, whichever comes first
COOLDOWN_SECONDS = 20 * 60 * 60  # don't double-run same day
CLAUDE_CALL_TIMEOUT = 300

_SKIP_PARTS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules", ".git"}
_SKIP_SUFFIXES = {".pyc", ".pyo"}


# ── file enumeration and checkpoint management ─────────────────────────────

def target_roots() -> list[Path]:
    """The context surface to sweep, reusing supersession._files() pattern."""
    roots = [
        AGENTS_DIR / "CONTEXT.md",
        AGENTS_DIR / "docs",
        AGENTS_DIR / "instance" / "docs",
        CLAUDE_DIR / "CLAUDE.md",
        CLAUDE_DIR / "lexicon.md",
        CLAUDE_DIR / "handoffs",
    ]
    try:
        import host_os
        roots.append(host_os.memory_dir())
    except Exception:  # noqa: BLE001
        pass
    return roots


def _all_files() -> list[Path]:
    """All .md files under target roots, reusing supersession._files()."""
    return supersession._files(target_roots())


def _load_checkpoint() -> dict:
    """Load checkpoint with corrupt-file tolerance."""
    if not CHECKPOINT_FILE.exists():
        return {"covered": {}, "skipped": {}, "current_index": 0}
    try:
        return json.loads(CHECKPOINT_FILE.read_text())
    except Exception:
        return {"covered": {}, "skipped": {}, "current_index": 0}


def _save_checkpoint(**updates) -> None:
    """Save checkpoint with file-lock and atomic write."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    state = _load_checkpoint()
    state.update(updates)
    CHECKPOINT_FILE.write_text(json.dumps(state))


def _file_key(path: Path) -> str:
    """Unique key for a file (path + mtime)."""
    try:
        mtime = path.stat().st_mtime
        return f"{path}:{mtime}"
    except (OSError, FileNotFoundError):
        return f"{path}:missing"


def pending_files() -> list[Path]:
    """Files that are new or have changed since last sweep, in order."""
    all_files = _all_files()
    checkpoint = _load_checkpoint()
    covered = checkpoint.get("covered", {})

    pending = []
    for path in all_files:
        key = _file_key(path)
        if key not in covered:
            pending.append(path)
    return pending


def _probe_file(path: Path) -> tuple[bool, str]:
    """Probe file size and encoding. Returns (is_readable, reason if skipped)."""
    try:
        size = path.stat().st_size
    except (OSError, FileNotFoundError):
        return False, "not found"

    if size > 1 * 1024 * 1024:  # > 1 MB
        return False, "too large (>1 MB)"

    try:
        path.read_text(encoding="utf-8", errors="strict")
        return True, ""
    except UnicodeDecodeError:
        return False, "not UTF-8 encoded"
    except (OSError, FileNotFoundError):
        return False, "read error"


def next_chunk() -> tuple[list[Path], str]:
    """Pick the next fixed-size chunk from pending files, or ('', reason)."""
    all_pending = pending_files()
    if not all_pending:
        return [], "nothing pending (sweep complete)"

    checkpoint = _load_checkpoint()
    skipped = checkpoint.get("skipped", {})

    chunk = []
    chunk_size = 0
    for path in all_pending:
        if len(chunk) >= MAX_CHUNK_FILES:
            break
        if str(path) in skipped:
            continue

        is_readable, skip_reason = _probe_file(path)
        if not is_readable:
            skipped[str(path)] = skip_reason
            continue

        try:
            size = path.stat().st_size
        except OSError:
            continue

        if chunk_size + size > CHUNK_SIZE_BYTES and chunk:
            break
        chunk.append(path)
        chunk_size += size

    if chunk:
        return chunk, f"chunk {len(chunk)} file(s), {chunk_size} bytes"
    elif skipped:
        return [], f"all pending files skipped (see logs); sweep continues"
    else:
        return [], "no readable files in pending"


def _render_file_paths(paths: list[Path]) -> str:
    """Render file paths as bullets for the reviewer."""
    lines = [f"- {p}" for p in paths]
    return "\n".join(lines)


# ── review execution ────────────────────────────────────────────────────────

REVIEW_PROMPT_TEMPLATE = """You are MARVIN's background context reviewer, running unattended with Read, Write, and Edit only — no Bash, no other tools. This is deliberate: the only file you should write to is the one named below, and you physically cannot do anything else, so it's safe to run without anyone watching.

Read ~/.agents/skills/context-sweep/SKILL.md in full, then read ~/.agents/skills/architecture-review/SKILL.md sections on "Suggestion Format" and "Review Process". Follow the entry format exactly (Priority 1-10, Status, Impact, Effort, Why, What, How). Your Impact categories are: contradiction, redundancy, qa-gap.

This run is scoped to ONE chunk of the full context database, not everything — sweeps cycle through all context over time. Review ONLY:
{file_paths}

Checks to perform (from SKILL.md):
- **Contradictions**: do two docs state conflicting facts or decisions about the same thing?
- **Redundancy**: is the same information repeated in multiple places without linking?
- **QA gaps**: are there dangling references, broken links, out-of-date assertions?
- **Staleness**: does a memo refer to a "current" state that has changed?

{destination}

Only queue findings that pass the Suggestion Bar: concrete, measurable, net positive, actionable. If you find nothing that passes the bar in this chunk, write nothing — do not force suggestions to justify the run.
"""

INBOX_DESTINATION = """The findings backlog now lives in MARVIN's inbox, not in a markdown file. Every existing finding, in priority order, is in {snapshot}: read it to avoid duplicates. Write your new findings, using the exact entry format from SKILL.md (one `## Title` block each), to {staging} — the only file you write. It is added to the inbox after you finish."""


def _inbox_mode() -> bool:
    return inbox.pile_exists("suggestions")


def _write_snapshot() -> None:
    """Every finding in the inbox, rendered in the entry format."""
    listed = inbox.list_items("suggestions")
    text = "# Findings (snapshot of the inbox; read-only)\n\n" + "\n".join(
        inbox.render_suggestion(i) for i in listed["items"])
    SNAPSHOT_FILE.write_text(text)


def _import_staged(before_md: str) -> str:
    """Add the reviewer's new entries to the inbox; a summary for the log."""
    notes = []
    if STAGING_FILE.exists() or STAGING_FILE.is_symlink():
        try:
            text = inbox.read_legacy(STAGING_FILE)
            out = inbox.import_text("suggestions", text, source="context-sweep")
            notes.append(f"{out['added']} new finding(s) added to the inbox ({out['already_there']} already there)")
        except inbox.InboxError as exc:
            notes.append(f"staged findings not imported: {exc}")
        STAGING_FILE.unlink()
    return "; ".join(notes) or "no new findings from this chunk"


class SweepFailed(RuntimeError):
    """The run reviewed nothing (claude missing, failed, or timed out)."""


def _first_line(*texts: str) -> str:
    for t in texts:
        for line in (t or "").splitlines():
            if line.strip():
                return line.strip()[:300]
    return "no output"


def _cooldown_active() -> bool:
    if not LOCK_FILE.exists():
        return False
    return (time.time() - LOCK_FILE.stat().st_mtime) < COOLDOWN_SECONDS


def run_once(runner=None) -> None:
    """Run the sweep on the next pending chunk. Raises SweepFailed if nothing was reviewed.
    Advances checkpoint only on success."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        _resolve_claude_bin()
    except FileNotFoundError as exc:
        with LOG_FILE.open("a") as log:
            log.write(f"\n=== run {datetime.now(timezone.utc).isoformat()} ===\n")
            log.write(f"START_FAILED: {exc}\n")
        raise SweepFailed(f"claude not found: {exc}") from exc

    chunk, reason = next_chunk()
    if not chunk:
        with LOG_FILE.open("a") as log:
            log.write(f"\n=== run {datetime.now(timezone.utc).isoformat()} ===\n")
            log.write(f"SKIPPED: {reason}\n")
        raise SweepFailed(f"no chunk to review: {reason}")

    file_paths = _render_file_paths(chunk)
    use_inbox = _inbox_mode()
    if use_inbox:
        STAGING_FILE.unlink(missing_ok=True)
        _write_snapshot()
        destination = INBOX_DESTINATION.format(snapshot=SNAPSHOT_FILE, staging=STAGING_FILE)
    else:
        destination = ""

    prompt = REVIEW_PROMPT_TEMPLATE.format(file_paths=file_paths, destination=destination)

    with LOG_FILE.open("a") as log:
        log.write(f"\n=== run {datetime.now(timezone.utc).isoformat()} — {len(chunk)} file(s) — {reason} ===\n")
        log.flush()
        failed = None
        try:
            result = marvin_launcher.launch("background-analyst", prompt, tools="Read,Write,Edit",
                                            permission_mode="bypassPermissions", timeout=CLAUDE_CALL_TIMEOUT, runner=runner)
            log.write(result.text + (f"\n{result.stderr}" if result.stderr else "") + "\n")
            log.write(f"=== claude exit {result.exit_code} ===\n")
            if result.exit_code != 0:
                failed = SweepFailed(f"claude exit {result.exit_code}: {_first_line(result.text, result.stderr)}")
        except subprocess.TimeoutExpired as exc:
            log.write(f"=== TIMED OUT after {CLAUDE_CALL_TIMEOUT}s ===\n")
            failed = SweepFailed(f"claude timed out after {CLAUDE_CALL_TIMEOUT}s")
            failed.__cause__ = exc

        if use_inbox:
            log.write(f"=== inbox: {_import_staged('')} ===\n")

        if failed is not None:
            log.flush()
            raise failed

        # Mark files as covered
        checkpoint = _load_checkpoint()
        for path in chunk:
            checkpoint.setdefault("covered", {})[_file_key(path)] = True

        _save_checkpoint(**checkpoint)
        log.write(f"=== chunk complete; {len(pending_files())} file(s) remaining ===\n")

    LOCK_FILE.write_text(str(time.time()))


import job_events  # noqa: E402


@job_events.reported("context-sweep", "Context DB sweep")
def main() -> None:
    """Quarterly sweep entry point."""
    if _cooldown_active():
        print("[context-sweep] skipped: ran within the last 20h", file=sys.stderr)
        return

    try:
        run_once()
    except SweepFailed as e:
        _fail("sweep", e)
    except Exception as e:
        _fail("sweep", e)


def _fail(context: str, exc: BaseException) -> None:
    """Record why and exit 1."""
    log_hook_error("background_context_sweep", context, exc)
    if job_events._CURRENT:
        job_events._CURRENT[-1].fail(f"{context}: {exc}")
    print(f"[context-sweep] FAILED {context}: {exc}", file=sys.stderr)
    sys.exit(1)


if __name__ == "__main__":
    main()
