## North-star fit

**Reuses before adding anything new:**
- `~/.agents/bench/RESULTS.md` Run 31 (`bench/cost_validation.sh`, `bench/cost_report.py`, PR #1036) — the clean-vs-marvin head-to-head harness the original acceptance criteria asked for was **already built and run** on 2026-11-02, before the owner's redirect. No new bench profiles/code are needed for the scope this attempt covers.
- `docs/agents/decisions-format.md` + the existing enforcement (`lib/decisions_check.py`, `dashboard/webhook-server/decisions_cli.js`, the `bin/gh` gate) — reused as-is for the new Decisions block, not reinvented.
- The `research` skill's source-tiering/triangulation process and `~/.agents/docs/research/*.md` doc convention (e.g. `local-models-review-2026-11-11.md`) — reused as the shape for the new doc.
- ADR 0029 (ticket design docs live in the PR) — the new Decisions block goes in a PR, not crammed into the issue body.

**Why this is the simplest sufficient step:** the owner's 2026-11-11 comment explicitly redirected #645 away from more paid A/B sessions (Run 31 already cost ~$16 and gave a real, usable answer: MARVIN costs +54% per task, no overall win) toward using numbers the field has already published. The "Workshop clean-up" comment (2026-12-03) confirms this is MARVIN's move now: produce "a list of candidate benchmarks, each with its published baseline, licence, the cost to run it once and how it maps to MARVIN's pitch... for the owner to pick from (Decisions format)." That is a desk-research-and-doc deliverable, not a code build — doing anything larger (e.g. actually standing up SWE-bench/Terminal-Bench runners) would be scope creep ahead of the owner's pick.

**Where it spends/saves:** spends WebSearch/fetch time only; spends **zero** bench API budget, which is the entire point of the pivot (Run 31 already drew 52%→57% of the plan's 7-day window). Direct instance of "research efficiency" and "compounding leverage" (north stars doc): start from what's already published, research only the gap (MARVIN-niche capabilities with no published number).

**Phone-OS fit:** indirect — this is investor-pitch evidence for the M1b/M5 demo milestones, not infra that moves MARVIN toward being the phone OS.

**User capability:** leaves Gil more capable, not more passive — he picks from a sourced, licensed, cost-estimated comparison via Decisions buttons instead of either trusting an unsourced claim or having to do the benchmark survey himself.

## Verification plan (this is a research/doc deliverable, not code — no unit tests apply)

The ticket has no "How we'll try to break it" section, and the deliverable is a sourced markdown doc + a Decisions block, not executable code. "Tests" here are verification gates — each one closes a specific way this kind of deliverable goes wrong, standing in for "verify fails when the content changes without the check changing":

1. **Primary-source gate** — every published baseline number must cite the benchmark's own leaderboard/repo/paper, with the scaffold/model version and date. Reject any number sourced only from a blog/tweet/secondary summary (misuse: stale or cherry-picked figures presented as settled).
2. **License gate** — license field read from the benchmark repo's actual `LICENSE` file/metadata, not inferred from the paper's prose (misuse: wrong license blocking later adoption).
3. **Cost-to-run gate** — cost estimate shows its arithmetic (task count × realistic $/task, or a cited reproduction report) rather than the vendor's own marketing number taken at face value (misuse: unverifiable or inflated/deflated cost claim).
4. **Mapping gate** — "maps to MARVIN's pitch" states each benchmark's per-instance task duration/shape against the original "~10-minute repeatable task" framing, not a vague "it's agentic coding" (misuse: picking a benchmark that doesn't actually evidence the pitch).
5. **Disagreement handling** — when two primary sources give different numbers for the same benchmark (common: official leaderboard vs. paper Table 1, different scaffolds), show both with their respective scaffold rather than silently picking one (misuse: false precision hiding scaffold-dependence, which is exactly why the owner wants published numbers instead of inventing our own in the first place).
6. **No-silent-drop gate** — if a named candidate (SWE-bench Verified, Terminal-Bench, Aider polyglot, τ-bench, or one more found in the search) turns out deprecated/paywalled/unreproducible, it still appears in the list marked "not viable" with the reason — the owner sees the full search surface (misuse: quietly filtering down to only the convenient options).
7. **MARVIN-niche carve-out** — the cross-machine pipeline / memory-recall / ticket-to-merged-PR capabilities the owner explicitly named as having no published number must appear flagged "needs our own head-to-head (reuse Run 31's harness)" rather than being dropped because the rest of the doc went all-published (misuse: over-applying the pivot to things it doesn't cover).
8. **Decisions-format gate** — before opening the PR, the Decisions block is validated against the repo's own parser (`lib/decisions_check.py` / `decisions_cli.js`), the same check `bin/gh`'s `pr create` gate runs, so it can't be refused as `DECISIONS_UNPARSED`/`DECISIONS_NOT_ASKABLE` (misuse: malformed block silently blocking Approve later).
9. **Scope-creep gate** — a reviewer should see no `bench/*.py` or profile changes land in this PR; this attempt is doc-only, pending the owner's pick (misuse: building ahead of the Decisions answer, repeating the exact mistake the 2026-11-11 comment was correcting).
10. **Numeric-ID / private-info hygiene** — every ticket/PR reference in the doc pairs a number with its title ([[feedback-avoid-bare-numeric-ids]]), and no personal/private details leak into a doc that may be read publicly.

## Decisions

<!-- marvin:decisions -->
### candidates: Which published benchmarks go in the comparison doc?
- [ ] A: SWE-bench Verified only (closest to "fix a real bug end to end," most widely cited)
- [ ] B: SWE-bench Verified + Terminal-Bench (adds general agentic/terminal-ops coverage)
- [ ] C: SWE-bench Verified + Terminal-Bench + Aider polyglot (adds multi-language code-editing)
- [ ] D: All four named in the owner's comment — SWE-bench Verified, Terminal-Bench, Aider polyglot, τ-bench — plus whatever else turns up in the search (broadest first pass)

### niche: Run our own head-to-head on MARVIN-niche capabilities (no published number exists)?
- [ ] Yes — reuse Run 31's harness (`bench/cost_validation.sh`) for cross-machine pipeline / memory-recall / ticket-to-merged-PR once the published-benchmark doc is picked
- [ ] No — published-benchmark comparison alone is enough for the investor pitch
- [ ] Not now — revisit after M2 (default build)

### where: Where should the sourced comparison doc live?
- [ ] A: New repo doc (e.g. `docs/research/published-agent-benchmarks-645.md`), PR carries the Decisions block
- [ ] B: Directly in the issue body, replacing the two now-stale `task`/`quality` decisions
- [ ] C: Both — doc in the repo, issue body links to it

## Task List

1. Shortlist candidates: confirm SWE-bench Verified, Terminal-Bench, Aider polyglot and τ-bench are still active/maintained as of Dec 2026, and search for 1–2 more public agentic-coding/tool-use leaderboards worth including.
2. For each candidate, gather via primary sources only: current published baseline (model/scaffold + score + date), license (from the repo's actual `LICENSE`), cost to run once (task count × cited $/task or a reproduction report), and how it maps to MARVIN's pitch (per-instance task duration/shape vs. the ~10-minute framing).
3. Explicitly carve out the MARVIN-niche capabilities the owner named (cross-machine pipeline, memory/recall, ticket-to-merged-PR) as "no published number — needs Run 31's harness," per his comment.
4. Draft the comparison doc (path per the `where` decision above) with the sourced table, confidence tier per claim (per the `research` skill's epistemic framework), and the niche carve-out.
5. Draft the Decisions block above in the final doc/PR, in exact `docs/agents/decisions-format.md` syntax.
6. Validate the Decisions block locally against `lib/decisions_check.py` / `decisions_cli.js` before opening anything, so the gate doesn't refuse it.
7. Open a doc-only PR referencing #645 (or edit the issue body, per the `where` decision), and show the doc to Gil via `marvin-show` rather than a file card or temp path.
8. Add a short comment on #645 marking the original `task`/`quality` Decisions as superseded by the owner's 2026-11-11 redirect, pointing to the new PR/doc — don't silently delete them.