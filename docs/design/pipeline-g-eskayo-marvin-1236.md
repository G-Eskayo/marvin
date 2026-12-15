## North-star fit

**Reuses** (no new abstraction built where one of these already does the job):
- `bin/gh`'s existing gate-import pattern (`lib/decisions_check.py` / `lib/pr_ticket_check.py`, wired at `bin/gh:363-380`) — a new `lib/ticket_filing.py` module plugs into `main()` the same way.
- `decisions_check.body_call(argv)` — already extracts `{cmd, body, body_file}` for `issue create`; reused as-is instead of re-parsing gh's flag grammar.
- `bin/gh`'s `priority_of(env)` shape (env override → heuristic fallback) — copied for a new `filed_by_of(env, at_terminal)`.
- `owner_decisions.py:main()`'s hand-rolled `--flag value` subcommand style (no argparse, stdlib only) — reused for `ticket_policy.py verdict --repo R --issue N`.
- `purpose_metrics.py`'s `if __name__ == "__main__": gh_env.mark_background()` convention — reused so the new CLI tags its own `gh` calls correctly for the gate's priority system.
- `docs/agents/decisions-format.md`'s existing Decisions-block syntax — reused verbatim for the "pursue?" question, no new format invented.
- `ticket_agents.py plan_triage` / `ticket_policy.triage_verdict` / `pol.is_parent_prd` — extended with one new early branch, not rewritten; rules-v2 (synonyms, Decisions-awareness, `hold`, coarse-ticket splitting — ticket #1232/"D") is explicitly left alone.

**Simplest sufficient approach:** the ticket's own title is "one filing path," not "fix triage's rules." Ticket A (`#1229`, the scored 164-ticket fixture) and ticket D (`#1232`, rules v2) are both still **open**, with nothing in the repo yet (`lib/tests/fixtures` has no triage fixture, `ticket_policy.py` has no CLI, `bin/gh` has no filing gate). Rather than block on #1229 or duplicate #1232's work, this plan does only what "every new ticket gets a state and a source" requires: (1) a filing-time gate that can never do anything but add a baseline label + a provenance marker, (2) a one-line safety-net for the bypass case, (3) pointing the one hand-authored recommendation step (the skill) at the one shared rule function. Everything else in the redesign doc stays for its own ticket.

**Where it spends/saves:** zero tokens — everything here is deterministic Python/shell, no model call. It removes real waste: the 2026-11-09 investigation found **174 open tickets with no state** silently invisible under "Waiting," which is exactly what this closes off at the source. The new CLI subcommand on `ticket_policy.py` is the single place `gh` is called for a verdict, replacing the `/triage` skill's own ad hoc reasoning — cheaper and more consistent, not more expensive.

**Machine:** no preference — pure Python/doc changes, runs wherever the suite runs (dispatched to `claimed:mac-mini` already).

**More capable or more passive?** More capable: closes the exact "35 high-priority tickets sit with no state" and "agent-written tickets become Gil's chore to re-write" failure modes (G1/G6 in the investigation) without taking any judgment away from Gil — `needs-info` still only ever means a real question to him, nothing here routes a question to him that wasn't already one.

**Scope calls made autonomously (noted, not escalated — these are sequencing/engineering choices, not product choices with different user-facing outcomes):**
- Ticket A's fixture (`lib/tests/fixtures/triage_backlog_2026-11-09.json`, scored against hand-labelled ground truth) does not exist yet and is a separate ticket. For AC3's "fixture A's 61 architecture-review tickets," this plan builds a small, local fixture from the *real* closed tickets `G-Eskayo/marvin#470–#530` (confirmed format via `gh issue view 470`: `## What to fix`, filed from `~/.claude/suggestions.md`, no acceptance-criteria section) rather than waiting on #1229.
- AC3 is read as a property of the **new filing gate** (it must never emit `needs-info`, only `needs-triage`, regardless of body content) — not a retroactive fix to `ticket_policy.triage_verdict`'s gap rules, which is ticket D's (`#1232`) explicit scope. This keeps the "forged marker" note true as written: *"the marker only changes who drafts, never what gets labelled"* — labelling stays content-only; the marker's only job here is provenance for the future drafting step (ticket E, `#1233`).
- The Homebrew-`gh` bypass attack ("the scan adds `needs-triage` on its next pass") requires one small addition to `ticket_agents.plan_triage`: a ticket with **zero** state-ish labels (not even `needs-triage`) gets only `needs-triage` added this pass, deferring `triage_verdict` to the pass after — so a ticket already carrying `needs-triage` (from `bin/gh` or a prior backstop pass) is evaluated exactly as it is today. No change to `triage_verdict`'s own rules.
- Source inference is `MARVIN_FILED_BY` (env override, set by callers that know their own identity) falling back to tty-detection ("person") or "chat" (default) — mirroring `priority_of`/`MARVIN_GH_PRIORITY` exactly. `architecture-review`/`audit`/`to-issues` skills are updated to set it; `beta-ingest` doesn't file tickets today (confirmed: no `gh issue create` call site in `lib/seal_beta_ingest.py`), so it's accepted as a valid value with nothing to wire yet.

**No owner Decision is needed for this ticket.** Everything above is an implementation/sequencing call with one reasonable answer, not a product choice with distinct user-facing outcomes Gil would need to pick between. The "pursue?" Decisions wording for placeholder ideas reuses wording Gil's own 2026-11-09 restart plan already specified, so it isn't reopened.

---

## Tests to write first

Mapped to the ticket's own "How we'll try to break it," plus the misuse categories the ticket didn't spell out.

**`lib/tests/test_ticket_filing.py` (new gate, `lib/ticket_filing.py`)**
1. `gh issue create --title T --body B` with no `--label` → output argv gets `--label needs-triage` appended; body gets `<!-- marvin:filed-by chat -->` appended (non-tty, no env var: default source).
2. Same call with `--label ready-for-agent` already present → no label added; marker still added.
3. `--label needs-info,bug` (comma-separated) → state (`needs-info`) is recognized, no `needs-triage` added.
4. `MARVIN_FILED_BY=architecture-review` env set → marker says `architecture-review`, not `chat`.
5. At a real terminal (`isatty` both streams), no `MARVIN_FILED_BY` → marker says `person`.
6. **Attack — forged marker:** body already contains `<!-- marvin:filed-by person -->` from a non-tty, non-env-set agent call → the forged marker is stripped and replaced with the gate's own `chat` marker; exactly one marker survives (no duplicate).
7. `--body-file path.md` → file content is read, marker appended, and argv is rewritten to point at a new temp file (original file untouched); temp file is cleaned up (no leak — checked via `tempfile`/`atexit` or explicit cleanup, not left for `/tmp` to accumulate).
8. `--body-file -` (stdin) → gate returns argv unchanged (stdin belongs to `gh`, same exemption `decisions_check.body_call` already makes).
9. No `--body`/`--body-file` at all (editor-launched creation) → argv unchanged (can't safely intercept an external editor).
10. Empty body (`--body ""`) → marker still appended to the empty string, no crash.
11. A 60 KB body, CRLF line endings, a body with the heading text inside a fenced code block → marker append is a plain string op, unaffected by any of these; verified explicitly since `decisions_check`'s own body-flag parser is reused but the marker-strip regex is new code.
12. `issue edit`/`issue comment` (not `create`) → gate returns argv unchanged (only `create` gets the backstop label; AC1 names `issue create` specifically).
13. `--label` value is itself malformed (`--label ""`, `--label` with no following value at end of argv) → no crash, treated as "no state named."
14. `gh issue create --help` → gate returns argv unchanged (matches the `--help`/`-h` exemption other gates already use).
15. Two copies of the gate calling each other (existing `GATE_MARKER`/`INSIDE_ENV` protection) → confirm the new import sits inside the same `main()` path that already short-circuits via `INSIDE_ENV`, so it only runs once per real call, not recursively.

**`lib/tests/test_ticket_policy.py` (extend — new `verdict` CLI + the bare-ticket backstop)**
16. `ticket_policy.py verdict --repo o/r --issue N` with a fake `gh issue view` (monkeypatched `subprocess.run`) returning a ready-for-agent-shaped body → prints the same JSON `triage_verdict` would compute directly.
17. Same CLI against an already-triaged/pinned/held/claimed issue → prints `{"state": null, ...}`, not an exception.
18. Malformed/missing `--repo` or `--issue` → usage message, exit code 2, no crash.
19. `gh` call itself fails (network, auth) → CLI reports the error and exits non-zero, never silently prints a fabricated verdict.
20. A real one of the frozen `#470–#530` fixture bodies run through `triage_verdict` directly (not the CLI) — documents today's unchanged behavior (still `needs-info` for missing AC); this is **not** supposed to pass as "fixed" — it's the baseline AC3 explicitly scopes away from this ticket. Named as a baseline/regression marker, not a pass/fail assertion the PR must flip.

**`lib/tests/test_ticket_agents.py` (extend — the bare-ticket backstop in `plan_triage`)**
21. A ticket with **zero** labels at all (the Homebrew-`gh`-bypass case) → `plan_triage` emits exactly one action: add `needs-triage`; `triage_verdict` is never called for it this pass (mock/spy confirms no needs-info/ready-for-agent action for this ticket in the same pass).
22. A ticket already carrying `needs-triage` only → `plan_triage` proceeds to full `triage_verdict` evaluation, unchanged from today (regression test — same inputs/outputs as before this change).
23. **Attack — a bare, unlabelled parent PRD** (title `PRD: ...`) → the backstop must not label it either; `pol.is_parent_prd` exemption is respected (matches `triage-labels.md`: a PRD carries no triage-role label).
24. A ticket that is bare **and** `pinned`/`hold`/`claimed:*` → the existing `SKIP_LABELS`/claim exemptions still apply; the backstop never fights a person's or a claim's state.
25. Both Macs' scans running the same pass concurrently against the same bare ticket → idempotent: the second `--add-label needs-triage` call is a no-op on GitHub's side, not a duplicate action/log row.
26. A ticket with 164 fixture-style entries run through `plan_triage` in one pass (realistic volume) → no per-pass budget blown by the new branch alone (it's one extra label-add per bare ticket, same cost shape as existing actions).

**`skills/triage/SKILL.md` / `docs/agents/triage-labels.md` changes — reviewed by reading, not unit-testable:**
27. Confirm by inspection that `needs-triage`'s meaning now appears exactly once in this repo's own docs (`docs/agents/triage-labels.md`), and `skills/triage/SKILL.md`'s Roles section references it instead of restating it (grep for the duplicate string disappearing).
28. Confirm the "pursue?" Decisions block text parses under the real parser (`decisions_check.parse`), the same check `bin/gh` itself runs on any ticket body that uses it.

---

## Task List

1. **`lib/ticket_filing.py` (new):** `filed_by_of(env, at_terminal)`, `label_values(argv)`/`has_state_label(argv)`, `strip_and_set_marker(body, source)`, and `apply(argv, env, at_terminal, read_file=None, write_temp=None) -> list[str]` — reuses `decisions_check.body_call` for the body/body_file extraction; only acts on `("issue", "create")`.
2. **Wire it into `bin/gh`:** add the `try: import ticket_filing; argv = ticket_filing.apply(...) ; except ImportError: pass` block in `main()`, before the existing `decisions_check` gate call, passing the same `at_terminal` expression already used at the two existing call sites.
3. **`lib/tests/test_ticket_filing.py` (new):** tests 1–15 above.
4. **`lib/ticket_policy.py`:** add an `if __name__ == "__main__":` CLI block — `verdict --repo O/R --issue N [--recheck] [--json]` — calling `gh_env.mark_background()` first, fetching the issue via `gh issue view` (`subprocess`), and printing `triage_verdict(issue, recheck=...)` as JSON. No change to any existing pure function.
5. **Extend `lib/tests/test_ticket_policy.py`:** tests 16–20 above, plus the frozen `#470`/representative `#470–#530`-style fixture bodies (`lib/tests/fixtures/triage_filing/architecture_review_sample.json`: one real captured body + several synthesized in the same documented format).
6. **`lib/ticket_agents.py`:** add the bare-ticket early-exit branch to `plan_triage` (zero state-ish labels, not a PRD → emit `needs-triage` only, skip `triage_verdict` this pass).
7. **Extend `lib/tests/test_ticket_agents.py`:** tests 21–26 above.
8. **`skills/triage/SKILL.md`:** change the "Recommend" step to call `~/.agents/venv/bin/python ~/.agents/lib/ticket_policy.py verdict --repo <owner/repo> --issue <N>` for its recommendation instead of ad hoc reasoning; trim the Roles section's five-state bullet list down to a pointer at `docs/agents/triage-labels.md`.
9. **`docs/agents/triage-labels.md`:** reword `needs-triage`'s meaning to "not yet evaluated" (the one place it's now defined); add a "Consumer rules" bullet replacing the placeholder-idea convention: an undesigned idea ticket stays `needs-triage` and asks a `### pursue: Pursue this now?` Decisions question (File a PRD / Park with Revisit by: date / Drop as wontfix) instead of a prose "needs its own PRD" note.
10. **Update the superseded memory note** (`~/.claude/projects/-Users-gileskayo/memory/marvin-roadmap-pointer.md`): the old "placeholder issue... explicit 'needs its own PRD' note" convention is replaced by the Decisions "pursue?" question in `docs/agents/triage-labels.md`, as of this ticket.
11. **Full suite run** (`run_tests.py` or the Python + dashboard suites per the "full suites before a hand-merge" rule) before opening the PR, since this touches a shared gate (`bin/gh`) and the ticket-agent pipeline (`ticket_agents.py`) that every repo's scan depends on.
12. **PR** against `G-Eskayo/marvin`, titled around "One filing path," `Closes #1236`, naming the existing patterns reused (per the delegation/report convention) and the scope notes above (fixture-A substitute, AC3 reading, bare-ticket backstop) so a reviewer isn't surprised by what's *not* in it (rules-v2 synonyms, drafting, the ask bar — tickets `#1232`/`#1233`/`#1234`).