#!/usr/bin/env python3
"""MR raiser for the MR pipeline (G-Eskayo/marvin#4).

Runs only after sandbox_orchestration.execute_ticket (G-Eskayo/marvin#3)
returns a passing result. Commits and pushes the worktree's branch, opens a
pull request referencing the originating ticket with the machine device,
metrics comparison, test results, and dev-environment evidence attached
(the fixed PR evidence schema -- G-Eskayo/marvin#72, ADR 0024), and posts a
summary comment back onto the ticket.

Deliberately does not know sandbox_orchestration's branch-naming convention
-- reads the worktree's actual current branch via git rather than
duplicating that logic here, so the two modules stay decoupled.

`open_pr` and `comment_on_ticket` are injectable hooks (default: real `gh`
subprocess calls) -- same testability seam as sandbox_orchestration's
`executor` hook, so orchestration logic (the passing-gate, what gets
committed) is testable without hitting the real GitHub API.
"""
from __future__ import annotations
import json
import re
import os
import subprocess
import sys
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mr_notification import notify_mr_ready as _default_notify_mr_ready  # noqa: E402
import machine_profile  # noqa: E402

# Gil authors every pipeline commit and MARVIN co-authors it: the ideas and direction are his, so the history
# should read as Gil guiding MARVIN, even where MARVIN wrote the code (2026-10-14). Pinned here rather than read
# from git config, which differs per machine and per repo and left the pipeline's history half one, half the other.
AUTHOR = "Gil Eskayo <145878126+G-Eskayo@users.noreply.github.com>"
CO_AUTHOR = "Co-Authored-By: MARVIN <marvin@marvin.dev>"

# sandbox_orchestration's verdict when the tests and metrics passed and only code review is left. Review runs last,
# so this verdict means everything before it passed.
REVIEW_BLOCKED = "code review found must-fix issues"
REVIEW_FINDINGS_LABEL = "review-findings"
APPROVED_LOOK_LABEL = "approved-look"


def _current_branch(worktree_path: Path) -> str:
    result = subprocess.run(
        ["git", "branch", "--show-current"],
        cwd=worktree_path, check=True, capture_output=True, text=True,
    )
    return result.stdout.strip()


def _leave_out_generated(worktree_path: Path, ticket_ref: str) -> None:
    """Files the project declares as generated (profile "generated", see generated_paths.py) change in nearly
    every PR and make unrelated PRs conflict, so they stay out of the pipeline's commit. Best effort: a
    project with no profile or no rules commits everything, exactly as before."""
    try:
        import generated_paths
        import project_profile as pp
        repo = _repo_of(ticket_ref)
        profile = pp.load_profile(repo) if repo else None
        dropped = generated_paths.unstage_generated(worktree_path, (profile or {}).get("generated", []))
        if dropped:
            print(f"[mr_raiser] left {len(dropped)} generated file(s) out of the commit", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        print(f"[mr_raiser] generated-file filter skipped: {exc}", file=sys.stderr)


def _format_dashboard_style(worktree_path: Path) -> None:
    """Fix the dashboard code style on the lines this ticket added, before committing (marvin#1679), so CI's Rules
    check finds nothing to refuse. Only staged dashboard JS/JSX is touched, and only on added lines. Best effort: a
    project without the checker, or a checker that fails, commits exactly as before."""
    script = worktree_path / "dashboard" / "scripts" / "style_check.mjs"
    if not script.is_file() or not (worktree_path / "dashboard" / "node_modules" / "eslint").exists():
        return
    try:
        staged = subprocess.run(["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "--", "dashboard"],
                                cwd=worktree_path, capture_output=True, text=True, timeout=60).stdout.split()
        staged = [p for p in staged if p.endswith((".js", ".jsx", ".mjs"))]
        if not staged:
            return
        base = os.environ.get("MARVIN_BASE") or "origin/main"
        subprocess.run(["node", str(script), "--fix", "--base", base], cwd=worktree_path, capture_output=True,
                       text=True, timeout=240)
        subprocess.run(["git", "add", "--", *staged], cwd=worktree_path, check=True, capture_output=True, timeout=60)
    except Exception as exc:  # noqa: BLE001
        print(f"[mr_raiser] dashboard style fix skipped: {exc}", file=sys.stderr)


def _ticket_title(ticket_ref: str) -> str | None:
    repo, _, number = ticket_ref.rpartition("#")
    try:
        out = subprocess.run(["gh", "issue", "view", number, "--repo", repo, "--json", "title", "-q", ".title"],
                             capture_output=True, text=True, timeout=30)
    except Exception:  # noqa: BLE001
        return None
    return (out.stdout.strip() or None) if out.returncode == 0 else None


def _subject(ticket_ref: str) -> str:
    """Says what the change does, in the repo's "<what> (#n)" form. A bare "Implement G-Eskayo/marvin#422" told
    nobody anything: an outside index quoted it back verbatim (2026-10-14). Falls back to that form, which
    ticket_evidence also recognises, when the title can't be read: an unreadable title never blocks the PR."""
    title = " ".join((_ticket_title(ticket_ref) or "").split())
    return f"{title} (#{ticket_ref.rpartition('#')[2]})" if title else f"Implement {ticket_ref}"


def _author_args() -> list[str]:
    """The owner authors a Mac pipeline commit. A box build (lib/box_build.py sets MARVIN_BOX_BUILD=1 in its VM) wrote
    the code in an untrusted VM as the bot, so it commits as the bot (GIT_AUTHOR_* from the VM), never as the owner."""
    return [] if os.environ.get("MARVIN_BOX_BUILD") == "1" else [f"--author={AUTHOR}"]


def _commit_and_push(worktree_path: Path, ticket_ref: str) -> str:
    branch = _current_branch(worktree_path)
    subprocess.run(["git", "add", "-A"], cwd=worktree_path, check=True)
    _leave_out_generated(worktree_path, ticket_ref)
    _format_dashboard_style(worktree_path)
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=worktree_path, check=True, capture_output=True, text=True,
    ).stdout
    if status.strip():
        subprocess.run(
            ["git", "commit", *_author_args(), "-m", _subject(ticket_ref), "-m", CO_AUTHOR],
            cwd=worktree_path, check=True, capture_output=True,
        )
    # A ticket sent back and re-dispatched is rebuilt from the current main under the SAME branch name, while
    # origin still holds the first attempt behind its open PR. That attempt is already preserved under
    # refs/rescue/ (sandbox_orchestration._preserve_prior_attempt), so replacing it is safe, and the lease
    # means we only replace the tip we last fetched, never someone else's newer push. Pipeline branches only.
    force = ["--force-with-lease"] if branch.startswith("pipeline/") else []
    pushed = subprocess.run(["git", "push", "-u", *force, "origin", branch], cwd=worktree_path, capture_output=True, text=True)
    if pushed.returncode != 0:  # keep git's own reason: a bare "exit status 128" hid a locked keychain through three attempts
        raise RuntimeError(f"git push of {branch} failed: {(pushed.stderr or pushed.stdout).strip()[-400:]}")
    return branch


def _format_comparison(comparison: dict) -> str:
    lines = [f"**Subsystem**: {comparison['subsystem']}", f"**Verdict**: {comparison['verdict']}", ""]
    lines.append("| Metric | Baseline | Current | Delta | Direction |")
    lines.append("|---|---|---|---|---|")
    for name, m in comparison.get("metrics", {}).items():
        lines.append(f"| {name} | {m['baseline']} | {m['current']} | {m['delta']:+} | {m['direction']} |")
    return "\n".join(lines)


def _format_test_results(test_results: dict | None) -> str:
    if not test_results or test_results.get("total") is None:
        return "Not available."
    text = (
        f"**Suite**: {test_results['suite']}\n"
        f"**Passed**: {test_results['passed']}\n"
        f"**Failed**: {test_results['failed']}\n"
        f"**Total**: {test_results['total']}"
    )
    if test_results.get("notes"):  # what the project's profile could NOT verify, so the PR never over-claims
        text += f"\n\n{test_results['notes']}"
    return text


def _image_url(path: str, repo: str | None, ref: str | None) -> str:
    """A PR description can't show a repo-relative image (#374), so point at the pushed file, pinned by full commit SHA
    on the raw host (#735): a branch link turns into whatever is newest ("old photos"), and blob/...?raw=true is a 404
    for a private repo in the dashboard."""
    if not repo or not ref or path.startswith(("http://", "https://")):
        return path
    from urllib.parse import quote
    return f"https://raw.githubusercontent.com/{repo}/{quote(ref, safe='')}/{quote(path, safe='/')}"


def _head_sha(repo: str | None, branch: str) -> str | None:
    """The pushed branch's commit, so images are pinned to exactly what was reviewed."""
    if not repo:
        return None
    from urllib.parse import quote
    try:
        r = subprocess.run(["gh", "api", f"repos/{repo}/commits/{quote(branch, safe='')}", "-q", ".sha"],
                           check=True, capture_output=True, text=True)
        sha = r.stdout.strip()
        return sha if re.fullmatch(r"[0-9a-f]{40}", sha) else None
    except (subprocess.CalledProcessError, OSError):
        return None


def _format_dev_evidence(dev_evidence: dict | None, repo: str | None = None, ref: str | None = None) -> str:
    if not dev_evidence:
        return "Not available."
    if dev_evidence.get("na"):
        return f"N/A — {dev_evidence.get('reason', 'no UI')}"
    if dev_evidence.get("error"):
        return f"⚠ **Screenshot missing: the UI change is not verified in a running app.** {dev_evidence['error']}"
    description = dev_evidence.get("description", "")
    shots = dev_evidence.get("screenshots")
    if shots:
        images = "\n\n".join(f"![{s.get('caption', 'Screenshot')}]({_image_url(s['path'], repo, ref)})" for s in shots)
        return f"{description}\n\n{images}".strip()
    screenshot = _image_url(dev_evidence.get("screenshot_path", ""), repo, ref)
    return f"![Screenshot]({screenshot})\n\n{description}".strip()


def _format_code_review(review: dict | None) -> str:
    """The build loop's review result (sandbox_orchestration): must-fix findings never reach a PR, so this is
    either passed (with any notes) or a plain warning that it didn't run."""
    if not review or review.get("clean") is None:
        why = (review or {}).get("error", "no review result was recorded")
        return f"⚠ **Not reviewed: the code review did not run** ({why}). Read the diff before approving."
    text = "Passed: no must-fix issues."
    if review.get("notes"):
        text += "\n\nNotes (not blocking):\n" + "\n".join(f"- {n}" for n in review["notes"])
    return text


def review_blocked_findings(execution_result: dict) -> list[str]:
    """The must-fix findings of a build whose ONLY remaining blocker is code review, else []. A build like that used to
    be thrown away after 3 rounds (Gil, 2026-12-02: 16 such failures in one night, each about 6 h of machine time);
    now it becomes a draft PR. With no finding to show there is nothing to finish from, so it stays a failure."""
    comparison = execution_result.get("final_comparison") or {}
    if execution_result.get("passing") or comparison.get("verdict") != REVIEW_BLOCKED:
        return []
    return [str(f).strip() for f in comparison.get("fix_these") or [] if str(f).strip()]


_FINDINGS_BLOCK = re.compile(r"<!-- marvin:review-findings(?: rounds=(\S*))? -->(.*?)<!-- /marvin:review-findings -->", re.DOTALL)
# Drafts raised before the block existed (2026-12-03/04, ~30 of them) carry only the visible list under this sentence.
_LEGACY_LEAD = "Fix these on this branch, then mark the PR ready:"


def _bullets(text: str) -> list[str]:
    return [line.strip()[2:].strip() for line in text.splitlines() if line.strip().startswith("- ") and line.strip()[2:].strip()]


def parse_open_findings(pr_body: str) -> list[str]:
    """The must-fix findings a review-held draft lists, in order. Reads the marked block, else the list a draft raised
    before the block existed shows under its lead sentence (the bullets right after it, up to the first other line).
    Nothing recognisable: [] (the caller parks it to a person rather than guess)."""
    if not pr_body:
        return []
    m = _FINDINGS_BLOCK.search(pr_body)
    if m:
        return _bullets(m.group(2))
    at = pr_body.find(_LEGACY_LEAD)
    if at < 0:
        return []
    found: list[str] = []
    for line in pr_body[at + len(_LEGACY_LEAD):].splitlines():
        stripped = line.strip()
        if stripped.startswith("- ") and stripped[2:].strip():
            found.append(stripped[2:].strip())
        elif stripped or found:
            break
    return found


def review_rounds(pr_body: str) -> int:
    """How many finishing rounds a review-held draft has had (the block's `rounds=`). A draft from before rounds were
    counted, or a junk value, is 0."""
    m = _FINDINGS_BLOCK.search(pr_body or "")
    try:
        return max(0, int(m.group(1))) if m and m.group(1) else 0
    except ValueError:
        return 0


def approved_look_rounds(pr_body: str) -> int:
    """How many build rounds an approved-look draft has had (the marker's `rounds=`). A draft from before rounds were
    counted, or a junk value, is 0."""
    m = re.search(r"<!-- marvin:approved-look(?: rounds=(\d+))? -->", pr_body or "")
    try:
        return max(0, int(m.group(1))) if m and m.group(1) else 0
    except (ValueError, AttributeError):
        return 0


def _format_open_findings(findings: list[str], rounds: int = 0) -> str:
    """The visible list IS the machine-readable block (markers around it, invisible on GitHub), so each finding shows
    once. `rounds` counts finishing rounds for the cap (run_ticket.REVIEW_ROUND_CAP)."""
    listed = "\n".join(f"- {f}" for f in findings)
    return ("⚠ **Not ready to merge: code review left must-fix findings the builder could not clear in its rounds.** "
            f"The tests and metrics passed. {_LEGACY_LEAD}\n\n"
            f"<!-- marvin:review-findings rounds={int(rounds)} -->\n{listed}\n<!-- /marvin:review-findings -->")


def _format_approved_look_feedback(rounds: int = 0) -> str:
    """The machine-readable round marker for an approved-look draft PR, counting build iterations."""
    return f"<!-- marvin:approved-look rounds={int(rounds)} -->"


_MOCKUP_MARKER = re.compile(r"<!--\s*marvin:mockup\s+[^\s>]+\s*-->", re.I)
_APPROVED_LOOK_MARKER = re.compile(r"<!-- marvin:approved-look(?: rounds=\d+)? -->")


def _decisions_section(body: str) -> str | None:
    """The body's Decisions section (its heading, the marker and the questions with their ticks), or None. It runs to
    the next # or ## heading, as docs/agents/decisions-format.md defines it."""
    lines = (body or "").splitlines()
    for i, line in enumerate(lines):
        if "<!-- marvin:decisions -->" in line:
            start = i - 1 if i > 0 and re.match(r"#{1,2}\s", lines[i - 1]) else i
            end = next((j for j in range(i + 1, len(lines)) if re.match(r"#{1,2}\s", lines[j])), len(lines))
            return "\n".join(lines[start:end]).rstrip()
    return None


def _carry_design_blocks(old_body: str, new_body: str) -> str:
    """A re-raise replaces the PR body; the design draft's own blocks must survive it (#1666 review): its mock-up
    markers (pr.mockups, the webhook's mock-up detection) and its Decisions section with the owner's ticks. Nothing
    else of the old body is kept, and a block already in the new body is not added twice."""
    carry = [m for m in dict.fromkeys(_MOCKUP_MARKER.findall(old_body or "")) if m not in (new_body or "")]
    decisions = _decisions_section(old_body)
    if decisions and "<!-- marvin:decisions -->" not in (new_body or ""):
        carry.append(decisions)
    return (new_body or "").rstrip() + ("\n\n" + "\n\n".join(carry) + "\n" if carry else "")


def _current_body(url: str) -> str:
    """The PR's body now, or "" when GitHub can't say (then nothing is carried, as before)."""
    try:
        r = subprocess.run(["gh", "pr", "view", url, "--json", "body"], capture_output=True, text=True, timeout=15, check=False)
        return json.loads(r.stdout).get("body") or "" if getattr(r, "returncode", 1) == 0 else ""
    except (subprocess.SubprocessError, ValueError, TypeError, AttributeError):
        return ""


def record_approved_look_round(pr_url: str, body: str, rounds: int) -> bool:
    """Count a build round on an approved-look draft that raised nothing (#1666 review): the branch couldn't be used or
    the run failed before any comparison. Without it the marker never advances and the round cap never fires. Rewrites
    only the marker; True when GitHub took the edit."""
    marker = _format_approved_look_feedback(rounds)
    new = _APPROVED_LOOK_MARKER.sub(marker, body or "", count=1) if _APPROVED_LOOK_MARKER.search(body or "") \
        else (body or "").rstrip() + "\n\n" + marker + "\n"
    r = subprocess.run(["gh", "pr", "edit", pr_url, "--body", new], capture_output=True, text=True, check=False)
    return getattr(r, "returncode", 1) == 0


def _format_device() -> str:
    """Stamp the machine that raised this PR, identified by stable hardware UUID. Catches failures
    (e.g. ~/.claude permission issues in sandboxed/headless runs) and falls back, rather than
    letting a dependency's failure block PR-raising."""
    try:
        return machine_profile.registry_id()
    except Exception:  # noqa: BLE001
        return "unknown-machine"


def _repo_of(ticket_ref: str) -> str | None:
    """'G-Eskayo/clarity-captions#7' -> 'G-Eskayo/clarity-captions'. gh must be told which repo: the
    process's own directory is not a reliable stand-in once more than one project is in play."""
    return ticket_ref.rsplit("#", 1)[0] if "/" in ticket_ref and "#" in ticket_ref else None


def _pr_body(link: str, intro: str, ticket_ref: str, branch: str, comparison: dict, test_results: dict | None,
             dev_evidence: dict | None, review_text: str) -> str:
    head = _head_sha(_repo_of(ticket_ref), branch) if dev_evidence and not dev_evidence.get("na") else None
    return (
        f"{link}\n\n"
        f"{intro}\n\n"
        f"## Device\n\n"
        f"{_format_device()}\n\n"
        f"## Metrics Comparison\n\n"
        f"{_format_comparison(comparison)}\n\n"
        f"## Test Results\n\n"
        f"{_format_test_results(test_results)}\n\n"
        f"## Dev Environment Evidence\n\n"
        f"{_format_dev_evidence(dev_evidence, _repo_of(ticket_ref), head)}\n\n"
        f"## Code Review\n\n"
        f"{review_text}"
    )


def _default_open_pr(
    ticket_ref: str,
    branch: str,
    comparison: dict,
    test_results: dict | None = None,
    dev_evidence: dict | None = None,
    base_branch: str = "main",
) -> str:
    body = _pr_body(f"Closes {ticket_ref}", "Autonomously implemented and verified by the MR pipeline.", ticket_ref,
                    branch, comparison, test_results, dev_evidence, _format_code_review(comparison.get("code_review")))
    repo = _repo_of(ticket_ref)
    repo_args = ["--repo", repo] if repo else []
    try:
        result = subprocess.run(
            ["gh", "pr", "create", *repo_args, "--title", _subject(ticket_ref), "--body", body,
             "--base", base_branch, "--head", branch],
            check=True, capture_output=True, text=True,
        )
        return result.stdout.strip()
    except subprocess.CalledProcessError as e:
        if "already exists" not in (e.stderr or ""):
            raise
    # A re-engaged ticket's earlier PR is still open on this branch and the push above already updated it:
    # refresh its description with the new results instead of opening a duplicate.
    # Try to fetch draft status and URL; if it fails, fall back to old behavior.
    is_draft = False
    url = None
    try:
        pr_view = subprocess.run(["gh", "pr", "view", branch, *repo_args, "--json", "isDraft,url"],
                                capture_output=True, text=True, timeout=10, check=False)
        if pr_view.returncode == 0:
            try:
                pr_data = json.loads(pr_view.stdout)
                is_draft = pr_data.get("isDraft", False)
                url = pr_data.get("url")
            except (json.JSONDecodeError, ValueError):
                pass
    except subprocess.TimeoutExpired:
        # Timeout trying to fetch PR data; fall back
        pass

    if url is None:
        # Couldn't get URL from the combined fetch; try a simple fetch
        try:
            url_check = subprocess.run(["gh", "pr", "view", branch, *repo_args, "--json", "url", "-q", ".url"],
                                      capture_output=True, text=True, timeout=10, check=True)
            url = url_check.stdout.strip()
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            raise RuntimeError(f"Could not fetch URL for PR on branch {branch}")

    # If this is a draft PR from review-findings or approved-look, mark it ready and remove the label
    if is_draft:
        try:
            subprocess.run(["gh", "pr", "ready", url], capture_output=True, text=True, timeout=10, check=False)
        except subprocess.TimeoutExpired:
            # Timeout marking ready, but proceed anyway
            pass
        issue_number = ticket_ref.rsplit("#", 1)[-1]
        # Remove review-findings label from the PR and issue (if present)
        subprocess.run(["gh", "pr", "edit", url, "--remove-label", REVIEW_FINDINGS_LABEL], capture_output=True, text=True, check=False)
        subprocess.run(["gh", "issue", "edit", issue_number, *repo_args, "--remove-label", REVIEW_FINDINGS_LABEL], capture_output=True, text=True, check=False)
        # Remove approved-look label from the PR and issue (if present)
        subprocess.run(["gh", "pr", "edit", url, "--remove-label", APPROVED_LOOK_LABEL], capture_output=True, text=True, check=False)
        subprocess.run(["gh", "issue", "edit", issue_number, *repo_args, "--remove-label", APPROVED_LOOK_LABEL], capture_output=True, text=True, check=False)

    body = _carry_design_blocks(_current_body(url), body)   # a design draft's mock-ups and Decisions survive (#1666)
    subprocess.run(["gh", "pr", "edit", url, "--title", _subject(ticket_ref), "--body", body], check=True, capture_output=True, text=True)
    subprocess.run(["gh", "pr", "comment", url, "--body",
                    "Reworked after being sent back: rebuilt on the current base branch and re-verified. The results above are the new ones."],
                   check=True, capture_output=True, text=True)
    return url


def _default_open_draft_pr(ticket_ref: str, branch: str, comparison: dict, findings: list[str],
                           test_results: dict | None = None, dev_evidence: dict | None = None,
                           base_branch: str = "main") -> str:
    """A draft PR for a review-blocked build. "Part of", not "Closes": the ticket stays open until the finished PR
    merges. GitHub refuses to merge a draft, and pr_order skips drafts, so it can't land or hold up another PR."""
    body = _pr_body(f"Part of {ticket_ref}",
                    "Built by the MR pipeline: tests and metrics passed, code review did not. Draft until the findings "
                    "below are fixed.", ticket_ref, branch, comparison, test_results, dev_evidence,
                    _format_open_findings(findings, rounds=int((comparison or {}).get("review_rounds") or 0)))
    repo = _repo_of(ticket_ref)
    repo_args = ["--repo", repo] if repo else []
    try:
        url = subprocess.run(
            ["gh", "pr", "create", *repo_args, "--draft", "--title", _subject(ticket_ref), "--body", body,
             "--base", base_branch, "--head", branch],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
    except subprocess.CalledProcessError as e:
        if "already exists" not in (e.stderr or ""):
            raise
        url = subprocess.run(["gh", "pr", "view", branch, *repo_args, "--json", "url", "-q", ".url"],
                             check=True, capture_output=True, text=True).stdout.strip()
        subprocess.run(["gh", "pr", "edit", url, "--title", _subject(ticket_ref), "--body", body],
                       check=True, capture_output=True, text=True)
        # An earlier ready PR on this branch now carries unfinished work: back to draft so it can't be merged.
        subprocess.run(["gh", "pr", "ready", url, "--undo"], capture_output=True, text=True)
    _add_label(["pr", "edit", url], REVIEW_FINDINGS_LABEL, repo)
    return url


def _default_open_approved_look_draft_pr(ticket_ref: str, branch: str, comparison: dict,
                                         test_results: dict | None = None, dev_evidence: dict | None = None,
                                         base_branch: str = "main") -> str:
    """A draft PR for an approved-look build (design has been approved, now building the real implementation).
    "Part of", not "Closes": the ticket stays open until the finished PR merges. The PR body carries a round marker
    so the pipeline counts how many iterations have been tried."""
    rounds = int((comparison or {}).get("approved_look_round") or 0)
    body = _pr_body(f"Part of {ticket_ref}",
                    "Built by the MR pipeline from an approved design. The implementation is being built on this draft branch.",
                    ticket_ref, branch, comparison, test_results, dev_evidence,
                    _format_approved_look_feedback(rounds=rounds))
    repo = _repo_of(ticket_ref)
    repo_args = ["--repo", repo] if repo else []
    try:
        url = subprocess.run(
            ["gh", "pr", "create", *repo_args, "--draft", "--title", _subject(ticket_ref), "--body", body,
             "--base", base_branch, "--head", branch],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
    except subprocess.CalledProcessError as e:
        if "already exists" not in (e.stderr or ""):
            raise
        url = subprocess.run(["gh", "pr", "view", branch, *repo_args, "--json", "url", "-q", ".url"],
                             check=True, capture_output=True, text=True).stdout.strip()
        body = _carry_design_blocks(_current_body(url), body)
        subprocess.run(["gh", "pr", "edit", url, "--title", _subject(ticket_ref), "--body", body],
                       check=True, capture_output=True, text=True)
        # An earlier ready PR on this branch now carries unfinished work: back to draft so it can't be merged.
        subprocess.run(["gh", "pr", "ready", url, "--undo"], capture_output=True, text=True)
    _add_label(["pr", "edit", url], APPROVED_LOOK_LABEL, repo)
    return url


def _clear_approved_look(ticket_ref: str, pr_url: str) -> None:
    """A finished approved-look build: the ticket and its PR drop the label, so the scan dispatches no further round.
    Best effort, like the other label edits: the PR is raised either way."""
    repo = _repo_of(ticket_ref)
    repo_args = ["--repo", repo] if repo else []
    n = ticket_ref.rsplit("#", 1)[-1]
    subprocess.run(["gh", "issue", "edit", n, *repo_args, "--remove-label", APPROVED_LOOK_LABEL], capture_output=True, text=True, check=False)
    subprocess.run(["gh", "pr", "edit", pr_url, "--remove-label", APPROVED_LOOK_LABEL], capture_output=True, text=True, check=False)


def _add_label(target: list[str], label: str, repo: str | None) -> None:
    """Best effort: create the label once if the repo lacks it. A label is for the board; it never fails the raise."""
    repo_args = ["--repo", repo] if repo else []
    added = subprocess.run(["gh", *target, *repo_args, "--add-label", label], capture_output=True, text=True)
    if getattr(added, "returncode", 0) != 0 and "not found" in (getattr(added, "stderr", "") or ""):
        subprocess.run(["gh", "label", "create", label, *repo_args, "--color", "fbca04",
                        "--description", "Built and tested; code review findings still open"], capture_output=True, text=True)
        subprocess.run(["gh", *target, *repo_args, "--add-label", label], capture_output=True, text=True)


def _default_comment_draft_on_ticket(ticket_ref: str, pr_url: str, findings: list[str]) -> None:
    issue_number = ticket_ref.rsplit("#", 1)[-1]
    repo = _repo_of(ticket_ref)
    subprocess.run(
        ["gh", "issue", "comment", issue_number, *(["--repo", repo] if repo else []), "--body",
         f"Built and tested, but code review left {len(findings)} must-fix finding(s) the builder could not clear. "
         f"The work is kept as a draft PR, with the findings listed, to finish rather than rebuild: {pr_url}"],
        capture_output=True,
    )
    _add_label(["issue", "edit", issue_number], REVIEW_FINDINGS_LABEL, repo)


def _default_comment_on_ticket(ticket_ref: str, pr_url: str) -> None:
    issue_number = ticket_ref.rsplit("#", 1)[-1]
    repo = _repo_of(ticket_ref)
    subprocess.run(
        ["gh", "issue", "comment", issue_number, *(["--repo", repo] if repo else []), "--body",
         f"Verification passed. Pull request raised: {pr_url}"],
        check=True, capture_output=True,
    )
    # A reworked ticket was tagged needs-reengagement when it was sent back; it has a fresh PR now, so the
    # board should stop calling it "sent back". A draft-PR round may have added review-findings or approved-look; remove them too.
    # Best effort: the labels may not be there.
    subprocess.run(["gh", "issue", "edit", issue_number, *(["--repo", repo] if repo else []),
                    "--remove-label", "needs-reengagement", "--remove-label", REVIEW_FINDINGS_LABEL, "--remove-label", APPROVED_LOOK_LABEL], capture_output=True)


def _post_fit_check(ticket_ref: str, worktree_path, pr_url: str) -> None:
    """North-star fit check as a PR comment (marvin#276). Best effort: it informs review, it never blocks a PR."""
    try:
        import fit_check
        fit_check.post(ticket_ref, Path(worktree_path), pr_url)
    except Exception as exc:  # noqa: BLE001
        print(f"[mr_raiser] fit check skipped for {ticket_ref}: {exc}", file=sys.stderr)


_default_fit_check = _post_fit_check


def _post_bench_check(ticket_ref: str, worktree_path, pr_url: str) -> None:
    """Automatic benchmark triggering (ADR 0086). Best effort: fires off async work if bench-relevant paths changed."""
    try:
        import bench_trigger
        bench_trigger.submit(ticket_ref, Path(worktree_path), pr_url)
    except Exception as exc:  # noqa: BLE001
        print(f"[mr_raiser] bench check skipped for {ticket_ref}: {exc}", file=sys.stderr)


_default_bench_check = _post_bench_check


def raise_mr(
    ticket_ref: str,
    execution_result: dict,
    test_results: dict | None = None,
    dev_evidence: dict | None = None,
    open_pr: Callable[[str, str, dict, dict | None, dict | None], str] | None = None,
    comment_on_ticket: Callable[[str, str], None] | None = None,
    notify: Callable[[str, str], dict] | None = None,
    fit_check: Callable[[str, object, str], None] | None = None,
    bench_check: Callable[[str, object, str], None] | None = None,
    open_draft_pr: Callable[..., str] | None = None,
    comment_draft_on_ticket: Callable[[str, str, list], None] | None = None,
) -> dict:
    """Given sandbox_orchestration.execute_ticket's result, raise a PR only
    if verification passed. `test_results` and `dev_evidence` are
    caller-supplied (e.g. from evidence_capture.capture_test_results /
    capture_dev_evidence against the same worktree execute_ticket already
    produced) -- this function only formats them into the PR body, it
    doesn't run tests or drive an app itself. If `dev_evidence` carries a
    screenshot file inside the worktree, it must already be written to
    disk before this call, since it's committed as part of the same
    `git add -A` this function makes. Returns
    {"raised", "pr_url", "reason"}."""
    findings = review_blocked_findings(execution_result)
    approved_look_build = "approved_look_round" in (execution_result.get("final_comparison") or {})
    # An approved-look build that passed is finished: it goes through the ready-PR path below, never another draft
    # round (#1666 review: every build, passing or not, used to open a draft, so none could ever become ready).
    is_approved_look = approved_look_build and not execution_result.get("passing")
    if findings or is_approved_look:
        branch = _commit_and_push(execution_result["worktree_path"], ticket_ref)
        if is_approved_look:
            # Approved-look build: use the new draft function that includes the round marker
            pr_url = _default_open_approved_look_draft_pr(ticket_ref, branch, execution_result["final_comparison"],
                                                         test_results, dev_evidence)
            (comment_draft_on_ticket or _default_comment_draft_on_ticket)(ticket_ref, pr_url, [])
            return {"raised": True, "pr_url": pr_url, "draft": True,
                    "reason": execution_result.get("explanation") or "approved-look build in progress"}
        else:
            # Review-findings draft: code review found must-fix issues
            pr_url = (open_draft_pr or _default_open_draft_pr)(ticket_ref, branch, execution_result["final_comparison"],
                                                              findings, test_results, dev_evidence)
            (comment_draft_on_ticket or _default_comment_draft_on_ticket)(ticket_ref, pr_url, findings)
            return {"raised": True, "pr_url": pr_url, "draft": True,
                    "reason": execution_result.get("explanation") or REVIEW_BLOCKED}
    if not execution_result["passing"]:
        return {
            "raised": False,
            "pr_url": None,
            "reason": execution_result.get("explanation") or "verification did not pass",
        }

    open_pr = open_pr or _default_open_pr
    comment_on_ticket = comment_on_ticket or _default_comment_on_ticket
    notify = notify or _default_notify_mr_ready

    worktree_path = execution_result["worktree_path"]
    branch = _commit_and_push(worktree_path, ticket_ref)

    pr_url = open_pr(ticket_ref, branch, execution_result["final_comparison"], test_results, dev_evidence)
    if approved_look_build:
        _clear_approved_look(ticket_ref, pr_url)
    comment_on_ticket(ticket_ref, pr_url)
    (fit_check or _default_fit_check)(ticket_ref, worktree_path, pr_url)
    (bench_check or _default_bench_check)(ticket_ref, worktree_path, pr_url)
    notify(ticket_ref, pr_url)

    return {"raised": True, "pr_url": pr_url, "reason": None}
