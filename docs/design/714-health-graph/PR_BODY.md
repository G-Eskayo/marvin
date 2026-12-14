# Health graph mock-up: 2–3 directions for code health visualization (marvin#714)

## Summary

This PR delivers a static, offline-driveable mock-up for comparing 2–3 real, interactive-feeling directions for the health graph visualization without touching the real app. The mock-up reuses the established "mock-up for approval" shape from every prior design-only ticket in this repo (`docs/design/847-health-card/`, `864-projects-shipped/`, etc.): a pure, tested view-logic module + static HTML + sample fixtures + screenshots.

**Status: mock-up for approval** — the real dashboard is unchanged. Zero new dependencies, zero production-code risk (no changes under `dashboard/src`, `lib/`, or any other production path).

## What's Built

1. **Pure logic module** (`docs/design/714-health-graph/health_graph_view.js`, tested) — state classification (7 states: called-expected, called-unexpected, missed, failed, repeat-failure-grouped-by-cause, unmonitored, stale), clustering for large graphs, colour-blind-safe styling (shape+icon independent of colour), drill-down level model (whole graph → cluster/file → node history → failing step), `source()` helper for data labeling, staleness gradient, and narrow-width flag.

2. **Comprehensive tests** (`dashboard/test/health_graph_view.test.js`) — all 44 tests pass, covering all 10 scenarios from the ticket's "How we'll try to break it" section: hundreds of nodes, all-red rollup, colour-blind safety, empty input, malformed records, missing data sources, repeat failures grouped by cause, staleness gradient, narrow-width layout, and concurrency/permissions (explicitly out of scope).

3. **Sample fixtures** (`sample_data.js`) — normal state, hundreds-of-nodes, all-red, empty, malformed-record, stale, missing-source, narrow-boundary, repeat-failures. Each demonstrates one edge case or requirement.

4. **Interactive mock-up** (`index.html`) — 3 selectable directions (a: graph+clustering, b: hierarchical tree, c: timeline) × 9 fixtures × 4 drill-down levels × 2 widths. Every state from step 1 rendered live, captioned with real data source or build-ticket gap. Query params: `?direction=a|b|c&fixture=<id>&level=<n>`.

5. **Screenshot script** (`shoot.mjs`) — reuses 847's `playwright-core`/Chrome-env pattern. Generates evidence table for PR. Run locally on a Mac with Chrome: `node docs/design/714-health-graph/shoot.mjs <outDir>`.

6. **Documentation** (`README.md`) — status, how to open, direction/fixture/level legend, real vs. build-ticket-gap data sources (hook stamp ✓, per-run-event-log ✗, graphify-query-calls partial, retrieval-eval ✓), narrow-width handling, state-style reference, out-of-scope note for concurrency/permissions.

## Data Sources — Gaps Identified

| Source | Status | Real File | Build-Ticket Gap |
|--------|--------|-----------|------------------|
| Hook stamp (freshness) | ✓ Real | `~/.agents/var/marvin.db` | None |
| Per-run event log | ✗ **Build gap** | `~/.cache/graphify-rebuild.log` | Unstructured; no trigger/outcome fields. Structured log is new work. |
| `graphify query` calls | Partial | `lib/tool_usage.py` has all Bash calls | Filtering for `^graphify query` specifically is new work. |
| Retrieval eval | ✓ Real | `bench/RESULTS.md` | None |

The mock-up labels each data gap plainly in the UI and README, so the owner knows where real integration work is needed after this approval.

## Evidence Table (Screenshot Workflow)

The screenshot script generates evidence covering:

| Direction | Fixture | Levels | Widths | Count |
|-----------|---------|--------|--------|-------|
| A (Graph+Clustering) | 4 (normal, hundreds, all-red, empty) | 0–3 | 1180, 820 | 32 |
| B (Tree) | 3 (normal, repeat-failures, stale) | 0–2 | 1180, 820 | 18 |
| C (Timeline) | 3 (normal, malformed, missing-source) | 0–2 | 1180, 820 | 18 |
| **Total** | | | | **68 screenshots** |

Each direction draws its own first two levels: A as cause clusters, B as a module tree (one card per module, then every module open), C as an event log (newest first, then grouped by severity). Levels 2 and 3 (node history, failing step) are the same detail panels in all three, with named states when there is no node or nothing failed. All at normal (1180px) and narrow (< 900px) widths.

**To generate evidence locally:**
```
cd docs/design/714-health-graph
node shoot.mjs ./shots
# Generates 68 PNG files for the PR evidence table
```

## Decisions

**For the owner** — the following choices surface during approval:

1. **Direction choice** — which layout (A: graph+clustering, B: tree hierarchy, C: timeline) best serves the use case? Or a hybrid?
   - Sub-choice for A: clustering threshold (currently 100 nodes) — above this, group by cause?
   - Sub-choice for B/C: drill-down depth — stop at cluster, or go deeper to individual steps?

2. **Narrow-width support** — required at all zoom levels, or only the primary view?

3. **Colour-blind safety** — confirm the shape+icon pairs (circle✓ diamond⚠ square◯ circle✕ star✕×N square— circle?) are sufficiently distinct?

4. **Grouping strategy for ">100 nodes"** — group by cause (current), by file, by severity, or configurable?

Owner's answer will file a follow-up build ticket to implement the chosen direction in the real dashboard (out of scope for this ticket).

## Acceptance Criteria ✓

- [x] Scaffold structure matches 847-health-card/ pattern exactly
- [x] Pure logic module tested (all 10 scenarios from ticket)
- [x] Sample fixtures cover all edge cases
- [x] index.html interactive with 2–3 directions and all drill-down levels
- [x] README documents real vs. build-ticket-gap data sources
- [x] shoot.mjs ready for local screenshot generation
- [x] No production files changed (zero `dashboard/src`, `lib/`, or other product changes)
- [x] All 44 tests passing

---

Generated with [Claude Code](https://claude.com/claude-code)
