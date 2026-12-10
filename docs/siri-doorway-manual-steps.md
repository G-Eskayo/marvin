# Siri Doorway — Manual Steps (Headless Environment Limitations)

This document describes the work that cannot be automated in a headless environment and must be done by hand on a real iOS device.

## Overview

The Siri doorway implementation has these components:
- **Automated (done by Claude in headless environment):**
  1. ✅ Shortcut build spec (`docs/siri-doorway-shortcut-spec.md`)
  2. ✅ Helper module (`dashboard/mobile-backend/siri_doorway_helpers.js`)
  3. ✅ Validator script (`dashboard/mobile-backend/siri_doorway_validator.js`)
  4. ✅ Test suite (`dashboard/test/siri_doorway.test.js`) — 46 tests passing
  5. ✅ README documentation (`dashboard/mobile-backend/README.md`)

- **Manual (requires iOS device and iCloud account):**
  1. 🔲 Build the Shortcut in the iOS Shortcuts app (step 2)
  2. 🔲 Generate the iCloud import link (step 7)
  3. 🔲 Device verification and video evidence (step 8)

## Step 2: Build the Shortcut in the GUI

**Prerequisites:**
- iOS device (iPhone, iPad, or Mac with Shortcuts app)
- Mobile backend running and reachable over Tailscale
- Access to `docs/siri-doorway-shortcut-spec.md`

**Process:**

1. Open the **Shortcuts** app on iPhone/iPad
2. Create a new, blank Shortcut (tap **+**)
3. Follow the exact action sequence in `docs/siri-doorway-shortcut-spec.md`:
   - Add actions in the exact order listed (A1–A24)
   - Set all variables and conditional branches as specified
   - Configure HTTP request with the correct headers and body format
   - Set timeout values (10 seconds for dictation and HTTP)
   - Add error handling branches (network error at A20, API error at A18)
4. Test the Shortcut locally (tap **▶** to run)
5. Rename it **exactly** to `"MARVIN"` (so "Hey Siri, MARVIN" triggers it)
6. **Export the Shortcut**:
   - Tap **⋯** (three dots) → **Share**
   - Choose **Copy iCloud Link** (for step 7)
   - Choose **Export** to get a `.shortcut` file (iOS 15+ exports are signed Apple Encrypted Archives)
   - The validator automatically handles both signed and unsigned formats
7. **Commit the `.shortcut` file** to the repo:
   - Save the exported `.shortcut` file as `docs/siri-doorway-shortcut.shortcut`
   - Commit with a message: `"Build Siri doorway Shortcut (ticket #671)"`
8. Run the validator to confirm it passes:
   ```bash
   cd dashboard
   node mobile-backend/siri_doorway_validator.js ../docs/siri-doorway-shortcut.shortcut
   ```

**Troubleshooting:**

- If an action type (like "Ask for Text with Voice Input") doesn't exist in your iOS version, check the Shortcuts release notes for the equivalent action name.
- The HTTP request must use the exact JSON structure: `{"text": "...", "source": "..."}` with no additional fields.
- Test with a real request to the backend to ensure networking works before committing.

## Step 7: Generate the iCloud Import Link

**Prerequisites:**
- The Shortcut built and working (step 2 complete)
- iCloud account that owns the Shortcut
- iOS device with the Shortcut installed and running

**Process:**

1. Open the **Shortcuts** app
2. Find the **MARVIN** Shortcut you built in step 2
3. Tap **⋯** (three dots) → **Share**
4. Tap **Copy iCloud Link**
5. Paste the link into the README and/or portfolio, with this text:

```markdown
To install the Siri doorway, tap this link on your iPhone:
[iCloud link here]

Or add it manually: Shortcuts app → Gallery → Search for "MARVIN" (or import the shared link above).

Once installed, say "Hey Siri, MARVIN" to start a voice conversation.
```

The link looks like: `https://www.iCloud.com/shortcuts/[ID]`

**Update the README:**

Add a "Quick start" or "Installation" section to `dashboard/mobile-backend/README.md` under the Siri doorway subsection:

```markdown
**Quick start:**

1. [Import the MARVIN Shortcut](https://www.icloud.com/shortcuts/YOUR_ID_HERE)
2. Set up Personal Requests on your iPhone (Settings → Home)
3. Say "Hey Siri, MARVIN" on your HomePod
```

(Replace `YOUR_ID_HERE` with the actual ID from the generated link.)

## Step 8: Device Verification and Video Evidence

**Prerequisites:**
- iOS device with the Shortcut imported and working
- HomePod (1st-gen or later, confirmed in ticket #651 root spike)
- Mobile backend running and reachable over Tailscale
- Video recording capability (iPhone built-in screen recording)

**Manual verification checklist:**

1. **Siri recognition:**
   - Say "Hey Siri, MARVIN" on iPhone
   - Confirm that the MARVIN Shortcut triggers (not Siri's own answer)
   - ✅ Screenshot: Shortcut running in the Shortcuts app

2. **HomePod via Personal Requests:**
   - Set up Personal Requests on the iPhone (Settings → Home → Personal Requests → Choose a Home)
   - Set the Tailscale address input in the Shortcut (or confirm it's set in settings)
   - Say "Hey Siri, MARVIN" on a HomePod in that home
   - ✅ Verify: HomePod responds with MARVIN's voice (not Siri's)
   - ✅ Verify: The exchange appears in the Thread on the iPhone
   - 📹 Record a 30-second video of the full round trip: "Hey Siri, MARVIN" → question → MARVIN's reply over AirPlay → Thread update

3. **Stop condition — stop phrase:**
   - Start a conversation: "Hey Siri, MARVIN"
   - Ask a question
   - Wait for a response
   - Say "that's all" (mid-conversation)
   - ✅ Verify: Loop exits gracefully
   - 📹 Record: 15-second video showing the loop exiting on the stop phrase

4. **Stop condition — silence:**
   - Start a conversation: "Hey Siri, MARVIN"
   - Ask a question
   - Wait for a response
   - Stay silent for 10 seconds (let the dictation timeout)
   - ✅ Verify: Loop exits gracefully
   - 📹 Record: 15-second video showing the loop exiting on silence

5. **Network error handling:**
   - Start a conversation: "Hey Siri, MARVIN"
   - Kill or disconnect the mobile backend (or stop the service)
   - Ask a question (or wait for the existing response to timeout)
   - ✅ Verify: Shortcut speaks `"MARVIN's Mac mini isn't answering."`
   - ✅ Verify: Loop exits (doesn't retry)
   - 📹 Record: 10-second video showing the error message and exit

**Capture video evidence:**

Use iPhone's built-in screen recording:
1. Control Center → Record (red dot)
2. Start recording
3. Run the test scenario
4. Stop recording
5. Save the video to the device

**Store evidence:**

Create a directory `docs/siri-doorway-evidence/` and add the videos:

```
docs/siri-doorway-evidence/
  - 01-homepod-full-turn.mp4 (30 sec: Hey Siri MARVIN → question → reply)
  - 02-stop-phrase.mp4 (15 sec: conversation → "that's all" → exit)
  - 03-silence-timeout.mp4 (15 sec: conversation → silence → exit)
  - 04-network-error.mp4 (10 sec: unreachable backend → error message)
```

**Commit and close:**

Once all videos are captured:
1. Commit the evidence videos
2. Update the ticket with links to the evidence (GitHub will render `.mp4` files)
3. Close the ticket

## Testing and Validation

**Automated tests (run in CI):**

```bash
cd dashboard
npm test -- test/siri_doorway.test.js
```

**Validator script (run locally after building Shortcut):**

```bash
cd dashboard
node mobile-backend/siri_doorway_validator.js ../docs/siri-doorway-shortcut.shortcut
```

## Notes

- **Why these steps are manual:**
  - Building a Shortcut requires the Shortcuts GUI, which is not available in a headless environment
  - Generating an iCloud link requires authenticating with an iCloud account from the device that owns the Shortcut
  - Device verification requires actual iOS hardware and a HomePod, which the headless environment doesn't have

- **Why they're not automated:**
  - Apple provides no supported CLI for authoring Shortcuts (the `shortcuts` CLI can run/list/sign existing ones, but cannot create new action graphs)
  - The `.shortcut` file format (`WFWorkflow`) is undocumented and reverse-engineered; building it without verification breaks the artifact

- **Why the approach is robust:**
  - The spec is precise enough that a human can build it step-by-step without ambiguity
  - The validator checks the committed Shortcut against invariants (no personal data, error handling wired correctly, etc.)
  - Tests verify the helper logic independently, so errors in the Shortcut build are caught by both the validator and by running the actual Shortcut
