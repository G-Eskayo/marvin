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

## Alternative: labelled options (images as choices)

When a question is visual (the owner picks between designs, screenshots, or layouts), you can offer the choices as
markdown images instead of a Decisions section. Use the alt text `Option <id>: label` for each choice image, with at
least 2:

```markdown
## Which design do you prefer?

![Option design_a: Design A](https://example.com/design_a.png)
![Option design_b: Design B](https://example.com/design_b.png)
```

The dashboard detects these and renders them as a single-choice decision form. The owner picks one and the system
converts it to a Decisions section with the choice recorded. Gate coverage is identical to explicit Decisions sections
(same merge-time checks, same re-engagement rules). No explicit Decisions section is needed.

Labelled options are ignored if a real Decisions section is present (Decisions sections take precedence). And prose
asks without either labelled options or a Decisions section are still refused as too vague.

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

## After the owner answers: it is MARVIN's move (marvin#607)

A PR whose latest *Decisions from the owner* comment has no commit after it, no owner-account reply carrying
`<!-- marvin:decisions-addressed -->`, and no completed follow-up ticket, is **waiting on MARVIN**, never on the owner.
After 4 hours (`MARVIN_DECISIONS_GRACE_HOURS`) the hourly ticket scan files one follow-up ticket *Act on owner decisions
on PR #N* (`ready-for-agent`, `owner-decisions`), flagged when the notes ask a question, and closes it once the PR is
addressed or closes. It shows at the top of the dashboard's ranked attention list. Whoever acts replies on the PR with
the marker. Code: `lib/owner_decisions.py`.

## Merge-time and merged-PR re-checks (marvin#1261)

The merge server does a fresh re-check of owner decisions at approve time (`assertOwnerDecisionsBuilt`,
`owner_decisions_gate.js`, `lib/owner_decisions.py::pr_built_status`): if the owner's answers to Decisions have been
built (a reply, a completed follow-up, an as-built decision, or work committed after the answers), the merge proceeds.
If not, it refuses (`OWNER_DECISIONS_UNBUILT`) and re-queues the same Approve so it retries once the answers are built.
This re-check happens just before the gate runs, after UI images and decision structure have been verified.

Code: `lib/owner_decisions.py` (`_fresh_status`, `pr_built_status`, `fetch_pr`), `dashboard/webhook-server/owner_decisions_gate.js`, `merge.js` (call site).

Code: `dashboard/webhook-server/decisions.js` (the one parser, pure; `decisions_cli.js` runs it for `lib/decisions_check.py`, the `bin/gh` rule), `decisions_gate.js` (merge-server check for open decisions),
`dashboard/electron/main/decisions_submit.js` (submit), `dashboard/src/components/Decisions.jsx` (the form).
