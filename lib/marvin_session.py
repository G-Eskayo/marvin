#!/usr/bin/env python3
"""The MARVIN button's session launcher (marvin#228, ADR 0059): opens a ready Interactive MARVIN session in WezTerm.

    marvin_session.py open [--ticket N] [--repo owner/name]   # prints {"ok": ..., "dir": ..., "error": ...}

- **With a ticket**, the session gets its own worktree on `ticket/<n>-<slug>` (the agreed naming, marvin#226),
  created from origin/main or reused if it already exists. Worktrees live under the pipeline's WORKTREES_ROOT, so
  the daily cleanup sweep removes them once their PR merges or closes (never with uncommitted work) and Health
  already shows their count and disk use. A session never starts in the shared ~/.agents checkout, where
  auto-sync commits.
- **Without a ticket**, it starts at home.
- **Its own environment**: the shell it opens sets PATH, the venv and the GitHub token (read from
  ~/.claude/.gh-token inside the shell, so it never appears on a command line), and marks the run Interactive.
  Nothing is inherited from Electron or launchd. The session itself gets MARVIN's layers from its hooks
  (marvin#291), as any Interactive session does.
- **One window**: the first press opens a window; later presses add a tab to that window while it's still open
  (marvin#375). The window is remembered with the WezTerm process that owns it, because window ids restart at 0
  when WezTerm restarts and an old id could now be one of Gil's own windows.
- **No duplicates**: if a chat tab for that ticket is already open on this Mac (in its worktree, or on a branch naming
  the ticket), it is focused and raised instead of opening a second one (marvin#1063).
- **This machine only**: it opens WezTerm on the machine that runs it. The phone's backend never calls it.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from marvin_launcher import KIND_ENV  # noqa: E402
from sandbox_orchestration import WORKTREES_ROOT  # noqa: E402
import proposals  # noqa: E402
import wezterm_cli  # noqa: E402  every wezterm cli call goes through it (marvin#1059)

HOME = Path.home()
WEZTERM_CANDIDATES = (HOME / ".local/bin/wezterm", Path("/Applications/WezTerm.app/Contents/MacOS/wezterm"),
                      Path("/opt/homebrew/bin/wezterm"))
SESSION_PATH = ":".join([str(HOME / ".agents/venv/bin"), str(HOME / ".local/bin"), "/opt/homebrew/bin",
                         "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"])
GH_TOKEN_FILE = HOME / ".claude" / ".gh-token"
WINDOW_STATE = HOME / ".claude" / "logs" / "marvin-session-window.json"  # machine-local, never synced
PROPOSALS_ROOT = HOME / ".claude" / "proposals"
PROMPT_DIR = HOME / ".claude" / "logs" / "marvin-session-prompts"  # machine-local, never synced


class SessionError(RuntimeError):
    pass


def slug(title: str, limit: int = 40) -> str:
    words = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return words[:limit].rsplit("-", 1)[0] if len(words) > limit else words


def branch_for(ticket: int, title: str) -> str:
    return f"ticket/{ticket}-{slug(title)}"


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)


def session_dir(clone: Path, ticket: int | None, title: str | None) -> Path:
    """Where the session starts: this ticket's worktree (created or reused), or home when there's no ticket."""
    if ticket is None:
        return HOME
    branch = branch_for(ticket, title or "")
    path = WORKTREES_ROOT / branch.replace("/", "-")
    if (path / ".git").exists():
        return path
    WORKTREES_ROOT.mkdir(parents=True, exist_ok=True)
    _git(clone, "fetch", "-q", "origin", "main")
    has_branch = _git(clone, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0
    args = ["worktree", "add", str(path), branch] if has_branch else \
        ["worktree", "add", "-b", branch, str(path), "origin/main"]
    added = _git(clone, *args)
    if added.returncode != 0:
        raise SessionError(f"couldn't create the worktree for #{ticket}: {added.stderr.strip()[:300]}")
    return path


def shell_script(directory: Path, prompt_file: Path | None = None, resume: str | None = None) -> str:
    """The session's shell. A prompt (Ask MARVIN about a proposal) is read from a file at run time, so its text,
    which came from a feed or a model, never becomes shell code."""
    return "\n".join([
        f"cd {shlex.quote(str(directory))} || exit 1",
        f"export PATH={shlex.quote(SESSION_PATH)}",
        f"export VIRTUAL_ENV={shlex.quote(str(HOME / '.agents/venv'))}",
        f"export {KIND_ENV}=interactive",
        f'[ -f {shlex.quote(str(GH_TOKEN_FILE))} ] && export GH_TOKEN="$(cat {shlex.quote(str(GH_TOKEN_FILE))})"',
        f"exec claude --resume {shlex.quote(resume)}" if resume  # marvin#1086: back onto a new version, same chat
        else f'exec claude "$(cat {shlex.quote(str(prompt_file))})"' if prompt_file else "exec claude",
    ])


def find_wezterm() -> str:
    try:
        return wezterm_cli.find_binary(candidates=WEZTERM_CANDIDATES, which=shutil.which)
    except wezterm_cli.WeztermError as exc:
        raise SessionError(str(exc)) from exc


def gui_identity(run: Callable = subprocess.run) -> str | None:
    """The WezTerm GUI sessions open in, as "pid start-time" (changes whenever WezTerm restarts); None if none runs.
    The same GUI wezterm_cli.main_gui picks, so the identity and the socket calls go to always agree."""
    gui = wezterm_cli.main_gui(run=run)
    return gui.identity if gui else None


def _windows(wez: "wezterm_cli.Wezterm") -> dict[int, int]:
    """pane id -> window id for every pane in that WezTerm (empty if it can't be asked)."""
    try:
        rows = wez.list() or []
        return {int(r["pane_id"]): int(r["window_id"]) for r in rows}
    except (wezterm_cli.WeztermError, ValueError, TypeError, KeyError):
        return {}


def _safe_seen_at(chat: dict) -> int:
    """Extract seen_at as a numeric value, tolerating malformed data."""
    seen_at = chat.get("seen_at")
    if isinstance(seen_at, (int, float)):
        return int(seen_at)
    if isinstance(seen_at, str):
        try:
            return int(seen_at)
        except (ValueError, TypeError):
            pass
    return 0


def _saved_window(state_file: Path, gui: str | None, live: set[int]) -> int | None:
    """The window an earlier press opened, only if the same WezTerm still has it open."""
    if gui is None:
        return None
    try:
        saved = json.loads(state_file.read_text())
        window = saved["window_id"]
    except (OSError, ValueError, TypeError, KeyError):
        return None
    if saved.get("gui") != gui or not isinstance(window, int) or isinstance(window, bool) or window not in live:
        return None
    return window


def _best_window(windows: dict[int, int], chats: list[dict], focused: set[int]) -> int | None:
    """A live-chat window with max seen_at → else a focused pane's window → else any open window → else None."""
    if not windows:
        return None
    best_chat = max((c for c in chats if isinstance(c, dict) and isinstance(c.get("pane"), int) and c.get("pane") in windows),
                    key=_safe_seen_at, default=None)
    if best_chat is not None:
        window = windows.get(best_chat.get("pane"))
        if window is not None:
            return window
    for pane in focused:
        if pane in windows:
            return windows[pane]
    all_windows = set(windows.values())
    if all_windows:
        return max(all_windows)
    return None


def _try_spawn(wez: "wezterm_cli.Wezterm", directory: Path, program: list[str], **where) -> int | None:
    try:
        return wez.spawn(directory, program, **where)
    except wezterm_cli.WeztermError:
        return None


def open_in_wezterm(directory: Path, wezterm: str | None = None, run: Callable = subprocess.run,
                    start: Callable[[list[str]], None] | None = None, state_file: Path = WINDOW_STATE,
                    identity: Callable[[Callable], str | None] = gui_identity, prompt_file: Path | None = None,
                    chats: Callable[[], list[dict]] | None = None) -> None:
    """A new tab in the window an earlier press opened if it's still open, else a new window in the running
    WezTerm; if no WezTerm GUI answers, start WezTerm with the session (never a hidden mux server: marvin#1059)."""
    wez = wezterm_cli.Wezterm.for_gui(wezterm_cli.main_gui(run=run), binary=wezterm or find_wezterm(), run=run,
                                      start=start)
    program = ["/bin/zsh", "-c", shell_script(directory, prompt_file)]
    state_file.parent.mkdir(parents=True, exist_ok=True)
    with open(state_file.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # two quick presses must not both decide "no window yet"
        gui = identity(run)
        windows = _windows(wez)
        window = _saved_window(state_file, gui, set(windows.values()))
        if window is None and gui is not None:
            # Try best_window to pick from current live windows (window IDs from current GUI are valid)
            try:
                # Pane ids are per GUI and restart at 0: only this GUI's answered chats say where a pane is.
                chats_list = [c for c in (chats or _live_chats)() if isinstance(c, dict) and wez.socket
                              and c.get("socket") == wez.socket and not c.get("unknown")]
                focused_panes = wez.focused_panes()
                window = _best_window(windows, chats_list, focused_panes)
            except Exception:
                window = None
        pane = _try_spawn(wez, directory, program, window_id=window) if window is not None else None
        if pane is None:  # no window yet, or it closed since we looked
            pane = _try_spawn(wez, directory, program, new_window=True)
        if pane is not None:
            _remember(state_file, gui, pane, wez)
            return
        state_file.unlink(missing_ok=True)  # a freshly started WezTerm has none of the old windows
    try:
        wez.start(directory, program)
    except wezterm_cli.WeztermError as exc:
        raise SessionError(f"WezTerm isn't running and couldn't be started: {exc}") from exc


def _remember(state_file: Path, gui: str | None, pane: int, wez: "wezterm_cli.Wezterm") -> None:
    window = _windows(wez).get(pane)
    if gui is None or window is None:
        state_file.unlink(missing_ok=True)
        return
    tmp = state_file.with_suffix(".tmp")
    tmp.write_text(json.dumps({"gui": gui, "window_id": window}))
    tmp.replace(state_file)


def _ticket_title(repo: str, ticket: int) -> str:
    out = subprocess.run(["gh", "issue", "view", str(ticket), "--repo", repo, "--json", "title", "-q", ".title"],
                         capture_output=True, text=True, timeout=30)
    if out.returncode != 0 or not out.stdout.strip():
        raise SessionError(f"couldn't read {repo}#{ticket}: {out.stderr.strip()[:200]}")
    return out.stdout.strip()


def _clone_for(repo: str) -> Path:
    import project_profile as pp
    profile = pp.load_profile(repo)
    clone = pp.resolve_clone(profile, pp._catalog(), ensure=True) if profile else None
    if clone is None:
        raise SessionError(f"no local checkout known for {repo} (add it with project onboarding)")
    return clone


def proposal_prompt(rec: dict) -> str:
    lines = [
        f"Let's talk about this proposal before I decide what to do with it: \"{rec['title']}\"",
        "",
        f"Problem: {rec['problem']}",
        f"Fix: {rec['fix']}",
        f"Why it matters: {rec['why']}",
        f"North star: {proposals.NORTH_STARS.get(rec.get('north_star'), 'unknown')}",
    ]
    if rec.get("technical"):
        lines.append(f"Technical details: {rec['technical']}")
    lines += ["", f"(Proposal {rec['id']}, stored at ~/.claude/proposals/{rec['id']}.json.)",
              "Help me weigh it: is it worth doing, what would it cost, what does it unlock? Don't build anything yet."]
    return "\n".join(lines) + "\n"


def write_prompt(rec: dict, prompt_dir: Path) -> Path:
    prompt_dir.mkdir(parents=True, exist_ok=True)
    path = prompt_dir / f"{rec['id']}.md"
    path.write_text(proposal_prompt(rec))
    return path


def _proposal_record(pid: str) -> dict:
    for rec in proposals.load_all(PROPOSALS_ROOT)["proposals"]:
        if rec["id"] == pid:
            return rec
    raise SessionError(f"no open proposal {pid[:60]!r}")


# ── an open chat for the ticket is focused, never duplicated (marvin#1063) ─────────────────────

def _live_chats() -> list[dict]:
    """This Mac's live chat tabs (session_work's records joined with WezTerm, marvin#1060)."""
    import session_work
    here = session_work._mac()
    return [c for c in session_work.list_chats() if c.get("mac") == here]


def _inside(path, root: Path) -> bool:
    try:
        p, r = Path(str(path)).resolve(), Path(root).resolve()
    except (OSError, ValueError, TypeError):
        return False
    return p == r or r in p.parents


def find_chat(chats: list[dict], directory: Path, repo: str, ticket: int) -> dict | None:
    """The ticket's chat: one working in its worktree (or a folder inside it, so a chat opened by hand counts), or one
    on a branch naming the same ticket in the same repo. With several, the one seen most recently."""
    match = [c for c in chats if isinstance(c, dict) and isinstance(c.get("pane"), int) and (
        _inside(c.get("cwd") or "", directory) or (c.get("ticket") == ticket and c.get("repo") == repo))]
    return max(match, key=lambda c: c.get("seen_at") or 0) if match else None


def _raise_gui(pid: int) -> None:
    """Bring that WezTerm process forward, onto its Space if it lives on another (best effort)."""
    subprocess.run(["/usr/bin/osascript", "-e", "tell application \"System Events\" to set frontmost of "
                    f"(first process whose unix id is {int(pid)}) to true"], capture_output=True, timeout=5)


def focus_chat(chat: dict, raise_app: Callable[[int], None] = _raise_gui) -> None:
    """Activate the chat's pane on its own WezTerm, then raise that WezTerm. Raises WeztermError if the pane is gone."""
    wezterm_cli.Wezterm(socket=chat.get("socket") or None).activate_pane(chat["pane"])
    m = re.search(r"gui-sock-(\d+)$", chat.get("socket") or "")
    if m:
        try:
            raise_app(int(m.group(1)))
        except (OSError, subprocess.TimeoutExpired):
            pass


def _open(ticket: int | None, repo: str, proposal: str | None, chats, focus) -> tuple[Path, dict | None]:
    if proposal is not None:
        if ticket is not None:
            raise SessionError("open a ticket or a proposal, not both")
        directory = HOME
        open_in_wezterm(directory, prompt_file=write_prompt(_proposal_record(proposal), PROMPT_DIR))
        return directory, None
    clone = _clone_for(repo) if ticket is not None else HOME
    directory = session_dir(clone, ticket, _ticket_title(repo, ticket) if ticket is not None else None)
    if ticket is not None:
        try:
            chat = find_chat((chats or _live_chats)(), directory, repo, ticket)
        except Exception:  # noqa: BLE001 -- the chat list is a nicety; a session must still open
            chat = None
        if chat is not None:
            try:
                (focus or focus_chat)(chat)
                return directory, chat
            except (wezterm_cli.WeztermError, ValueError, KeyError):
                pass  # it closed a moment ago: open a fresh one
    open_in_wezterm(directory)
    return directory, None


def open_session(ticket: int | None, repo: str = "G-Eskayo/marvin", proposal: str | None = None,
                 chats: Callable[[], list[dict]] | None = None, focus: Callable[[dict], None] | None = None) -> Path:
    return _open(ticket, repo, proposal, chats, focus)[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["open", "focus"])
    parser.add_argument("--ticket", type=int)
    parser.add_argument("--repo", default="G-Eskayo/marvin")
    parser.add_argument("--proposal")
    parser.add_argument("--id", help="chat id (for focus command)")
    args = parser.parse_args(argv)

    if args.command == "focus":
        if not args.id:
            print(json.dumps({"ok": False, "error": "focus requires --id"}))
            return 1
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import session_work
        try:
            chats_list = session_work.list_chats()
            chat = next((c for c in chats_list if c.get("id") == args.id), None)
            if not chat:
                print(json.dumps({"ok": False, "error": "chat not found"}))
                return 1
            focus_chat(chat)
            print(json.dumps({"ok": True}))
            return 0
        except Exception as exc:
            print(json.dumps({"ok": False, "error": str(exc)}))
            return 1

    try:
        directory, chat = _open(args.ticket, args.repo, args.proposal, None, None)
    except (SessionError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1
    out = {"ok": True, "dir": str(directory), "focused": chat is not None}
    if chat is not None:
        out["pane"] = chat["pane"]
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
