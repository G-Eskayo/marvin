I have everything needed. Here's the plan.

## North-star fit

Reuses, with no new backend code: `lib/chat_send.py::send`/`unsafe`/`clean` (the "safe send" with idle re-check, dialog detection, control-char stripping, and logging — marvin#1067), `dashboard/electron/main/chat_tabs.js::createChatSender` and `createChatsReader` (the `marvin:sendToChat`/`marvin:listChats` IPC already wired in `index.js:439-442`, exposed at `window.api.marvin.{listChats,sendToChat}` in `preload/index.js:103-110`), and `dashboard/src/components/Decisions.jsx`'s existing pure-function pattern (`initialDraft`, `changedAnswers`, `submitOutcome`) plus its `status.state === 'saved'` block where the new control lands. `pr.ticketNumber` / the `ticketNumber` variable already computed in `WorkshopItem.jsx:145` is reused as "which chat" key (chats are keyed by `ticket` = `ticket_from_branch`, `lib/session_work.py:349`) — no new matching concept is invented.

It's the smallest slice that works end to end: the entire backend (idle checks, dialog-on-screen refusal, control-char stripping, "from the dashboard" note, logging) is already built and tested by #1067/#1064; this ticket only adds a client-side "which chat, what text" step and a button. No new store, no new IPC channel, no new Python.

Tokens/resources: zero new backend processes or polling — `listChats()` is called once per click, on demand, reusing the existing on-demand read path (not a timer).

Capability: this directly removes the "wait for the chat to notice on GitHub" relay step for Gil — it leaves him more able to move fast across many ticket chats (north star 3), without taking any judgment away from him (he still picks the answer and the send is only one click, visibly marked).

One correction to the ticket's own stated fit: it says this reuses "the session store, hooks table, wezterm wrapper, existing dashboard data" — true, but all of that is already wrapped by `chat_send.py` and `chat_tabs.js`; the real reuse surface for *this* ticket is narrower and higher-level: the `marvin:listChats`/`marvin:sendToChat` IPC pair, not the lower-level pieces. Worth stating precisely so the next reader doesn't think this ticket reopens `chat_send.py`.

Judgment calls (reversible, not escalated):
- **Several chats share the ticket → refuse, don't guess.** Picking one of several candidates silently risks sending Gil's answer into the wrong chat; the codebase's own pattern here is fail-closed (#1067's own idle re-check). So: 0 matches → clear "no chat" message; 2+ matches → clear "ambiguous" message; exactly 1 → attempt the send and surface whatever `chat_send.py`/`createChatSender` already returns (busy, dialog-on-screen, etc.) — no re-implementation of idle checking.
- **What "the chat that asked" resolves to when the panel is on a PR vs. a ticket.** `number` passed to `<Decisions>` is a PR number on `MrDetail.jsx`/`WorkshopItem.jsx` (PR case) but a ticket number on `ProjectBoard.jsx`. A new `ticketNumber` prop (defaulting to `number`, which is already correct for the ticket-only case) is added and explicitly overridden at the two PR call sites using the ticket number they already compute (`pr.ticketNumber`, the existing `ticketNumber` variable in `WorkshopItem.jsx:145`).
- **What text is sent**: one line per just-submitted decision, `"<id>: <chosen option(s) or text>"`, joined with `\n`. No note, no question text, no raw GitHub body — matches "sends only the decision id and answer" literally. Composed from the same `changes` object already computed for the GitHub PATCH, not re-derived from the saved result, so it can't drift from what Gil actually picked.

## Tests (write first)

New pure functions (`dashboard/src/components/Decisions.jsx`, tested in `dashboard/test/decisions_view.test.jsx` alongside the existing pure-function tests):

1. `chatsForTicket(macs, ticketNumber)` — filters to `here: true` macs only, by `ticket === ticketNumber`.
   - no chats at all → `[]`
   - chats exist but none `here` (only the other Mac) → `[]` (never sends cross-Mac, per #1058 decision)
   - `ticketNumber === null` → `[]` (malformed/missing input)
   - several chats, only some on-ticket → returns just the matching ones
2. `pickSendTarget(chats)`:
   - `[]` → `{ why: ... }` ("no live chat for that ticket")
   - one chat → `{ chat }`
   - two+ chats on the same ticket → `{ why: ... }`, not a silent pick (ticket's explicit break-it case)
3. `decisionAnswerText(changes)`:
   - single choice question → `"id: Label"`
   - multi-choice → `"id: Label A, Label B"`
   - text question → `"id: free text"`
   - empty `changes` → `""` (guarded by the caller, not sent)
   - a label containing control characters / huge text → passed through as-is; `chat_send.py`'s own `clean()` is the enforcement point (not re-implemented), so a test confirms the composed text is forwarded verbatim and *not* pre-stripped client-side (stripping twice would silently alter "what Gil picked")
4. `sendDecisionsToChat({ ticketNumber, changes, listChats, sendToChat })` (the orchestration):
   - `ticketNumber == null` → refuses locally, never calls `listChats`
   - `listChats` rejects (dependency failure, e.g. WezTerm/python down) → caught, returned as a clear `why`, never throws into the render
   - `listChats` resolves with no matching chat → refuses with "no chat" message, never calls `sendToChat`
   - `listChats` resolves with 2 matching chats → refuses with "ambiguous" message, never calls `sendToChat`
   - exactly 1 match → calls `sendToChat(chat.id, text)` exactly once, with exactly the composed text (nothing else), and returns its `{ok,why}` verbatim — covers "the chat busy" (via the existing `why` value) without re-asserting `chat_send.py`'s own idle logic
   - called twice back-to-back (simulated double-click) → test the button-level guard, not this function: see below
   - a chat whose `canSend` is false but still matches 1:1 (e.g. it just started working) → still attempted; the real "busy" refusal comes back from `sendToChat`'s own result, proving no redundant pre-check masks the real collaborator's answer

Component-level (`decisions_view.test.jsx`, React behaviour via `renderToStaticMarkup`/interaction test already used in that file):
- after a successful save, the send control appears only when `ticketNumber != null`
- clicking it while a send is in flight is a no-op (button `disabled` during `sending`) — covers "two sends at once"
- a successful send shows a clear "sent" state; a refusal shows the exact `why` text (acceptance: "says clearly when the chat can't take it now")
- editing the answers again after a send hides/disables the control until the next successful save (a stale `changes` can never be resent as if it were a fresh answer — "a person's mistakes")
- `MrDetail.jsx`/`WorkshopItem.jsx`/`ProjectBoard.jsx` each pass the ticket number through unchanged for a PR with no linked ticket (`ticketNumber: null`) — the panel renders with no send control, not a crash (malformed/missing upstream data)

## Decisions
<!-- marvin:decisions -->
### button-label: Wording for the send control and its states
- [ ] A: "Send to chat" / "Sending…" / "Sent to the chat."
- [ ] B: "Tell the chat" / "Telling the chat…" / "The chat has it."
- [ ] C: "Pass to chat" / "Passing…" / "Passed to the chat."

### placement: Where the send control sits on the panel
- [ ] A: Appears only right under the "Saved to the description" message, right after a save
- [ ] B: A persistent row at the bottom of the panel whenever it's in its answered (not editing) state

## Task List

1. Add `chatsForTicket(macs, ticketNumber)` and `pickSendTarget(chats)` pure functions to `Decisions.jsx`, with tests.
2. Add `decisionAnswerText(changes)` pure function to `Decisions.jsx`, with tests.
3. Add `sendDecisionsToChat({ ticketNumber, changes, listChats, sendToChat })` orchestration function, with tests covering every path above (no match, ambiguous, dependency failure, happy path, busy-chat passthrough).
4. Wire `Decisions` component: new `ticketNumber` (default `number`), `listChats`, `sendToChat` props; snapshot `changes` into state at submit time; render the send control inside the `status.state === 'saved'` block (wording/placement per the Decisions above), with `idle | sending | sent | error` UI state and the button disabled while sending.
5. Pass the real ticket number at the two PR call sites: `MrDetail.jsx` (`ticketNumber={pr.ticketNumber}`) and `WorkshopItem.jsx` (`ticketNumber={ticketNumber}`); leave `ProjectBoard.jsx` unchanged (its `number` already is the ticket number).
6. Extend `decisions_view.test.jsx` with the component-level tests above (render states, disabled-while-sending, hide-on-re-edit, null-ticketNumber cases for all three call sites).
7. Build a quick mock-up (two short screenshots: idle "Send to chat" state and a refusal state) and show it with `marvin-show` alongside the PR, since the ticket calls for deciding this on screen and the Decisions block above carries the actual choice.
8. Run the full dashboard test suite (not just the new file) before opening the PR, per the hand-merge/full-suite rule.