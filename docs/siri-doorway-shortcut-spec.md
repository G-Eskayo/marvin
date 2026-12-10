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

### Part 0: One-Time Configuration (Before Adding to Siri)

**Before you add this Shortcut to Siri, you must configure it once from the home screen.** This runs the setup steps below, which save your Tailscale address, port, and device name as input variables. These persist as part of the Shortcut and are reused on every "Hey Siri, MARVIN" invocation, so you only run this setup step once.

**Step 1 (run once, manually from home screen)**: Use a "Comment" action to label this section: `"=== SETUP (run once, then can invoke via Siri) ==="`

**Step 2**: Create input variables that will be reused:
- **Tailscale address input**: `Ask for Text` → Prompt: `"Tailscale address (e.g., 100.x.x.x or marvin.ts.net)"` → Save to: `address`
- **Port input**: `Ask for Number` → Prompt: `"Port (default 8788)"` → Save to: `port`
- **Device input**: `Ask for Text` → Prompt: `"Device: iphone, watch, or homepod"` → Save to: `device`

After Step 2, **these values are saved as part of the Shortcut and will be retained on every invocation**, including hands-free "Hey Siri" calls. You will not be prompted again.

**After completing setup**, proceed to add the Shortcut to Siri (Shortcuts app → ⓘ menu → Add to Siri) so that "Hey Siri, MARVIN" triggers it without further configuration.

### Part 1: Voice Input Loop

**Step 3**: Create a loop control variable  
- `Set "loop_active" to true` (you'll check this at the bottom of the loop to exit)

**Step 4**: Repeat Action  
- Choose: `Repeat` with `Repeat Index` → Set N times to a large number (e.g., `1000`), which acts as the loop until we break it manually

(The loop will iterate up to 1000 times; inside, we'll break when the user says "that's all" or stays silent through a timeout.)

**Step 5** (inside the loop): Dictate Text Action  
- Choose: **Dictate Text** (this is the native voice capture action in Shortcuts)
- Prompt: (leave blank, or enter "Listening..." as a UI hint)
- Language: (your language, e.g., English)
- Save result to: `voice_text`

(This is the **only voice capture step**. The older "Ask for Text with Voice Input" may not exist in your Shortcuts version; use "Dictate Text" or "Ask for Input" with language option, depending on your OS version. Test it manually first to confirm voice input works.)

**Step 6** (inside the loop): If Condition — handle silence/timeout  
- **If** `voice_text` is empty (user was silent, or dictation timed out)  
  - **Then** `Speak Text: "I didn't catch that. Try again."`  
  - Then `Continue` (back to Step 5 to try again)  
- **Otherwise**: Continue to Step 7

(This guards against 1000 silent iterations and ensures the loop only advances when there's actual input.)

**Step 7** (inside the loop): If Condition  
- **If** `device` is "homepod"  
  - **Then**: `Set variable "source" to "homepod"`
- **Otherwise, if** `device` is "watch"  
  - **Then**: `Set variable "source" to "watch"`
- **Otherwise**  
  - **Then**: `Set variable "source" to "iphone"`

(This translates the user's input into the official device names for the endpoint.)

### Part 2: Network Request & Error Handling

**Step 8** (inside the loop): Get Contents of URL  
- URL: Use `address` and `port` variables to build: `http://<address>:<port>/voice` (e.g., `http://100.x.x.x:8788/voice`)
- Method: `POST`
- Headers: (none needed; Shortcuts adds Content-Type automatically)
- Request body: 

Create a dictionary with:
```
{
  "text": <voice_text>,
  "source": <source>,
  "stream": false
}
```
(The variables will be substituted.)

- Save result to: `api_response`
- **On Error** (network timeout, connection refused, DNS failure, etc.):
  - `Speak Text: "Sorry, I can't reach MARVIN right now. Check your Tailscale and try again."`
  - `Set "loop_active" to false` (to exit the loop on the next check)
  - Continue to Step 11 (the final exit check at the bottom of the loop)

(Do NOT retry in a loop — one network failure and stop.)

### Part 3: Extract and Speak the Reply

**Step 9** (inside the loop): If Condition — check response structure  
- **If** `api_response` contains a key `"ok"`  
  - (Dictionary values in Shortcuts: use "Get Dictionary Value" to extract)
  - **Then** continue to Step 10
  - **Otherwise** (response is malformed or null):
    - `Speak Text: "I got a reply but couldn't understand it. Try again."`
    - Continue to Step 11 (exit check)

**Step 10** (inside the loop): If Condition — handle response status  
- **If** `api_response["ok"]` equals `true`:
  - **Then** extract `result_data` from `api_response["data"]` (Get Dictionary Value)
  - Then extract `reply_text` from `result_data["speech"]` (Get Dictionary Value)
  - Then `Speak Text` with `reply_text`, **Wait until done: Yes**
  - **Otherwise** (error response: device not registered, empty text, text too long, internal error, etc.):
    - Extract `speech` from `api_response["speech"]` (Get Dictionary Value)
    - **If** `speech` is not empty:
      - **Then** `Speak Text` with `speech`, **Wait until done: Yes**
    - **Otherwise** (no speech field, e.g., from the device-gate 403):
      - `Speak Text: "Your device isn't registered. Add it to your phone's settings."`
    - Then `Set "loop_active" to false` (exit loop on any error)

### Part 4: Check for Exit Condition

**Step 11** (inside the loop): If Condition — check for exit phrase  
- **If** `voice_text` contains `"that's all"` (match case-insensitively):
  - **Then** `Speak Text: "Done. Talk to you later."`
  - Then `Set "loop_active" to false`
  - Otherwise: Continue (loop will check the exit flag below)

**Step 12** (inside the loop): If Condition — exit the loop  
- **If** `loop_active` is `false`:
  - **Then** use a "Stop Shortcut" action to break out of the loop
  - Otherwise: Continue (loop repeats to Step 5 for the next voice input)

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
  → Shortcut sends the final request
  → MARVIN replies with acknowledgment
  → Shortcut loop exits
  → Shortcut ends
```

---

## Testing the Shortcut (Before Gil Builds)

1. **Build the Shortcut step-by-step** in the Shortcuts app following the steps above.
2. **Run it manually from home screen** (not via "Hey Siri" first):
   - Tap the Shortcut icon and run it
   - You will be prompted to enter your Tailscale address (e.g., `100.x.x.x` or `marvin.ts.net`)
   - You will be prompted to enter the port (usually `8788` for the dashboard)
   - You will be prompted to enter the device name (`iphone`, `watch`, or `homepod`)
   - Speak a simple question: "What time is it?" when prompted to listen
   - Confirm MARVIN replies and the Shortcut loops back to listen for the next question
3. **Test silence/timeout**: Stay silent when the Shortcut prompts you to listen (or wait for dictation timeout). The Shortcut should speak "I didn't catch that. Try again." and loop back for another attempt.
4. **Test exit condition**: Say "that's all" on any turn. The Shortcut should speak "Done. Talk to you later." and exit the loop.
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
| "I didn't catch that. Try again." repeatedly | Voice input failed, silence detected, or dictation timed out | Speak clearly and loudly when the Shortcut says "Listening..."; test voice input manually in Shortcuts app first |
| Configuration prompts appear every time I say "Hey Siri, MARVIN" | The initial setup (Part 0) was not properly saved as input variables | Re-run the Shortcut from the home screen and carefully complete Steps 1–2. After confirming it asks only once, add it to Siri. If prompts still appear, the Shortcut's input variable handling may need adjustment based on your iOS/macOS version. |
| Network error immediately on first question | Tailscale not running, wrong address, or port unreachable | On your host, run `tailscale status` to confirm Tailscale is up; verify the address and port you entered in Step 2 match your Tailscale IP and dashboard port |
| "Your device isn't registered..." after network worked | Device is not in `~/.claude/mobile-allowlist.json` on the host, or device name is incorrect | Verify you entered the correct device name (`iphone`, `watch`, or `homepod`) in Step 2. On your host, add your device's Tailscale node name to `~/.claude/mobile-allowlist.json` in the `devices` array and restart the mobile-backend service. |
| Shortcut doesn't loop back after MARVIN speaks | Loop structure broken or missing loop-break check | Verify Steps 11–12 are inside the loop; check that "loop_active" is set to false when "that's all" is detected or on error |
| Personal Requests not enabled | Siri > Personal Requests toggle is off on device | Enable it in Settings > Siri (iPhone), or Home app > HomePod settings (HomePod) — exact path varies by OS version (see Setup section) |
| "I don't know this device" (from MARVIN) | Device name doesn't match registered names or the router's list | Verify you entered a device name exactly matching one of: `iphone`, `watch`, `homepod` (lowercase) |

---

## Next: Device Verification Checklist

After the Shortcut is built and exported, run this checklist on the actual device:

- [ ] Shortcut runs manually (tapped from home screen)
- [ ] Voice capture works ("Listening..." prompt appears)
- [ ] MARVIN replies are spoken aloud
- [ ] Loop continues after first reply
- [ ] Saying "that's all" exits the loop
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
