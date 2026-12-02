#!/usr/bin/env python3
"""Daily improvement digest — assembles context from the roadmap, recent handoffs,
QA knowledge base, and bench results, then asks Claude to brainstorm improvements.

Run via launchd daily or manually:
    ~/.agents/venv/bin/python ~/.agents/skills/improve/scripts/daily_digest.py

Output: ~/.claude/daily-digest/YYYY-MM-DD.md
"""
from __future__ import annotations
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ── paths ──────────────────────────────────────────────────────────────────────
CLAUDE_DIR   = Path.home() / ".claude"
DIGEST_DIR   = CLAUDE_DIR / "daily-digest"
ROADMAP      = CLAUDE_DIR / "marvin-roadmap.md"
HANDOFFS_DIR = CLAUDE_DIR / "handoffs"

sys.path.insert(0, str(Path.home() / ".agents" / "lib"))
from notify import notify  # noqa: E402
import marvin_launcher  # noqa: E402
import inbox  # noqa: E402

RESULTS_MD   = Path.home() / ".agents" / "bench" / "RESULTS.md"
QA_SCRIPTS   = Path.home() / ".agents" / "skills" / "qa-agent" / "scripts"
SAFETY_MONITOR_SCRIPTS = Path.home() / ".agents" / "skills" / "safety-monitor" / "scripts"

sys.path.insert(0, str(QA_SCRIPTS))
sys.path.insert(0, str(SAFETY_MONITOR_SCRIPTS))
try:
    from verify import pass_or_quarantine
    _SAFETY_MONITOR_AVAILABLE = True
except ImportError:
    _SAFETY_MONITOR_AVAILABLE = False

TODAY = datetime.now(timezone.utc).strftime("%Y-%m-%d")
OUT_FILE = DIGEST_DIR / f"{TODAY}.md"

CLAUDE_FAILED_PREFIX = "(claude call failed:"


# ── context assembly ───────────────────────────────────────────────────────────

def _missing(msg: str) -> str:
    return f"\n\n❌ **Missing input:** {msg}\n\n"


def roadmap_summary() -> str:
    if not ROADMAP.exists():
        return "(roadmap not found)"
    text = ROADMAP.read_text(errors="ignore")
    # extract lines with status tags — these are the actionable items
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if any(tag in stripped for tag in
               ("`[build]`", "`[done]`", "`[decision]`", "`[research]`", "## ")):
            lines.append(stripped)
    return "\n".join(lines[:80])  # cap at ~80 lines to stay under context budget


def recent_handoffs_summary() -> str:
    if not HANDOFFS_DIR.exists():
        return "(no handoffs)"
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    recent = []
    for f in sorted(HANDOFFS_DIR.glob("*.md"), reverse=True)[:5]:
        try:
            mtime = datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc)
            if mtime < cutoff:
                continue
            text = f.read_text(errors="ignore")
            # extract first 300 chars of "What we were working on" section
            m = re.search(r"##\s*What we were working on\s*\n(.*?)(?=\n##|\Z)",
                          text, re.DOTALL | re.IGNORECASE)
            snippet = m.group(1).strip()[:300] if m else text[:300]
            recent.append(f"[{f.stem}]\n{snippet}")
        except OSError:
            continue
    return "\n\n".join(recent) if recent else "(no handoffs in last 7 days)"


def bench_summary() -> str:
    if not RESULTS_MD.exists():
        return _missing(f"Bench results file not found at {RESULTS_MD}")
    try:
        text = RESULTS_MD.read_text(errors="ignore")
    except OSError as e:
        return _missing(f"Failed to read {RESULTS_MD}: {e}")
    if not text.strip():
        return _missing("Bench results file is empty")
    lines = text.splitlines()
    # grab the last run section (last ~40 lines)
    return "\n".join(lines[-40:])


def qa_kb_summary() -> str:
    try:
        import chromadb
        client = chromadb.PersistentClient(path=str(CLAUDE_DIR / "chroma"))
        col = client.get_or_create_collection("qa-knowledge")
        all_meta = col.get(include=["metadatas"])["metadatas"]
        total = len(all_meta)
        by_cat: dict[str, int] = {}
        by_domain: dict[str, int] = {}
        for m in all_meta:
            cat = m.get("category", "unknown")
            dom = m.get("domain", "")
            by_cat[cat] = by_cat.get(cat, 0) + 1
            if dom:
                by_domain[dom] = by_domain.get(dom, 0) + 1
        cat_str = ", ".join(f"{c}:{n}" for c, n in
                            sorted(by_cat.items(), key=lambda x: -x[1])[:6])
        dom_str = ", ".join(f"{d}:{n}" for d, n in
                            sorted(by_domain.items(), key=lambda x: -x[1])[:5])
        return f"Total entries: {total}\nBy category: {cat_str}\nBy domain: {dom_str}"
    except Exception as exc:
        return f"(KB unavailable: {exc})"


def improvement_queue_summary() -> str:
    root = CLAUDE_DIR / "inbox"
    if inbox.pile_exists("improvement-queue", root):  # moved into the inbox (ADR 0083)
        items = inbox.list_items("improvement-queue", root)["items"]
        # filter out VERBOSITY items (dropped from auto-fixer scope)
        items = [i for i in items if i["fields"].get("kind") != "VERBOSITY"]
        if not items:
            return "(improvement queue is empty)"
        waiting = sum(1 for i in items if i["status"]["state"] == "open")
        recent = sorted(items, key=lambda i: (i.get("added") or "", i["id"]))[-15:]
        lines = [f"{waiting} of {len(items)} item(s) still open. Most recent:"]
        lines += [f"- {i.get('added') or '?'} {i['fields'].get('project', '')}: {i['title']}"
                  + ("" if i["status"]["state"] == "open" else f" [{inbox.mark_of(i)}]") for i in recent]
        return "\n".join(lines)
    queue = CLAUDE_DIR / "improvement-queue.md"
    if not queue.exists():
        return "(no improvement queue)"
    text = queue.read_text(errors="ignore")
    lines = [line for line in text.splitlines() if "[VERBOSITY]" not in line]
    # last 20 lines (most recent entries)
    return "\n".join(lines[-20:])


REVIEWER_LOG = Path.home() / ".agents" / "skills" / "self-improve" / ".background_review.log"
FAILURE_SIGNATURES = (
    "Not logged in", "has not been trusted", "START_FAILED",
    "claude call failed", "Traceback (most recent call last)",
)


def reviewer_health_summary() -> str:
    """Computed directly from the log, not via an LLM guess at "does this
    look healthy" — these hooks are built to fail silently on purpose (so a
    broken one never interrupts an interactive session), which means
    without this, nobody would ever find out. Parses background_review.py's
    "=== run <ts> ===" / "=== end (exit N) ===" markers into individual
    runs and classifies each by real exit status, not vibes."""
    if not REVIEWER_LOG.exists():
        return _missing(f"Background reviewer log not found at {REVIEWER_LOG}")

    try:
        text = REVIEWER_LOG.read_text(errors="ignore")
    except OSError as e:
        return _missing(f"Failed to read {REVIEWER_LOG}: {e}")

    if not text.strip():
        return _missing("Background reviewer log is empty")

    if not re.search(r"=== run \S+ ===", text):
        return _missing(f"Background reviewer log at {REVIEWER_LOG} has no recognizable run markers")

    runs = re.split(r"\n(?====[ ]run\s)", text)
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)

    total, failed, failure_details = 0, 0, []
    for run in runs:
        m = re.search(r"=== run (\S+) ===", run)
        if not m:
            continue
        try:
            ts = datetime.fromisoformat(m.group(1))
        except ValueError:
            continue
        if ts < cutoff:
            continue
        total += 1

        end_m = re.search(r"=== end \(exit (-?\d+)\) ===", run)
        exit_code = int(end_m.group(1)) if end_m else None
        hit_signature = next((sig for sig in FAILURE_SIGNATURES if sig in run), None)

        if exit_code is None:
            failed += 1
            failure_details.append(f"{ts.strftime('%m-%d %H:%M')}: never completed (no end marker — killed, crashed, or still running)")
        elif exit_code != 0 or hit_signature:
            failed += 1
            reason = hit_signature or f"exit code {exit_code}"
            failure_details.append(f"{ts.strftime('%m-%d %H:%M')}: {reason}")

    if total == 0:
        # Log exists and parses, but no runs in the 7-day window.
        return "No background-reviewer runs in the last 7 days."

    summary = f"{total} run(s) in the last 7 days, {total - failed} succeeded, {failed} failed."
    if failure_details:
        summary += "\nFailures:\n" + "\n".join(f"  - {d}" for d in failure_details[:5])
    return summary


# ── claude call ────────────────────────────────────────────────────────────────

DIGEST_PROMPT_TEMPLATE = """You are MARVIN's daily improvement analyst. Your job is to review the state of the MARVIN agent system and generate a focused, actionable daily digest.

--- ROADMAP STATUS ---
{roadmap}

--- RECENT SESSION WORK (last 7 days) ---
{handoffs}

--- QA KNOWLEDGE BASE ---
{qa_kb}

--- BENCH RESULTS (latest) ---
{bench}

--- IMPROVEMENT QUEUE (recent) ---
{queue}

--- BACKGROUND REVIEWER HEALTH (last 7 days) ---
{reviewer_health}

Generate today's digest. Be specific — reference actual files, skills, metrics, and roadmap sections where relevant. Keep each item to 2–3 sentences.

Return ONLY the digest content below, as your final response text. Do not
attempt to write, save, or persist it yourself — not via Write, Edit, Bash,
or any other tool. A separate process handles saving your response; trying
to do it yourself will fail (no permission prompt is available in this
context) and produce a broken digest that narrates the failure instead of
containing real content.

## Compounding Move
Among everything in the roadmap and improvement queue right now, the single item whose main justification is what it unlocks or accelerates afterward — not its own standalone value. Name the specific future items it sets up and how, not just that it's "foundational."

## Feature Combinations
Two existing capabilities that would multiply in value if connected or merged. Explain the mechanism, not just the idea.

## Trim Candidates
One or two things currently in the system that may be carrying cost without measurable benefit. Be specific about what to cut and why.

## Wild Idea
One capability that doesn't exist yet but would significantly advance one of the north stars. Creative but grounded — explain the mechanism.

## Quick Win
One specific improvement actionable in under 2 hours with immediate impact. Name the file and the change.
"""


def call_claude(prompt: str) -> str:
    # Runs a full agentic session (CLAUDE.md discovery, tool use), not a scoped
    # completion — it genuinely reads repo files to ground the digest, which is
    # why this routinely takes 90-120s+. Found 2026-07-03: the old 120s cap was
    # tight enough that a normal run timed out; timeout raised to give headroom.
    try:
        result = marvin_launcher.launch("background-analyst", prompt,
            # Read/Grep/Bash stay available — that's the deliberate agentic
            # grounding this relies on (see comment above). Write/Edit are
            # blocked: found 2026-07-06, without this the model attempts to
            # persist the digest itself via the Write tool, gets silently
            # denied (no TTY to approve a permission prompt), and narrates
            # that failure into the digest body instead of returning plain
            # text — this script's own OUT_FILE.write_text() below is the
            # only thing that should ever write the file.
            permission_mode=None, disallowed_tools="Write,Edit", timeout=240,
        )
    except Exception as exc:
        return f"{CLAUDE_FAILED_PREFIX} {exc})"
    if result.exit_code != 0 or not result.text.strip():
        return f"{CLAUDE_FAILED_PREFIX} {result.stderr[:200] or 'empty output, rc=' + str(result.exit_code)})"
    return result.text.strip()


# ── main ───────────────────────────────────────────────────────────────────────

def main() -> None:
    sys.path.insert(0, str(Path.home() / ".agents" / "lib"))
    import brief_fallback  # noqa: E402
    import budget_governor  # noqa: E402

    allowed, reason = budget_governor.background_gate("daily-digest")
    if not allowed:
        print(f"[daily-digest] {reason} — skipping", flush=True)
        return

    DIGEST_DIR.mkdir(parents=True, exist_ok=True)

    # Check if this machine should build (primary always builds; standby only after deadline)
    uh, um = brief_fallback.usual_time("daily-digest")  # the primary plist's own schedule
    decision = brief_fallback.should_run(local_path=OUT_FILE, usual_hour=uh, usual_minute=um)
    if not decision.should_build:
        print(f"[daily-digest] {decision.reason} — skipping", flush=True)
        return

    # Close TOCTOU window: recheck just before writing
    if brief_fallback.produced(OUT_FILE):
        print(f"[daily-digest] Today's digest already exists: {OUT_FILE}", flush=True)
        return

    print("[daily-digest] Assembling context...", flush=True)

    reviewer_health = reviewer_health_summary()

    prompt = DIGEST_PROMPT_TEMPLATE.format(
        roadmap=roadmap_summary(),
        handoffs=recent_handoffs_summary(),
        qa_kb=qa_kb_summary(),
        bench=bench_summary(),
        queue=improvement_queue_summary(),
        reviewer_health=reviewer_health,
    )

    print("[daily-digest] Calling claude...", flush=True)
    content = call_claude(prompt)

    # Score the brainstormed content before it ships — a confident, specific
    # sounding claim about a file/skill/metric that doesn't exist is the
    # actual failure mode this guards, not factual disagreement. Skip
    # verifying a known call_claude() failure string — nothing to catch there.
    already_failed = content.startswith(CLAUDE_FAILED_PREFIX)
    if _SAFETY_MONITOR_AVAILABLE and not already_failed and not pass_or_quarantine(content, loop_name="daily_digest", source_context=prompt):
        print("[daily-digest] content quarantined by safety-monitor — see ~/.claude/quarantine.md", flush=True)
        notify("MARVIN daily-digest quarantined", "Today's digest was flagged for review — check ~/.claude/quarantine.md",
               open_target=str(Path.home() / ".claude" / "quarantine.md"))
        content = (
            "_Quarantined by safety-monitor before shipping — flagged as risky "
            "against the daily_digest rubric. See `~/.claude/quarantine.md` for "
            "the full text and to approve/modify/deny._"
        )

    header = (
        f"# MARVIN Daily Digest — {TODAY}\n\n"
        f"> Generated by `daily_digest.py` at "
        f"{datetime.now(timezone.utc).strftime('%H:%M UTC')}\n\n"
    )

    # Written directly, not through the LLM — the whole point is a number
    # you can trust without wondering if it got paraphrased. This is the
    # part of the digest that actually answers "how would I know if it
    # failed," since these hooks are built to fail silently on purpose.
    health_section = f"## System Health\n\n{reviewer_health}\n\n---\n\n"

    # Close TOCTOU window: final check before write (another process may have built it while we were generating)
    if brief_fallback.produced(OUT_FILE):
        print(f"[daily-digest] Another process built the digest while we were working; skipping write", flush=True)
        return

    OUT_FILE.write_text(header + health_section + content + "\n")
    print(f"[daily-digest] Written to {OUT_FILE}", flush=True)


if __name__ == "__main__":
    main()
