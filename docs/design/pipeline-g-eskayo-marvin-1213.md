## North-star fit

**Reuses:** the inventory's own §5 amendment text (`instance/docs/plans/tab-consolidation-intent-and-gaps-2026-11-09.md`) verbatim wherever it gives exact wording — no new prose invented where the owner-reviewed text already exists. For ADRs, reuses the existing `## Amendment (YYYY-MM-DD): ...`-at-the-foot pattern already used in ADR 0030, 0043, 0064, 0069, 0073 (append, never rewrite the original decision). For tickets, reuses the `issue-tracker.md:34` pattern that a public-engine ticket may be closed by a companion PR in the private instance repo.

**Simplest sufficient approach:** mechanical, surgical text edits at named anchors — no new doc structure, no new tooling. The only judgment call is scope: **this worktree is a checkout of the public `G-Eskayo/marvin` repo only.** `instance/` is a separate, private git repo (ADR 0071) that physically does not exist inside this worktree and that Bash cannot reach from here (verified: `git -C ~/.agents/instance status` is refused by the sandbox even though `Read`/`Glob` can see the file for reference). So `review-tab-merge-2026-10-29.md` and `vitals-v5-2026-10-30.md` (§5.1, §5.2) and the potholes plan (part of §5.6) **cannot be amended by this PR**. Per `feedback-surface-blocked-steps-to-gil`, I'm surfacing this rather than silently skipping it or faking it: this PR does every reachable item, and closes with a plain note (not a Decisions block — there's no design tradeoff to pick between, it's a hard access boundary) recommending a companion ticket/PR scoped to a session with instance-repo access, matching the established "private instance PR for a public engine ticket" pattern.

**Spends tokens where:** reading every target file once before editing (exact-match anchors, no guessing) and re-grepping after, to actually satisfy AC2 rather than assert it.

**Phone-OS fit:** neutral — pure documentation consistency, no runtime behavior.

**User capability:** leaves Gil with accurate docs/tickets (less time lost to "which tab is this actually in now") and an honest, visible flag on the one piece this agent's sandbox can't reach, rather than a silent gap — consistent with why the ticket exists (half-applied decisions feel broken).

## Reachable vs. out-of-reach inventory

| §5 item | Repo | Reachable from this worktree? |
|---|---|---|
| 5.1 Workshop plan | private instance | **No** |
| 5.2 Vitals spec | private instance | **No** |
| 5.3 CONTEXT.md (9 edits) | public marvin | Yes |
| 5.4 ADRs 0052, 0083, 0053, 0068, 0036 | public marvin | Yes |
| 5.5 Tickets 861, 878, 873, 883, 920, 864, 1123 | GitHub, public marvin repo | Yes (via `gh issue edit`) |
| 5.6 potholes plan | private instance | **No** |
| 5.6 `docs/design/864-projects-shipped/index.html` INV table | public marvin | Yes |
| 5.6 code text (`WorkshopTab.jsx:302`, `ActivityBoard.jsx`, `App.jsx:167`) | public marvin | Explicitly "for whoever builds it" — not touched by a docs-only ticket |
| health-metrics-redo plan | private instance | N/A — ticket says leave it as history |

## Tests / verification (no "How we'll try to break it" section exists on this ticket — these are the misuse cases I derived for a pure doc-rewrite job)

1. **Stale/mismatched anchor**: the quoted "today" text in §5 may have drifted since 2026-11-09. Verify: `Read` each target file immediately before editing and match the exact current substring — never blind-insert from the plan doc's quote.
2. **Already-amended (re-run) idempotency**: this is attempt #4 (3 prior verification failures). Before touching a file, grep it for its own `Amended (2026-12-01` / already-present `2026-11-09` marker so a re-run doesn't double-insert.
3. **Ticket state drift**: a target ticket (861/878/873/883/920/864/1123) may now be closed/renamed/relabeled. `gh issue view <n>` each one first; don't blind `gh issue edit`.
4. **Body clobber**: `gh issue edit --body` replaces the whole body — always edit the body text fetched moments earlier, never a reconstructed/partial body (risk: dropping existing Decisions blocks, e.g. 883's answered `window` block, 1123's answered block).
5. **Decisions-gate false trip**: none of the inserted text may read as a new prose question (`DECISIONS_NOT_ASKABLE`/`DECISIONS_UNPARSED` from `bin/gh`) — plain statements only, no "Should..." headings.
6. **ADR rewrite vs. append**: diff review after each ADR edit must show pure addition (new `## Amendment` section at the foot), zero deletions in the existing Decision/body text — §5.4 is explicit this is a foot-note, not a rewrite.
7. **AC2 grep over/under-reach**: the "old placement phrases" grep must exclude genuine history (CHANGELOG, the explicitly-"leave it" health-metrics-redo plan, this inventory doc's own §3 "today" tables describing current, not target, state) while still catching every stale forward-looking claim (e.g. CONTEXT.md:1527's "Activity ▸ Projects" row inside the section being retitled at 5.3.9, which §5 doesn't quote verbatim but which the heading change makes stale).
8. **Dual-date requirement**: AC1 requires *both* today's actual edit date (2026-12-01) and the attribution ("Gil, 2026-11-09") on every amendment — not just one.
9. **Unreachable instance repo**: don't fabricate having edited `instance/docs/plans/*` — verify via the Bash-sandbox boundary already confirmed, and report the gap plainly instead.
10. **Concurrent edit**: `git status`/`git diff` before committing each file (shared-worktree safety default); `gh issue edit` is server-side so no local merge-conflict risk there.
11. **861's dual requirement**: AC3 needs both a body re-scope *and* a separate comment — verify both exist, not just one.

No application code changes, so no new pytest/vitest unit tests; "verify fails when code changes without a test changing" doesn't apply to a text-only change — the above checklist (anchor-match before edit, grep sweep + diff-shape review after) is the equivalent gate for this ticket.

## Decisions

None required — the one real open question (how the private-instance-repo portion gets delivered) isn't a design tradeoff for Gil to pick between; it's a hard sandbox boundary, so I'm making the call myself (file a follow-up companion ticket/PR against the instance repo) and flagging it plainly in the PR body per `feedback-surface-blocked-steps-to-gil`, rather than forcing a button-choice where there's nothing to weigh.

## Task List

1. **CONTEXT.md** — apply all 9 edits from §5.3, each with `*(Amended 2026-12-01: ... — Gil, 2026-11-09.)*`:
   - Monitored system (line ~518): "work MARVIN does on a project" → "the machines MARVIN's work runs on" + Workshop note.
   - Worker lifecycle (line ~545): "(its history is in Activity)" → "(its history is on the Workshop item page)".
   - Dead and stuck (line ~588): add "Shown in Workshop ▸ Now ▸ Stuck."
   - Vitals tab layout (line ~555): add pipeline-is-Workshop's note + settle the "still open" column-placement line (settled 2026-11-04, over the map, on the left).
   - "Where things live" (line ~1097): replace the whole paragraph with the §5.3.5 text.
   - "Device columns on Activity" (line ~1502): retitle, add split note.
   - "Chat helpers in Activity" (line ~1506): retitle, replace the Activity-lists-them sentence.
   - "Autonomous agents (Health)" → "(Vitals ▸ Producers)" (locate exact heading/line).
   - "Project goals on the boards and in Activity" (line ~1521): retitle heading, and fix the now-stale "Activity ▸ Projects" row wording inside the same section (line ~1527) so AC2's grep is actually clean.
2. **ADR 0052** (`D3`, line 110): append `## Amendment (2026-12-01)` note per §5.4.1.
3. **ADR 0083** (decision 6, line 39): append amendment note per §5.4.2.
4. **ADR 0053, 0068, 0036**: append refresh/amendment notes per §5.4.3 (Activity's Next up → Workshop ▸ Up next; Proposals → Workshop ▸ Proposals; Project readiness panel → Workshop ▸ Projects).
5. **Ticket 861**: new title + new first paragraph (§5.5.1), plus a separate comment stating what moved where (AC3's second requirement).
6. **Ticket 878**: replace the two bullet lines and the tab-dot/badge/boot-verdict line (§5.5.2).
7. **Ticket 873**: add the settled-decision note (write it as settled, not conditional, since `vitals-verdict` is already answered).
8. **Ticket 883**: change the AC line "It appears in Vitals under the pipeline..." → Workshop wording (§5.5.4).
9. **Ticket 920**: add the Workshop ▸ Stuck / grey-in-Vitals note (§5.5.5).
10. **Ticket 864**: add the pipeline-line/helpers/dispatch-switch sentence to "What to build" (§5.5.6).
11. **Ticket 1123**: append "and shows in the Workshop's pipeline line" to the breaker bullet (§5.5.7).
12. **`docs/design/864-projects-shipped/index.html`**: amend the 3 INV-table destination cells (banner, device columns, chat helpers) per §5.6.
13. **Grep sweep**: run the AC2 grep across every file touched (and the rest of the public repo) for old placement phrases outside history sections; fix any remaining hits.
14. **File the companion follow-up** (ticket or PR note) covering the private-instance-repo portion (§5.1, §5.2, potholes plan) that this worktree cannot reach, and reference it from this PR's description.
15. **PR body**: name every §5 location touched, explicitly list the 3 instance-repo locations as out of scope for this PR with the reason, and close AC1 for the reachable set / AC3 for ticket 861.