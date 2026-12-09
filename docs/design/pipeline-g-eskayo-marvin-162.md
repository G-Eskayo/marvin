## North-star fit

- **Reuses, before adding anything new:**
  - `lib/mr_notification.py`'s existing `phone_notify: Callable | None = None` slot and `_fire`'s `_try()` wrapper (`lib/mr_notification.py:50-52,79-99`) — the "one alert path" (ADR 0083, #1123) already calls a phone channel on every `notify_mr_ready`/`notify_needs_you`/`notify_regression`/`alert_on_change` alert and already tries it, catches its exception, and records the real result. This ticket only has to *fill* that slot, exactly as `desktop_notify: Callable = _notify.desktop` is filled two lines above it (`lib/mr_notification.py:50`). No new alert plumbing, routing, or "told the owner" bookkeeping.
  - `mr_raiser.py:474`'s existing `notify(ticket_ref, pr_url)` call, made once per successful `raise_pr` — this **is** the "PR becoming ready" trigger the ticket asks to wire; nothing to add on the pipeline side.
  - `dashboard/mobile-backend/thread_store.js`'s existing `append({..., clientId})` / `findByClientId(clientId)` (`thread_store.js:30-54`) and `offline_batch_api.js`'s dedupe-by-`clientId` pattern (`offline_batch_api.js:70-95`) — reused as-is for "one delivery, no duplicates": a `deliver()` call carrying the PR URL as `clientId` is a no-op push+no-op Thread-append on retry, with zero new dedup machinery.
  - `dashboard/mobile-backend/device_gate.js`'s `loadAllowlist(path)` shape (`device_gate.js:23-34`, read fresh on every call, tolerant of a missing/malformed file) — reused for a new `push_token_store.js` that reads `~/.claude/mobile-push-tokens.json`, the same "operator-managed JSON file" pattern as `~/.claude/mobile-allowlist.json`. No registration HTTP endpoint is built (no iOS counterpart exists yet — confirmed against `marvin-mobile` issues).
  - `dashboard/electron/main/refresh_server.js`'s `createRefreshServer`/`startRefreshServer` shape (JSON-body-POST, single route, `EADDRINUSE`-safe, never crashes the host process — `refresh_server.js:17-43,99-120`) and `live_channel.js`'s precedent of a second, loopback-only internal listener on its own port (`live_channel.js:14,54-57`, port 7881) — reused as the *shape* for a new, always-on `deliver_api.js` listener on `127.0.0.1:7882` (next free port after 7878/7879/7880/7881). Not literally imported, since `refresh_server.js` is shared with the Electron app and hardcoded to `/refresh`; mobile-backend gets its own tiny instance of the same pattern.
  - Node's built-in `crypto.sign(..., { dsaEncoding: 'ieee-p1363' })` for the ES256 JWT MARVIN Mobile's APNs auth token needs — avoids adding any npm dependency (`mobile-backend/package.json` currently has zero deps) and avoids hand-rolling DER→JOSE signature conversion.

- **Why this is the simplest sufficient approach:** everything above is either filling an already-shaped slot or copying an already-proven shape one level over; the only genuinely new code is the APNs HTTP/2 client itself (Apple's wire format has no existing equivalent in this repo) and the loopback bridge from Python to it. No registration API, no quiet-hours/batching (explicitly #163's job, which is `blocked by #162`, confirming the split), no persistent HTTP/2 connection pooling (a few pushes a day doesn't justify it).

- **Resources:** zero new processes (one more tiny listener inside the already-launchd-supervised mobile-backend service), zero new npm/pip dependencies, no Claude usage spent (pure Node/Python, matching `notify.py`'s existing "no model call to send an alert" guarantee, already covered by `test_the_phone_slot_is_empty_until_958_and_says_so_without_spending_a_claude_call`).

- **More capable, not more passive:** this removes the dead "phone" channel in the existing alert path — Gil starts actually getting told on his phone when a PR is ready, instead of only via desktop banner/dashboard ping, closing a real gap (ADR 0083's phone slot has been empty since #958 closed).

- **Machine:** the Mac Mini, unconditionally — it's the only machine running `dashboard/mobile-backend` (ADR 0042) and the only one with the APNs key (ticket #153, closed 2026-11-11).

## Decisions

Genuinely unresolved, not guessable from the repo:

<!-- marvin:decisions -->
### bundle-id: What's the exact `apns-topic` (iOS bundle identifier) to send pushes to?
No bundle ID is documented anywhere in `G-Eskayo/marvin` or found by searching `marvin-mobile`'s issues; sending with the wrong value gets every push silently rejected (`BadTopic`). I'll wire it as an `APNS_BUNDLE_ID` env var (no hardcoded guess) so this doesn't block the PR, but it needs a real value before a push can ever reach the device.
- [ ] Gil supplies the exact bundle ID from the Xcode project now (reply on the ticket)
- [ ] Leave `APNS_BUNDLE_ID` unset for this PR; Gil sets it in the mobile-backend's launchd plist once the Xcode project exists/confirmed

### token-source: How does a device's push token get into the backend for v1?
No registration endpoint exists on either side (`marvin-mobile` has no issue for registering for remote notifications yet). Default in this plan: a hand-edited `~/.claude/mobile-push-tokens.json` (same pattern as `~/.claude/mobile-allowlist.json`) — Gil captures the token once from Xcode's console during a TestFlight/debug run and pastes it in.
- [ ] Hand-edited file for v1 (matches this plan); build a `/register-push-token` endpoint in a later ticket once the iOS side exists
- [ ] Build the registration endpoint now, in this ticket, even without an iOS caller yet

<!-- /marvin:decisions -->

(Not a decision: APNs environment. TestFlight builds use Apple's **production** APNs environment, not sandbox — that's determined by the distribution provisioning profile, not a choice to make here. Implemented as `APNS_HOST` env var defaulting to `api.push.apple.com`, overridable for local Xcode-debug testing.)

## Tests first

No "How we'll try to break it" section exists on #162 itself, so these come from the repo's standard adversarial checklist applied to this feature's actual dependencies (APNs HTTP/2 transport, the `.p8` key file, the push-token file, the Thread store, the Python→Node bridge) plus the two literal acceptance criteria ("tested against a faked transport", "no duplicates").

**`dashboard/test/mobile_backend_apns_sender.test.js`** (new `apns_sender.js`, transport injected — satisfies "tested against a faked transport" directly):
- builds a JWT whose header/payload/signature verify against the EC test keypair's public key (`crypto.verify(..., {dsaEncoding:'ieee-p1363'})`), with `kid`=keyId and `iss`=teamId
- caches the auth token across sends within the refresh window; regenerates once past it (two sends, one cheap clock fake)
- sends `POST /3/device/<token>` with `apns-topic`, `apns-priority`, `authorization: bearer <jwt>` to the faked transport, and surfaces its response back to the caller
- a non-2xx APNs response (`400 BadDeviceToken`, `410 Unregistered`) rejects with that reason surfaced, not swallowed
- transport throwing (network down, like a dead `connect ECONNREFUSED`) rejects, doesn't crash
- bad/empty/malformed `deviceToken` (empty string, non-hex, 10x too long) is rejected before ever calling the transport
- oversized title/body (the APNs 4 KB alert payload cap) is truncated, not rejected and not silently dropped
- missing/unreadable key file at send time raises a clear error, not a generic ENOENT
- concurrency: 20 parallel `send()` calls reuse one cached token and each completes with its own result (no cross-talk)

**`dashboard/test/mobile_backend_push_token_store.test.js`** (new `push_token_store.js`, mirrors `device_gate.loadAllowlist`'s test shape):
- missing file → `[]`; malformed JSON → `[]` (never throws); valid `{tokens:[...]}` → the array; non-string/empty entries filtered out, not passed to the sender

**`dashboard/test/mobile_backend_proactive_delivery.test.js`** (new `proactive_delivery.js`):
- `deliver({title, body, openTarget}, 'normal')` appends one `source:'proactive', role:'assistant'` Thread message and sends exactly one push per registered token
- second `deliver()` call with the same `clientId` (= the PR URL) is a no-op: no new Thread message, no new push, returns a `deduped: true` result — the literal "no duplicates" criterion, driven by concurrent/retried calls (simulated back-to-back, and "arrives while the first is still in flight")
- zero registered tokens still writes the Thread message (so Chat/Dashboard see it) but returns `pushResults: []`, never throws
- one of two registered tokens' send throws (stale token) → the other still gets attempted and its result still comes back; the failure is captured per-token, not thrown
- empty/huge/malformed `message` (no `body`, `body` is 50 000 chars, `title` is `null`) never throws and the Thread/push payload end up within the same bounds `mr_notification._fire` already enforces (title ≤200, body ≤1000) for consistency across the Python/Node boundary

**`dashboard/test/mobile_backend_deliver_api.test.js`** (new `deliver_api.js`, internal loopback listener):
- valid `POST /deliver` JSON body calls the injected `onDeliver` and answers `200 {ok:true, data}`
- malformed JSON body → `400`, never calls `onDeliver`
- missing required field (no `body`) → `400`
- wrong method/path → `404`
- `onDeliver` throwing → `500` with the error message, server keeps running (next request still works)
- oversized body (mirrors `refresh_server.js`'s `MAX_SHOW_BODY` cap) → `413`, not an unbounded buffer
- a second instance started on an already-bound port logs and doesn't crash the process (mirrors `startRefreshServer`'s `EADDRINUSE` handling)

**`lib/tests/test_mobile_push.py`** (new, mirrors `test_default_dashboard_ping_posts_to_the_webhook_servers_mr_ready_endpoint`'s technique):
- POSTs the right URL/method/JSON body (`title`, `body`, `urgency`, `openTarget`, `dedupeKey`=`openTarget`) to `http://127.0.0.1:<port>/deliver`
- `{"ok":true,...}` response → returns a string starting with `"sent"`
- `{"ok":false,"error":"..."}` response → raises with that error (so `mr_notification._try` records the real reason)
- connection refused / timeout (mobile-backend not running) → raises, doesn't hang past the timeout
- malformed/non-JSON response body → raises cleanly, not a raw `JSONDecodeError` leaking up

**`lib/tests/test_mr_notification.py`** (edit existing — tests try to break it, not just happy-path the new wiring):
- new: default `mn.phone_notify is mobile_push.deliver_push` when not monkeypatched (today it's silently `None` — this is the actual wiring verification for "wire the first trigger")
- rewrite `test_the_phone_slot_is_empty_until_958...`: #958 is closed and #162 (this ticket) fills the slot now — rename/reframe as "the phone channel can still be explicitly disabled" (keeps the same `monkeypatch.setattr(mn, "phone_notify", None)` behavior, since ops may legitimately want to turn it off)
- `test_mr_ready_reaches_desktop_with_a_click...` already exercises `notify_mr_ready` through `_fire` with `chans` fixture (`phone_notify=None`) — add a sibling test with `phone_notify` monkeypatched to a fake that records `(title, msg, open_target)` and asserts `open_target == pr_url`, i.e. the PR URL is what becomes `phone_notify`'s dedupe key end-to-end
- a `phone_notify` that raises (dead backend) still leaves `delivered == ["desktop", "dashboard"]`, matching the existing "one channel failing never stops the others" test's pattern

## Task List

1. **`dashboard/mobile-backend/apns_sender.js`** — `createApnsSender({keyId, teamId, bundleId, host, keyPath, readKey, transport})`: ES256 JWT auth-token builder (cached, Node core `crypto` only) + `send({deviceToken, title, body, collapseId})` over an injectable HTTP/2 transport (default: real `node:http2`). Validates `deviceToken`, truncates oversized title/body.
2. Write and pass `dashboard/test/mobile_backend_apns_sender.test.js` against a faked transport.
3. **`dashboard/mobile-backend/push_token_store.js`** — `loadPushTokens(path)`, mirroring `device_gate.loadAllowlist`; reads `~/.claude/mobile-push-tokens.json`.
4. Write and pass `dashboard/test/mobile_backend_push_token_store.test.js`.
5. **`dashboard/mobile-backend/proactive_delivery.js`** — `createProactiveDelivery({threadStore, apnsSender, loadDeviceTokens})` → `deliver(message, urgency)`: Thread append (`source:'proactive'`) + fan-out push to every registered token, dedup via `threadStore.findByClientId`, bounded title/body, per-token failure isolation.
6. Write and pass `dashboard/test/mobile_backend_proactive_delivery.test.js`.
7. **`dashboard/mobile-backend/deliver_api.js`** — `createDeliverServer(onDeliver)` + `startDeliverServer(onDeliver, {port, host, log})`, mirroring `refresh_server.js`'s JSON-POST/size-cap/`EADDRINUSE`-safe shape, route `POST /deliver`.
8. Write and pass `dashboard/test/mobile_backend_deliver_api.test.js`.
9. Wire all four into **`dashboard/mobile-backend/index.js`**: instantiate `apnsSender`/`proactiveDelivery` from env (`APNS_KEY_ID`, `APNS_TEAM_ID`, `APNS_BUNDLE_ID`, `APNS_HOST`), start the deliver listener unconditionally on `127.0.0.1:${MARVIN_MOBILE_DELIVER_PORT:-7882}`, call `proactiveDelivery.deliver(...)` from `onDeliver`.
10. Document the new endpoint, ports, and `~/.claude/mobile-push-tokens.json` format in `dashboard/mobile-backend/README.md`, matching the existing per-endpoint doc style.
11. **`lib/mobile_push.py`** (new) — `deliver_push(title, message, open_target)`: POST JSON to `http://127.0.0.1:${MARVIN_MOBILE_DELIVER_PORT:-7882}/deliver`, return `"sent"`/raise, matching `phone_notify`'s existing contract.
12. Write and pass `lib/tests/test_mobile_push.py`.
13. Edit **`lib/mr_notification.py`**: `import mobile_push as _mobile_push`; change `phone_notify: Callable | None = None` to `phone_notify: Callable = _mobile_push.deliver_push`; update the stale `#958`-era docstring/comment (line 9-11, 52) to reflect that this slot is now filled by #162.
14. Update `lib/tests/test_mr_notification.py` per the tests-first list above (new default-wiring test, reframed "slot empty" test, dedupe-key assertion on `notify_mr_ready`).
15. Run the full suites before considering this done (not just the new files): `cd dashboard && npm test` and `~/.agents/venv/bin/python -m pytest lib/tests/ -q` — per the full-suites-before-hand-merge rule, since this touches the shared alert path every other channel (`alert_on_change`, `notify_needs_you`, `notify_regression`) also runs through.