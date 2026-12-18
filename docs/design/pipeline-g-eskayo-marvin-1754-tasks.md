1. `dashboard/electron/main/mr_review.js`: rewrite `parseTicketRef` to delegate to `ticket_refs.js::prTicketRefs` (closes-wins-else-first-in-text-order), dropping the old narrow regex.
2. `dashboard/electron/main/board.js`: fix `buildCompleted` to resolve the completing PR via `prTicketRefs(...).find(r => r.relation === 'closes')` instead of the now-broadened `parseTicketRef`, so a `Part of` PR never gets credited as finishing a ticket.
3. `dashboard/electron/main/decisions_submit.js`: add single-flight de-dup (per `prUrl`) and a GitHub-sourced "already sent back?" check to `sendBackForOptions`; on the ticketless branch, add/create the `sent-back-for-options` PR label alongside the comment.
4. `dashboard/src/lib/prState.js`: recognize `sent-back-for-options` on a ticketless PR and show a persistent blocked card instead of re-offering the button.
5. `dashboard/webhook-server/decisions.js`: add pure `labelledOptions(body)` (≥2 "Option `<letter>`"-captioned images, `[]` once a Decisions block exists).
6. `dashboard/electron/main/mr_review.js`: compute `pr.labelledOptions` in `listPipelinePrs`.
7. `dashboard/src/lib/prState.js`: new top-priority card branch for `pr.labelledOptions?.length`, offering an `answerLabelledOptions` action.
8. `dashboard/electron/main/decisions_submit.js`: add `answerLabelledOptions({repo, number, choice}, {exec})` — validates, synthesizes a ticked Decisions block from the captions, PATCHes the body, then calls the existing `submitDecisions` to record/move labels.
9. `dashboard/webhook-server/decisions_cli.js` + `lib/decisions_check.py`: surface `labelledOptions` and extend `refusal()` to fire `DECISIONS_NOT_ASKABLE` for captioned-but-unblocked bodies.
10. `dashboard/webhook-server/decisions_gate.js`: extend `assertDecisions` to also refuse `DECISIONS_UNSTRUCTURED` when `labelledOptions(body).length` and no Decisions summary.
11. `dashboard/electron/main/index.js` + `dashboard/electron/preload/index.js`: wire `decisions:answerLabelledOptions` IPC + preload exposure.
12. `dashboard/src/components/MrReview.jsx` (`ApproveDenyActions`): render the new pick-one buttons (reused automatically by `WorkshopItem.jsx`).
13. `docs/agents/decisions-format.md`: document the captioned-options fallback (gate refusal + dashboard pick-one), keeping the one source-of-truth doc accurate.
14. Run the full Python + vitest suites before calling this done.