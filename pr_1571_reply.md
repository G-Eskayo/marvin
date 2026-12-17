## What changed

The **disk** decision asked where to measure the 4B/9B candidates on disk — the assumption being that a measurement pass would need to happen after the decision was recorded. But the measurement already happened on 2026-12-04, ten days before the decision comment (2026-12-14), via a study-only Ollama instance on MARVIN-Cold. That instance used neither the Mini's nor the laptop's disk — it was a one-time bench run, not a persistent model swap. So there's nothing to free, and the 9B model did not wait for room; it was already measured before the decision was posted.

The final model pick is **qwen3.5:4b + injection/rejection guards** (level-word guard dropped after test results showed it cut real-mail level accuracy from 9/10 to 6/10). This is already committed as `ab0717e59cde8692531efbc39c74ac1c98848f2d` on `ticket/1406-mail-model-study`, with 45 tests passing.

## No UI changes to verify

This PR touches only `lib/`, `bench/`, and docs — no dashboard or UI diff. No screenshots exist to retake.

## Earlier work: what stays

Four docs cite #1406 for other reasons (the model study itself, its build order, the Extractor interface):
- **Kept:** `instance/docs/plans/email-triage-backbone-2026-12-04.md` — cites #1406 as "the pick" source for the `Extractor` interface and build order; no disk-placement claim.
- **Kept:** `instance/docs/plans/nod-trial-2026-12-03.md` — cites #1406 as a follow-up ("score candidates on injection/phishing too"); no disk-placement claim.
- **Kept:** `~/.claude/projects/-Users-gileskayo/memory/MEMORY.md` — index line only, links to the project note; no disk-placement claim.
- **Kept:** `~/.claude/projects/-Users-gileskayo/memory/project-email-triage.md` — references #1406 as "study first, picks the extractor" in the build order; no disk-placement claim.

None of these carry a disk-placement question, so none need amending.

<!-- marvin:decisions-addressed -->
