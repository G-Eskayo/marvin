## North-star fit

**Reuses before adding anything:**
- `docs/adr/0071-public-engine-private-instance.md` (public-by-allow-list rule) and `docs/adr/0072-paid-add-ons-live-in-private-repos.md` (free-in-engine vs paid-in-private-repo split) — cited, not restated, as the public/private rule the ticket's first bullet asks for.
- The **audience-ladder** already written in `docs/readme-criteria.md` ("Audience ladder" section) is *exactly* the layered lay→technical→portfolio model the owner's 2026-11-10 comment re-describes. No new audience model needed — add one TEMPLATES.md profile that applies it, don't re-derive it.
- `skills/readme/TEMPLATES.md`'s existing profile system (App / Library / Skill / Research / Infrastructure) is extended with one more profile ("Add-on"), not a new templating mechanism.
- The **Privacy Boundary** table pattern already exists twice in this repo (`skills/resume-tailor/README.md`'s "Privacy model" table, `skills/resume-tailor/docs/architecture.md` §6) — template that shape instead of inventing a new one.
- For the privacy-check bullet, `lib/rule_checks.py::_patterns()` (used by `secret_hits()`, which already backs the required CI "Rules" check and `bin/pre-push-guard`) is the existing pattern-loader over `config/push-guard/patterns.txt` (shared) and `~/.claude/private-push-patterns.txt` (owner-private, never committed). `lib/readme_audit.py` will call that loader rather than re-implement regex matching.
- `G-Eskayo/resume-tailor` and `G-Eskayo/paper-dive` are *already* one-public-repo-per-add-on (confirmed via `gh repo view`) — the owner's "shape" decision is already the established pattern for two of four add-ons, done without any new infrastructure.

**Why this is the simplest sufficient approach:** Checking the ticket's own "run by the existing readme audit" wording against the AC2 parenthetical ("the gh gate rule and gitleaks") surfaced a real question: are these the same mechanism? They're not quite — `bin/pre-push-guard`/`rule_checks.secret_hits()` only protect commits made through a *local checkout that has the hook wired* (reliably true for `~/.agents`, not guaranteed for a bare clone of a standalone add-on repo). `lib/readme_audit.py` can already audit *any* repo by name over the network (`readme_audit.py G-Eskayo/paper-dive`), hook or no hook — so giving it its own privacy check (reusing the same two pattern files) closes a real gap for exactly the repos this ticket is about, rather than duplicating what the commit gate already does for `~/.agents` itself.

**Tokens:** cheap. One new check function (thin wrapper reusing existing pattern-loading), one new TEMPLATES.md profile (prose), one README rewritten using material that already exists in this repo (resume-tailor's own architecture/privacy docs), one read-only audit call against a separate repo for evidence. No new scripts, no new repos created in this PR, no network service.

**Phone-OS fit:** none directly — this is a documentation/tooling ticket, not a device-reachable feature.

**More capable or more passive:** more capable — it gives the owner a reusable, mechanically-checked way to put his work in front of recruiters and business-student readers without hand-auditing every README for leaked secrets or jargon-heavy openings each time; nothing here removes his own voice or judgment (he still writes/approves the prose; the push-guard/rule_checks gates still run unchanged).

**Scope call I'm making (not an owner Decision — an engineering-sequencing fact, not a preference):** `portfolio` and `seal_ingest` (the two other entries in `lib/addon_migrate.py`'s `KNOWN_ADDONS`) have **no public repo today** and are tightly coupled to the owner's personal accounts (`portfolio-page` writes directly to his WordPress site via `wp-cli`; `seal_ingest` reads his iMessage attachments under Full Disk Access). ADR 0072 itself says their repo split is "decided per add-on" and not yet done. Writing them a "public GitHub face" README before that split exists would mean documenting a repo that doesn't exist. I'm treating that split as separate, larger, higher-blast-radius follow-up work (new public repo creation, deciding free-vs-paid placement) and scoping *this* ticket to: the reusable template/check infrastructure, plus bringing the one add-on whose public README lives inside this repo (`resume-tailor`) in line with it. `paper-dive`'s README lives in a different repository (`G-Eskayo/paper-dive`) that this worktree/PR cannot edit; I can only audit it read-only and flag findings for a follow-up ticket there. No paid add-on (e.g. a future "MARVIN voice") exists as a private repo yet either, so the template's paid/README-only variant is built as infrastructure with nothing yet to apply it to.

No `## Decisions` section: the owner already answered `shape` and `paid` in the 2026-11-10 comment; the only remaining open point (above) is a feasibility call, not a preference, so I made it rather than parking it.

## Tests I will write first

Derived from the general misuse checklist (the ticket has no "How we'll try to break it" section of its own):

1. `lib/tests/test_readme_audit.py` — new `check_privacy`/`"PRIVACY"` goal, each written to fail until implemented:
   - a clean README → `pass`.
   - a shared-pattern secret shape (e.g. `sk-ant-` + 40 chars) anywhere in the text → `fail`, message never echoes the matched string.
   - a short fake credential under the shared patterns' own length floor (mirrors `patterns.txt`'s stated design) → **not** flagged (false-positive guard).
   - a planted string from a temp private-patterns file → `fail` as "matches one of your private patterns", string never appears in the finding.
   - private-patterns file missing (the common case when auditing a repo on a machine without `~/.claude` set up) → no crash, reported as `info` ("checked shared patterns only"), not a silent `pass` and not a hard `fail`.
   - shared patterns file missing/unreadable → no crash (reuses `rule_checks._patterns`'s existing `OSError` → `[]` handling); the other six goals still complete.
   - a secret **inside a fenced code block** (the actual 2026-10-25 incident ADR 0071 describes) → still flagged — this check must scan raw text, unlike the prose-only checks that call `strip_code()`.
   - a huge README with the planted secret near the end → still found (no truncation).
   - two distinct matches (one shared, one private) in the same text → both reported.
   - `"PRIVACY"` appears in `GOALS`/`score`/`render_markdown()` output without breaking them.
2. `lib/tests/test_readme_audit.py` — regression against the real file: `skills/resume-tailor/README.md` via `fetch_local`, first asserting the **current** gap (`PROVE/visual-evidence` is `fail` today — zero images, zero mermaid blocks), then after the rewrite asserting zero `fail` findings across all seven goals.
3. `lib/tests/test_rule_checks.py` — one named regression (`...a_secret_in_a_readme_is_blocked_like_any_other_file`) staging a secret-shaped line in a `README.md` through `secret_hits()`, to explicitly lock in (not just generically imply) that AC2's existing gate covers README content, traceable to this ticket.

Non-mechanical parts (jargon-free opening, "a test reader summary matches the intent", technical-accuracy of the deeper sections) are, per `docs/readme-criteria.md`'s own "What a program cannot judge" section, left to the documented manual review step in `skills/readme/SKILL.md` — performed and recorded in the PR description, not new code.

## Task List

1. Add the failing/locking tests listed above to `lib/tests/test_readme_audit.py` and `lib/tests/test_rule_checks.py`.
2. Implement `check_privacy()` in `lib/readme_audit.py`: add `"PRIVACY"` to `GOALS`, wire it into `audit()`, and load shared/private patterns via `lib/rule_checks.py::_patterns()` (import, don't re-implement) against this engine's own `config/push-guard/patterns.txt` and `~/.claude/private-push-patterns.txt`.
3. Add an **"Add-on (public GitHub face)"** profile to `skills/readme/TEMPLATES.md`: lay-language header/opening (reusing the Common Header), a "How it works"/deeper-technical section for hiring-manager readers, a **Privacy Boundary** table (shape reused from `skills/resume-tailor/README.md`'s "Privacy model"), one line citing ADR 0071/0072 for what's public vs private, and a **paid-add-on variant** (README-only, no code, link to the portfolio for deeper proof).
4. Add a one-line cross-reference in `docs/readme-criteria.md`'s "Audience ladder" section pointing add-on READMEs at the new TEMPLATES.md profile.
5. Rewrite `skills/resume-tailor/README.md` to the new profile: keep the plain-language opening and benefit-oriented bullets lay-only; move jargon (WeasyPrint, the bidirectional 13pt–8.5pt auto-fit mechanism, the font bug) into the existing deeper sections, each term explained on first use there; add the missing PROVE visual — a real terminal transcript of `/tailor` or a redacted screenshot of an actually-rendered PDF (generate it by running `scripts/render_pdf.py` against a synthetic, non-personal example; never fabricate output); keep the existing Privacy model table and Status line, which already match the new template.
6. Run the audit locally against `skills/resume-tailor` and iterate until every goal (including PRIVACY) is `pass`/acceptable `warn`, matching `skills/readme/SKILL.md`'s own "zero fails" bar.
7. Perform the manual lay-reader test (read only the opening paragraph + the new visual) and a technical-accuracy pass on the deeper sections against the current code; record both as evidence in the PR description (AC1).
8. Read-only: run `readme_audit.py G-Eskayo/paper-dive` for evidence in the PR description; since it's a separate repository, file any findings as a follow-up ticket there rather than editing it here.
9. State plainly in the PR description that `portfolio`, `seal_ingest`, and any future paid add-on (no public repo today) are out of scope for this PR, with the reasoning from "Scope call" above, and recommend a follow-up ticket to split each before this template applies to them.
10. Run the full targeted test suite (`lib/tests/test_readme_audit.py`, `lib/tests/test_rule_checks.py`) plus the repo's standard check suite before opening the PR.