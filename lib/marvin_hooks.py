#!/usr/bin/env python3
"""MARVIN's Claude Code hooks, at user level, each declaring which launch kinds it runs for (marvin#291, ADR 0059).

Hooks used to live in ~/.claude/settings.local.json, which Claude Code applies only to sessions started in the
home folder, so a session started anywhere else (a project, a worktree, ~/.agents) ran none of them. They now live
in the synced ~/.claude/settings.json, so they reach every session on both Macs, and each command goes through
`gate`, which reads the launch-kind marker the MARVIN launcher sets:

- **all**: safety and telemetry (the merge guard, skill activity) run for every kind.
- **interactive**: session upkeep (sync, session report, self-review, handoff prompts, auto-route) runs only
  when a person is in the session. No marker means a person started `claude` by hand: Interactive.

`install` writes the hooks and the one memory folder (`autoMemoryDirectory`) into settings.json and takes the
hooks out of settings.local.json, keeping a backup. Run it on each Mac after this lands:
`~/.agents/venv/bin/python ~/.agents/lib/marvin_hooks.py install`.

The gate runs on every tool call, so it imports nothing beyond the standard library.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import host_os  # noqa: E402  (memory_dir: the synced memory on every machine, ADR 0069)

KIND_ENV = "MARVIN_LAUNCH_KIND"  # the same marker marvin_launcher sets
HOME = Path.home()
AGENTS = HOME / ".agents"
PY = str(AGENTS / "venv" / "bin" / "python")
GATE_SCRIPT = AGENTS / "lib" / "marvin_hooks.py"
USER_SETTINGS = HOME / ".claude" / "settings.json"
LOCAL_SETTINGS = HOME / ".claude" / "settings.local.json"
PROJECTS = HOME / ".claude" / "projects"
MAIN_MEMORY = host_os.memory_dir()


@dataclass(frozen=True)
class Hook:
    event: str
    command: tuple[str, ...]
    kinds: frozenset[str]
    matcher: str | None = None
    timeout: int | None = None  # seconds Claude Code waits before giving up on it (its default is 60)


def _py(script: str) -> tuple[str, ...]:
    return (PY, str(AGENTS / script))


def session_start_chain(upkeep: list[str], report: str) -> str:
    """Upkeep in order, then the report whatever upkeep did: a failed step must not hide the report (2026-10-25)."""
    return "; ".join([*upkeep, report])


_SESSION_START = session_start_chain([
    f"{PY} {AGENTS}/lib/code_sync.py pull {AGENTS}",
    f"{PY} {AGENTS}/lib/code_sync.py pull {HOME}/.claude",
    f"{PY} {AGENTS}/lib/activity_relay.py catch-up",
    f"{PY} {AGENTS}/skills/handoff/scripts/check_remote_session.py",
], f"{PY} {AGENTS}/lib/session_start_report.py")
_ALL, _INTERACTIVE = frozenset({"all"}), frozenset({"interactive"})
_EDITS = "Write|Edit|MultiEdit|NotebookEdit"

HOOKS: list[Hook] = [
    Hook("PreToolUse", _py("lib/gh_merge_guard.py"), _ALL, "Bash"),
    *(Hook("PostToolUse", _py(s), _INTERACTIVE, "Write|Edit") for s in (
        "skills/self-improve/scripts/rebuild-manifest.py",
        "skills/handoff/scripts/emit-resume-prompt.py",
        "skills/qa-agent/scripts/qa_session_capture.py",
        "skills/improve/scripts/improvement_sweep.py",
        "skills/self-improve/scripts/background_review.py",
        "skills/handoff/scripts/trigger_code_sync.py",
    )),
    Hook("PostToolUse", _py("brain-map/scripts/skill_activity.py"), _ALL),
    Hook("SessionStart", ("/bin/sh", "-c", _SESSION_START), _INTERACTIVE),
    Hook("UserPromptSubmit", _py("skills/route/scripts/auto_route_hook.py"), _INTERACTIVE),
    # Sessions know what other sessions are working on (#326, ADR 0062): every session's request and edits go on
    # the live list; a person's session is asked before editing a file another live session edited.
    Hook("UserPromptSubmit", (*_py("lib/session_work.py"), "hook", "prompt"), _ALL),
    Hook("PostToolUse", (*_py("lib/session_work.py"), "hook", "post"), _ALL, _EDITS),
    Hook("PreToolUse", (*_py("lib/session_work.py"), "hook", "pre"), _INTERACTIVE, _EDITS),
    # A person's chat in a WezTerm tab records which tab it is (marvin#1060, PRD #1058), so the dashboard and the
    # other slices can name, find and focus it. Silent, capped at 5 s, and it never fails a session.
    Hook("SessionStart", (*_py("lib/session_work.py"), "hook", "start"), _INTERACTIVE, None, 5),
    # ...and keeps its state (marvin#1061): working, waiting on you (a permission or a question), your turn, done.
    *(Hook(event, (*_py("lib/session_work.py"), "hook", step), _INTERACTIVE, matcher, 5) for event, matcher, step in (
        ("Stop", None, "stop"),
        ("Notification", None, "notify"),
        ("PreToolUse", "AskUserQuestion", "ask"),
        ("PostToolUse", None, "tool"),
        ("SessionEnd", None, "end"),
    )),
    # Helpers a chat starts with the Agent tool get a run log the Activity tab shows (#612). A person's chats only:
    # the pipeline's own subagents are already its run. Capped at 5 s here and 3 s inside the script.
    *(Hook(event, (*_py("lib/chat_helpers.py"), "hook", step), _INTERACTIVE, matcher, 5) for event, matcher, step in (
        ("SubagentStart", None, "start"),
        ("PostToolUse", "Agent", "launched"),
        ("PreToolUse", "SubagentHandback", "report"),
        ("SubagentStop", None, "stop"),
    )),
    # Show Gil things with marvin-show, never a file card or a temp path (#715). The guard denies a file card or an
    # artifact from a temp folder (it had dropped out of settings.json, so the 2026-11-02 screenshots slipped
    # through); the temp-deliverable hook reminds a session whose reply points at a temp-only image, PDF or page.
    Hook("PreToolUse", _py("lib/deliverable_location_guard.py"), _ALL, "SendUserFile|Artifact", 5),
    Hook("PostToolUse", (*_py("lib/temp_deliverable_hook.py"), "post"), _ALL, "Write|Edit|MultiEdit|Bash", 5),
    *(Hook(event, (*_py("lib/temp_deliverable_hook.py"), "stop"), _ALL, None, 5) for event in ("Stop", "SubagentStop")),
]


def gate(kinds: str, command: list[str]) -> None:
    """Run `command` (replacing this process, so stdin and the exit code pass straight through) when the
    session's launch kind is one of `kinds`; otherwise exit 0 without reading anything."""
    kind = os.environ.get(KIND_ENV) or "interactive"
    wanted = set(kinds.split(","))
    if "all" in wanted or kind in wanted:
        os.execv(command[0], command)
    sys.exit(0)


def settings_hooks() -> dict:
    """The `hooks` block for settings.json, every command wrapped in the gate. Hooks sharing an event and
    matcher stay in one group, in table order."""
    out: dict[str, list[dict]] = {}
    for hook in HOOKS:
        cmd = _portable(f"{PY} {GATE_SCRIPT} gate {','.join(sorted(hook.kinds))} -- {shlex.join(hook.command)}")
        groups = out.setdefault(hook.event, [])
        group = next((g for g in groups if g.get("matcher") == hook.matcher), None)
        if group is None:
            group = {"matcher": hook.matcher, "hooks": []} if hook.matcher else {"hooks": []}
            groups.append(group)
        group["hooks"].append({"type": "command", "command": cmd, **({"timeout": hook.timeout} if hook.timeout else {})})
    return out


def _portable(command: str) -> str:
    """settings.json is synced to every machine and their homes differ (mac-mini-2012's is /home/marvin), so this
    home is written as $HOME: Claude Code runs a hook through a shell, and the session-start chain's own /bin/sh
    expands it inside its quotes. `install` on the Mini put absolute paths back on 2026-10-25."""
    return command.replace(str(HOME) + "/", "$HOME/")


def _portable_memory(memory_dir: Path) -> str:
    """The memory folder as ~/..., which Claude Code and host_os.memory_dir both expand, when it is under this home."""
    try:
        return "~/" + str(Path(memory_dir).relative_to(HOME))
    except ValueError:
        return str(memory_dir)


def _scripts_in(command: str) -> list[str]:
    """The .py/.sh scripts a hook command runs, in order: the gate itself, the script after `--`, and each script
    of a `sh -c '... && ...'` chain (a quoted chain is one shell word, so it is split again)."""
    try:
        words = shlex.split(command)
    except ValueError:  # an unbalanced quote: plain words, quotes dropped, still better than losing the script
        words = command.replace("'", " ").replace('"', " ").split()
    out: list[str] = []
    for w in (w.replace("$HOME/", str(HOME) + "/") for w in words):
        found = _scripts_in(w) if any(c.isspace() for c in w) else [w] if w.endswith((".py", ".sh")) else []
        out += [s for s in found if s not in out]
    return out


def wired_scripts(paths=(USER_SETTINGS, LOCAL_SETTINGS)) -> list[dict]:
    """Every script a Claude Code hook actually runs, read from the live settings files (user level, and the old
    home-folder level), one entry per script with each trigger it runs on ("PostToolUse: Write|Edit"). The map's
    Infrastructure section and auto_fix's never-touch list read this, so neither needs to know how hooks are
    wired; both read settings.local.json alone until #291 moved the hooks out of it and they each saw none."""
    found: dict[str, dict] = {}
    for path in paths:
        try:
            settings = json.loads(Path(path).read_text(encoding="utf-8"))
            hooks = settings.get("hooks", {})
        except (OSError, ValueError, AttributeError):
            continue
        status = settings.get("statusLine")  # the status line runs a script too (plan_usage, #872)
        if isinstance(status, dict) and status.get("type") == "command":
            for script in _scripts_in(status.get("command") or ""):
                triggers = found.setdefault(script, {"path": script, "triggers": []})["triggers"]
                if "statusLine" not in triggers:
                    triggers.append("statusLine")
        for event, entries in hooks.items() if isinstance(hooks, dict) else ():
            for entry in entries if isinstance(entries, list) else ():
                if not isinstance(entry, dict):
                    continue
                trigger = f"{event}: {entry['matcher']}" if entry.get("matcher") else event
                for h in entry.get("hooks") or ():
                    if not isinstance(h, dict) or h.get("type") != "command":
                        continue
                    for script in _scripts_in(h.get("command") or ""):
                        triggers = found.setdefault(script, {"path": script, "triggers": []})["triggers"]
                        if trigger not in triggers:
                            triggers.append(trigger)
    return sorted(found.values(), key=lambda r: (Path(r["path"]).name, r["path"]))


def _load(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


def _save(path: Path, settings: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(settings, indent=2) + "\n")
    tmp.replace(path)


def install(user_path: Path = USER_SETTINGS, local_path: Path = LOCAL_SETTINGS,
            memory_dir: Path = MAIN_MEMORY) -> None:
    user = _load(user_path)
    user["hooks"] = settings_hooks()
    user["autoMemoryDirectory"] = _portable_memory(memory_dir)
    import plan_usage  # the status line records the plan's 5-hour and weekly meters, wrapping any existing one (#872)
    user["statusLine"] = plan_usage.statusline_setting(user.get("statusLine"))
    _save(user_path, user)
    local = _load(local_path)
    if "hooks" in local:
        backup = local_path.with_name(local_path.name + ".pre-marvin-hooks")
        if not backup.exists():
            shutil.copy2(local_path, backup)
        del local["hooks"]
        _save(local_path, local)


def stray_memories(projects: Path = PROJECTS, main: Path = MAIN_MEMORY) -> list[Path]:
    """Notes written to a memory folder other than the main one: the split this ticket ends."""
    return sorted(p for p in projects.glob("*/memory/*.md") if p.parent.resolve() != main.resolve())


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["gate"] and len(args) >= 4 and args[2] == "--":
        gate(args[1], args[3:])
    elif args == ["install"]:
        install()
        import commit_check  # the direct-commit check (ADR 0063 gate 4, #337) in ~/.agents' git hooks
        print("commit check:", commit_check.install_hook(AGENTS))
        import rule_checks  # the repo's rules before each commit (marvin#826): secrets, instance split, Decisions
        print("rule checks:", rule_checks.install_hook(AGENTS))
        import wezterm_look  # MARVIN's WezTerm look on this Mac (marvin#1069): one guarded loader in wezterm.lua
        try:
            print("wezterm look:", wezterm_look.install())
        except (OSError, ValueError) as exc:
            print("wezterm look: not installed:", exc)
        strays = stray_memories()
        print(f"hooks installed in {USER_SETTINGS}; memory -> {MAIN_MEMORY}")
        import chat_restart  # chat tabs move onto a new Claude Code when it lands (marvin#1086): a WatchPaths job
        print("claude update watch:", chat_restart.install_watch())
        if strays:
            print(f"{len(strays)} note(s) in other memory folders, merge them into the main memory:")
            print("\n".join(f"  {p}" for p in strays))
    else:
        sys.exit("usage: marvin_hooks.py gate <kinds> -- <command...> | install")
