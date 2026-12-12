## North-star fit

**Reuses, before adding anything new:**
- `webhook-server/merge_stage_relay.js::allowedPeerAddress` — the existing loopback/Tailscale-only check already used to guard `/merge-stage`; reused as-is (not reimplemented) to guard the new `/github-webhook-relay` route.
- `webhook-server/gh_auth.js::loadGhToken`'s exact shape (env override → trimmed secret file → `'none'`) — copied for a new `loadGithubWebhookSecret`, so the webhook secret follows the one credential-loading convention this repo already has, not a new one.
- The `ping(repo)` closure already inlined at the bottom of `index.js` (lines ~543-557: `githubFeed?.refresh`, `rebuildCheck`, `refreshFacts().finally(() => mergeQueue.kick(repo))`, the two `forwardRefreshPing`s) — extracted unchanged into a named `onRepoChanged(repo)` so the ETag watch, the new public webhook, and the new peer relay all drive **the same** "something changed" effect instead of three copies of it. This is the exact shape the parked attempt's own tests expected (`onRepoChanged`, `relayGithubChange`) but never actually called.
- `webhook-server/safety_labels.js::handleSafetyRequest` / `electron/main/portfolio_remote.js::handlePortfolioRequest` — the established pattern for a new route in `index.js`: one pure, fully-exported async handler (`{method, headers, rawBody}` in, `{status, body}` out) that the test suite imports and calls directly, with `index.js` itself kept to a few lines of glue. This is how I resolve the prior review's核心 complaint ("tests never exercise `index.js`") without inventing a new way to test an HTTP route — I just follow the one this repo already uses.
- `webhook-server/boards.js::readRegistry` — reused to build the board-repo allowlist (`.map(b => b.repo)`), the same call `index.js` already makes for the ETag watch.
- `webhook-server/merge_stage_relay.js::createStageRelay`'s per-peer serialized-line-with-backoff *shape* is reused conceptually for the mini→laptop relay, but implemented as its own small function (`createChangeRelay` in the new `github_webhook.js`) rather than generalizing `merge_stage_relay.js` — that file is merge-pipeline-critical with its own test suite; two call sites doesn't earn touching it (Composability: "don't abstract for only two call sites").

**Simplest sufficient approach:** one new module (`github_webhook.js`) holding every pure/testable piece (signature check, dedup, event/repo extraction, the relay), two thin route blocks added to `index.js`'s existing `createServer` callback (mirroring how `/merge-stage`, `/safety/label` etc. already sit there), and a fixed setup script. No new port, no new process, no new dependency — HMAC is Node's built-in `crypto`. A delivery's *content* (push vs. issues vs. check_run) is deliberately not branched on: like the existing ETag detector, it only asks "did repo X change?" and lets the existing refresh/queue machinery re-read whatever it needs — adding per-event-type logic would duplicate what `onRepoChanged` already does for the exact same "something changed" signal.

**Where it spends/saves:** spends a few hundred lines of new, boring code and one HMAC check per delivery (microseconds). Saves the thing the ticket exists for: most of the ~16,111 `gh` calls/day the laptop alone was making via 20 s polling, once GitHub's own push lands directly — the ETag watch keeps running unslowed for now (ticket says slow it down only once deliveries are proven reliable), so this change only *adds* a faster path, it removes nothing load-bearing yet.

**Phone-OS direction:** a real push trigger is strictly more OS-shaped than a 20 s timer — event-driven, works the instant something happens rather than up to 20 s late, degrades gracefully (ETag backstop) when the network path is down.

**Capability vs. passive:** pure infrastructure; no user-facing behavior changes, nobody's skill or judgment is replaced. Gil's only manual steps (flip Funnel on in the Tailscale admin console if not already; paste the printed Payload URL + secret into each board repo's GitHub webhook settings) are collected into one printed checklist, per the ticket's own scope note.

**Machine:** the Mac mini only, per #1293's answer (`t566-endpoint`) — it's the one with the registered primary-host role (`device_identity.js::isPrimaryHost`) and the existing `MARVIN_GITHUB_FEED` primary-only logic in `index.js` already assumes that machine. The laptop never gets a public address; it only receives the relayed ping.

## Decisions

None needed. The one real design choice this ticket depended on (which Funnel topology to build) was already answered by the owner in G-Eskayo/marvin#1293 (`t566-endpoint`): **one Funnel address on the mini, every delivery signature-checked, relayed to the laptop, 20 s check kept as backup.** Everything below is implementation detail (secret file name, dedup cap size, route paths) that doesn't rise to an owner choice.

## Tests to write first

From the ticket's "How we'll try to break it" + Attacks list, plus the parked attempt's own named defects, plus the standard misuse categories:

**`verifySignature` (pure, `github_webhook.js`)**
1. Correct `sha256=` HMAC over the exact raw body → `true`.
2. Wrong secret → `false`.
3. One-byte-tampered body, correct-looking signature for the *original* body → `false`.
4. Missing `X-Hub-Signature-256` header → `false` (fail closed), no throw.
5. Header present but malformed (`sha1=...`, random text, wrong length) → `false`, no throw (guards `timingSafeEqual`'s length requirement — this is exactly the kind of bad/malformed input a `Buffer.from` + length-mismatch crash would otherwise produce).
6. No secret configured → `false` (never "accept everything").
7. Empty-body delivery with a correctly-computed signature over the empty body → `true` (edge case, not off-by-one rejected).

**Raw body reading (`readRawBody`, pure)**
8. A multi-byte UTF-8 character split exactly across two chunk boundaries reconstructs correctly as a Buffer (the existing string-concatenating `readBody` has this latent bug; HMAC correctness depends on getting the real bytes, so this gets its own reader and its own test).
9. Oversized body (over cap) → rejects/destroys the request before the limit, same shape as the existing `readBody`.

**`createDeliveryDedup` (pure)** — this is the exact bug the prior build was parked on:
10. First time an ID is seen → not a duplicate; same ID again → duplicate.
11. Inserting `cap + 1` distinct IDs evicts the oldest and bounds the Set's size — and, critically, the oldest evicted ID is simply forgotten (no second "shadow" tier), so there is no state in which an ID can be replayed indefinitely. This directly re-tests the reviewer's own stated bar: "a plain LRU would process it at most once."
12. Concurrency: two requests carrying the *same* delivery ID, dispatched via `Promise.all` (not sequentially) — exactly one is accepted, the other sees "duplicate." (Repeats/concurrency category; also guards against an `await` sneaking in between the seen-check and the mark-as-seen.)

**`handleGithubWebhookRequest` (the function `index.js` actually wires in — closes the "never exercises `index.js`" gap)**
13. Wrong method (GET) → 404/405, nothing processed.
14. Forged signature → 401, `onChange`/`relay` never called.
15. Valid signature, unlisted event type (e.g. `star`) → 200 `{accepted:false}`, no side effects.
16. Valid signature, `push` for a registered repo → 200 `{accepted:true}`, `onChange(repo)` and `relay(repo)` each called exactly once, **not awaited** (response returns before either settles).
17. Valid signature, repo not in the registry → 200 `{accepted:false}`, no side effects (the Attacks-list "delivery for a repo not on the board" case).
18. Oversized payload → 413, no signature check even attempted.
19. Well-signed but malformed-JSON body (signature covers the raw bytes regardless of JSON validity) → 400, no throw.
20. Missing `X-GitHub-Delivery` header → 400 (can't dedup what has no ID).
21. Replayed delivery: same ID + same valid signature sent twice → second call 200 `{accepted:false, reason:'duplicate'}`, `onChange` not called the second time (the Attacks-list "replayed old delivery" case).
22. Registry read throws (dependency failure) → fails closed to `{accepted:false}`, no crash (dependency-failure category, mirrors `support_sync.js`'s own try/catch-to-`[]`).
23. `relay(repo)` rejects (simulating "the laptop asleep when a delivery arrives") → the function still resolves 200 promptly; the rejection never surfaces to the caller or to GitHub.
24. Two concurrent valid deliveries for two *different* repos → both processed independently, no cross-talk in dedup or registry checks.

**`createChangeRelay` (mirrors `merge_stage_relay.test.js`'s own style for the analogous case)**
25. A reachable peer gets the ping; an unreachable one ("asleep") is skipped for its quiet window, not retried immediately, and the call returns at once regardless (never blocks the webhook response).
26. `peers()` throwing, or no peers registered → resolves, nothing thrown.

**`/github-webhook-relay` wiring in `index.js` + `cleanRelayMessage`**
27. A non-peer source address (not loopback/Tailscale) → 403, `onRepoChanged` never called (reuses `allowedPeerAddress`, already covered by its own tests — this test is about the new route actually calling it).
28. A peer address but a malformed body (missing/garbage `repo`) → 400, no crash.
29. A peer address with a `repo` the registry doesn't list → rejected, not blindly trusted even though the sender is a known peer (defense in depth).

**`setup_github_funnel.sh`**
30. Regression test for the exact parked defect: with a stubbed `tailscale status --json` reporting multiple peers plus a `Self.DNSName`, the script's printed Payload URL uses `Self.DNSName` (stripped of the trailing dot), never the first peer's Tailscale IP that the old `grep | awk` pipeline would have picked.
31. Secret file missing → script generates one, writes it `chmod 600`, and the printed secret matches the file's (trimmed) contents.

## Task List

1. `dashboard/webhook-server/github_webhook.js` (new): `verifySignature`, `readRawBody`, `GITHUB_WEBHOOK_MAX_BODY`, `WEBHOOK_EVENTS`, `repoFromPayload`, `createDeliveryDedup`, `loadGithubWebhookSecret` (mirrors `gh_auth.js::loadGhToken`), `handleGithubWebhookRequest`, `cleanRelayMessage`, `createChangeRelay`.
2. `dashboard/test/github_webhook.test.js` (new): tests 1–24 above.
3. `dashboard/test/github_webhook_relay.test.js` (new, or a second describe block in the same file): tests 25–26, plus a direct test of `cleanRelayMessage`.
4. Refactor `dashboard/webhook-server/index.js`: extract the inline `ping` closure (bottom of the file) into a named `onRepoChanged(repo)`; pass it to `startChangeWatch`'s `ping` unchanged in behavior.
5. Wire `/github-webhook` (POST) into `index.js`'s request handler: `readRawBody` → `handleGithubWebhookRequest(..., { secret: webhookSecret, allowedRepos: () => readRegistry().map(b => b.repo), dedup: webhookDedup, onChange: onRepoChanged, relay: githubChangeRelay })` → write the response.
6. Wire `/github-webhook-relay` (POST) into `index.js`: `allowedPeerAddress` guard (403 if it fails) → bounded JSON body read → `cleanRelayMessage` → registry check → `onRepoChanged(repo)` → `{ok:true}`.
7. Instantiate `webhookDedup = createDeliveryDedup()` and `githubChangeRelay = createChangeRelay({ peers: peerHosts, post: fetch-based post with timeout })` alongside the module's other singletons.
8. Add tests 27–29 for the `/github-webhook-relay` wiring (importing `index.js`'s route logic the same way `merge_stage_relay.test.js` exercises `/merge-stage`'s pure pieces — i.e. by testing the exported `cleanRelayMessage`/`allowedPeerAddress` call chain, not by booting the real server).
9. `dashboard/webhook-server/scripts/setup_github_funnel.sh` (new): fix the DNS-name bug (`tailscale status --json` → `.Self.DNSName`, trailing dot stripped), generate/read the secret file (`~/.claude/.github-webhook-secret`, `chmod 600`), run `tailscale serve`/`tailscale funnel` for the single `/github-webhook` path, and print a `## Your task` checklist (enable Funnel in the admin console if needed; the Payload URL; the secret; the list of board repos from the registry that need the webhook added, for `push`, `pull_request`, `issues`, `check_run`, `check_suite`).
10. `dashboard/test/setup_github_funnel.test.js` (new): tests 30–31, stubbing `tailscale`/`jq` on `PATH`.
11. `dashboard/webhook-server/README.md`: document the `POST /github-webhook` and `POST /github-webhook-relay` contracts, the secret file/env var, and rotation (regenerate the file, re-run the setup script, update each board repo's GitHub webhook secret — no overlap period needed given volume).
12. `CONTEXT.md` "Triggers over polling": amend with the new paragraph — real push now live via Funnel + `github_webhook.js` on the mini, HMAC-checked, relayed to the laptop via `/github-webhook-relay` (same peer-address guard as `/merge-stage`); the ETag watch (`gh_watch.js`) stays as backstop, unslowed for now.
13. `dashboard/test/polling_guard.test.js`: update the `reason` strings (not counts) for the `'webhook-server/gh_watch.js'` and `'webhook-server/index.js'` `ALLOWLIST` entries to reflect their new backstop role.
14. Run the full dashboard test suite (`npm test` in `dashboard/`) and the polling guard specifically, before considering this done — per "Full suites before a hand-merge."