# Siri Doorway Shortcut Specification

**Version**: 1.0  
**Related**: ADR 0075, ticket #671  
**Purpose**: Build a macOS/iOS Shortcut that acts as the voice input layer for MARVIN, letting "Hey Siri, MARVIN" trigger a conversation that continues until the user says "that's all".

## Overview

The Shortcut is a thin bridge: it captures what you say via iOS/macOS's native voice recognizer, sends it to the MARVIN voice endpoint over Tailscale, speaks the reply aloud, and loops until you say "that's all". Siri opens the door; MARVIN does the thinking. All exchanges land in the same Thread, so a question asked on a HomePod appears on your phone.

**Supported devices**: iPhone, Apple Watch, HomePod (via Siri Personal Requests on iPhone/Watch, then AirPlay to HomePod).  
**NOT supported**: Apple TV (separate native-app endpoint, ticket marvin-mobile#9).

---

## Setup: Enable Personal Requests

**Before building**, verify that Personal Requests are enabled on your device(s). The exact Settings path and wording varies by OS version and device — flag the actual wording from your device during the manual build step (task 1 above).

### iPhone (Approximate Path)
Settings > Siri & Search section, look for a **Personal Requests** toggle and enable it. Exact setting names vary by iOS version.

### HomePod (via iPhone Home app)
Home app > tap your HomePod > Settings > **Personal Requests** toggle. This enables Siri to run your Shortcuts on HomePod via voice from an iPhone or Apple Watch.

### Apple Watch (via iPhone)
Watch app > Siri section, enable **Personal Requests** or the equivalent setting for voice automation on the watch.

**Device verification task**: After building the Shortcut in steps 1–5 below, run it on your actual device and note the exact Settings path and wording for enabling Personal Requests. This documentation will be verified against live device state before shipping.

---

## Shortcut Actions, Step by Step

Build the Shortcut in the iOS Shortcuts app (iPhone/iPad) or macOS Shortcuts (Mac). Each action below is a step in the visual editor; use the exact names given (they vary between app versions).

### Part 0: Configuration, stored in the Shortcut itself

The address, port and device are **Text actions inside the Shortcut**, never `Ask for Text`/`Ask for Number`: those prompt on every run, and a "Hey Siri" or HomePod run can't type anything. A Text action's contents are saved in the Shortcut, so every run, including hands-free ones, reuses them.

**Step 1**: `Text` → `100.x.x.x` (the Mini's Tailscale address or name, e.g. `marvin.ts.net`) → `Set Variable` `address`
**Step 2**: `Text` → `8788` → `Set Variable` `port`
**Step 3**: `Text` → `iphone` (or `watch` / `homepod`) → `Set Variable` `device`

- **Building it yourself:** type your own values into the three Text actions. That's the whole setup.
- **Sharing it (the install link, Decision below):** in the Shortcut's details, add one **Import Question** per Text action ("What's your Mini's Tailscale address?", "Which port?", "Which device is this: iphone, watch or homepod?"). Shortcuts asks these once, when someone imports the iCloud link, and writes the answers into the Text actions. Nothing is asked at run time. (Confirm the exact name and place of the Import Questions setting on the build device; it has moved between OS versions.)

### Part 1: Listen, and decide whether to stop, before anything is sent

Shortcuts has no unbounded loop and no `Continue` or `Break` action. The loop is a capped `Repeat`, and every way out is `Stop This Shortcut`, which is safe because nothing follows the loop except the cap message.

**Step 4**: `Repeat` **20** times. That is the most turns in one conversation, and a hard cap, so a stuck loop can't run on.

**Step 5** (inside): `Dictate Text` → save to `voice_text`. Set "Stop Listening" to **After Pause**, so silence ends the dictation.

**Step 6** (inside): silence ends the conversation, exactly as "that's all" does.
- `If` `voice_text` **does not have any value**:
  - `Speak Text`: `Talk to you later.`
  - `Stop This Shortcut`
- `End If`

**Step 7** (inside): the exit phrase, checked **before** anything is sent, so "that's all" never costs a brain turn or lands in the Thread.
- `Match Text` in `voice_text`, pattern (Case Sensitive **off**):
  `^\W*(ok(ay)?\W+)?(that['’]?s|that is)\W+all(\W+(for now|thanks|thank you))*\W*$`
- `If` `Matches` **has any value**:
  - `Speak Text`: `Done. Talk to you later.`
  - `Stop This Shortcut`
- `End If`

The pattern matches the straight and curly apostrophes iOS dictation produces ("that's all", "that’s all", "thats all", "that is all"), with an optional "okay" before it and "for now" / "thanks" / "thank you" after it. It must be the **whole** utterance, so a real question that merely contains the words ("is that all the PRs?") is sent as normal.

### Part 2: Send it

**Step 8** (inside): `Get Contents of URL`
- URL: `http://` `address` `:` `port` `/voice`
- Method: `POST`, Request Body: `JSON`, with fields `text` = `voice_text`, `source` = `device`, `stream` = `false` (Boolean)
- Save to `api_response`

**Step 9** (inside): the Mini didn't answer.
- `If` `api_response` **does not have any value** (connection refused, timeout, no Tailscale):
  - `Speak Text`: `MARVIN's Mac mini isn't answering.` (exactly this phrase: the design's device check listens for it)
  - `Stop This Shortcut`
- `End If`

On the build device, confirm that an unreachable Mini reaches this branch. Some OS versions stop the Shortcut with their own error before it. The device checklist below checks it.

### Part 3: Speak the reply

The `/voice` contract (`dashboard/mobile-backend/voice_api.js`; README, "Response (not streaming, for the Siri doorway)"): success is `200 { "ok": true, "data": { "speech": … } }`, with `speech` **inside `data`**. A refusal or failure is `{ "ok": false, "speech": … }`, with `speech` at the **top level**, except the device gate's 403, which has no `speech` at all.

**Step 10** (inside): `Get Dictionary Value` `ok` from `api_response`.
- `If` `ok` **is** `true` (use `Get Dictionary Value` `data`, then `speech` from that):
  - `Speak Text` the `speech`, **Wait Until Finished: on**
  - (the Repeat goes round to Step 5 for the next turn)
- `Otherwise`:
  - `Get Dictionary Value` `speech` from `api_response`
  - `If` it **has any value**: `Speak Text` it. `Otherwise`: `Speak Text`: `MARVIN didn't accept that request. Check that this device is on its list.`
  - `Stop This Shortcut`
- `End If`

### Part 4: After the loop

**Step 11**: `End Repeat`, then `Speak Text`: `That's twenty turns. Say "Hey Siri, MARVIN" to start again.` (only reached at the cap)

---

## Example Flow (User Perspective)

```
User: "Hey Siri, MARVIN"
  → Siri activates the Shortcut
  → Shortcut prompts: "Listening..."
  → Voice recognition starts

User: "What's on the board?"
  → Shortcut sends `{ text: "What's on the board?", source: "iphone", stream: false }` to /voice
  → MARVIN replies: "Three PRs waiting, board is green."
  → Shortcut speaks: "Three PRs waiting, board is green."
  → Shortcut loops back to voice capture

User: "Merge the first one"
  → Shortcut sends `{ text: "Merge the first one", source: "iphone", stream: false }` to /voice
  → MARVIN replies: "I'd merge PR 657. Confirm on your phone."
  → Shortcut speaks the plan
  → User taps "Allow" on their phone (Face ID confirms the action)
  → MARVIN runs the merge in the Thread
  → Shortcut loops back

User: "that's all"
  → matched before anything is sent: nothing goes to MARVIN or the Thread
  → Shortcut speaks: "Done. Talk to you later." and ends

(silence)
  → dictation ends on the pause with no text
  → Shortcut speaks: "Talk to you later." and ends
```

---

## Testing the Shortcut (Before Gil Builds)

1. **Build the Shortcut step-by-step** in the Shortcuts app following the steps above.
2. **Run it manually from the home screen** (not via "Hey Siri" first). It should go straight to listening, with no questions: the address, port and device are in the Text actions.
   - Speak a simple question ("What time is it?"), confirm MARVIN's reply is spoken and the Shortcut listens again.
3. **Test silence**: stay silent when it listens. It should say "Talk to you later." and end, with no retry loop.
4. **Test the exit**: say "that's all" (also try "that is all" and "okay, that's all, thanks"). It should say "Done. Talk to you later.", end, and add nothing to the Thread. Then ask "is that all the PRs?": that must be sent as a question.
5. **Add to Siri** (once manual testing works):
   - In Shortcuts, tap the ⓘ menu on the Shortcut
   - Add to Siri (record a phrase like "MARVIN")
6. **Test voice activation**:
   - Say "Hey Siri, MARVIN"
   - Confirm the Shortcut launches and voice capture starts (using the values you configured in step 2)

---

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| It says "Talk to you later." as soon as it starts | Dictation heard nothing (silence ends the conversation by design) | Speak once it is listening; test `Dictate Text` on its own in the Shortcuts app first |
| It asks for the address, port or device when run | `Ask for Text`/`Ask for Number` actions were used for Part 0 | Replace them with Text actions (Part 0); only Import Questions may ask, and only at import |
| "MARVIN's Mac mini isn't answering." on the first question | Tailscale not running, wrong address, or port unreachable | On the Mini, run `tailscale status` to confirm Tailscale is up; check the Text actions in Part 0 hold its Tailscale address and the dashboard port |
| "MARVIN didn't accept that request..." after the network worked | Device is not in `~/.claude/mobile-allowlist.json` on the host, or the device name is incorrect | Check the `device` Text action in Part 0 holds `iphone`, `watch` or `homepod`. On your host, add your device's Tailscale node name to `~/.claude/mobile-allowlist.json` in the `devices` array and restart the mobile-backend service. |
| Shortcut doesn't listen again after MARVIN speaks | Steps 5–10 aren't inside the Repeat, or a `Stop This Shortcut` sits on the success path | Steps 5–10 go between `Repeat` and `End Repeat`; only the silence, exit, unreachable and refused branches stop |
| Personal Requests not enabled | Siri > Personal Requests toggle is off on device | Enable it in Settings > Siri (iPhone), or Home app > HomePod settings (HomePod) — exact path varies by OS version (see Setup section) |
| "I don't know this device" (from MARVIN) | Device name doesn't match registered names or the router's list | The `device` Text action must be exactly one of `iphone`, `watch`, `homepod` |

---

## Next: Device Verification Checklist

After the Shortcut is built and exported, run this checklist on the actual device:

- [ ] Shortcut runs manually (tapped from home screen)
- [ ] Voice capture works ("Listening..." prompt appears)
- [ ] MARVIN replies are spoken aloud
- [ ] Loop continues after first reply
- [ ] Saying "that's all" (and "that’s all", "that is all") ends it, and nothing new appears in the Thread
- [ ] "is that all the PRs?" is sent as a question, not taken as the exit
- [ ] Staying silent ends it ("Talk to you later.")
- [ ] With the Mini unreachable, it says exactly "MARVIN's Mac mini isn't answering." and nothing else
- [ ] It never asks for the address, port or device when run
- [ ] "Hey Siri, MARVIN" activates via voice automation
- [ ] Shortcut runs from Siri (not from home screen tap)
- [ ] At least one side-effect request flows through (e.g., "merge PR 123" gets a plan, then confirmed on phone)
- [ ] Export the Shortcut to iCloud link (share → iCloud link, or export file)

---

## Decision: Install Link

**Placeholder**: iCloud link to the built Shortcut (to be filled in after Gil builds and exports it).  
**Purpose**: Any user can tap the link to import the Shortcut into their own Shortcuts app, and configure it for their own Tailscale address.  
**Format**: `https://www.icloud.com/shortcuts/[ID]` (generated after export).

(See `docs/agents/decisions-format.md` for how this decision will be carried in the PR.)
