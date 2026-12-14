# MR-approval webhook contract

`G-Eskayo/marvin#11`'s dashboard-side "Approve" button POSTs here.
`G-Eskayo/marvin#11` is explicit that the exact n8n node topology is
separate downstream design/build work — this directory is a real, working
reference implementation of the contract that topology needs to satisfy,
not a stub. Swap it for an actual n8n workflow (Webhook node → Execute
Command node, same request/response shape) whenever that gets built; the
dashboard doesn't need to change either way, since it only knows the URL
in `MARVIN_MR_WEBHOOK_URL` (and, for Deny, `MARVIN_MR_DENY_WEBHOOK_URL`).

## Contract: `POST /approve`

**Request**: JSON body `{ "pr_url": "<full GitHub PR URL>" }`

**Behavior**: runs `gh pr merge <pr_url> --merge` and waits for it to finish.

**Response**:
- `200 { "merged": true }` on success
- `500 { "merged": false, "error": "<message>" }` on failure (bad URL, merge conflict, already merged, etc.)

**Streamed progress (marvin#568)**: send `Accept: application/x-ndjson` and the answer is `200` with one JSON line per
stage event as it happens, `{"type":"progress","event":{id, seq, stage, state, at, detail?, count?, machine?, estimateMs?}}`
(stages: queued, fetching, rebasing, installing, tests, merging, after, done; states: running, done, failed, skipped),
then one `{"type":"result","status":<the status above>,"body":<the body above>}`. A stream that ends with no result
line means the webhook went away mid-merge: the dashboard shows "interrupted". Without the header the response is
exactly as above. The same events are also posted to the dashboard's refresh port on this Mac as
`{"topics":["merge"],"merge":{"url","event"}}`. Each merge's start, stage changes and finish are logged to
`~/.claude/logs/dashboard-webhook.log`; merges in flight are kept in `~/.claude/logs/merge-inflight.json` and reported
as interrupted when the webhook starts again; real durations go to `~/.claude/logs/gate-run-durations.jsonl`.

## Contract: `POST /deny`

ADR 0025's Deny action — one endpoint, two terminal actions carried in `action`.

**Request**: JSON body
```
{
  "action": "send_feedback" | "drop",
  "pr_url": "<full GitHub PR URL>",
  "ticket_number": <originating ticket's issue number, or null>,
  "reasons": ["<reason category>", ...],
  "comment": "<optional free text>"
}
```

**Behavior**:
- `send_feedback`: posts the structured feedback (reasons + comment) as a comment on both the PR
  and its ticket, releases the ticket's `claimed:*` label(s), and adds `needs-reengagement` (created
  on first use) so a future review/debug/improve pipeline can find it. Leaves the PR and ticket open
  — ADR 0025 explicitly defers how that pipeline consumes the tag.
- `drop`: closes the PR and its ticket and releases the claim. No comment, no re-engagement — this
  is the irreversible path (see ADR 0025's "Known gap").

**Response**:
- `200 { "done": true }` on success
- `400 { "done": false, "error": "<message>" }` on a malformed request (bad JSON, unknown `action`)
- `500 { "done": false, "error": "<message>" }` on failure (bad URL, `gh` call failed, etc.)

## Running it

```
node webhook-server/index.js          # listens on :7878 by default
PORT=8080 node webhook-server/index.js
```

The dashboard defaults to `http://localhost:7878/approve` and
`http://localhost:7878/deny`; override with `MARVIN_MR_WEBHOOK_URL` /
`MARVIN_MR_DENY_WEBHOOK_URL` if this runs on a different port or machine.

## Contract: `POST /github-webhook` (ADR 0075)

**Real push notifications** from GitHub, HMAC-verified, relayed to peers.
Triggers the same `onRepoChanged` handler as the ETag backstop (`gh_watch.js`),
but at zero rate-limit cost and with event-driven latency instead of ~20 s polls.

**Setup**: run `dashboard/webhook-server/scripts/setup_github_funnel.sh` once per machine to:
- Generate/read the shared secret (`~/.claude/.github-webhook-secret`, mode 0o600)
- Configure Tailscale Funnel on `/github-webhook`
- Print a checklist for adding webhooks to each board repo in GitHub

**Secret rotation**: regenerate the file, restart webhook-server, re-run the setup script,
and update each GitHub webhook's secret. No overlap period needed; the dedup window is 24 h.

**Request**: HTTP `POST https://<dns-name>/github-webhook` with
- Header `X-Hub-Signature-256: sha256=<hmac-sha256(secret, body)>` (GitHub standard, constant-time compared)
- Header `X-GitHub-Event: push | pull_request | issues | check_run | check_suite`
- Header `X-GitHub-Delivery: <UUID>` (deduplication key, required)
- JSON body `{ "repository": { "full_name": "owner/repo" }, ... }` (GitHub event schema)

**Behavior**: 
1. Verify HMAC signature against `GITHUB_WEBHOOK_SECRET` (or env var).
2. Check the event type is one we handle (`push`, `pull_request`, `issues`, `check_run`, `check_suite`).
3. Dedup by delivery ID (24 h window).
4. Extract repo from payload and check it's in the board registry.
5. Call `onRepoChanged(repo)` to refresh facts and kick the merge queue (same as ETag watch).
6. Relay the event to peer Macs via `/github-webhook-relay` (best-effort, never slows down the merge).

**Response**:
- `202 { "ok": true }` on success (delivery accepted; relay is best-effort and async)
- `202 { "ok": true }` on duplicate delivery (dedup window)
- `202 { "ok": true }` on ignored event type (we don't handle it)
- `400 { "ok": false, "error": "..." }` on missing delivery ID header or invalid JSON
- `403 { "ok": false, "error": "..." }` on signature mismatch, no allowed repos, or repo not in registry
- `413 { "ok": false, "error": "..." }` if body exceeds 1 MB (real payloads < 100 KB)

## Contract: `POST /github-webhook-relay`

**Peer relay for real-time webhook notifications**: the Mac that received the GitHub webhook
forwards the event to peers so they all refresh immediately, instead of waiting ~20 s for their
own ETag watch.

**Allowed sources**: Tailscale addresses (`100.64.0.0/10`, `fd7a:115c:a1e0::/48`) only. Loopback is refused: on a
Mac that runs the Funnel, public traffic reaches this server from `127.0.0.1`. Any other source gets `403`.

**Request**: JSON body `{ "repo": "owner/repo", "event": "push" | "pull_request" | ... }`, with header
`x-marvin-relay-signature: sha256=<HMAC-SHA256 of the body with the shared webhook secret>`. A missing or wrong
signature, or no secret on this Mac, gets `401`.

**Behavior** (`github_webhook.handleRelayRequest`):
1. Check the source IP is Tailscale (not loopback), then the signature.
2. Parse and validate the message (repo must have `/`, event must be known).
3. Check the repo is in the board registry.
4. Call `onRepoChanged(repo)` synchronously.

**Response**:
- `200 { "ok": true }` on success
- `400 { "ok": false }` on invalid message or repo not in registry
- `403 { "ok": false }` on disallowed source IP

## Deliberately out of scope here

No end-to-end auth on `/approve` and `/deny`, no queueing, no retry. This is the same "dashboard is a trigger,
not a queue" scope line #11 itself draws — a real production n8n workflow
should add whatever's appropriate (auth on the webhook, at minimum) before
this is exposed beyond localhost. GitHub webhook endpoints (`/github-webhook`, `/github-webhook-relay`)
use HMAC verification and IP whitelisting respectively; the relay endpoints are Tailscale-only.
