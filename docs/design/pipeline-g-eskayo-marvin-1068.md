## North-star fit

Reuses, before adding anything: `window.api.marvin.listChats` / `window.api.marvin.sendToChat` (`dashboard/electron/main/chat_tabs.js` `createChatsReader`/`createChatSender`, already wired in `dashboard/electron/main/index.js:441-442` and exposed in `dashboard/electron/preload/index.js:103-110`) and `lib/chat_send.py::send` (all shipped and closed by marvin#1067/#1064/#1061 — no new IPC channel, no new Python, no new store). Reuses the existing `Decisions` component's submit/status machinery (`dashboard/src/components/Decisions.jsx`) and its `changedAnswers` helper, plus the `ticketNumber` each call site (`WorkshopItem.jsx`, `MrDetail.jsx` via `pr.ticketNumber`, `ProjectBoard.jsx` via `card.number`) already resolves for other purposes. The ticket's own "North-star fit" (reuses #1058's store/hooks/wrapper/dashboard data) checks out against the code: `#1067`'s safe-send primitive already does every unsafe-send check (idle signals, ESC/control-char stripping, dialog-screen detection, "from the dashboard" note, logging) — nothing of that is rebuilt here.

Simplest sufficient approach: this is a pure renderer change — compose the "`id: answer`" text for just the answers that were in this submit, find the one live chat on *this* Mac whose `ticket`+`repo` match, and call the existing `sendToChat`. No new backend code, no new store field, no new concept (CONTEXT.md already names "Chat tab", #1058/#1060) — fewer tokens and less surface than any alternative (e.g. a new "requesting chat" IPC round trip would duplicate what `listChats` already returns). It leaves Gil more capable, not more passive: it removes a manual "go find the chat and paste the answer" step while keeping him in control — the send is an explicit click, shows exactly what will be sent, and surfaces the backend's own plain-English refusal reasons rather than silently guessing.

The two prior automated attempts (comments on #1068) both failed at `git commit` with no hook output captured and no code ever landed on the branch (worktree is clean, `pipeline/g-eskayo/marvin#1068` tracks `origin/main` with nothing ahead) — nothing to learn design-wise from them; treated as environment/hook noise, not feedback on approach.

## Tests to write first

All in `dashboard/test/decisions_view.test.jsx` (extending the existing `Decisions` suite) plus a small pure-function suite for the text composer, following the existing pattern of injectable `listChats`/`sendToChat` props (mirrors `submit`/`onRecorded` already on `Decisions`):

1. **Composes only the decision id and chosen option** (acceptance #2) — for single, multi (`choices.join(', ')`) and text-kind answers, the sent string is exactly `id: answer` per changed question, newline-joined, with no raw GitHub markdown, no ticket title, no extra ids beyond what changed in this submit.
2. **Matches what Gil picked** (acceptance #1) — the sent text reflects the draft's current choice at submit time, not GitHub's prior stored answer or a stale draft.
3. **Unchanged submit sends nothing** — `changes === {}` (acceptance of `submitDecisions`'s `unchanged:true` path) renders no send control at all.
4. **No live chat for that ticket** — `listChats()` resolves with no chat on the "here" Mac matching `(repo, ticketNumber)`: no button renders (no dead control, no crash).
5. **The chat busy** — exactly one match; clicking Send calls `sendToChat`, which resolves `{ok:false, why:"the chat is busy, so it isn't waiting for you"}`; that exact message is shown plainly (acceptance #3).
6. **A permission dialog on screen** — `sendToChat` resolves `{ok:false, why:"a permission or question prompt is on the chat's screen"}`; shown plainly, same code path as #5 (no special-casing needed — proves the UI doesn't try to re-derive idle state itself).
7. **Several chats on the same ticket** — two matches on the "here" Mac (e.g. two sessions whose branch both parse to the same ticket): a chooser appears, Send stays disabled until one is picked, and the send targets only the chosen chat's id (never the first by default).
8. **The chat closing mid-send** — `sendToChat` resolves `{ok:false, why:"that chat isn't open on this Mac any more"}` after an initially-matching chat; shown plainly, no crash.
9. **Two sends at once** — clicking Send twice fast only invokes `sendToChat` once while a send is in flight (button disabled during `sending`).
10. **A very long / malformed answer** — a text-question answer near/over `chat_send.py`'s `MAX_CHARS` is still handed through verbatim; the backend's own refusal (`{ok:false, why:"the text is too long..."}`) is shown plainly — proves no length logic is duplicated in the renderer.
11. **`listChats` itself fails (dependency down)** — rejects or throws: treated as "no chat to send to" (control hidden), never an uncaught render error.
12. **Malformed `listChats` response** — missing `macs`, a `here` entry with no `chats` array, chat rows missing `ticket`/`repo`: all filtered out defensively, no crash, no false match.
13. **Never offers the other Mac's chat** — a chat matching ticket+repo but on a non-`here` Mac entry is never offered as a send target, even if present in the payload (defense-in-depth on top of `canSend`/`here` already enforced server-side by #1067/#1064).
14. **Repo match is case-insensitive; `ticketNumber == null` never matches** — a chat with `ticket: null` (e.g. a home session) is never offered when the panel itself has no resolved ticket number (stale-state / "a person's mistake" guard — no guessing).

## Decisions
<!-- marvin:decisions -->
### send-control-wording: Wording and placement for the "send to chat" control after Gil answers Decisions
- [x] A: One line in the existing "Saved to the description." banner: "Send to the chat on this ticket →" button, disabled until a single match is resolved (implemented as the default below)
- [ ] B: A separate small button next to "Submit decisions" itself, before saving ("Submit & send to chat")
- [ ] C: Something else (say what, as a note)
> **Note:** The ticket flagged this as "build interactively" with Gil; this attempt runs headless with nobody to show mock-ups to, so it ships option A (simplest, reuses the existing saved-state banner, no new layout) and leaves this open for Gil to redirect in one click.

## Task List

1. Add a pure `decisionAnswerLines(questions, answers)` helper to `dashboard/src/components/Decisions.jsx` (or `dashboard/src/lib/decision_refs.js` if that reads cleaner) that renders changed answers as `id: answer` lines (single → label, multi → joined labels, text → raw text), covering test #1–#3.
2. Add `ticketNumber`, `listChats = () => window.api.marvin.listChats()`, `sendToChat = (id, text) => window.api.marvin.sendToChat(id, text)` props to `Decisions`, defaulting exactly like the existing `submit`/`onRecorded` props.
3. In `onSubmit`, capture `decisionAnswerLines(questions, changes)` at click time and carry it through `submitOutcome`'s saved status as `sendText`, so it survives the `editing`/`followGithub` re-renders (covers test #2–#3).
4. Add a small `SendToChat` sub-component rendered only when `status.state === 'saved' && status.sendText`: resolves `listChats()` on mount/ticketNumber change, filters to the `here: true` mac's chats matching `ticket === ticketNumber` and case-insensitive `repo` match, renders nothing on zero matches, a disabled-until-chosen picker on 2+ matches, and a single Send button on exactly one match (covers test #4, #7, #12–#14).
5. Wire the Send click to `sendToChat(chosenId, status.sendText)`, disable the button while in flight, and render `{ok:false, why}` plainly or a short confirmation on `{ok:true}` (covers test #5, #6, #8–#11).
6. Thread `ticketNumber` through the three call sites: `WorkshopItem.jsx` (`ticketNumber` already in scope), `MrDetail.jsx` (`pr.ticketNumber`), `ProjectBoard.jsx`'s `TicketDrilldown` (`card.number`).
7. Write/extend the test suite in `dashboard/test/decisions_view.test.jsx` per the 14 cases above, injecting fake `listChats`/`sendToChat`.
8. Run the dashboard's full Vitest suite (not just this file) before opening the PR, per the "full suites before a hand-merge" rule, and open the PR with "Closes #1068" and the Decisions block above.