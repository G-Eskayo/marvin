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


def _format_open_findings(findings: list[str]) -> str:
    return ("⚠ **Not ready to merge: code review left must-fix findings the builder could not clear in its rounds.** "
            "The tests and metrics passed. Fix these on this branch, then mark the PR ready:\n\n"
            + "\n".join(f"- {f}" for f in findings))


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
    url = subprocess.run(["gh", "pr", "view", branch, *repo_args, "--json", "url", "-q", ".url"],
                         check=True, capture_output=True, text=True).stdout.strip()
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
                    _format_open_findings(findings))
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


def parse_open_findings(pr_body: str) -> list[str] | None:
    """Extract the must-fix findings from a draft PR body formatted by _format_open_findings.
    Returns [] / None if the format is not recognized (unparseable signal)."""
    if not isinstance(pr_body, str):
        return None
    # Look for the Code Review section with the "⚠ **Not ready" marker
    if "⚠ **Not ready to merge: code review left must-fix findings" not in pr_body:
        return None
    # Extract findings between the marker and the next section
    lines = pr_body.split("\n")
    findings = []
    in_findings = False
    for line in lines:
        if "⚠ **Not ready to merge: code review left must-fix findings" in line:
            in_findings = True
            continue
        if in_findings:
            if line.startswith("- "):
                finding = line[2:].strip()
                if finding:
                    findings.append(finding)
            elif line.startswith("#") or line.startswith("##"):
                break
    return findings if findings else None


def finish_draft_pr(pr_url: str, ticket_ref: str, comparison: dict,
                   test_results: dict | None = None, dev_evidence: dict | None = None,
                   base_branch: str = "main") -> None:
    """Finalize a draft PR: swap 'Part of' to 'Closes', rewrite body, convert to ready,
    remove review-findings label, and merge."""
    repo = _repo_of(ticket_ref)
    repo_args = ["--repo", repo] if repo else []

    # Get the branch name from the PR (we need this for the body which includes branch info)
    branch_proc = subprocess.run(
        ["gh", "pr", "view", pr_url, *repo_args, "--json", "headRefName", "-q", ".headRefName"],
        capture_output=True, text=True, check=True
    )
    branch = branch_proc.stdout.strip()

    # Rewrite PR body: "Part of" -> "Closes" and replace findings section with normal code review
    body = _pr_body(f"Closes {ticket_ref}", "Autonomously implemented and verified by the MR pipeline.", ticket_ref,
                   branch, comparison, test_results, dev_evidence, _format_code_review(comparison.get("code_review")))

    # Edit PR with new body (still draft)
    edit_result = subprocess.run(
        ["gh", "pr", "edit", pr_url, *repo_args, "--body", body],
        capture_output=True, text=True
    )
    if edit_result.returncode != 0:
        raise RuntimeError(f"Failed to edit PR body: {edit_result.stderr}")

    # Convert to ready (undo draft)
    ready_result = subprocess.run(
        ["gh", "pr", "ready", pr_url],
        capture_output=True, text=True
    )
    if ready_result.returncode != 0:
        raise RuntimeError(f"Failed to mark PR ready: {ready_result.stderr}")

    # Remove the review-findings label
    label_result = subprocess.run(
        ["gh", "pr", "edit", pr_url, *repo_args, "--remove-label", REVIEW_FINDINGS_LABEL],
        capture_output=True, text=True
    )
    if label_result.returncode != 0:
        raise RuntimeError(f"Failed to remove review-findings label: {label_result.stderr}")

    # Post a comment about completion
    subprocess.run(
        ["gh", "pr", "comment", pr_url, "--body",
         "Findings fixed and verified. Merging now."],
        capture_output=True, text=True
    )

    # Merge the PR
    merge_result = subprocess.run(
        ["gh", "pr", "merge", pr_url, "--auto", "--squash"],
        capture_output=True, text=True
    )
    if merge_result.returncode != 0:
        raise RuntimeError(f"Failed to merge PR: {merge_result.stderr}")


def update_draft_findings(pr_url: str, ticket_ref: str, findings: list[str]) -> None:
    """Update a draft PR with new findings, keeping it in draft status and preserving the full PR body."""
    repo = _repo_of(ticket_ref)
    repo_args = ["--repo", repo] if repo else []

    # Fetch the full PR body first so we can preserve everything except the findings section
    pr_data_result = subprocess.run(
        ["gh", "pr", "view", pr_url, *repo_args, "--json", "body,headRefName", "-q", "."],
        capture_output=True, text=True, check=True
    )
    pr_data = json.loads(pr_data_result.stdout)
    old_body = pr_data.get("body", "")

    # Find and replace the findings section while preserving everything else
    # The findings section starts with "⚠ **Not ready to merge" and goes until the next ## header or end
    import re
    findings_pattern = r"⚠ \*\*Not ready to merge[^#]*(?:##|$)"
    findings_text = _format_open_findings(findings)

    # If old body has findings section, replace it; otherwise append
    if re.search(findings_pattern, old_body):
        new_body = re.sub(findings_pattern, findings_text + "\n\n", old_body)
    else:
        # Insert before ## Code Review or at the end
        if "\n## Code Review" in old_body:
            new_body = old_body.replace("\n## Code Review", "\n" + findings_text + "\n\n## Code Review")
        else:
            new_body = old_body.rstrip() + "\n\n" + findings_text

    # Edit PR to update findings section (stays draft, preserves rest of body)
    result = subprocess.run(
        ["gh", "pr", "edit", pr_url, *repo_args, "--body", new_body],
        capture_output=True, text=True
    )
    if result.returncode != 0:
        raise RuntimeError(f"Failed to update PR findings: {result.stderr}")

    # Post comment about remaining work
    subprocess.run(
        ["gh", "pr", "comment", pr_url, "--body",
         f"Re-verified with {len(findings)} remaining finding(s) to fix."],
        capture_output=True, text=True
    )

    # Keep review-findings label (don't remove it - still a draft)


def _default_comment_on_ticket(ticket_ref: str, pr_url: str) -> None:
    issue_number = ticket_ref.rsplit("#", 1)[-1]
    repo = _repo_of(ticket_ref)
    subprocess.run(
        ["gh", "issue", "comment", issue_number, *(["--repo", repo] if repo else []), "--body",
         f"Verification passed. Pull request raised: {pr_url}"],
        check=True, capture_output=True,
    )
    # A reworked ticket was tagged needs-reengagement when it was sent back; it has a fresh PR now, so the
    # board should stop calling it "sent back". Best effort: the label may not be there.
    subprocess.run(["gh", "issue", "edit", issue_number, *(["--repo", repo] if repo else []),
                    "--remove-label", "needs-reengagement"], capture_output=True)


def _post_fit_check(ticket_ref: str, worktree_path, pr_url: str) -> None:
    """North-star fit check as a PR comment (marvin#276). Best effort: it informs review, it never blocks a PR."""
    try:
        import fit_check
        fit_check.post(ticket_ref, Path(worktree_path), pr_url)
    except Exception as exc:  # noqa: BLE001
        print(f"[mr_raiser] fit check skipped for {ticket_ref}: {exc}", file=sys.stderr)


_default_fit_check = _post_fit_check


def raise_mr(
    ticket_ref: str,
    execution_result: dict,
    test_results: dict | None = None,
    dev_evidence: dict | None = None,
    open_pr: Callable[[str, str, dict, dict | None, dict | None], str] | None = None,
    comment_on_ticket: Callable[[str, str], None] | None = None,
    notify: Callable[[str, str], dict] | None = None,
    fit_check: Callable[[str, object, str], None] | None = None,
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
    if findings:
        branch = _commit_and_push(execution_result["worktree_path"], ticket_ref)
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
    comment_on_ticket(ticket_ref, pr_url)
    (fit_check or _default_fit_check)(ticket_ref, worktree_path, pr_url)
    notify(ticket_ref, pr_url)

    return {"raised": True, "pr_url": pr_url, "reason": None}
