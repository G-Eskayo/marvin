"""Rule A1 (#1234): a ticket is only marked needs-info, and so put in the owner's Your move, when it really asks them something.

The gate at bin/gh: for `issue edit ... --add-label needs-info` it checks the ask with ticket_policy.ask_quality: the
body sent in the same call if there is one, else the ticket's body; plus the ticket's latest comment. No real ask
(an open Decisions question, a "What we still need from you" list of specific questions, or a complete "Your task")
and the call is refused, ASK_MISSING. MARVIN_ASK_OK="<reason>" lets one call through, logged (a parked build failure is
MARVIN's gap, not the owner's). It fails open: anything it can't read or fetch lets gh go on. Mirrors decisions_check.py.
"""
from __future__ import annotations
import os
from pathlib import Path

OVERRIDE = "MARVIN_ASK_OK"
LABEL = "needs-info"

_VALUED = {"--title", "-t", "--repo", "-R", "--add-label", "--remove-label", "--add-assignee", "--remove-assignee",
           "--milestone", "-m", "--add-project", "--remove-project", "--body", "-b", "--body-file", "-F"}
_BODY = {"--body": "body", "-b": "body", "--body-file": "body_file", "-F": "body_file"}


def _body_call(argv) -> dict | None:
    """{cmd, issues, repo, body, body_file} for an `issue edit` that adds needs-info, else None."""
    if len(argv) < 2 or (argv[0], argv[1]) != ("issue", "edit") or "--help" in argv or "-h" in argv:
        return None
    call = {"cmd": "issue edit", "issues": [], "repo": None, "body": None, "body_file": None}
    adds = False
    rest = list(argv[2:])
    i = 0
    while i < len(rest):
        flag, eq, value = rest[i].partition("=")
        if flag in _VALUED:
            if not eq:
                i += 1
                value = rest[i] if i < len(rest) else None
            if flag == "--add-label" and value and LABEL in [v.strip() for v in value.split(",")]:
                adds = True
            elif flag in ("--repo", "-R"):
                call["repo"] = value
            elif flag in _BODY:
                call[_BODY[flag]] = value
        elif not flag.startswith("-"):
            call["issues"].append(flag)
        i += 1
    return call if adds else None


def _latest_comment(issue) -> str:
    comments = issue.get("comments") or []
    last = comments[-1] if comments else {}
    return (last.get("body") if isinstance(last, dict) else "") or ""


def gate(argv, say, log, env=os.environ, ask=None, read_file=None) -> int | None:
    """What bin/gh calls: 1 (refused, said why) or None (go on). `log(entry)` records overrides and refusals.
    `ask(args)` runs gh with those args and returns its JSON."""
    call = _body_call(argv)
    if not call:
        return None
    override = (env.get(OVERRIDE) or "").strip()
    if override:
        log({"cmd": call["cmd"], "ask_override": override[:200]})
        return None
    import ticket_policy
    new_body = call["body"]
    if new_body is None and call["body_file"]:
        if call["body_file"] == "-":
            return None  # the body is on stdin, which belongs to gh: nothing to read here
        try:
            new_body = (read_file or (lambda f: Path(f).read_text()))(call["body_file"])
        except OSError:
            return None  # gh says the file is missing, in its own words
    if new_body is not None and not ticket_policy.ask_quality(new_body):
        return None  # the same call carries the ask
    if not call["issues"] or not callable(ask):
        return None
    missing = []
    for n in call["issues"]:
        args = ["issue", "view", n, "--json", "body,comments"] + (["--repo", call["repo"]] if call["repo"] else [])
        try:
            issue = ask(args)
            if not isinstance(issue, dict):
                raise ValueError("gh answered something that isn't an issue")
        except Exception as e:  # noqa: BLE001 -- a check that can't run must never break gh
            say(f"couldn't check what #{n} asks ({str(e)[:160]}); letting it through")
            return None
        body = new_body if new_body is not None else (issue.get("body") or "")
        problems = ticket_policy.ask_quality(body, _latest_comment(issue))
        if problems:
            missing.append((n, problems))
    if not missing:
        return None
    for n, problems in missing:
        say(f"ASK_MISSING: #{n} would go to the owner's Your move (needs-info) without asking anything real: "
            + "; ".join(problems)[:300])
    say("Put the ask in the ticket first: an open Decisions question, a 'What we still need from you' list of specific "
        "questions, or a complete 'Your task'.")
    say(f'(only if a person agrees there is nothing to ask: {OVERRIDE}="<reason>" gh ...)')
    log({"cmd": call["cmd"], "rc": 1, "ask": [n for n, _ in missing]})
    return 1
