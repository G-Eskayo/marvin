"""Rule A1 (ADR to come): when a ticket is marked needs-info, the caller must supply what is being asked.

Gate at bin/gh: when `issue edit ... --add-label needs-info` is detected without a body providing the question,
it refuses unless the body is fetched (via `ask()` callback to gh) or MARVIN_ASK_OK is set. Mirrors
decisions_check.py and pr_ticket_check.py.
"""
from __future__ import annotations
import os
from pathlib import Path

OVERRIDE = "MARVIN_ASK_OK"


def _body_call(argv) -> dict | None:
    """{cmd, is_add_label_needs_info, body, body_file, issue_number, repo} for a call that sets needs-info, else None."""
    if len(argv) < 2 or (argv[0], argv[1]) not in {("issue", "edit")} or "--help" in argv or "-h" in argv:
        return None

    has_add = False
    i = 2
    while i < len(argv):
        arg = argv[i]
        if arg == "--add-label":
            if i + 1 < len(argv):
                val = argv[i + 1]
                if "needs-info" in val.split(","):
                    has_add = True
                    break
                i += 2
            else:
                i += 1
        elif arg.startswith("--add-label="):
            val = arg.split("=", 1)[1]
            if "needs-info" in val.split(","):
                has_add = True
                break
            i += 1
        else:
            i += 1

    if not has_add:
        return None

    _VALUED = {"--title", "-t", "--repo", "-R", "--label", "-l", "--add-label",
               "--remove-label", "--assignee", "-a", "--add-assignee", "--remove-assignee",
               "--reviewer", "-r", "--add-reviewer", "--remove-reviewer", "--milestone", "-m",
               "--project", "-p", "--add-project", "--remove-project", "--template", "-T", "--recover",
               "--body", "-b", "--body-file", "-F"}
    _BODY = {"--body": "body", "-b": "body", "--body-file": "body_file", "-F": "body_file"}

    call = {"cmd": f"{argv[0]} {argv[1]}", "is_add_label_needs_info": True, "body": None, "body_file": None,
            "issue_number": None, "repo": None}
    rest = list(argv[2:])
    i = 0
    while i < len(rest):
        arg = rest[i]
        flag, eq, value = arg.partition("=")
        if not arg.startswith("-") and call["issue_number"] is None:
            call["issue_number"] = arg
        elif flag == "--repo" or flag == "-R":
            if not eq:
                i += 1
                value = rest[i] if i < len(rest) else None
            call["repo"] = value
        elif flag in _BODY:
            if not eq:
                i += 1
                value = rest[i] if i < len(rest) else None
            call[_BODY[flag]] = value
        elif flag in _VALUED and not eq:
            i += 1
        i += 1

    if call["body"] is None and call["body_file"] in (None, "-"):
        return call  # call that adds needs-info without a body, or body on stdin
    return None


def gate(argv, say, log, env=os.environ, ask=None) -> int | None:
    """What bin/gh calls: 1 (refused, said why) or None (go on). `log(entry)` records overrides and refusals.
    `ask(args)` is a callback that runs gh with the given args and returns JSON."""
    call = _body_call(argv)
    if not call:
        return None

    override = (env.get(OVERRIDE) or "").strip()
    if override:
        log({"cmd": call["cmd"], "ask_override": override[:200]})
        return None

    if call["body_file"] and call["body"] is None:
        try:
            body = (lambda f: Path(f).read_text())(call["body_file"])
        except OSError:
            return None
    else:
        body = call["body"]

    if body:
        return None

    if not ask or not callable(ask):
        say("needs-info is being added but there is no body saying what is being asked; letting it through")
        return None

    try:
        import ticket_policy
        view_args = ["issue", "view", "--json", "body"]
        if call["issue_number"]:
            view_args.append(call["issue_number"])
        if call["repo"]:
            view_args.extend(["--repo", call["repo"]])
        issue_view = ask(view_args)
        issue_body = issue_view.get("body") if isinstance(issue_view, dict) else None
        questions = ticket_policy.ask_quality(issue_body or "")
        if questions:
            msg = "NEEDS_ASK_BODY: needs-info is being added but the caller did not say what is being asked. "
            msg += "Either provide --body with the question or let the ticket carry the clarifications it needs."
            say(msg)
            say(f'(only if a person agrees: {OVERRIDE}="<reason>" gh ...)')
            log({"cmd": call["cmd"], "rc": 1, "ask": "needs_info_without_body"})
            return 1
    except Exception as e:
        say(f"couldn't check what is being asked ({str(e)[:160]}); letting it through")
        return None

    return None
