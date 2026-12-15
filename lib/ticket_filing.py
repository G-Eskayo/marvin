"""Ticket filing system (ADR 0082, marvin#1236): when creating a new issue, automatically apply state labels
(ready-for-agent / ready-for-human / needs-info / needs-triage) based on the ticket's content.

The purpose: bare-ticket early exit (AC1) — a zero-state-label idea ticket goes in as `needs-triage` only,
skipping the full triage_verdict check until it's answered the "pursue?" Decisions question.

Integrates into bin/gh before decisions_check: modifies argv to add --label flags when filing an issue.
Only acts on ("issue", "create"). Reuses decisions_check.body_call for body/body_file extraction.
"""
from __future__ import annotations
import atexit
import json
import os
import re
import tempfile
from pathlib import Path

try:
    # Relative import when called from bin/gh's sys.path insert
    import decisions_check
except ImportError:
    decisions_check = None


# ── pure: who and what ───────────────────────────────────────────────────────

def filed_by_of(env, at_terminal: bool) -> str:
    """The filer's identity: a background job name, chat, or person.
    at_terminal: sys.stdin.isatty() and sys.stderr.isatty(), already computed by bin/gh.

    Priority: MARVIN_FILED_BY override > XPC_SERVICE_NAME > MARVIN_JOB > "chat" (background) or "person" (terminal).
    """
    # Explicit override
    override = env.get("MARVIN_FILED_BY")
    if override and override != "0":
        return override

    if at_terminal:
        return "person"

    # Background: try to detect the job name
    svc = env.get("XPC_SERVICE_NAME", "")
    if svc and svc.startswith("com.marvin."):
        return svc
    job = env.get("MARVIN_JOB")
    if job and job != "0":
        return job

    # Default for background (no terminal, no explicit job)
    return "chat"


def label_values(argv: list[str]) -> list[str]:
    """Extract all --label and -l values from argv. Returns list of label strings, split on commas."""
    labels = []
    i = 0
    while i < len(argv):
        flag = argv[i]
        if flag in ("--label", "-l"):
            if i + 1 < len(argv):
                # Split on commas to handle --label "needs-info,bug"
                for lbl in argv[i + 1].split(","):
                    labels.append(lbl.strip())
                i += 2
            else:
                i += 1
        elif flag.startswith("--label="):
            # Split on commas to handle --label=needs-info,bug
            for lbl in flag[8:].split(","):
                labels.append(lbl.strip())
            i += 1
        else:
            i += 1
    return labels


def has_state_label(argv: list[str]) -> bool:
    """Check whether argv already has a state label (ready-for-agent, ready-for-human, needs-info, needs-triage, wontfix)."""
    state_labels = {"ready-for-agent", "ready-for-human", "needs-info", "needs-triage", "wontfix"}
    for label in label_values(argv):
        if label in state_labels:
            return True
    return False


_MARKER = re.compile(r"<!--\s*marvin:filed-by\b.*?-->", re.S)


def strip_and_set_marker(body: str, source: str) -> str:
    """The body with every provenance marker it came with removed (a forged one could claim a person filed it) and
    exactly one true marker appended: <!-- marvin:filed-by <source> -->. Text around a removed marker is kept."""
    body = _MARKER.sub("", body or "")
    new_marker = f"<!-- marvin:filed-by {source} -->"
    if body.strip():
        return body.rstrip() + "\n" + new_marker
    return new_marker


def _write_temp(body: str) -> str:
    """The marked body as a temp file for gh's --body-file; removed when bin/gh exits (gh runs as its child)."""
    fd, path = tempfile.mkstemp(prefix="marvin-filing-", suffix=".md")
    with os.fdopen(fd, "w") as f:
        f.write(body)
    atexit.register(lambda p: Path(p).unlink(missing_ok=True), path)
    return path


# ── apply: main entry point ──────────────────────────────────────────────────

def apply(argv: list[str], env: dict, at_terminal: bool, read_file=None, write_temp=None) -> list[str] | None:
    """Modify argv for issue create: add provenance marker and --label needs-triage if no state label yet.
    Returns modified argv, or None if no changes needed. Integrates via decisions_check.body_call pattern."""
    # Only for ("issue", "create")
    if len(argv) < 2 or (argv[0], argv[1]) != ("issue", "create"):
        return None
    if "--help" in argv or "-h" in argv:
        return None

    # Check if argv already has a state label
    if has_state_label(argv):
        return None

    # Determine if we need to modify argv
    new_argv = list(argv)
    modified = False

    # Try to get the body to check if it's a PRD (which are exempt) and add provenance marker
    if decisions_check:
        call = decisions_check.body_call(argv)
        if call and (call["body"] or call["body_file"]):
            try:
                if call["body"]:
                    body = call["body"]
                else:
                    body = (read_file or (lambda f: Path(f).read_text()))(call["body_file"])
            except OSError:
                body = ""
            # Parent PRDs are exempt (issue_policy.is_parent_prd check)
            if _is_parent_prd(body):
                return None
            # Mark the body with the filer's provenance (always, to replace any forged markers)
            filer = filed_by_of(env, at_terminal)
            if call["body"] is not None:
                # Inline body: replace in argv
                new_body = strip_and_set_marker(call["body"], filer)
                for i, arg in enumerate(new_argv):
                    if arg in ("--body", "-b"):
                        if i + 1 < len(new_argv):
                            new_argv[i + 1] = new_body
                            modified = True
                            break
                    elif arg.startswith("--body="):
                        new_argv[i] = "--body=" + new_body
                        modified = True
                        break
            elif call["body_file"] and call["body_file"] != "-":
                # File body: a marked copy in a temp file (the caller's own file is never changed)
                new_body = strip_and_set_marker(body, filer)
                temp_file = (write_temp or _write_temp)(new_body)
                for i, arg in enumerate(new_argv):
                    if arg in ("--body-file", "-F"):
                        if i + 1 < len(new_argv):
                            new_argv[i + 1] = temp_file
                            modified = True
                            break
                    elif arg.startswith("--body-file="):
                        new_argv[i] = f"--body-file={temp_file}"
                        modified = True
                        break

    # Bare tickets get needs-triage label (plan_triage will check this on the first pass)
    new_argv.extend(["--label", "needs-triage"])
    modified = True

    return new_argv if modified else None


def _is_parent_prd(body: str) -> bool:
    """Check if body looks like a parent PRD (exempt from needs-triage). Mirrors ticket_policy.is_parent_prd."""
    import re
    if not body:
        return False
    return bool(re.search(r"^##\s*(Problem Statement|User Stories)\s*$", body, re.I | re.M))


def gate(argv, say, log, env=os.environ, read_file=None, write_temp=None) -> list[str] | None:
    """What bin/gh calls: modified argv or None. `log(entry)` records decisions. `say(msg)` prints to stderr."""
    at_terminal = hasattr(say, "__self__")  # rough heuristic; will be set properly by bin/gh
    result = apply(argv, env, at_terminal, read_file=read_file, write_temp=write_temp)
    if result and result != argv:
        log({"cmd": f"issue create", "ticket_filing": "added needs-triage label"})
    return result
