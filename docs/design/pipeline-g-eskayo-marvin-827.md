## North-star fit

**Reuses before adding anything new:**
- `windowOpenHandler` / `openLink` (`dashboard/electron/main/external_links.js:10,22`) — the exact mechanism already wired to `mainWindow.webContents.setWindowOpenHandler` (`index.js:421`) for new-window links, and already exposed to renderers as `show:openLink` (`index.js:1347`, `preload/index.js:182`, used by `ShowWindow.jsx:27,147`). The missing half — a `will-navigate` guard for same-frame hijacks — is added as a sibling pure factory in the same file, not a new subsystem.
- The app's own convention for every external link: `target="_blank" rel="noreferrer"` (`MrDetail.jsx:241`, `MrReview.jsx:321`, `CompletedView.jsx:106`, `ProposalsSection.jsx:220`, `WorkshopItem.jsx:210`, `Decisions.jsx:225`, `PortfolioHub.jsx:659,837`, `SafetyReviews.jsx:20`, `Markdown.jsx:119`, `IssueBody.jsx:151`). `SupportTab.jsx:208-211` is the **only** `<a>` in `src/` missing it — that's the literal bug, not a missing mechanism.
- `safeUrl` (`dashboard/src/lib/issueBody.js:118`) — the shared "links from untrusted content" sanitizer, already wired via `urlTransform` in `IssueBody.jsx:180` and `SafetyReviews.jsx:30`. `Markdown.jsx:126` is the only renderer still using an identity `urlTransform={(url) => url}` — i.e. no sanitization at all.
- `safeExternalUrl`'s control-character rejection (`dashboard/src/lib/pdf_nav.js:8`, `/[\u0000-\u001f]/`) — reused to close a gap in `safeUrl` (see below), rather than inventing a second control-char check.

**Why this is the simplest sufficient approach:** every piece is a one- or few-line change to an existing, already-tested primitive (a prop on an anchor, a new paired event handler next to an existing one, swapping one `urlTransform` implementation for an existing one, one extra regex check in a shared helper). No new abstraction, no new IPC channel, no new component.

**Where it spends vs. saves:** zero added runtime cost (pure functions, no polling); a few more lines of main-process wiring. Token/compute cost is in getting this right once instead of a 6th failed attempt (the ticket has failed verification 5 times already per its comment history, mostly on timeouts, but once on an unspecified "must-fix" review finding — a narrow fix that ignores the named attack would plausibly repeat that).

**Phone-OS / capability direction:** a dashboard that can't be trusted not to hijack itself, or to execute script from a peer's support message, isn't something you'd want running unattended on a phone-shaped surface. This directly hardens that.

**More capable, not more passive:** purely defensive; Gil's workflow (click a ticket link, read a support thread) is unchanged — it just can't break the app or run script anymore.

### A finding beyond the ticket's literal "Fix" text

Investigating `Markdown.jsx` (used by `SupportTab.jsx`'s `Thread`, which renders **peer-authored, untrusted markdown from the other side of a support link**) turned up two issues the ticket's suggested fix doesn't cover, but its own break-it list ("a `javascript:` URL in markdown") requires closing:

1. `Markdown.jsx:126` disables react-markdown's URL sanitization entirely (`urlTransform={(url) => url}`), unlike every other markdown renderer in the dashboard. A `javascript:` URL in a support reply would render as a live `href` — Chromium can execute a `javascript:` URI on click without ever firing `will-navigate` or `setWindowOpenHandler`, so the new navigation guard (below) would **not** catch this one; only not-rendering the href in the first place does.
2. `Markdown.jsx`'s custom `a` renderer treats any `file:///…` URL as a "open this path on this Mac" dash-link (`parseDashLink`, `Markdown.jsx:47-54,108`) **unconditionally** — including in untrusted content like a support thread. The actual open/reveal call (`docs:openLink`) is already scoped to safe roots (`files_search.js:46` `isLinkable`), so this isn't arbitrary-file-read, but it does let a peer's message produce a clickable "open a real file on your Mac" link with zero caller control. That feature exists on purpose for the master map (`CONTEXT.md:1016-1020`, "The map is clickable") — it should stay trusted-only, not available by default to every `Markdown` consumer.

Both are pre-existing gaps, not introduced by this ticket, but they sit on the exact code path (#827's own named attack, #827's own component) this ticket must prove safe against, so I'm fixing them here rather than filing a separate ticket that would leave this one's acceptance criterion unmet.

## Tests first

All in `dashboard/test/`, vitest + `renderToStaticMarkup`/plain functions, following each file's existing convention.

**From "How we'll try to break it":**
1. A `javascript:` URL in markdown (`[click](javascript:alert(1))`, and image form `![x](javascript:alert(1))`) rendered via `SupportTab`'s `Thread`/`Markdown` → href is dropped, link renders as plain text, no `javascript:` substring anywhere in the output. *(new `markdown.test.jsx`, mirroring `issue_body.test.jsx:106-110,140-143`)*
2. Middle-click: a bare `<a>` with no `target` still only ever reaches `setWindowOpenHandler`/the new `will-navigate` guard, never a same-frame load — covered by test 5 below (the guard doesn't distinguish click type; Chromium's own `auxclick`→new-window routing for middle-click is Electron's documented behavior, not ours to re-test, but the *regression* case — a plain left-click navigating the frame — is exactly test 5).

**Misuse the section didn't list:**
3. Bad/malformed/empty href: `''`, `null`, whitespace-only, a scheme-less string with an embedded control character (`'java\nscript:alert(1)'`, `'java\tscript:alert(1)'`) — must be rejected, not silently treated as a "repo-relative path" (this is a real bypass in the existing `safeUrl`, since its regex requires the colon immediately after the scheme letters and a raw `\n`/`\t` breaks that match while the browser's own URL parser strips it before navigating). *(extend `issue_body.test.jsx`'s existing `safeUrl` describe block, `issue_body.test.jsx:70-81`)*
4. A `vbscript:`, `data:text/html`, and protocol-relative (`//evil.com/x`) URL in `Markdown` content — rejected, same battery already used against `safeUrl` in `issue_body.test.jsx:77` and against every other URL-safety function in this codebase (`external_links.test.js:51`, `mockups.test.js:109`, `show_web.test.js:45`, etc.).
5. A plain, same-document navigation attempt on the main window (the actual bug: click a link with no `target`) — a fake `webContents`-shaped object firing `will-navigate`/`will-redirect` is intercepted: `event.preventDefault()` is called and the URL is handed to `open()`, never left to load in place. Also: the handler never throws when `open()` throws (mirrors `windowOpenHandler`'s own "still denies... when opening throws" test, `external_links.test.js:69-72`). *(extend `external_links.test.js`)*
6. Regression: ordinary safe links keep working — `https://`, `mailto:`, `dash://ticket/...`, `dash://doc/...` still render as live links/dash-navigation in `Markdown`; the SupportTab ticket link (`repo#number`) still renders with `target="_blank" rel="noreferrer"` and still shows the real URL. *(`markdown.test.jsx` + extend `support_view.test.jsx`)*
7. Trust boundary: a `file:///...` dash-link in `Markdown` renders as plain text (not an openable link) by default; it renders as the live file-open link only when the caller explicitly opts in (`trustFileLinks`) — proving a support thread or a ticket's custom field can't produce one, while the master map still can. *(`markdown.test.jsx`)*
8. Repeats/concurrency: firing `will-navigate` twice in a row (e.g. a double navigation attempt) calls `open()` twice and prevents both — no shared mutable state to get confused. *(`external_links.test.js`)*
9. A person's mistake: mixed-case scheme (`JAVASCRIPT:`, `JaVaScRiPt:`), leading/trailing whitespace around a dangerous URL — rejected (case-insensitive, trimmed) — already partly covered by `safeUrl`'s existing `/i` flag; add the explicit case to the regression suite so it's pinned.
10. Stale state: re-rendering the same `Thread`/`Markdown` content twice (as the support poll does) produces the same sanitized output both times — no caching of a pre-sanitized "approved" URL that could go stale if the content's trust level changes between renders. *(covered implicitly by pure-function tests 1-4,7, no extra test needed — noted here so it isn't missed.)*

No test needed for "each dependency failing" (no network/IO dependency in any of this — it's pure string/DOM logic) or "wrong permissions"/"wrong machine" (not applicable to renderer-side link rendering).

## Decisions

None. Every choice here (reuse `target="_blank"`, reuse `safeUrl`, gate `file://` behind a `trustFileLinks` prop defaulting to the master map only, pair `will-navigate` with `will-redirect` the same way the other three windows already do) follows a convention the codebase has already picked in every comparable place. There's nothing genuinely open for Gil to choose between.

## Task List

1. `dashboard/src/components/SupportTab.jsx:208-211` — add `target="_blank" rel="noreferrer"` to the ticket link, matching the convention used everywhere else in the dashboard.
2. `dashboard/electron/main/external_links.js` — add `navigationGuard(open)`, a pure factory mirroring `windowOpenHandler`: on a `will-navigate`/`will-redirect` event, `event.preventDefault()` then `open(url)` (swallowing a throw), never letting the frame navigate.
3. `dashboard/electron/main/index.js:421` (in `createWindow()`) — wire `mainWindow.webContents.on('will-navigate', guard)` and `.on('will-redirect', guard)`, where `guard = navigationGuard((url) => openLink(url, { openExternal: shell.openExternal }))`, right next to the existing `setWindowOpenHandler` line.
4. `dashboard/src/lib/issueBody.js:118` (`safeUrl`) — reject any URL containing an ASCII control character (reuse `pdf_nav.js:8`'s `/[\u0000-\u001f]/` check), closing the `java\nscript:`-style scheme-sniffing bypass before it's relied on by a new consumer.
5. `dashboard/src/components/Markdown.jsx` — replace `urlTransform={(url) => url}` with a transform that: keeps a `dash://ticket/…` or `dash://doc/…` URL as-is; keeps a `file://…` dash-link only when the component is told to trust it; otherwise defers to `safeUrl(url) ?? ''`. Add a `trustFileLinks = false` prop. Add the same "no href → plain text" fallback `IssueBody.jsx` already has, so a stripped link degrades to plain text instead of a dead `<a href="">`.
6. `dashboard/src/components/DocsExplorer.jsx` (`DocViewer`, ~line 378-400, and its call site ~line 1040+) — thread `trustFileLinks={selectedRepo === MASTER_ID}` into the `markdown={{ ctx, onLink }}` prop object passed to `FileView`/`Markdown`, so the master map's "Open folder" / knowledge-pointer links keep working and nothing else gets that power by default.
7. Write/extend the tests from the list above: new `dashboard/test/markdown.test.jsx`; extend `dashboard/test/issue_body.test.jsx` (safeUrl control-char cases), `dashboard/test/external_links.test.js` (navigationGuard), `dashboard/test/support_view.test.jsx` (ticket link has `target="_blank"`).
8. Run the existing suites touching these files (`markdown_images.test.js`, `render_smoke.test.jsx`, `issue_body.test.jsx`, `external_links.test.js`, `support_view.test.jsx`, `safety_reviews.test.jsx`) to confirm nothing regresses, per the full-suite-before-hand-merge rule.
9. Take 900px and 1440px screenshots of the Support tab's thread view (per the ticket's acceptance criterion) and `marvin-show` them on the PR, since the link now visibly carries an external-link affordance.