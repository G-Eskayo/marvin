Confirmed the pattern uses `FakeGitHub` fixtures from `test_resume_check`, temp dirs, and a "GitHub is a fake answering the real query" testing philosophy — the same seam I'll reuse. I have everything needed to write the plan.

---

## North-star fit

**Reuses before adding anything new:**
- `lib/profile_parity.py`'s entire engine — surface readers (`url`/`pdf`/`file`/`git`/`github` in `READERS`), rule kinds (`forbid`, `count`, `title_near`, `require` in `_apply`), the honesty-by-construction contract (`Unreachable` → "couldn't check", a broken rule → a finding, private values redacted via `_redact`/`_private_patterns`), and the digest-cached `check()`/`health_row()` shape. The ticket itself says "extend `profile_parity.py` with a coverage pass" — this plan does that literally, adding one new aggregated-text field per surface and a small catalogue→rules compiler, rather than a parallel reader/rule stack.
- `lib/parked.py`'s `sweep()` idempotency pattern (file once, not every run; two Macs sweeping make the same single change; an answered/fixed item is left alone) for turning a drift finding into a ticket — the one piece of "the pipe" this ticket can build today.
- The *existing* ticket pipeline (`ticket_pipeline.py` → `mr_raiser.py`) to turn a filed ticket into an update or a PR. No new PR-authoring code.
- `lib/tests/test_parked.py` / `test_resume_check.FakeGitHub`'s "GitHub is a fake answering the real query" harness for every new test.

**Why simplest sufficient:** the only genuinely new mechanism needed is "is feature F mentioned anywhere on surface S, with the right status/number, and never on a public surface if private" — which collapses onto `require`/`title_near`/`count`/`forbid` once each surface's texts gain one synthetic aggregated field. No new rule-kind code, no new reader code, no new PR-opening code.

**Where it spends vs. saves:** spends one more read pass per surface on the same `REFRESH_HOURS` cadence profile_parity already pays for (reuse the same cached read where a surface is shared between the two checks, rather than fetching twice). Saves the much larger cost of building #1146's full notice→act→verify event loop just to satisfy this ticket.

**Leaves Gil more capable, not more passive:** drift becomes a named, one-shot ticket he can approve/edit — new or rewritten wording still waits for him (same rule #1146 already decided for facts vs. copy), so nothing publishes in a voice that isn't his.

**Where this ticket stops, and why:** #1146 (the publishing loop — event feed, change classifier, live Vitals run records), #726 (add-on loader manifests) and #1241 (value metrics) are all still-open, unbuilt tickets. 1243's "What to build" assumes they exist ("generated from... the add-on loader manifests," "goes through the publishing loop (#1146)"). They don't yet, so this plan builds the catalogue and coverage check as a **hand-fed, ticket-filing** system now, with explicit extension points (`source` tags) for #726/#1241 to start feeding it later, and flags the full real-time "notice" + auto-render pipe as #1146's scope, not duplicated here. This is the plan's central Decision (below) — I'm not guessing silently on a sequencing call this size.

## Decisions

<!-- marvin:decisions -->
### sequencing: Build the catalogue + coverage check now, ahead of #1146/#726/#1241?
- [ ] A: Yes — build the features catalogue (hand-written entries) and the coverage pass now; file tickets on drift through the existing ticket pipeline; let #726/#1241 start feeding the catalogue's `source` field once they land, and let #1146 take over real-time "notice" later.
- [ ] B: No — hold 1243 until #1146 exists, and scope this ticket to just the catalogue schema + doc, no coverage check yet.

### ticket-filing: Which coverage findings auto-file a ticket, vs. stay a Health row only (like `profile:parity` does today)?
- [ ] A: All four kinds (missing / status mismatch / number mismatch / private leak) auto-file, idempotently, same as `parked.py`'s sweep
- [ ] B: Only private leak auto-files (treated as urgent/red); missing/status/number stay amber Health rows until manually promoted, same as `profile:parity` today
- [ ] C: Auto-file all four, but private leak gets its own red/urgent Health severity and immediate filing, the other three keep the existing 6-hour cadence

### status-vocabulary: Default status-word buckets for matching surface text
- [ ] A: Use the default set below (shipped/in_testing/planned/retired with common synonyms) and let Gil edit the config file afterward
- [ ] B: Gil specifies the exact wording per status before this is built, since getting this wrong reproduces the ticket's own motivating bug ("Built, in testing" vs. "In progress")

<!--
Default vocabulary for option A:
  shipped:    shipped, built, live, in production, released, GA
  in_testing: in testing, testflight, beta, testing now
  planned:    planned, coming soon, in progress, upcoming
  retired:    retired, sunset, no longer available, discontinued
-->

## Tests (written first)

From the ticket's "How we'll try to break it":
1. A surface hand-edited to differ from the source is flagged, never silently overwritten — coverage run never mutates a surface's fixture file; a finding appears instead of a write.
2. A feature renamed (catalogue `name` changes, `id` stays) is still tracked correctly — no duplicate ticket, no false "missing" against the old wording when an `aliases` pattern still matches.
3. An add-on removed is marked retired, never left claiming it's live — a surface still saying "shipped"/"live" for a catalogue-`retired` feature is flagged as a mismatch, not silently dropped.

From the acceptance criteria:
4. Missing feature on a surface that should carry it → finding naming the surface and the feature.
5. Status mismatch (surface text's status word isn't in the catalogue's declared status's allowed set) → finding with was/want.
6. Number mismatch (a number near the feature's mention disagrees with the catalogue) → finding with was/want.
7. A private feature's name/id on a public surface → finding; the same feature on a private-only surface → no finding.
8. A private feature's value is redacted in every output (Health row, filed ticket body) — never printed raw, same contract as `profile_parity`'s `REDACTED`.
9. Drift → a ticket is filed exactly once (idempotent); a second sweep over the same unresolved finding doesn't duplicate it; two concurrent sweeps (both Macs) produce the same single ticket — modeled directly on `test_parked.py`'s existing concurrency case.
10. A finding that disappears (surface now fixed) doesn't get re-filed or reopened.

Misuse the two sections above didn't name:
11. Malformed catalogue (bad JSON, not an object, a feature missing `id`/`status`) is a finding naming the bad entry, never a crash — same `ValueError`/rule-error contract as `profile_parity.load_facts`/`_apply`.
12. Empty catalogue (`features: {}`) is a clean no-op: zero findings, zero tickets, a green Health row ("0 features tracked"), not "unknown."
13. Huge catalogue (hundreds of features × many surfaces) stays bounded — reuses `run()`'s existing `ThreadPoolExecutor` cap; cost stated as O(features × surfaces) rule evaluations per surface read.
14. Each surface-reading dependency failing (unreachable URL, missing git checkout, `gh` down) is "couldn't check," never a false pass — direct reuse of `Unreachable` handling.
15. Wrong permissions: the ticket-filing `gh` call fails (auth/perm) → reported, not swallowed, and doesn't stop other surfaces' findings from being reported.
16. Stale state: an unchanged catalogue within `REFRESH_HOURS` returns the cached report; a changed catalogue (new digest) busts the cache immediately even mid-window — reuses `check()`'s existing digest contract.
17. A person's mistake: a bad regex in a feature's `aliases`/pattern is a rule-error for that feature only, not a crash that hides every other feature's findings — reuses `evaluate()`'s per-rule try/except.
18. Wrong schema shape: catalogue file is a JSON list instead of an object → reported as unreadable, never a crash (same `load_facts` "not a JSON object" contract).

## Task List

1. Decisions above answered by Gil (sequencing, ticket-filing policy, status vocabulary) — blocks everything else, since the compiler and severity logic depend on the answers.
2. Define the features-catalogue schema (`config/features-catalog.json` in the instance, read via `instance.path()` exactly like `public-profile.json`): `schema`, `features` keyed by stable `id` (`name`, `aliases`, `value_line`, `status{value,since,evidence,source}`, `public`, `numbers`, `surfaces`), `surfaces` (same shape as `profile_parity`'s), `status_vocabulary`. Document it in CONTEXT.md alongside the existing "Profile parity" entry.
3. In `lib/profile_parity.py`: inject one aggregated `"(all)"` text entry per surface in `check_surface` (joined, squashed text of every field already read for that surface) — zero new reader code.
4. Add `catalog_rules(catalog) -> list[dict]`: compiles each feature into existing rule shapes scoped to `fields: ["(all)"]` — `require` for presence (missing), `title_near` for status mismatch (feature name as `near`, `status_vocabulary` entries as `title`/`allowed`), `count` for number mismatch, `forbid`+`private`+`public_only` for private-feature leaks. No new rule kinds.
5. Add `load_catalog()`, `catalog_path()`, and a coverage-specific `check()`/`health_row()` pair (own `CHECK_ID` `features:coverage`, own cache file) that reuse `run()`/`evaluate()` unchanged, following the Decisions' answer on severity (private-leak possibly red/immediate vs. the rest on the existing 6-hour cadence).
6. Add `sweep()` to file (or update) a GitHub ticket per unresolved coverage finding, modeled directly on `parked.py`'s `sweep()`: idempotent (an already-open ticket for the same finding is left alone), closes/quiets when the finding disappears, injectable ticket-creation hook (same DI seam as `mr_raiser.open_pr` / `ticket_promotion.ticket_creator`) so tests never touch real GitHub.
7. Write the tests above first (`lib/tests/test_feature_parity.py` or extend `test_profile_parity.py`), using `test_resume_check.FakeGitHub` and temp-dir fixture surfaces, following `test_parked.py`'s structure.
8. Wire `features:coverage` into the Health checks registry (`lib/health_checks.py`) next to `profile:parity`.
9. Hand-write the first catalogue entries (MARVIN Mobile, Voice, Portfolio add-on, etc.) in the private instance repo, each dated and sourced, to prove the check against real surfaces — this is the step that would have caught the "Built, in testing" vs. "In progress" Mobile-status drift the ticket cites.
10. CONTEXT.md entry for the catalogue + coverage check (doc-first, before/alongside the code, per repo convention) and a short note in `docs/agents/` pointing `#726`/`#1241`'s future authors at the `source` field they should start populating.