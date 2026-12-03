# Decisions: asking the owner to choose

**Rule (owner, 2026-10-09):** if a PR or ticket needs the owner to choose something, it gives him the options to
answer, and it can't be approved until the required ones are answered. Asking in prose ("A, B or C?", a "Choose" or
"Open questions" heading, a checklist item ending in "?") is **too vague**: the dashboard shows *Too vague: needs
options*, hides Approve, and the merge server refuses it (`DECISIONS_UNSTRUCTURED`).

`bin/gh` holds the rule for every chat and agent (rule I2, ADR 0080, marvin#742): `pr create|edit|comment` and
`issue create|edit|comment` are refused when the body has a heading that asks (`## Decisions`, `## Open questions`,
`## Choose`, ...) but no `<!-- marvin:decisions -->` block (`DECISIONS_NOT_ASKABLE`), or a block that doesn't parse
(`DECISIONS_UNPARSED`). A heading that only reports, like `## Decisions recorded`, is fine. If a person agrees a body
isn't a question to the owner, `MARVIN_DECISIONS_OK="<reason>"` lets that one call through, and it is logged.

Put every question the owner must answer in one **Decisions** section:

```markdown
## Decisions
<!-- marvin:decisions -->
### dance: Which launch animation?
- [ ] A: Clap & wiggle
- [ ] B: Balance a bubble
- [ ] C: Belly slide & wave

### handoff: Hand-off into the start screen
- [ ] Glide
- [ ] Dive

### mix: Mix parts of several? (pick any) (optional)
- [ ] A's clap
- [ ] B's bubble

### character: Any changes to the character? (text) (optional)
```

- The `<!-- marvin:decisions -->` line marks the section. It runs until the next `#` or `##` heading.
- Each question is `### <id>: <question>`. The id is lowercase letters, digits, `-` or `_`, and unique.
- Options are task-list items (`- [ ]`), at least two per choice question. Make each option self-explanatory, and put
  any image it refers to above the section (the PR detail shows images first).
- Flags go at the end of the question line:
  - none: **one** answer, **required**.
  - `(pick any)`: several answers allowed.
  - `(text)`: a written answer, with no options.
  - `(optional)`: not required for approval.
- Don't answer the questions yourself, and don't pre-tick a box unless it records an answer the owner already gave.

## How it's answered

In the dashboard's PR detail (or ticket page), the section shows as big option buttons, a note box per question and
text boxes for `(text)` questions. **Submit decisions** writes the answers into the description itself:

- the chosen boxes are ticked (`- [x]`)
- `> **Answer:** ...` goes under a `(text)` question and `> **Note:** ...` under any question with a note

Then a *Decisions from the owner* comment is posted as the record, with the answers in a `marvin-decisions` JSON block.
The description is the source of truth: the card, the merge gate and GitHub all read it.

- **PRs:** Approve stays disabled (*Answer the decisions first*), and the merge server refuses (`DECISIONS_PENDING`),
  until every required question is answered.
- **Tickets:** a ticket labelled `needs-info` with a Decisions section moves to `ready-for-agent` once every required
  question is answered.

## After the owner answers: it is MARVIN's move (marvin#607, amended marvin#1481)

A PR whose latest *Decisions from the owner* comment has no commit after it, no owner-account reply carrying
`<!-- marvin:decisions-addressed -->`, and no completed follow-up ticket, is **waiting on MARVIN**, never on the owner.
After 4 hours (`MARVIN_DECISIONS_GRACE_HOURS`) the hourly ticket scan files one follow-up ticket *Act on owner decisions
on PR #N* (`ready-for-agent`, `owner-decisions`), flagged when the notes ask a question, and closes it once the PR is
addressed or closes. It shows at the top of the dashboard's ranked attention list.

The agent acts on the follow-up by carrying out the owner's choices on the PR's branch, then writes the full reply to
`.marvin-decisions-reply.md` in the worktree: answers, what changed (with the commit), screenshot notes, and — if there
are earlier answers listed — the same `path`:line targets amended or kept. The agent never commits this file, never posts
it, and never writes `<!-- marvin:decisions-addressed -->` itself. After the ticket pipeline's `lib/run_ticket.py` raises
the PR, it posts the reply on behalf of the agent (idempotent across retries/races), adding the marker. The PR is marked
addressed, the follow-up closes, and the ticket moves on; zero-change-but-reply-only tickets close as passed without raising
a PR. Code: `lib/owner_decisions.py` (`post_reply`, `earlier_targets`, `mismatch_detail`), `lib/run_ticket.py` (`settle`
and `build`).

## Merge-time and merged-PR re-checks (marvin#1261)

The merge server does a fresh re-check of owner decisions at approve time (`assertOwnerDecisionsBuilt`,
`owner_decisions_gate.js`, `lib/owner_decisions.py::pr_built_status`): if the owner's answers to Decisions have been
built (a reply, a completed follow-up, an as-built decision, or work committed after the answers), the merge proceeds.
If not, it refuses (`OWNER_DECISIONS_UNBUILT`) and re-queues the same Approve so it retries once the answers are built.
This re-check happens just before the gate runs, after UI images and decision structure have been verified.

Code: `lib/owner_decisions.py` (`_fresh_status`, `pr_built_status`, `fetch_pr`), `dashboard/webhook-server/owner_decisions_gate.js`, `merge.js` (call site).

Code: `dashboard/webhook-server/decisions.js` (the one parser, pure; `decisions_cli.js` runs it for `lib/decisions_check.py`, the `bin/gh` rule), `decisions_gate.js` (merge-server check for open decisions),
`dashboard/electron/main/decisions_submit.js` (submit), `dashboard/src/components/Decisions.jsx` (the form).
