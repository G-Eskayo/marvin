# Features catalogue sourcing (marvin#1243)

The features catalogue (`config/features-catalog.json` in the instance) is the single source for MARVIN's
feature list, status (shipped/in_testing/planned/retired), and expected counts, piped to every surface:
site, README, portfolio pages, etc. The coverage check (`lib/feature_parity.py`) watches for drift.

## Catalogue entry structure

Each feature in the `features` object is keyed by a stable `id` and carries:

- `name`: the feature's display name (may change; `id` does not)
- `aliases`: list of alternate names or aliases to match against (e.g., "Mobile app" for "MARVIN Mobile")
- `value_line`: one-line user-facing value proposition
- `status`: object with:
  - `value`: one of `shipped`, `in_testing`, `planned`, `retired`
  - `since`: ISO date when this status was set
  - `evidence`: link or reference proving this status (ticket, branch, PR, etc.)
  - `source`: **[key field for ticket #726 and #1241]** where this entry came from (see below)
- `public`: boolean; if false, the feature is private and must never appear on public surfaces (checked)
- `numbers`: map of surface-name to expected count (e.g., `{"site": 1, "readme": 2}`) for validating counts
- `surfaces`: list of surface ids where this feature should be mentioned

## The `source` field

The `source` is where this entry's data comes from. When hand-written (the initial catalogue entries), it carries
a date and author:

```json
"source": "hand-written by Gil, 2026-12-06"
```

Ticket **#726** (add-on loader manifests) and **#1241** (value metrics) will start feeding the catalogue's raw data:

- **#726**: add-on loader manifests should populate `name`, `aliases`, `public`, and `source` → `"addon-loader:marvin-mobile"`
- **#1241**: value metrics should populate `numbers` and `source` → `"value-metrics:marvin-site"` (and the numbers map)

When these tickets land, the **source** field will tell the coverage check's ticket sweep which team owns
updating each entry, so "MARVIN Mobile is planned but we haven't updated the catalogue" becomes a ticket
pointing to the right place, not a dangling drift finding.

## For authors of #726 and #1241

Before closing your ticket, verify that:

1. At least one feature entry carries your team's new `source` tag (e.g., `addon-loader:marvin-mobile`)
2. The coverage check runs and produces either green (all surfaces match) or amber (findings are filed as tickets)
3. The first few feature entries you populate follow the schema above exactly

If the coverage check crashes or silently skips your entries, that's a bug in feature_parity.py — grep the
findings for `rule-error` and file a ticket with the malformed entry and the error message.

## Ticket filing via sweep()

The coverage check has a `sweep()` function (not yet wired up; see parked.py's sweep pattern for idempotency)
that files or updates one GitHub ticket per coverage finding, following the same grammar and idempotency rules
as the parked choices system. When a finding's `source` field names a ticket, that ticket gets the first comment.
