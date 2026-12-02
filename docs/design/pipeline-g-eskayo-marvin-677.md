## North-star fit

Reuses the exact pattern already in `resolvePrImageUrl` (`dashboard/electron/main/pr_images.js:40`) that refuses a `..` path segment for the repo-relative `clean` path (`clean.split('/').includes('..')`) — the same check is added for `headRef`'s segments. No new abstraction, no new file: one function gets a per-segment `encodeURIComponent` pass before it's spliced into the raw.githubusercontent.com URL, mirroring the existing `blob[4].split('/').includes('..')` guard at line 35. This is the simplest sufficient fix — `encodeURIComponent` per segment is exactly what's needed (slashes preserved as separators, everything else escaped), nothing more. It spends a handful of CPU cycles per image resolution (negligible) to fix a real, recurring failure: every pipeline-branch PR currently 404s on its own screenshots, which is exactly the north-star-3 case — the owner can't see what he's being asked to approve, so he's less able to judge the work, not more. Fixing this makes him more capable (he can actually review images instead of hitting broken links or chasing sha-pinned workarounds).

No CONTEXT.md/ADR decision governs this file specifically (confirmed by grep — no existing decision contradicts or already covers this); `mr_review.js:411` confirms `pr.headRefName` (raw, unencoded, as returned by GitHub) is the value flowing into `headRef` here, which matches the ticket's framing.

## Decisions

None needed — the ticket fully specifies behavior (encode per-segment, refuse `..`, don't pre-decode) and acceptance criteria are concrete and testable.

## Tests to write first (in `dashboard/test/pr_images.test.js`)

Extending the existing `resolvePrImageUrl` test block (near line 104), one `it` covering `resolvePrImageUrl` with a `headRef` containing special characters:

1. **`#` in the ref** (acceptance criterion / ticket example): `resolvePrImageUrl('x.png', { repo: 'G-Eskayo/marvin', headRef: 'pipeline/g-eskayo/marvin#807' })` → `https://raw.githubusercontent.com/G-Eskayo/marvin/pipeline/g-eskayo/marvin%23807/x.png`. Confirms slashes are kept as segment separators and `#` is encoded.
2. **Literal `%23` already in the ref is encoded once more, not decoded first** (break attempt: a ref containing an already-escaped-looking substring): `headRef: 'foo%23bar'` → segment becomes `foo%2523bar` (the `%` itself becomes `%25`), proving no decode-then-reencode step exists.
3. **Unicode in the ref**: e.g. `headRef: 'féature/日本'` encodes correctly via `encodeURIComponent`, slash kept.
4. **A ref that is a full 40-char sha**: passes through unchanged (hex chars are untouched by `encodeURIComponent`), confirming the common case isn't broken.
5. **A `..` segment in the ref returns null**: `headRef: '../evil'` and `headRef: 'a/../b'` both → `null`.
6. **Spaces and `?` in a segment are encoded**: part of the general "special chars encoded, slashes kept" criterion.
7. **Empty or missing `headRef` still returns null** (regression guard — already covered by the existing `!headRef` check, but add explicit case since it's named in "How we'll try to break it").
8. **Repo-relative image resolution end-to-end** via `parsePrImages`: a body with `![x](docs/a.png)` and `CTX`-like context whose `headRef` is `'pipeline/g-eskayo/marvin#807'` resolves to the `%23`-encoded URL — proves the encoding reaches the real caller path (`parsePrImages` → `resolvePrImageUrl`), not just the unit function.

These cover every case in "How we'll try to break it" plus the acceptance criteria. No additional misuse case (huge/malformed input, dependency failure, concurrency, permissions, stale state) applies here: `resolvePrImageUrl` is a pure string function with no I/O, already exercised for huge/malformed bodies elsewhere in the suite (lines 87–97), and `headRef` is a bounded GitHub ref string, not user-controlled freeform input beyond what's already tested.

The 4th acceptance criterion ("a pipeline PR's repo-root images render in PR detail — screenshot on the PR") is a manual/visual check, not a unit test; it will be satisfied by construction once `resolvePrImageUrl` is correct, and can be confirmed with `marvin-show` against a real pipeline PR if one with repo-relative images is available, but isn't a new automated test.

## Task List

1. In `dashboard/electron/main/pr_images.js`, in `resolvePrImageUrl` (line 30–42): after the existing `if (!repo || !headRef) return null` (line 38), split `headRef` on `/`, return `null` if any segment is `..`, else map each segment through `encodeURIComponent` and rejoin with `/` before building the final `https://raw.githubusercontent.com/${repo}/${ref}/${clean}` URL (replacing the current raw `${headRef}` interpolation at line 41).
2. Add the test cases listed above to `dashboard/test/pr_images.test.js`, extending the existing `resolvePrImageUrl` `describe` block (around line 104) plus one `parsePrImages`-level case.
3. Run the `dashboard` test suite (`pr_images.test.js`) to confirm all new and existing tests pass, including the pre-existing `..`/path-traversal and double-encoding-adjacent cases (lines 81–112) stay green.
4. If a real pipeline PR with repo-relative images in its description is available, verify the rendered PR detail with `marvin-show --pr <N>`; otherwise note in the PR description that this criterion is satisfied by the unit test covering the exact `pipeline/g-eskayo/marvin#807` case and could not be visually confirmed without a live example.