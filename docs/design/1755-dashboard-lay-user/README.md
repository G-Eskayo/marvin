# Mock-up: a Workshop a newcomer can use (ticket 1755)

**Prototype.** It is deleted once Gil picks a direction. Open `index.html` in a browser. The bar at the bottom switches between the variants, starts the first-run tour, and resets.

The question it answers: what should the first screen be, so a person who has never seen MARVIN knows what to do without a seminar?

It uses the dashboard's current look on purpose. The new terminal style (#1594) and the celestial identity are separate decisions, so this judges layout and behaviour only.

| Variant | Idea |
|---|---|
| 1 · Inbox with an end | One list of only what needs you, grouped by what you do (choose, or look and OK). Groups are capped with "Show N more like this", and the list ends with "You're done for now ✓". |
| 2 · One at a time | No list. One card at a time with OK, Send back or Later, a progress bar, keyboard keys (↵ for OK, B for send back, → for later), and an "All done" ending. |
| 3 · Four questions | The first screen is four big boxes that never scroll: "Does anything need me?", "What is MARVIN doing?", "What's about to be added?", "Is anything broken?". Click one to see only that list. |

All three variants include:
- A one-line summary of everything else.
- After any action, a green line says what happened and what's next, with Undo for 10 s.
- A "?" with a one-sentence explanation on each section.
- Back returns you to the same place and highlights the row you came from, with Esc, ⌘[ and the mouse back button. This was tested headlessly: the scroll position is kept, and focus returns to the opened row.
- A 4-step first-run tour.
- Titles in plain words.

Verdict: _pending Gil's pick, recorded in the PR's Decisions_.
