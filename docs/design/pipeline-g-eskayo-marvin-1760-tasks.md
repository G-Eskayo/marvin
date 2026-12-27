1. Re-fetch PR #1592's current comments (`gh pr view 1592 --repo G-Eskayo/marvin --comments`) to confirm no new commit or `<!-- marvin:decisions-addressed -->` reply has landed since `2026-12-14T18:02:44Z` (guards against a stale plan and a duplicate reply).
2. Draft the reply body (write to a temp file, post via `--body-file`, never heredoc-in-`$()` per [[gh-body-file-not-heredoc-substitution]]), containing:
   - `<!-- marvin:decisions-addressed -->` marker.
   - What was decided: `workshop-covers` → "Not yet, keep holding"; the optional `gaps` note came through empty, so no specific gap was named to act on — stated plainly, not guessed.
   - Earlier-answers resolution for both flagged docs: `docs/design/pipeline-g-eskayo-marvin-1215.md` and `-tasks.md` are **kept as written** — neither restates or re-answers `workshop-covers` (no `### workshop-covers:` heading in either); both only cite #1213 as precedent/status for scoping an unrelated new ticket (Workshop ▸ pipeline-activity, H12). No amendment needed.
   - Screenshots: N/A — no UI/code changed, nothing to retake or re-pin.
   - Confirms PR #1592 stays a held draft exactly as Gil's chosen option directs; no commit needed.
3. Post the comment on PR #1592 via `gh pr comment 1592 --repo G-Eskayo/marvin --body-file <file>` (through the existing `bin/gh` gate).
4. Verify the comment posted successfully (non-zero exit → retry once, then report the failure rather than claiming done).
5. Confirm issue #1760 closes itself once the scan sees the reply (per `lib/owner_decisions.py`'s self-closing follow-up logic) — no manual close needed; if it doesn't auto-close on the next hourly scan, that's a separate signal worth flagging, not something to force here.