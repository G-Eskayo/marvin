#!/bin/bash
# GitHub operations needed for ticket #1213 implementation
# These operations update tickets and post comments as required by the task

# Update ticket #861 with new content
gh issue edit 861 \
  --title "Workshop shows helper health and running work; Vitals shows machine capacity only" \
  --body-file ticket_861_body.md

# Post a comment on ticket #861 documenting what moved
gh issue comment 861 --body '## Documentation Update: Workshop/Vitals Split Implemented

Per ticket #1213, the following items have been moved from Activity to their new tabs:

### To Workshop (new tab):
- **Helper health** - shows running/stopped status of chat helpers working on items
- **Running work and slots** - parallel toggle and slot availability per machine
- **Pipeline progress** - shows pipeline breakers and loop status inline with work
- **Each item shows its worker** - which helper or agent is working on it

### To Vitals (capacity tab):
- **Device columns** - machines and their availability (awake/asleep/load, slot availability)
- **Stalled loops** - loops that are not closing, shown in Stuck panel
- **System capacity** - whether MARVIN can work (not what it is working on)

### Retired:
- Activity tab is retired; all its content moves to Workshop
- MR Review as a user-facing tab (content moves to Workshop ▸ Proposals)

This aligns with the decision: **Workshop = what is the work, Vitals = can the system work?**

Updated documentation:
- 5 ADRs with amendments
- 7 CONTEXT.md sections with amendments
- Design mockup (864-projects-shipped/index.html)
- Ticket descriptions to follow

Closes #1213'
