## North-star fit

**Reuses before adding anything new:**
- The established "mock-up for approval" delivery shape used by every prior design-only ticket in this repo: `docs/design/<ticket>-<slug>/{README.md, index.html, <logic>.js, sample_data.js, shoot.mjs}`, with a pure, tested view-logic module separate from the static HTML (`docs/design/847-health-card/`, `864-projects-shipped/`, `1655-workshop-section-motion/`, `answers-are-approval-924/`). `847-health-card` is the closest precedent: a Health-tab card mock-up, driven by `?scene=<id>&view=grid|detail`, screenshotted (including an 820px-wide shot — under the 900px bar this ticket also sets) by a `shoot.mjs` using `playwright-core` already vendored in `dashboard/node_modules` (no install needed in a worktree).
- The Health tab's existing visual language, verbatim rather than inventing a new one: `SEVERITY_COLOR` in `dashboard/src/components/HealthDashboard.jsx`/`HealthDrilldown.jsx` (red/yellow/green/unknown/asleep/unmonitored), and `MoonIcon` as the live precedent for "colour never alone" (asleep is blue+moon-shaped, deliberately not red). `RecentErrors` (`HealthDashboard.jsx:70`) already renders "folded, newest first, ×count" — it **is** "grouped by cause, not a flat log" for today's single flat error list; the mock-up extends this existing component's grammar to the graph rather than inventing a new one. `lib/tool_usage.py`'s `CAUSE_RULES`/cause-bucketing is the existing model for *what* a "cause" is.
- The Map's already-settled visual rules (`CONTEXT.md` "Map colour", "Staleness gradient", "Not enough data yet"): shape as a second cue regardless of colour, grey (not a sixth severity) for staleness, never-0%-never-healthy for missing data. The code graph is explicitly "starting with the code graph" per the ticket — same lens, not a new one.
- Grid → click → drill-down navigation already shipped in `HealthDashboard.jsx`/`HealthDrilldown.jsx` is the base for the "one control per level" requirement, rather than a bespoke nav pattern.

**Why this is the simplest sufficient approach:** a static, offline-driveable `index.html` + pure JS logic module, screenshotted by a script, is the lightest thing that lets the owner compare 2–3 real, interactive-feeling directions without touching the real app — it is exactly the shape every prior "mock-up only" ticket in this repo shipped, so there's no new review burden or convention to learn. No React, no app wiring, no server.

**Where it spends/saves:** zero new dependencies, zero production-code risk (acceptance criterion: no production changes), reuses a vendored screenshot toolchain. It spends design time up front comparing directions so a later build ticket doesn't re-litigate layout — compounding leverage, not a one-off.

**Owner more capable, not more passive:** this ticket is pure Decisions-delivery — the design choice (which direction, how nodes group, how deep drill-down goes) is explicitly the owner's call (`#1293` t714-first), and the deliverable's whole job is to hand him real, inspectable options with named data sources instead of a guessed design getting built and possibly wasted. That matches north star 3 directly.

**Data-source honesty check (the ticket's "Data" bullet, verified against code, not assumed):** the ticket says to cite "hook stamp and per-run event log," `graphify query` calls via `lib/tool_usage.py`, and the retrieval eval. Checked each:
- **Hook stamp** — real: `graphify-out/.marvin_freshness.json` (`lib/graphify_freshness.py::read_stamp`), holds only the *last* attempt/success, no trigger field.
- **"Per-run event log"** — does **not** fully exist yet: today there is only `~/.cache/graphify-rebuild.log`, an unstructured `nohup ... >>LOG 2>&1` append (raw stdout/stderr of each rebuild, no structured trigger/outcome fields, no history beyond what's appended). The mock-up will say this plainly and label it as a build-ticket gap, not invent a structured log that isn't there.
- **`graphify query` calls from transcripts** — partially exists: `lib/tool_usage.py` records every `Bash` call's command text (`_extract_input`, line 171-172) but aggregates only by tool name ("Bash"), not by command pattern — there is no existing rollup that isolates `graphify query` specifically. The mock-up will cite this as "transcripts via `lib/tool_usage.py`, filtered for `^graphify query`" and flag that the filter itself is new build work.
- **Retrieval eval** — real and current: `bench/RESULTS.md` "Retrieval eval — 2026-10-26" (rg hit@5 0.67 vs graphify 0.38; multi-hop rg 3/4 vs graphify 0/4), produced by `bench/retrieval_eval.py`.

This matters because the plan corrects the ticket's framing rather than silently assuming all three sources already exist in finished form.

## Tests to write first

All in a new pure logic module (`docs/design/714-health-graph/health_graph_view.js`), tested in `dashboard/test/health_graph_view.test.js` (follows the `864-projects-shipped` placement: lives in the suite `npm test` already runs, not an orphan file). No live data, no network, no file I/O in this module — it's fed fixtures, so none of these are integration tests.

From "How we'll try to break it":
1. **Hundreds of nodes** — given N nodes above the declared group threshold, the clustering function returns grouped clusters (not N individual rows); given N below threshold, returns them ungrouped; exact boundary (N = threshold, threshold±1) test.
2. **Every node red at once** — given an all-red fixture, the rollup function doesn't throw and collapses to a legible "common cause" summary (reusing the `lib/common_cause.py`/CONTEXT.md "Common cause" fold-into-one-row idea) rather than rendering hundreds of unreadable red dots.
3. **Colour-blind / greyscale check** — a test enumerating every defined state asserts each has a **unique (shape, icon-or-label) pair independent of colour** — i.e., no two states collapse to the same mark once colour is removed.

Misuse the ticket's list didn't name:
4. **Empty input** — zero nodes/edges renders a named empty state, not a blank screen or a crash.
5. **Malformed/partial records** — a node missing `cause`, `timestamp`, or `trigger` falls back to an explicit "unknown" label, never a thrown error or a silently blank cell.
6. **Each cited dependency "failing" (missing)** — stamp file absent, per-run log absent, `tool_usage.py` output absent, retrieval eval never run: each maps to the existing "not enough data yet" state (CONTEXT.md), never a false green or a false 0.
7. **Repeats** — identical consecutive failures (same cause, same node) fold into one grouped row with a count, not N flat rows (direct test of the "repeat failure, grouped by cause" requirement, mirroring `RecentErrors`' `×count` behavior).
8. **Stale state** — a node whose `checked_at` is older than its declared tolerance desaturates per the existing staleness-gradient rule (reused, not reinvented) rather than keeping a confident colour forever.
9. **Narrow width / a person's mistake** — layout at width values between 400–900px (not only the one width shot) doesn't clip or force horizontal scroll; clicking a node with no history yet (new file, never touched) opens a drill-down that says so instead of erroring.
10. **Concurrency / wrong permissions — explicitly out of scope, stated as such**: this is a static, offline HTML mock-up reading no live files and taking no input from outside, so file-permission and concurrent-writer failures aren't reachable here (those are already covered by `lib/graphify_freshness.py`'s `fcntl` lock in production code); the README will say this rather than silently skip it.

No "Attacks" list applies: this deliverable is not outward-facing (local file, sandboxed, no form fields, no network, nothing the owner's instance exposes to anyone else), so the injection/XSS/CSRF class of tests in the north stars' testing guidance doesn't apply — stated explicitly rather than omitted silently.

## Decisions

No owner decision is needed to *execute* this plan — the ticket's scope, the 2–3-direction requirement, and the "code graph first" boundary are all already settled (`#1293` t714-first). The Decisions section the ticket itself asks for is part of the deliverable: the PR will carry a `<!-- marvin:decisions -->` block (format per `docs/agents/decisions-format.md`) letting the owner pick the chosen direction and any sub-choices that come up while designing it (e.g., the clustering threshold for "hundreds of nodes," how many drill-down levels). That block is built in step 6 below, not guessed now.

## Task List

1. Scaffold `docs/design/714-health-graph/` (`README.md`, `index.html`, `health_graph_view.js`, `sample_data.js`, `shoot.mjs`), following `docs/design/847-health-card/` exactly.
2. Write the pure logic module `health_graph_view.js` first against the tests above: state classification (called-expected, called-unexpected, missed, failed, repeat-failure-grouped-by-cause, unmonitored, stale/grey), clustering for large graphs, the shape/icon/label-per-state map (colour-blind safe), drill-down level model (whole graph → cluster/file → node history → failing step), and a `source()` helper that labels every number with its real file (or "not enough data yet" if the source is missing).
3. Write `dashboard/test/health_graph_view.test.js` covering all 10 cases above against that module; get them passing before building any markup.
4. Build `sample_data.js` fixtures: normal state, hundreds-of-nodes, all-red, empty, malformed record, stale, missing-source, narrow-boundary.
5. Build `index.html` with 2–3 selectable directions (`?direction=a|b|c`, mirroring `847`'s `?scene=`/`?view=` convention), each rendering every state from step 2 and all drill-down levels, each captioned with its real data source (and gap, where one exists per the Data section above).
6. Write `README.md` (status: mock-up for approval, how to open locally, scene/param legend, which sources are real vs. a build-ticket gap, the narrow-width note, the out-of-scope note for permissions/concurrency) and draft the PR body's Decisions section (direction choice + any sub-choices surfaced while building step 5).
7. Write `shoot.mjs` to screenshot every direction × every state, at normal width and at a width under 900px (reusing `847`'s `playwright-core`/Chrome-env pattern), for the PR's evidence table.
8. Run the screenshot script, assemble the PR with the evidence table, the Decisions block, and confirm no files under `dashboard/src`, `lib/`, or any other production path changed.
9. (Not part of this ticket's build, noted for after owner approval per acceptance criterion 4: file the follow-up build ticket from the chosen direction — out of scope here.)