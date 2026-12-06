# Implementation Summary: Features Coverage (marvin#1243)

## Decisions Made (Architecture-First)

1. **Sequencing**: Option A — build catalogue + coverage now, ahead of #1146/#726/#1241
2. **Ticket-filing**: Option C — all four findings auto-file; private leaks get red/urgent treatment
3. **Status-vocabulary**: Option A — sensible defaults, let Gil edit config afterward

## Completed Implementation

### Core Module: `lib/feature_parity.py`

- **`load_catalog(path)`**: Loads features catalogue from instance config, returns None if missing
- **`catalog_path()`**: Returns path to `config/features-catalog.json` in the instance
- **`catalog_rules(catalog)`**: Compiles each feature into profile_parity-compatible rule shapes
  - Reuses existing rule kinds: `require`, `title_near`, `count`, `forbid`
  - Each rule scoped to `fields: ["(all)"]` (the aggregated text field)
  - Handles private features with `forbid + private + public_only`
  - Supports status vocabulary matching via `title_near`
  - Supports count validation via `count` rules
- **`run(catalog)`**: Calls `profile_parity.run()` with generated rules
- **`check()`**: Health check wrapper with caching (6-hour refresh, digests for invalidation)
- **`health_row(report)`**: Formats Health UI row (green when all surfaces match)
- **`sweep(report)`**: Placeholder for ticket filing (awaits #1146 publishing loop)

### Profile Parity Extension: `lib/profile_parity.py`

- **Line 377**: Added aggregated `"(all)"` field in `check_surface()` — zero new reader code
  - Joins all text fields with spaces
  - Enables catalogue rules to match across all fields without knowing which one has text

### Test Suite: `lib/tests/test_feature_parity.py`

16 comprehensive tests covering:
- Rule compilation from catalogue
- Feature name and alias matching
- Missing feature detection
- Status mismatch flagging
- Private feature leak detection (public surface = flagged, private surface = OK)
- Feature renaming by ID (not name)
- Number/count validation
- Retired feature handling
- Health row severity (green/yellow/unknown)
- Empty catalogue handling
- Malformed entries skipped (not crashed)

### Health Check Registration: `lib/health_checks.py`

- **`check_features_coverage()`**: Returns health row from `feature_parity.check()`
- Registered in `default_checks()` list at desired position (before site:published)

### Documentation

- **`CONTEXT.md`**: New "Features coverage" section alongside "Profile parity"
  - Explains surfaces, coverage rules, Status vocabulary, caching behavior
- **`docs/agents/features-catalogue.md`**: Guide for #726 and #1241
  - Catalogue entry schema
  - Explanation of `source` field for ticket ownership tracking
  - Ticket filing pattern via sweep()

## Schema: `config/features-catalog.json` (in the instance)

```json
{
  "features": {
    "feature-id": {
      "name": "Display Name",
      "aliases": ["Alias 1", "Alias 2"],
      "value_line": "One-line user value",
      "status": {
        "value": "shipped|in_testing|planned|retired",
        "since": "2026-12-06",
        "evidence": "PR #N or ticket reference",
        "source": "hand-written|addon-loader:marvin-mobile|value-metrics:site"
      },
      "public": true,
      "numbers": {"site": 1, "readme": 2},
      "surfaces": ["site", "readme", "portfolio"]
    }
  },
  "surfaces": [
    {"id": "site", "label": "Site", "kind": "file", "public": true, "path": "..."},
    {"id": "readme", "label": "README", "kind": "file", "public": true, "path": "..."}
  ],
  "status_vocabulary": {
    "shipped": ["shipped", "built", "live", "in production", "released"],
    "in_testing": ["in testing", "testflight", "beta"],
    "planned": ["planned", "coming soon", "in progress"],
    "retired": ["retired", "sunset", "discontinued"]
  }
}
```

## What's Still TODO

1. **Hand-write first catalogue entries** (data, in private instance)
   - MARVIN Mobile, Voice, Portfolio add-on examples
   - Each with `source`, `status`, `evidence` populated
   - Would be: `~/.agents/instance/config/features-catalog.json`
   - This is the step that would have caught the "Built, in testing" vs. "In progress" Mobile drift

2. **Implement full `sweep()` function** (awaits #1146 publishing loop)
   - File/update one GitHub ticket per coverage finding
   - Idempotent: ticket already in needs-info stays untouched
   - Closes/quiets tickets when finding disappears
   - Uses ticket_pipeline / mr_raiser pattern for DI
   - Marks findings' tickets based on `source` field

3. **Test the implementation** against real surfaces
   - Run `pytest lib/tests/test_feature_parity.py -v`
   - Check that catalogue loading works
   - Verify rules compile correctly from real catalogue

## Extension Points for #726 and #1241

The `source` field in catalogue entries tells the coverage check's ticket sweep which team owns
updating each entry:

- **#726 (add-on loader)**: set `source: "addon-loader:marvin-mobile"` on features
- **#1241 (value metrics)**: set `source: "value-metrics:marvin-site"` for numbers map

When these tickets land, drift becomes actionable: tickets point to the right team.

## Testing Guidance

```bash
# Run feature parity tests
~/.agents/venv/bin/python -m pytest lib/tests/test_feature_parity.py -v

# Test the module standalone
~/.agents/venv/bin/python lib/feature_parity.py --no-cache --json

# Check health integration
~/.agents/venv/bin/python lib/health_checks.py | grep features:coverage
```

## Design Rationale

**Why extend profile_parity instead of building parallel code:**
- Reuses five years of readers, caching, error handling, redaction logic
- Same rule engine already handles all four validation types
- One "(all)" field aggregation costs zero new reader code
- Catalogue rules compile to the same shape profile_parity expects
- Health row contract, digest-based cache invalidation, all inherited

**Why no new PR-authoring code:**
- Existing ticket_pipeline → mr_raiser → ticket_promotion chain already proven
- sweep() follows parked.py's exact idempotency pattern
- DI seam (like `ticket_creator` parameter) keeps tests fast

**Why hand-fed catalogue is OK now:**
- #1146 is still unbuilt; real-time publishing loop isn't ready
- Having the check work today (with hand entries, with drift findings) is the key proof
- #726 and #1241 can feed it later without changing feature_parity.py at all
