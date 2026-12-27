1. Draft the PR #1571 reply (plain prose + a results table reference, no bare `## Decisions` heading) covering:
   - What was chosen (quote the `disk` decision verbatim) and why it can't be literally "carried out" now: the 4B/9B measurement already happened on 2026-12-04, ten days before the decision was recorded, via a study-only Ollama instance that used none of the Mini's (or the laptop's) disk — so nothing needs freeing and the 9B model did not "wait for room," it was already measured.
   - Confirm there's nothing left to build for the study itself: final pick is **qwen3.5:4b + injection/rejection guards** (level-word guard dropped), already committed as `ab0717e5` on `ticket/1406-mail-model-study`, 45 tests passing per the PR description.
   - State plainly: no screenshots exist to retake (this PR has no UI-visible change — `lib/`, `bench/` and docs only).
   - List the four "earlier answer" files with an explicit **kept** call and one-line reason each:
     - `instance/docs/plans/email-triage-backbone-2026-12-04.md` — cites #1406 only as "the pick" source for the `Extractor` interface and build order; no disk-placement claim to amend.
     - `instance/docs/plans/nod-trial-2026-12-03.md` — cites #1406 only as a follow-up ("score candidates on injection/phishing too"); no disk-placement claim.
     - `~/.claude/projects/-Users-gileskayo/memory/MEMORY.md` — index line only, links to the project note; no disk-placement claim.
     - `~/.claude/projects/-Users-gileskayo/memory/project-email-triage.md` — references #1406 as "study first, picks the extractor" in the build order; no disk-placement claim.
2. Re-run the verification checks above (timestamps, branch head, duplicate-reply check, gh-gate heading rule) immediately before posting, since state can drift between planning and execution.
3. Post the reply on PR #1571 via `~/.agents/bin/gh pr comment 1571 --repo G-Eskayo/marvin` ending with `<!-- marvin:decisions-addressed -->`.
4. Do not close issue #1764 manually — let the hourly ticket scan close it once it sees the marker reply.
5. Do not touch `lib/mail_extract.py` or any other engine file for this ticket — the model pick is already wired as a constructor parameter (no hard-coded default), and wiring a production default belongs to ticket #1569 (triage backbone), out of this ticket's scope.