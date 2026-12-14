# Health graph mock-up (marvin#714)

**Status: mock-up for approval (owner's decision: `#1293` t714-first). The real dashboard is unchanged.**

Open `index.html` straight from Finder in Chrome, or with `?direction=a|b|c&fixture=<id>&level=<n>`. Every card is live and responds to clicks for drill-down navigation.

## Directions

Three selectable layout/grouping strategies for code health visualization:

- **Direction A: Graph + Clustering** (`direction=a`) — force-directed graph with nodes clustered by cause above 100 nodes. Drill-down: whole graph → cluster → node history → failing step.
- **Direction B: Hierarchical Tree** (`direction=b`) — tree hierarchy by file/module. Reflects code structure. Level 0: one card per module with its check and failure counts; level 1: every module open into its checks. The module is the id before its first dash, standing in for a file until real nodes carry one.
- **Direction C: Timeline** (`direction=c`) — newest-first event log grouped by severity. Reflects temporal order. Level 0: the whole log, newest first; level 1: grouped Failed / Needs a look / Fine / Stale or unmonitored, newest first in each.

## Fixtures

Test each fixture by appending `?fixture=<id>`:

- `normal` (default) — mix of called (green), missed/unexpected (yellow), failed (red)
- `hundreds-of-nodes` — 150 nodes; clustering kicks in
- `all-red` — 15 failures; demonstrates common-cause rollup
- `empty` — zero nodes; demonstrates empty state
- `malformed-record` — missing cause, timestamp, trigger; fallback to "unknown"
- `stale` — nodes older than their tolerance; opacity desaturates per staleness gradient
- `missing-source` — no checked_at/tolerance_ms; demonstrates "not enough data yet"
- `narrow-boundary` — exactly 100 nodes (at clustering threshold)
- `repeat-failures` — identical consecutive failures; grouped by cause with count

## Drill-down Levels

Navigate via buttons in the page or append `?level=<n>`:

- **Level 0: Whole graph** — all nodes/edges at once
- **Level 1: Cluster / File** — grouped by cause (or by file in Direction B)
- **Level 2: Node history** — single node's recent history
- **Level 3: Failing step** — drill into one failure's details and cause

## Data Sources

| Source | Status | Real file / build-ticket gap |
|--------|--------|------------------------------|
| Hook stamp (freshness record) | Real | `~/.agents/var/marvin.db` (via `lib/graphify_freshness.py`) |
| Per-run event log | **Build-ticket gap** | `~/.cache/graphify-rebuild.log` (unstructured, no trigger/outcome fields; structured log is new work) |
| `graphify query` calls | **Partially real, filter is new** | `lib/tool_usage.py` has all Bash calls; filtering for `^graphify query` is new work |
| Retrieval eval | Real | `bench/RESULTS.md` (rg hit@5 0.67 vs graphify 0.38; multi-hop rg 3/4 vs graphify 0/4) |

## Narrow Width

At width < 900px:
- Grid switches to 1 column
- Text does not clip or force horizontal scroll
- Drill-down navigation remains responsive

Resize the window to test responsiveness.

## State Styles (Colour-blind Safe)

Every state has a unique (shape, icon) pair independent of colour:

| State | Severity | Shape | Icon | Example |
|-------|----------|-------|------|---------|
| Called (expected) | Green | Circle | ✓ | `graphify query` succeeded |
| Called (unexpected) | Yellow | Diamond | ⚠ | `graphify query` returned partial data |
| Missed | Yellow | Square | ◯ | Expected `graphify query` but didn't run |
| Failed | Red | Circle | ✕ | `graphify query` crashed |
| Repeat failure (grouped) | Red | Star | ✕×N | 5 consecutive `graphify query` timeouts |
| Unmonitored | Unmonitored (grey) | Square | — | No check defined for this call |
| Stale (data gap) | Unknown (grey) | Circle | ? | Data older than tolerance; opacity desaturates |

## Out of Scope (Stated Explicitly)

**Concurrency and file permissions** are explicitly out of scope here. This is a static, offline HTML mock-up reading no live files and taking no input from outside, so file-permission and concurrent-writer failures aren't reachable. Those are already covered by `lib/graphify_freshness.py`'s `fcntl` lock in production code.

## Next Steps (After Owner Approval)

The owner's decision on direction and sub-choices (clustering threshold, drill-down depth, grouping strategy) will file a follow-up build ticket to implement the chosen direction in the real dashboard. See the PR's Decisions section for the choices surfaced while building this mock-up.
