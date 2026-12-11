## North-star fit

- **Reuses:** `dashboard/electron/main/show_web.js` (`SHOW_WEB_PARTITION`, `installWebSession`, `isLocalHost`, `createWebPane`) for the whole session/pane/navigation-guard pattern, and `show_window.js` (`ensureWebSession`/`openWeb`) for how a pane's session is created lazily and swapped per item. The new GitHub persistent session is a second instance of the same pattern (a second `installXSession`-style function, a second `ensure*Session`), not a new architecture. The IPC/preload additions follow the existing `show:*` pairs (`ipcMain.handle` in `index.js:1342-1347`, `preload/index.js:176-200`) and the event-push pattern already used for `show:web`/`show:item`.
- **Simplest sufficient approach:** one extra Electron session partition (`persist:marvin-github`), a hostname allowlist function mirroring `isLocalHost`'s defensive style, and a navigation guard added to the existing `createWebPane` rather than a parallel pane implementation. No new window, no new webview type, no OAuth/proxy code — Electron's own cookie persistence and GitHub's own `logged_in` cookie do the work.
- **Resources:** adds no network calls, no polling (the signed-in indicator is pushed from a `session.cookies.on('changed', …)` listener, not polled — matches `feedback-trigger-based-not-polling.md`). One extra in-process session object, created lazily only when a GitHub page is actually shown.
- **Capability vs. passivity:** this removes a round trip (switching to Chrome to act on a ticket/PR) without taking any judgment away from Gil — he still signs in himself, still clicks the tick-boxes and comments himself. Pure friction removal; nets him more capable, not more passive.
- **Out of scope, flagged not silently dropped:** the "Open in Workshop" button is tracked as #1215 item C7 and isn't in #1228's acceptance criteria — I'm not building it here. Ticket 1216 (turning the *main* window's sandbox on) is a separate, already-filed ticket; the web pane itself (`createWebPane`) is already `sandbox: true, contextIsolation: true`, no preload, so this ticket's "it runs sandboxed" requirement is already met for the part this ticket touches.
- **Manual-only gap I can't close headlessly:** "test passkeys/Touch ID and 2FA in Electron" needs a real display and real hardware; I can't exercise WebAuthn from this worktree. I'll wire GitHub's own sign-in pages through unmodified (no interception of `navigator.credentials`), which is the only thing that gives WebAuthn/passkeys a chance to work, and flag in the PR that Gil needs to confirm Touch ID/2FA by hand after merge — this is a surfaced limitation, not a guess.

## Decisions
<!-- marvin:decisions -->
### cross_host_link: A link on a signed-in GitHub page points off github.com (e.g. a doc link, an external contributor's site). Where should it open?
- [ ] A: In the system browser (reuses the existing "Open in browser" fallback path; zero new UI, destination never touches any MARVIN session)
- [ ] B: Inside the same show window, in a fresh throwaway (ephemeral, non-GitHub) pane — stays inside MARVIN, like any other `marvin show <url>`, costs one extra pane-swap code path

## Tests (written first)

From #1228's "How we'll try to break it" and #1462's (both apply — #1462 was closed as a duplicate "build from both"):

1. `isGithubHost`: true for `github.com`, `api.github.com`, `avatars.githubusercontent.com`, `github.githubassets.com`; **false** for the lookalikes `github.com.evil.example`, `githubusercontent.evil`, `notgithub.com`, `evil-githubusercontent.com.attacker.net`, plus garbage input (`undefined`, `123`, `''`, `'not a url'`) — never throws.
2. `githubRequestOk`: true for `https://github.com/...`, `data:`, `blob:`; false for any non-github host, any non-http(s)/ws(s) scheme (`javascript:`, `file:`), and every local/LAN address already covered by `isLocalHost` (local addresses can never be a github host, so they're refused here too — "Local and network addresses are still refused").
3. `installGithubSession`: refuses every non-allowlisted request via `onBeforeRequest`, denies all permission requests/checks, cancels downloads — mirrors the existing `installWebSession` test, scoped to the github allowlist.
4. `partitionFor(url)`: a github.com URL → `GITHUB_PARTITION`; a non-github URL → `SHOW_WEB_PARTITION`; a malformed URL → `SHOW_WEB_PARTITION` (fails closed, never the persistent one).
5. `createWebPane` on the persistent partition: navigating to another `*.github.com` page (in-page link, redirect, or `will-navigate`) stays attached, same view, no external call.
6. `createWebPane` on the persistent partition: a `will-navigate` to a non-github host is blocked **and** routed per the Decision above — never silently left on the GitHub-cookied view. ("A link to a non-GitHub site from that window doesn't carry the GitHub session.")
7. Same for `will-redirect` to a non-github host — covers "a GitHub page that redirects to another site → that site gets no GitHub cookies" (the navigation never happens in that session at all).
8. `setWindowOpenHandler` (pop-up) on the persistent partition: a pop-up to another github.com host loads in-view (covers "OAuth or 2FA sign-in flows that use a pop-up: handled in the same view, sign-in completes"); a pop-up to a non-github host is denied and routed the same way as #6.
9. Lookalike hosts (`github.com.evil.example`, `githubusercontent.evil`) run through the full pane guard (not just `isGithubHost` in isolation): blocked, same as #6 — defense in depth.
10. Regression: the existing ephemeral `SHOW_WEB_PARTITION` pane's cross-host navigation is **unchanged** (still allowed in-view) — proves the new restriction only applies when `partition.startsWith('persist:')`.
11. `show_window.js` `openWeb`: a github.com item creates its pane with `GITHUB_PARTITION` and calls `ensureGithubSession` (not `ensureWebSession`); a non-github item still uses `SHOW_WEB_PARTITION`/`ensureWebSession` — regression + new-path coverage.
12. `GITHUB_PARTITION.startsWith('persist:')` is true (the testable proxy for "survives app restart" — Electron's own disk persistence, same style as the existing inverse assertion for `SHOW_WEB_PARTITION`).
13. `githubStatus()`: a faked session whose `cookies.get` resolves `logged_in=yes` for `.github.com` → signed in; no such cookie, or `logged_in=no` → signed out.
14. Cookie-change broadcast: firing a fake `ses.cookies.on('changed', …)` pushes `show:github` to every open show window's `webContents` (event-driven, not polled) — covers "the session expires or 2FA is required again: a clear sign-in prompt, never a silent read-only page."
15. `githubSignOut()`: calls `clearStorageData()` on the GitHub partition; a `githubStatus()` call afterwards reports signed out — covers "Sign out clears the partition" and "the next GitHub page is signed out."
16. No IPC path exposes the partition's cookies: enumerate the preload's exposed `window.api.show` surface and the object `createShowWindows` returns, assert no method returns cookie values and `githubStatus()`'s return shape carries only a boolean/enum, never cookie contents — fails if anyone later adds e.g. `show.getGithubCookies`.
17. Dependency failing: `session.fromPartition` or `cookies.get`/`cookies.on` throwing or rejecting never crashes the window — `githubStatus()` and `ensureGithubSession()` catch and fail closed to "signed out."
18. Concurrency/repeats: calling `githubSignOut()` twice back-to-back, or while a GitHub pane is mid-load, doesn't throw and leaves the partition cleared.
19. `ShowWindow.jsx` header: renders the signed-in/out state from `api.githubStatus()`, updates live when `api.onGithub` fires, "Sign out of GitHub" calls `api.githubSignOut()` and is only enabled when signed in.
20. "Both Macs sign in separately": documented/verified by inspection (no sync code anywhere touches Electron's `persist:` partition storage under `userData`) rather than a brittle test — I'll grep the sync/sweep scripts as part of implementation and note the result in the PR instead of asserting it.

## Task List

1. `show_web.js`: add `GITHUB_PARTITION = 'persist:marvin-github'`, `isGithubHost(hostname)`, `githubRequestOk(url)`, `installGithubSession(ses)`, `partitionFor(url)`.
2. `show_web.js` `createWebPane`: accept an `onExternal(url)` callback; when `partition.startsWith('persist:')`, restrict `will-navigate`/`will-redirect`/`setWindowOpenHandler` to github hosts, routing refused targets through `onExternal` (implementing whichever Decision option is chosen).
3. `show_window.js`: add `ensureGithubSession()` (lazy, mirrors `ensureWebSession`); `openWeb` picks `partitionFor(item.url)` and the matching ensure-function; wire a cookie-changed listener on the github session that recomputes status and `webContents.send('show:github', …)` to every live `byProject` window.
4. `show_window.js`: add `githubStatus()` and `githubSignOut()` to the object `createShowWindows` returns.
5. `index.js`: pass a `githubOpenExternal` implementation (`shell.openExternal`, or the ephemeral-pane swap per the Decision) into `createShowWindows`; add `ipcMain.handle('show:githubStatus', …)` and `ipcMain.handle('show:githubSignOut', …)`.
6. `preload/index.js`: add `show.githubStatus()`, `show.githubSignOut()`, `show.onGithub(callback)`.
7. `ShowWindow.jsx`: header badge + "Sign out of GitHub" button wired to the new API, updating from `onGithub`.
8. Tests 1-20 above, split across `show_web.test.js`, `show_window.test.js`, and `show_window_view.test.jsx`.
9. Update `docs/agents/showing-things.md`'s web-page paragraph to describe the GitHub persistent session and its isolation rules (doc-first, keeps the canonical doc accurate).
10. Grep sync/sweep scripts (Mac-mini/laptop sync, cleanup sweep) to confirm none touch Electron's `userData` session storage; note the result in the PR body rather than asserting it in a test (item 20).
11. PR body: carry the Decisions section above, link #1228 and note #1462 as the duplicate whose design is folded in, and flag the WebAuthn/Touch ID manual-verification gap for Gil.