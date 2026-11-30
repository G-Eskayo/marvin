## North-star fit

**Reuses before adding anything new:** the `portfolio-page` skill end-to-end (`~/.agents/skills/portfolio-page/SKILL.md`), `lib/portfolio_longform.py:author()`/`rollback()` for writing the page, `lib/portfolio_sync_dev.py:run()` for the sync→pages→capture→parity→evaluate pipeline, `lib/portfolio_content.py:findings_for_evaluation()`/`evaluate()` (ADR 0051) for content checks, and `lib/support.py:redact_names()`/`_instance_config()` — the private-name list the `support` add-on already maintains (ADR 0073) — as the source list for the one new check this ticket needs (see below), instead of inventing a second private-name registry.

**Simplest sufficient approach:** everything in the ticket except one check is already built — authoring, diagrams, evaluation, screenshots at any width are existing, working tools. The only real gap against AC #2 ("no private names, paths or IPs") is that nothing today checks page copy/alt-text/filenames for that automatically; `portfolio_content.check_copy` only catches AI phrases and em-dashes. A small, deterministic regex check (reusing `support.redact_names`) closes that gap for every current and future portfolio page, not just this one — no OCR, no new service, no new dependency.

**Where it spends/saves:** runs on the dev host (mac-mini, where Docker/Playwright/wp-cli already live per ADR 0003/0038) — no new infra. Token cost is mostly the one research-and-write pass (facts, copy, diagrams); the pipeline's own deterministic evaluator replaces repeated model judgment of "does this look right."

**Structural finding (see Decision below):** the sibling ticket #393 (same ask, for Seal Speak) was closed by linking **G-Eskayo/portfolio-website-updater PR #8** — the actual content change lands in that repo's git tree (`content/longform/marvin.json`, diagram sources, figures) and in WordPress via wp-cli, not as a code diff in `G-Eskayo/marvin`. This worktree is a `marvin`-repo pipeline worktree (`pipeline/g-eskayo/marvin#840`), which only has a sensible diff to review if the new privacy check is what it carries. I think the two prior failed attempts ("must-fix issues", "mixed") most likely came from trying to force a `marvin`-repo diff onto a task whose real deliverable is elsewhere — this is exactly the kind of thing to flag rather than retry a third time unchanged.

**More capable, not more passive:** this automates the fact-gathering/evidence/authoring grind Gil would otherwise do by hand; "promotion to production stays Gil's manual step" (the ticket's own line) keeps the judgment call — what the public sees — with him.

## Tests to write first

**A. Unit tests, new code** — add to `lib/tests/test_portfolio_content.py` (same style as the existing `check_copy`/`check_media_markup` tests), for a new `check_privacy(html, instance_names=None)` in `lib/portfolio_content.py`, wired into `findings_for_evaluation()`:

1. Copy containing a name from `support.redact_names(_instance_config())` → flagged (ticket's "images checked for private data" / memory `feedback-no-private-names-in-public-repos`).
2. Copy/alt text/image filename containing a local absolute path (`/Users/gileskayo/...`, `~/Developer/...`, `~/.claude/...`) → flagged.
3. Copy/filename containing an internal hostname or IP (`gils-mac-mini`, `mac-mini-2012`, a `192.168.x.x`/`100.x.x.x` tailscale/private-range address, `.local`) → flagged.
4. Clean, ordinary technical copy ("runs on a Mac mini", "the dashboard") → **not** flagged — only exact configured/pattern-matched private strings trip it, so it never blocks honest technical description (no false positive on the generic word "mini").
5. Empty, `None`, or malformed/garbage HTML input → no crash, no finding (reuses `_visible_text`'s existing tolerant stripping).
6. A very large copy blob / deeply nested broken markup → doesn't hang (bounded regex, same pattern as `check_copy`).
7. `instance.json` missing, unreadable, or empty (dependency failing) → `_instance_config()` already degrades to `{}`; the new check must still catch the universal path/IP/hostname patterns rather than silently passing everything.
8. A name that only coincidentally shares a substring with a real public term (e.g. an org name) is not swept in — match only the exact configured redact strings, not partial/loose matches.
9. Calling the check twice on identical input gives identical output (pure function, no caching/staleness).

**B. Verification against the real dev site (no mocks — this is WordPress/Docker/Playwright, the real collaborator, per the north stars)**:

10. "Each claim traced to its source; a claim with no source is removed" — before authoring, every factual/number claim drafted for the page is checked off against a fact-log (repo file, merged PR, or a real log/metrics read) built during step 2 of the skill; anything that can't be checked is cut, not softened.
11. "Narrow layout checked on the Mini" — after authoring, screenshot the rendered page at **860px and 1440px** on the real dev site (scrolled first — lazy-loaded figures) and confirm no clipped text, no horizontal overflow, nav usable at 860px (matches Gil's own review habit, memory `feedback-gil-views-mockups-narrow-on-mini`).
12. `portfolio_sync_dev.py` run end-to-end on the dev host after authoring: `evaluate` step reports zero error-severity findings (warnings reviewed, not required to be zero, per `judge_evaluation`).
13. Dependency failing: wp-cli/Docker down, or the `.wp-app-password` missing/stale, during `author()` → fails closed with a clear error and the pre-existing page untouched (already true: the WP update only runs after the backup write; `MigrationError` is raised on a non-zero wp-cli exit).
14. Wrong permissions: the write user is not the WordPress admin → `author()`'s `post update` call fails and reports, not a half-written page.
15. Stale/concurrent state: another session's earlier long-form conversion already wrote `before-longform.json` for this slug → `rollback()`'s collision-safe backup naming (`_collision_safe_backup_path`) must not overwrite it when a *new* rollback/author cycle runs.
16. A person's mistake: the live page was hand-edited between fact-gathering and authoring, or (as here) is **already long-form**, not the short-page layout `author()` expects internally → confirm the skill's documented order (`--rollback` first, then `--author`) is what's actually run, and that skipping it is caught (an `author()`/`convert()` call against a long-form page returns `{"ok": False, "stage": "skipped", ...}` via `ConversionError`, it does not silently corrupt the page).

## Decisions
<!-- marvin:decisions -->
### pr-location: Where does #840's actual deliverable land?
- [ ] A: Open the real content PR in `G-Eskayo/portfolio-website-updater` (content/longform/marvin.json, diagram sources, figures), body line `Closes G-Eskayo/marvin#840` — same shape as #393 → portfolio PR #8. This `marvin`-repo pipeline PR (`pipeline/g-eskayo/marvin#840`) carries only the new privacy check (tests above) with `Part of G-Eskayo/marvin#840`.
- [ ] B: Same split, but skip the marvin-repo PR for this ticket entirely — close #840 with a comment linking the portfolio-website-updater PR (exactly like #393), and file the privacy-check addition as its own separate small ticket instead of bundling it here.
- [ ] C: Keep everything inside this `marvin`-repo worktree: write the content/diagram sources here for review only, and leave the dev-site authoring and the portfolio-website-updater PR to be done by hand later.

## Task List

1. Resolve `pr-location` (default to A if no answer lands before the next dispatch attempt).
2. On the dev host (mac-mini): confirm the dev site is up; read the live `/ai-projects/marvin/` page's current markup, `content/longform/marvin.json` (content_type, existing sections/roles), the matching `templates/content/<type>.json`, and `templates/design-rules.json` (viewports) — the live page is already long-form (rebuilt 2026-10-06 per ADR 0051), so rebuilding needs `--rollback` before `--author`, not `--author` alone.
3. Gather and verify facts (pipeline, dashboard, phone/voice, several Macs): pull real numbers (merged-PR counts, test counts, the three machines, voice endpoint status — PR #1401 is currently **open**, not merged, so phrase accordingly unless it's merged by build time) and write a claim→source fact-log; cut anything unsourced.
4. Check the other direction: look for strong, checked material the current page omits (mutation-score gate, cross-machine failover, the north-stars doc itself) and decide what leads.
5. Capture evidence: dashboard screenshots (Playwright `_electron`, after quitting the installed app), an architecture diagram (`portfolio_diagrams.py new marvin setup run marvin`), privacy pass on every image (blur phone/email/paths/names, look at the result).
6. Write `content/longform/marvin.json`: lead, sections with roles, "built-with" list matching current `built_with_marvin` pages, Gil's voice (no em-dashes/AI phrases), honest status on in-progress pieces (Mobile, voice).
7. Add `check_privacy()` to `lib/portfolio_content.py`, wired into `findings_for_evaluation()`, with the tests from section A above.
8. Roll back the live page, then `portfolio_longform.py /ai-projects/marvin/ --author content.json` (`--plan` dry run first).
9. Run `portfolio_sync_dev.py`; confirm zero error-severity findings from `portfolio_eval.py`/`portfolio_content.py`.
10. Screenshot the full rendered page at 860px and 1440px (scrolled first); check narrow layout, overflow, clipped text.
11. Report to Gil via `marvin-show` for every screenshot/diagram; name what's uncommitted and anything cut for lack of a source.
12. Close out per the resolved `pr-location` decision.