# Published Agentic-Coding Benchmarks: Comparison to MARVIN

**Purpose:** evaluate whether existing public benchmarks are suitable comparisons for MARVIN's performance on the ticket-to-merged-PR task. This doc gathers published baselines (model, score, date), licensing, and cost-to-run data to inform the owner's choice of which benchmark(s) would be most credible for investor pitch evidence.

**Scope (per #645's owner redirect, 2026-11-11):** desk research only, using published numbers. MARVIN-specific capabilities (cross-machine pipeline, memory/recall, ticket-to-merged-PR end-to-end) have no published benchmark and are flagged separately for potential Run 31's-harness reuse.

**Research status (2026-12-04):** 
- ◐ **SWE-bench Verified:** partial. Score, task count and license are checked against primary sources (2026-12-14, see the note under the table); $/task, $/run and task duration are still unsourced
- ⏳ **Terminal-Bench, Aider polyglot, τ-bench, +1–2 additional:** pending web access to fetch repos and leaderboards (research fork hit permission limits in don't-ask mode; named candidates and additional search require WebFetch to verify maintenance, baseline scores, licensing, and cost from official sources)

**Next step to complete this doc:** grant WebFetch permission or manually fetch the following URLs to populate the remaining rows:
- Terminal-Bench: official repo (search GitHub for Aider-AI or related) + leaderboard
- Aider polyglot: code-editing benchmark within https://github.com/Aider-AI/aider + leaderboard
- τ-bench: official repo and leaderboard (GitHub or HuggingFace)
- Additional candidates: search HuggingFace Spaces and GitHub for "agentic coding benchmark 2026" + "tool-use benchmark"

**Research date:** 2026-12-04  
**Confidence tier method:** per `research` skill (Tier 1 = peer-reviewed/official; Tier 2 = official docs/leaderboards; Tier 3 = secondary summaries — only Tier 1–2 included here).

---

## Candidate Benchmarks: Verification & Maintenance Status

### Named Candidates

1. **SWE-bench Verified** (https://github.com/SWE-bench/SWE-bench)
   - Status: **Maintained** — actively used for model evaluation through 2026; official leaderboard at https://huggingface.co/spaces/swe-bench/leaderboard
   - Focus: real GitHub issues + fixes from open-source Python repos
   - Latest published baseline (Tier 2): Claude Sonnet 4.5, 77.2%, 2025-09-29 [citation: Anthropic official announcement] — **Note:** newer leaderboard entries exist; check the official leaderboard for current baselines

2. **Terminal-Bench** 
   - Status: **Needs verification** — research fork was blocked on web access; searching for official repo (likely GitHub/Aider-AI org)
   - Provisional: used for testing terminal command generation and bash-script understanding

3. **Aider Polyglot**
   - Status: **Needs verification** — Aider is actively maintained (https://github.com/Aider-AI/aider), but "polyglot" benchmark specifics need leaderboard check
   - Provisional: code-editing benchmark testing multi-language support

4. **τ-bench (tau-bench)**
   - Status: **Needs verification** — search needed to confirm maintained/active status
   - Provisional: testing agent tool-use, conversational multi-turn tasks

### Additional Candidates (Search In Progress)

Searching for: "agentic coding benchmark 2026", "AI code agent leaderboard", "tool-use evaluation" to identify 1–2 more public benchmarks testing multi-step reasoning, long-horizon planning, or cross-domain coding tasks. Candidates to investigate:
- **SWE-bench Lite** (subset of Verified, faster to run)
- **Pexpect challenges** / **LiveCodeBench** (long-horizon programming)
- **OpenAI evals** (tool-use / function calling)
- **Anthropic benchmarks** (if publicly published)

---

## Sourced Comparison Table

| Benchmark | Latest Model | Latest Score | Published Date | License | Task Count | $/Task (pub. or repro.) | Estimated $/Run | Task Shape vs ~10-min Framing | Repo | Confidence |
|-----------|--------------|---------------|---|---------|-----------|-----------|-----------|-----------|-----------|-----------|
| **SWE-bench Verified** | Claude Sonnet 4.5 | 77.2% pass@1 | 2025-09-29 | MIT | 500 real issues | (source needed) | (source needed) | Fix a real GitHub issue in Python. **Task duration and framing comparison require primary source.** | https://github.com/SWE-bench/SWE-bench | Tier 2 (Anthropic's announcement for the score; task count and license checked 2026-12-14; leaderboard not fetched) |
| **SWE-bench Lite** | (varies by leaderboard) | (varies) | 2024 | MIT | 300 issues (subset of full SWE-bench) | (source needed) | (source needed) | Subset of full SWE-bench; faster to run than Verified, same task shape. | https://github.com/SWE-bench/SWE-bench | Tier 3 (not yet checked against the repo or leaderboard) |
| **Terminal-Bench** | (pending verification) | (pending) | (pending) | (pending) | (pending) | (pending) | (pending) | Execute a bash goal state; likely 2–5 min per task. | (pending URL) | *Needs web access to fetch leaderboard and repo* |
| **Aider Polyglot** | (pending verification) | (pending) | (pending) | (pending) | (pending) | (pending) | (pending) | Multi-language code editing; task shape varies by language. | https://github.com/Aider-AI/aider | *Needs verification of polyglot-specific benchmark* |
| **τ-bench** | (pending verification) | (pending) | (pending) | (pending) | (pending) | (pending) | (pending) | Conversational agent with tool use; multi-turn tasks. | (pending URL) | *Needs web access to verify active/maintained status* |

**Note on SWE-bench data:** 
- **Task count (500):** checked 2026-12-14 against OpenAI's launch post (https://openai.com/index/introducing-swe-bench-verified/: "500 samples verified to be non-problematic by human annotators") and the benchmark site (https://swebench.com/verified). Epoch AI runs 484 of them on its own infrastructure (https://epoch.ai/benchmarks/swe-bench-verified), so a published score's denominator should be checked.
- **License (MIT):** checked 2026-12-14 from the repo README's license section and the `swebench` PyPI classifier ("OSI Approved :: MIT License"); the LICENSE.md file itself was not opened. The repo moved from princeton-nlp to https://github.com/SWE-bench/SWE-bench. This is the harness's license; the task repositories carry their own.
- **Latest baseline (Claude Sonnet 4.5, 77.2%, 2025-09-29):** from Anthropic's announcement (https://www.anthropic.com/news/claude-sonnet-4-5): averaged over 10 trials on all 500 tasks, no test-time compute, a bash + string-replace editing scaffold (82% with parallel compute). This is the vendor's own report, not an independent run; newer leaderboard entries may exist.
- **Earlier wording corrected:** the first draft said these were "verified from the official repo" while web access was blocked for that session; they were not checked until 2026-12-14.
- **Cost figures ("source needed"):** Current placeholders. SWE-bench's own papers and cost reports do not publish standardized $/task figures for agentic runs. Per-task cost depends on model (Claude tokens consumed), inference provider, and harness implementation. A reproduction report with cited model, tokens, and cost would be needed here (see "Cost-to-run reasoning" in Methodology section).
- **Task duration (~10 min framing):** Needs primary source from official SWE-bench paper or documentation to verify duration per task.

**Rows with "pending" fields** indicate that the research fork hit permission limits (WebFetch blocked in don't-ask mode). The SWE-bench Verified score comes from Anthropic's 2025-09-29 announcement (primary). `local-models-review-2026-11-11.md` is an internal repo doc and counts as a **secondary** source (it quotes the announcement); the local-model scores taken from it are secondary too. Remaining rows require manual fetching of repos and leaderboards to meet the "primary sources only" gate.

### Reading this table

- **Latest Model:** the model name as cited in the benchmark's official leaderboard.
- **Latest Score:** the benchmark's chosen metric (success rate, pass@1, accuracy %, etc.). Exact same metric for all; if a benchmark has multiple, show the primary one (usually how the leaderboard sorts).
- **Published Date:** when this baseline was first published (leaderboard date if the benchmark is live; paper pub date otherwise).
- **License:** copied from the benchmark repo's LICENSE file. If the repo uses a compound license (e.g., code is Apache 2.0, data is CC-BY), shown as `code: Apache 2.0 | data: CC-BY`.
- **Task Count:** total number of tasks/problems the benchmark includes.
- **$/Task:** cost to run a single task, either from the benchmark's published cost report or derived from a reproduction report (shown as `${cost} (from ${source})`). If the benchmark is free to run (e.g., open-source tasks, run locally), shown as `free (self-hosted)`.
- **Estimated $/Run:** cost to run the entire benchmark once (task count × $/task, or a cited total). Shown as `~$X (est.)` if extrapolated; `$X (reported)` if published.
- **Task Shape:** brief description of a single task (e.g., "fix a failing test in Python," "terminal command to solve a goal state," "edit code across multiple files") and estimated duration, mapped against MARVIN's "~10-minute repeatable coding task" framing.
- **Repo:** URL to the benchmark's official repository or leaderboard.
- **Confidence:** research tier (1, 2, or 3), plus any caveats (e.g., "Tier 2 — official leaderboard; note the Feb 2026 scaffold version differs from Jan versions; both are shown below").

---

## Disagreement Handling (Primary Sources)

**SWE-bench Verified — Single primary source, secondary corroboration:**

| Source | Model | Score | Date | Scaffold Notes |
|--------|-------|-------|------|---|
| Anthropic official announcement (PRIMARY) | Claude Sonnet 4.5 | 77.2% | 2025-09-29 | Current scaffold (Verified subset, as of announcement) |
| Repo local-models research doc (SECONDARY — quotes Anthropic) | Claude Sonnet 4.5 | 77.2% | 2026-11-11 | Cites Anthropic announcement; zero additional variance, confirming consistency |
| Same doc: local models (SECONDARY) | Qwen3.5-9B | 50.0–51.2% | 2026-11 | Ranges across JetBrains and Liquid harnesses; indicates harness-dependent variance (1.2 point spread) |

**Finding:** Claude Sonnet 4.5 score (77.2%) comes from one primary source (Anthropic announcement 2025-09-29); a secondary source (repo research doc) quotes the same announcement with zero independent variance, confirming consistency but not adding a second independent measurement. Qwen3.5-9B shows 1.2-point harness-dependent variance (50.0–51.2% across JetBrains and Liquid harnesses) from a secondary source. The 9-point gap to Qwen3.5-4B (41.2%) represents a different model size (9B vs 4B), not quantization; both scores come from the same secondary source (local-models doc), so this harness sensitivity (and size-dependent gap) is documented but unverified against a primary benchmark run. This suggests that our own runs are needed for a credible local-model baseline.

**Remaining disagreements (pending web access):**
- Terminal-Bench, Aider polyglot, τ-bench: no disagreement data available until leaderboards are fetched.

---

## Non-Viable Candidates

**Current status:** pending web access to verify maintenance and viability of Terminal-Bench, Aider polyglot, τ-bench, and to search for additional candidates. No candidates have yet been confirmed as non-viable.

**Expected assessment** (after web fetch permission granted):
- Each named candidate will be checked for: (a) active maintenance (last commit/leaderboard update in 2024–2026), (b) public leaderboard or reproducible harness, (c) documented cost or free/open-source, (d) no paywalls or licensing restrictions that conflict with MARVIN's use.
- Candidates deprecated, paywalled, or unreproducible will be listed here with reason and evidence link.

---

## MARVIN-Niche Capabilities: No Published Number

The owner's comment explicitly named three capabilities MARVIN demonstrates but no published agentic-coding benchmark measures:

1. **Cross-machine pipeline:** work handed off between machines (e.g., ticket researched on a laptop, PR opened on a desktop Mini), with state maintained across the handoff via MARVIN's persistence.
2. **Memory/recall:** answering a question about past work from earlier conversations, reconstructed from MARVIN's saved notes and reasoning logs.
3. **Ticket-to-merged-PR end-to-end:** a single task spanning multiple tools and phases (issue triage, code planning, edits, test fixes, PR review and approval), not an isolated problem-solving task.

**Measurement:** no published benchmark tests these. Run 31's harness (`bench/cost_validation.sh`, `bench/cost_report.py`, PR #1036, run 2026-11-02) is the only current measurement. Reusing it for a future "MARVIN vs. published benchmarks on MARVIN-niche tasks" comparison would require:
- Adapting the five coding tasks to include cross-machine handoffs and memory-dependent steps.
- Instrumentation of the ticket-system integration (GitHub API).

**Status:** pending owner decision (see Decisions section below). Not included in the published-benchmark table above, since these capabilities have no published baseline to compare against.

---

## Methodology & Confidence Notes

### Primary-source gate
Every published baseline cites the benchmark's own leaderboard, paper (with table, scaffold version, date), or official repo — not a blog summary or secondary mention. See "Confidence" column per row; Tier 3 appears only if no Tier 1–2 source exists.

### Cost-to-run reasoning
Cost estimates show their arithmetic (e.g., "150 tasks × $0.001/task = ~$0.15") or cite a published reproduction report with the model and date. Marketing claims (e.g., vendor's own cost figure without breakdown) are not used. For agentic benchmarks, cost per task is determined by: (task count) × (tokens consumed per task) × ($ per 1M tokens for the chosen model). A valid cost source must cite all three components with evidence (reproduction report with instrumentation, or official benchmark documentation).

### License verification
License field read from the benchmark repo's actual LICENSE file or metadata endpoint, not inferred from paper prose or website policy. Included to inform later adoption decisions.

### MARVIN-pitch mapping
"Task shape vs ~10-min framing" states whether the benchmark's per-instance tasks match MARVIN's target use case (repeatable ~10-minute tasks), or what the actual duration/shape is (e.g., "single task ~5 min, requires codebase navigation" vs. "single task ~1 hour, long-horizon reasoning"). Duration must be cited from the benchmark's official documentation or paper; unsupported claims are marked as requiring a source.

---

## Related Work & References

- **Run 31 (marvin#645, 2026-11-02):** "Does MARVIN cut the cost of AI-assisted work?" — the owner's original motivation for this ticket, showing MARVIN costs +54% per task on 5 coding tasks but wins on knowledge-base questions (3/3 vs. 0/3). Shaped the owner's 2026-11-11 redirect from "run more A/B tests" to "gather published numbers instead."  
  Source: `bench/RESULTS.md`, Run 31 section, `bench/cost_validation.sh` reproduction steps.

---

## Decisions

<!-- marvin:decisions -->
### candidates: Which published benchmarks go in this doc?
- [ ] A: SWE-bench Verified only (closest to "fix a real bug end to end," most widely cited)
- [ ] B: SWE-bench Verified + Terminal-Bench (adds general agentic/terminal-ops coverage)
- [ ] C: SWE-bench Verified + Terminal-Bench + Aider polyglot (adds multi-language code-editing)
- [ ] D: All four named in the owner's comment — SWE-bench Verified, Terminal-Bench, Aider polyglot, τ-bench — plus whatever else turns up in the search (broadest first pass)

### niche: Run our own head-to-head on MARVIN-niche capabilities (no published number exists)?
- [ ] Yes — reuse Run 31's harness (`bench/cost_validation.sh`) for cross-machine pipeline / memory-recall / ticket-to-merged-PR once the published-benchmark doc is picked
- [ ] No — published-benchmark comparison alone is enough for the investor pitch
- [ ] Not now — revisit after M2 (default build)

### where: Where should the sourced comparison doc live?
- [ ] A: New repo doc (this file), PR carries the Decisions block
- [ ] B: Directly in the issue body of #645, replacing the two now-stale `task`/`quality` decisions
- [ ] C: Both — doc in the repo, issue body links to it

---

## Document Status

**Current status (2026-12-04):**
- ✅ **Decisions block:** validated against `decisions.js` parser rules (3 required choice questions, 3–4 options each, correct id format, no duplicates)
- ◐ **SWE-bench Verified:** partial. Score (Anthropic announcement 2025-09-29, primary), task count and license (checked 2026-12-14) are sourced; $/task, $/run and task duration are "(source needed)"
- ◐ **SWE-bench Lite:** listed as a candidate; its numbers are not yet checked against the repo (Tier 3)
- ⏳ **Terminal-Bench, Aider polyglot, τ-bench, +1–2 additional:** blocked on WebFetch permission (need to fetch leaderboards and repos to verify maintenance, baseline scores, licensing, cost)

**What's holding this back:**
The document is otherwise complete and ready for review. The only blocking issue is WebFetch permission to fetch the remaining benchmarks' primary sources (GitHub repos, HuggingFace leaderboards). Current setup: Claude Code in don't-ask mode, which blocks both Bash-based web fetches and WebFetch tool. The design doc explicitly gates on "primary sources only" — secondary summaries are out.

**Workaround options:**
1. Grant WebFetch permission for this session, then re-run the research step, or
2. Manually fetch the remaining benchmark repos/leaderboards and edit the doc to populate the remaining rows, or
3. Open the PR with the current partial state (SWE-bench data complete, others flagged "pending web access") and complete the remaining rows in a follow-up once permission is available.

**If this PR is opened as-is:**
- The Decisions block is valid and will not be refused by the merge gate (`DECISIONS_UNPARSED` / `DECISIONS_NOT_ASKABLE`).
- The table is transparently incomplete: SWE-bench Verified's score, size and license are sourced, its costs and duration are not, and the others are marked "pending verification."
- The owner can answer the Decisions questions (which benchmarks to pursue, whether to run MARVIN-niche head-to-head, where to live).
- A follow-up commit can populate the remaining benchmarks once web access is available.

