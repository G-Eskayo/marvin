I have enough grounding now. Here's the plan.

## North-star fit

No code in this `marvin` repo needs to change for ticket #840's remaining scope. Reused before adding anything: `lib/portfolio_content.py:findings_for_evaluation()`/`evaluate()` (ADR 0051) and `lib/portfolio_eval.py:check_overflow()` (viewport checks already parametrized over `templates/design-rules.json`'s `"viewports"` list, ADR 0038) for the evaluator pass; `lib/portfolio_longform.py` author/rollback and `portfolio_sync_dev.py` for authoring; the `portfolio-page` skill's own documented "Privacy pass, always" step (manual blur + look, already a reused pattern) for AC #2, instead of new code.

I checked the ticket's own fit claims against the repo and corrected two:

1. **The "alt/src regex bug" in `lib/portfolio_content.py` does not exist in current `main`.** I read the file (lines 104-111): `check_media_markup` already uses `[^"']*`/`[^"']+`, not the buggy `(["\'])(.+?)\1` backreference pattern the 2026-11-25 review flagged. I traced the bug to `git show 10409500` — a cleanup-sweep backup of an abandoned worktree (`backup/pipeline/g-eskayo/marvin#840-20261130`) that added a new `check_privacy()` function using that exact broken pattern. It never merged (3 failed code-review iterations) and was swept aside. There is nothing to fix here; re-fixing a bug that isn't present would be wasted work.
2. **The four "unsupported claims" aren't on the live, merged page.** `gh pr diff 19 --repo G-Eskayo/portfolio-website-updater` (merged 2026-11-09, "Part of #840") contains none of the four flagged phrases. All four trace to `docs/design/marvin-content.json` in that same abandoned backup commit — draft content from the attempt that got "must-fix" review 2026-11-25/26, which (per Gil's 2026-12-03 comment, "the page lives in the WordPress DB") was apparently authored onto the dev site's live WordPress before being abandoned. So this is real, live cleanup work, just not a marvin-repo diff.

Everything this ticket still needs — fixing/removing the 4 claims, swapping October screenshots for current ones, rerunning the evaluator at 860/1440px — lives in `G-Eskayo/portfolio-website-updater`'s content and WordPress dev-site DB on the mac-mini. I confirmed `~/Developer/portfolio-website-updater` (the skill's documented path, `project_catalog.portfolio_repo_path()` default) does not exist on this worktree's host. **This marvin-repo worktree cannot execute any of the remaining work** — this is the exact structural mismatch the prior abandoned attempt already flagged in its own `pr-location` decision (never answered), and it is very likely why all three prior automated iterations failed: the dispatch kept trying to force a marvin-repo diff onto a task whose deliverable lives elsewhere.

I verified each of the four flagged claims against the code rather than guessing:
- *"MARVIN picks the machine with the most headroom"* — overstated. `lib/scanner_role.py:6` and ADR 0013 say dispatch "picks any live, idle machine" by liveness + current load, not strictly "most headroom." North star 5 states headroom-aware dispatch as the *goal*, not shipped behavior. Per the ticket's own rule ("a claim with no source is removed"), this should be cut or rephrased to the actual selection logic.
- *Seal Speak "MARVIN … picks the best engine per scenario"* — false attribution. `grep -i "best engine\|select_engine"` across `lib/` returns nothing; engine choice is documented in memory as a Seal Speak app design rule, not a MARVIN capability. Remove/reattribute.
- *Research Colony "running experiments"* — false. `skills/research-colony/SKILL.md` describes fetch → correlate → synthesize-digest; there is no experiment-running step. Remove or replace with what it actually does.
- *"Playwright testing on real UIs"* — likely true, just needs a citation. Real Playwright-driven UI tests exist: `dashboard/test/{cdp_capture,portfolio,screenshot_capture}.test.js` plus 3 files under `lib/tests/`. Fix by citing these rather than cutting the claim.

This leaves the user (Gil) more capable only once promoted — the ticket already keeps that judgment call with him ("promotion to production stays Gil's manual step").

## Verification (no new unit tests — no code changes land in this repo)

Mapped from "How we'll try to break it" plus the standard misuse list, as checks to run during authoring on the dev host, not as pytest cases:

1. **Each claim traced to its source** — for the 4 flagged phrases: either find a real code/doc source and rewrite accurately (as above), or cut entirely. No claim ships without a trace line in a fact log.
2. **Images checked for private data** — every new/replacement screenshot gets the skill's manual blur pass (phone, email, paths, hostnames, IPs) and a human look at the *blurred result* before upload. This is the real risk surface (pixels), which no HTML-text regex (like the abandoned `check_privacy()`) would have caught anyway — don't rebuild that function.
3. **Narrow layout checked on the Mini** — run `portfolio_eval.py` with `templates/design-rules.json`'s `"viewports"` including 860 and 1440 (add 860 if missing); `check_overflow()` must report zero `page-overflow` findings at both widths on the MARVIN page.
4. **Dependency failing** — WordPress/Docker/wp-cli down during `--author`: must fail closed, pre-existing page untouched (already true per `portfolio_longform.py`'s backup-before-write order).
5. **Stale state / person's mistake** — the page is already long-form (rebuilt by PR #19); must `--rollback` before `--author`, never `--author` straight onto it, and never re-run `--author` without first checking the live page for the abandoned attempt's leftover draft content.
6. **Repeats** — running `portfolio_sync_dev.py` twice back to back doesn't duplicate sections or figures.
7. **Bad/empty input** — a cut claim leaves no dangling reference (broken link, orphaned figure) in the section it came from.

## Decisions
<!-- marvin:decisions -->
### host: Where does the remaining work for #840 get executed?
- [ ] A: Redispatch #840 so the next attempt's worktree runs on/reaches the mac-mini, and opens the real content fix as a PR in `G-Eskayo/portfolio-website-updater` ("Part of G-Eskayo/marvin#840"), matching PR #19's precedent
- [ ] B: Gil does the three remaining items by hand on the dev site and closes #840 himself
- [ ] C: Keep dispatching from a marvin-repo-only worktree (not recommended — this is the same mismatch behind all three prior failed iterations; nothing here is reachable without mac-mini access)

## Task List

TOO_VAGUE: Not vague — every remaining item is concrete and traced (the 4 exact claims, the exact screenshots, the exact evaluator widths) — but it's **not executable from this worktree**: the deliverable repo (`G-Eskayo/portfolio-website-updater`) and the WordPress dev site it must be authored to both live on the mac-mini, and this marvin-repo worktree has no path to either (`~/Developer/portfolio-website-updater` doesn't exist here). Committing to numbered implementation steps in *this* repo would misrepresent work that can't actually happen here — exactly the mistake the prior 3 failed iterations made. The concrete steps for whoever does have mac-mini access are: (1) on the dev host, check the live `/ai-projects/marvin/` page for the abandoned attempt's draft text containing the 4 flagged phrases and remove/rewrite each per the trace above; (2) capture fresh dashboard/architecture screenshots this week with the skill's Playwright + blur process, replacing the October ones; (3) confirm `templates/design-rules.json` includes viewports 860 and 1440, run `portfolio_sync_dev.py`, and confirm zero `page-overflow`/error-severity findings at both; (4) report to Gil via `marvin-show`, close #840 once the Decision above picks a path forward.