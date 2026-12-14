#!/usr/bin/env python3
"""PostToolUse hook: when a handoff doc is written, scan the project it describes
and append the top code-quality issues to ~/.claude/improvement-queue.md.

Runs after qa_session_capture so both hooks fire on the same handoff event.
Never blocks or errors the originating tool — any failure exits silently.

The queue moved into the inbox (lib/inbox.py, ADR 0083): once its improvement-queue pile exists, each finding is added
there as one item keyed by its bullet text, so a finding seen again on a later day is the same item (its first date and
any auto-fix status kept). Until the pile exists, findings are appended to improvement-queue.md as before.
"""
from __future__ import annotations
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

# ── paths ──────────────────────────────────────────────────────────────────────
HANDOFF_DIR   = Path.home() / ".claude" / "handoffs"
QUEUE_FILE    = Path.home() / ".claude" / "improvement-queue.md"
QA_SCRIPTS    = Path.home() / ".agents" / "skills" / "qa-agent" / "scripts"
SAFETY_MONITOR_SCRIPTS = Path.home() / ".agents" / "skills" / "safety-monitor" / "scripts"

sys.path.insert(0, str(Path.home() / ".agents" / "lib"))
from hook_errors import log_hook_error  # noqa: E402
import inbox  # noqa: E402
from ticket_policy import rank_by  # noqa: E402

PILE = "improvement-queue"

sys.path.insert(0, str(QA_SCRIPTS))
sys.path.insert(0, str(SAFETY_MONITOR_SCRIPTS))
try:
    from verify import pass_or_quarantine
    _SAFETY_MONITOR_AVAILABLE = True
except ImportError:
    _SAFETY_MONITOR_AVAILABLE = False


# ── project path resolution ────────────────────────────────────────────────────

KNOWN_PROJECTS: dict[str, Path] = {
    "marvin":        Path.home() / ".agents",
    "marvin-bench":  Path.home() / ".agents" / "bench",
    "resume-tailor": Path.home() / ".agents" / "skills" / "resume-tailor",
    "hermes-agent":  Path.home() / "hermes-agent",
    "charter":       Path.home() / "charter",
    "portfolio":     Path.home() / "Developer" / "portfolio-website-updater",
}


def find_project_path(project_name: str) -> Path | None:
    low = project_name.lower()
    for key, path in sorted(KNOWN_PROJECTS.items(), key=lambda kv: len(kv[0]), reverse=True):
        if key in low and path.exists():
            return path
    candidate = Path.home() / project_name
    if candidate.exists():
        return candidate
    return None


def extract_project(text: str) -> str:
    m = re.search(r"##\s*What we were working on\s*\n(.*?)(?=\n##|\Z)",
                  text, re.DOTALL | re.IGNORECASE)
    if not m:
        return "session"
    snippet = m.group(1).strip()[:200].lower()
    for name in sorted(KNOWN_PROJECTS, key=len, reverse=True):
        if name in snippet:
            return name
    return "session"


# ── issue prioritisation ───────────────────────────────────────────────────────

KIND_PRIORITY = ["logic", "naming", "style", "kiss", "oop",
                 "complexity", "comment"]


def top_issues(entries: list[dict], limit: int = 5) -> list[dict]:
    anti = [e for e in entries if e["metadata"]["category"] == "anti-pattern"
            and "[VERBOSITY]" not in e["document"]]

    def sort_key(e):
        doc = e["document"]
        for kind in KIND_PRIORITY:
            if f"[{kind.upper()}]" in doc:
                return rank_by(kind, KIND_PRIORITY)
        return rank_by(None, KIND_PRIORITY)

    anti.sort(key=sort_key)
    # deduplicate by first 80 chars of document
    seen: set[str] = set()
    result = []
    for e in anti:
        key = e["document"][:80]
        if key not in seen:
            seen.add(key)
            result.append(e)
        if len(result) >= limit:
            break
    return result


def format_issue(entry: dict) -> str:
    doc = entry["document"]
    # pull out the [KIND] prefix, message, and file
    m = re.match(r"\[(\w+)\]\s*(.*?)\s*\(file:\s*([^)]+)\)", doc)
    if m:
        kind, msg, filepath = m.group(1), m.group(2), m.group(3).strip()
        # trim trailing "Suggestion: ..." from msg
        msg = re.sub(r"\s*Suggestion:.*$", "", msg).strip()
        return f"- **[{kind}]** {_without_line_ref(msg)} (`{filepath}`)"
    return f"- {doc[:120]}"


# ── queue writer ───────────────────────────────────────────────────────────────

_BLOCK_HEADING_RE = re.compile(r"^## (\d{4}-\d{2}-\d{2}) — (.+)$")
# "at line 148" moves every time the file above it is edited, so it is never part of a finding's identity (#1565).
_LINE_REF_RE = re.compile(r" at line \d+\b")
_MARK_SEP = " — auto-fix: "
_FOOTER = "*{n} item(s). Run `qa_scan.py <project> --dry-run` for the full list.*"


def _without_line_ref(text: str) -> str:
    return _LINE_REF_RE.sub("", text)


def _identity(bullet: str) -> str:
    """What makes two queue bullets the same finding: the bullet without its auto-fix mark or line number."""
    return _without_line_ref(bullet.split(_MARK_SEP, 1)[0]).rstrip()


def _sections(text: str) -> list[tuple[str | None, str | None, str]]:
    """(date, project, section text) per `---`-separated section; date/project None for the header or anything else."""
    out = []
    for section in text.split("\n---\n"):
        m = _BLOCK_HEADING_RE.match(section.splitlines()[0]) if section.strip() else None
        out.append((m.group(1), m.group(2), section) if m else (None, None, section))
    return out


def _queued_identities(project_name: str) -> set[str]:
    """Every finding ever queued for this project, in any block, whatever its mark or line number. O(file)."""
    if not QUEUE_FILE.exists():
        return set()
    return {_identity(line)
            for _, project, section in _sections(QUEUE_FILE.read_text())
            if project == project_name
            for line in section.splitlines() if line.startswith("- ")}


def _render_block(date_str: str, project_name: str, bullets: list[str]) -> str:
    return f"## {date_str} — {project_name}\n\n" + "\n".join(bullets) + "\n\n" + _FOOTER.format(n=len(bullets)) + "\n"


def compact_queue(text: str) -> str:
    """The queue with each finding kept once per project, in the block where it first appeared, line numbers dropped.
    A later copy's auto-fix mark moves to the first copy if that had none; blocks left empty are dropped. Idempotent.
    One-time cleanup of the repeats written before #1565 (run: improvement_sweep.py --compact)."""
    rendered: list[tuple[str, str, list[str]] | str] = []
    first: dict[tuple[str, str], tuple[list[str], int]] = {}
    for date_str, project, section in _sections(text):
        if project is None:
            rendered.append(section)
            continue
        bullets: list[str] = []
        for line in section.splitlines():
            if not line.startswith("- "):
                continue
            key = (project, _identity(line))
            if key in first:
                where, i = first[key]
                if _MARK_SEP in line and _MARK_SEP not in where[i]:
                    where[i] = _identity(line) + _MARK_SEP + line.split(_MARK_SEP, 1)[1]
                continue
            first[key] = (bullets, len(bullets))
            bullets.append(_without_line_ref(line.split(_MARK_SEP, 1)[0]).rstrip()
                           + (_MARK_SEP + line.split(_MARK_SEP, 1)[1] if _MARK_SEP in line else ""))
        rendered.append((date_str, project, bullets))
    return "\n---\n".join(r if isinstance(r, str) else _render_block(*r) for r in rendered
                           if isinstance(r, str) or r[2])


def _use_inbox() -> bool:
    return inbox.pile_exists(PILE)


def queue_snapshot() -> str:
    """What changed-or-not is judged by: the queue file's text, or the inbox pile's item ids."""
    if _use_inbox():
        return "\n".join(sorted(i["id"] for i in inbox.list_items(PILE)["items"]))
    return QUEUE_FILE.read_text() if QUEUE_FILE.exists() else ""


def append_to_queue(project_name: str, issues: list[dict]) -> bool:
    """Returns True if the block was appended (or skipped as a pure repeat of
    the last one queued for this project), False if safety-monitor
    quarantined it instead (garbled/mismatched entry — see rubrics/improvement_sweep.md)."""
    issue_lines = list(dict.fromkeys(format_issue(issue) for issue in issues))
    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    use_inbox = _use_inbox()
    if use_inbox:
        items = [inbox.queue_line_item(line, project_name, date_str, "improvement-sweep") for line in issue_lines]
        known = {i.get("key") for i in inbox.list_items(PILE)["items"]}
        if all(i["key"] in known for i in items):
            return True  # every finding is already queued (or already handled)
    else:
        queued = _queued_identities(project_name)
        issue_lines = [line for line in issue_lines if _identity(line) not in queued]
        if not issue_lines:
            return True  # every finding was queued before, in some block, under some mark or line number

    block = "\n---\n" + _render_block(date_str, project_name, issue_lines)

    # No LLM generates this content (it's a deterministic regex/sort over the
    # scan output), so there's no hallucination risk in the generative sense —
    # what this actually catches is an extraction bug: a [KIND] tag that
    # doesn't match its message, a garbled/truncated fragment, or a malformed
    # file path.
    if _SAFETY_MONITOR_AVAILABLE and not pass_or_quarantine(block, loop_name="improvement_sweep"):
        return False

    if use_inbox:
        inbox.add_many(PILE, items)
    elif not QUEUE_FILE.exists():
        QUEUE_FILE.write_text("# Improvement Queue\n\n" + block)
    else:
        existing = QUEUE_FILE.read_text()
        QUEUE_FILE.write_text(existing + block)
    return True


def _report_outcome(appended: bool, before: str, after: str, project_name: str, count: int) -> str:
    if not appended:
        return (f"\n[improve] {count} improvement(s) for '{project_name}' "
                f"quarantined by safety-monitor — see ~/.claude/quarantine.md")
    if after == before:
        return (f"\n[improve] {count} improvement(s) for '{project_name}' "
                f"already queued (nothing new) — skipped")
    where = "the inbox (improvement-queue)" if _use_inbox() else "~/.claude/improvement-queue.md"
    return f"\n[improve] {count} improvement(s) queued for '{project_name}' → {where}"


# ── main ───────────────────────────────────────────────────────────────────────

def compact_file() -> None:
    """Rewrite the queue file compacted, keeping the original beside it as improvement-queue.md.bak."""
    text = QUEUE_FILE.read_text()
    compacted = compact_queue(text)
    QUEUE_FILE.with_name(QUEUE_FILE.name + ".bak").write_text(text)
    QUEUE_FILE.write_text(compacted)
    count = lambda t: sum(1 for line in t.splitlines() if line.startswith("- "))  # noqa: E731
    print(f"[improve] compacted {QUEUE_FILE}: {count(text)} → {count(compacted)} bullet(s); original kept as .bak")


def main() -> None:
    if sys.argv[1:] == ["--compact"]:
        compact_file()
        return
    try:
        payload = json.load(sys.stdin)
    except Exception as e:
        log_hook_error("improvement_sweep", "parsing stdin payload", e)
        return

    if payload.get("tool_name") not in ("Write", "Edit", "MultiEdit"):
        return

    fp = (payload.get("tool_input") or {}).get("file_path", "")
    if not fp:
        return

    p = Path(fp)
    try:
        in_handoffs = HANDOFF_DIR.resolve() in [d.resolve() for d in p.parents]
    except Exception as e:
        log_hook_error("improvement_sweep", f"resolving path {fp}", e)
        return
    if not in_handoffs or p.suffix.lower() != ".md":
        return

    try:
        text = p.read_text(errors="ignore")
    except Exception as e:
        log_hook_error("improvement_sweep", f"reading handoff {p}", e)
        return

    project_name = extract_project(text)
    project_path = find_project_path(project_name)
    if project_path is None:
        project_path = Path.home() / ".agents"
        project_name = "marvin"

    try:
        from qa_scan import scan
        entries = scan(project_path)
    except Exception as e:
        log_hook_error("improvement_sweep", f"scanning project {project_path}", e)
        return

    issues = top_issues(entries, limit=5)
    if not issues:
        return

    try:
        before = queue_snapshot()
        appended = append_to_queue(project_name, issues)
        after = queue_snapshot()
        print(_report_outcome(appended, before, after, project_name, len(issues)), flush=True)
    except Exception as e:
        log_hook_error("improvement_sweep", f"writing queue/quarantine for {project_name}", e)
        return


if __name__ == "__main__":
    main()
