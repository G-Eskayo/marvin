# Siri Doorway Shortcut Build Spec

## Overview

This Shortcut ("MARVIN") implements the Siri doorway to MARVIN's voice endpoint (ADR 0075). It runs on iPhone/iPad/Watch and listens for a voice turn, sends it to the mobile backend's `/voice` endpoint, speaks the reply, and repeats until the user says "that's all" or stays silent, all within a single Siri invocation.

**Shortcut name:** MARVIN (so "Hey Siri, MARVIN" triggers it directly)

## Input Variables

Build these as Shortcut input fields (ask for them on first run if not set):

1. **`tailscaleAddress`** (string, required)
   - Example: `100.100.100.100` or `mvm123.ts.net`
   - User configures this per device in iPhone Settings → Personal Requests → MARVIN
   - The `/voice` endpoint listens only on this Tailscale address

2. **`tailscalePort`** (string, default: `"3000"`)
   - The port the mobile backend listens on
   - Defaults to `3000`; most installs should not change this

3. **`voiceSource`** (string, default: `"iphone"`)
   - One of: `iphone`, `watch`, `appletv`, `homepod`
   - Sent to the endpoint as the `source` field so MARVIN knows which device is speaking
   - Set to `homepod` only when invoked via Personal Requests on a HomePod

## Action Flow

### Setup (runs once at start)

**A1: Get Dictionary → `Config`**
- Create a Dictionary with:
  - `"baseUrl"`: `"https://" + [tailscaleAddress] + ":" + [tailscalePort]`
  - `"endpoint"`: `[baseUrl] + "/voice"`
  - `"defaultSource"`: `[voiceSource]`

**A2: Set Variable → `StopPhrase`**
- Value: `"that's all"`

**A3: Set Variable → `SessionLoop`**
- Initialize: empty list to track this session's turns

### Main Loop (runs until stopped)

**A4: Ask for Number** (get spoken input)
- Prompt: (empty, so Siri just listens)
- Voice Input: ON
- Number input? NO (we want text, not a number)
- Actually: use **Ask for Text with Voice Input**
  - Ask: `""` (no prompt text; Siri just listens)
  - Voice Input: ON
  - Allowed Answers: (leave empty)
  - Timeout: 10 seconds (allow silence)

**A5: Set Variable → `UserInput`**
- Capture the result from A4
- Handle empty: if the input is empty or nil, treat as "silence detected, stop loop"

**A6: Conditional - Is `UserInput` empty or null?**
- **True branch:** Jump to A23 (exit loop, speak closing message)
- **False branch:** Continue to A7

**A7: Conditional - Does `UserInput` match stop phrase?**
- Match exactly (case-insensitive): convert `UserInput` to lowercase, strip trailing punctuation, check if it equals "that's all"
- Helper logic: use the `isStopPhrase()` function from the helper module (see step 3) to match "that's all" exactly (case-insensitive, punctuation-stripped, Unicode-safe)
- **True branch:** Jump to A23 (exit loop, speak closing message)
- **False branch:** Continue to A8

**A8: Show Result** (optional, for testing on device)
- Display: `UserInput`
- Shows what Siri heard, for verification during manual testing

**A9: Create HTTP Request → `VoiceRequest`**
- URL: `[Config.endpoint]` (from Setup)
- Method: POST
- Headers:
  - `Content-Type`: `application/json`
- Body (JSON):
  ```json
  {
    "text": "[UserInput]",
    "source": "[Config.defaultSource]"
  }
  ```

**A10: Send HTTP Request**
- Request: `VoiceRequest`
- Wait for response
- Timeout: 10 seconds
- If timeout or network error → Jump to A20 (network error handling)

**A11: Set Variable → `Response`**
- Capture the HTTP response body (should be JSON)

**A12: Conditional - Is response valid JSON?**
- Try to Parse JSON from `Response`
- **Parse failed:** Jump to A20 (network error handling)
- **Parse succeeded:** Continue to A13, with `ResponseData` = parsed JSON

**A13: Conditional - Response status is OK?**
- Check: `ResponseData.ok == true`
- **False:** Jump to A18 (API error handling)
- **True:** Continue to A14

**A14: Extract speech field**
- Set Variable → `Speech`
- Value: `ResponseData.data.speech` (from the successful response)
- If missing, default to: `"I didn't catch that. Try again."`

**A15: Speak the response**
- Speak: `Speech` (use system voice, natural speech rate)

**A16: Append to session log** (for debugging)
- Add `{"turn": [length of SessionLoop], "said": UserInput, "heard": Speech}` to `SessionLoop`
- (Optional; can be removed in final build if log gets too large)

**A17: Loop back to A4**
- Use "Repeat" or jump back to A4

### Network Error Handling (A20)

Triggered when network is unreachable or HTTP request times out.

**A20: Set Variable → `Speech`**
- Value: `"MARVIN's Mac mini isn't answering."` (the exact phrase from the ticket's error handling)

**A21: Speak the response**
- Speak: `Speech`

**A22: Stop the loop & jump to A24**

### API Error Handling (A18)

Triggered when the endpoint returns an error (400/403/413/500).

**A18: Extract error speech from response**
- Set Variable → `Speech`
- Value: `ResponseData.data.speech` (the error message from the API)
- If missing, default to: `"Something went wrong. Try again."`

**A19: Speak the error**
- Speak: `Speech`

**A20: Loop back to A4**
- Repeat, since an error response doesn't mean we should exit

### Loop Exit (A23)

**A23: Speak closing message**
- Speak: `"See you later."` (or omit for silent close)

**A24: Done**

## Stop Condition Matching

The stop condition is checked in A7 above. The matching logic must be:

1. Convert `UserInput` to lowercase
2. Remove trailing punctuation (periods, exclamation marks, question marks, commas)
3. Check if the result equals `"that's all"` (with the Unicode apostrophe, since Siri preserves it)
4. If match found, exit the loop

This logic is implemented in the `compareSpeakable()` helper (step 3), which the Shortcut spec mirrors exactly.

## Variables Used

- `Config` (Dictionary): baseUrl, endpoint, defaultSource
- `StopPhrase` (String): `"that's all"`
- `SessionLoop` (Array): list of turns for the session (optional logging)
- `UserInput` (String): the dictated voice input
- `VoiceRequest` (HTTP Request object): the POST request to the voice endpoint
- `Response` (String): the HTTP response body
- `ResponseData` (Dictionary): parsed JSON response
- `Speech` (String): the text to speak (from the endpoint or error message)

## Error Cases Explicitly Handled

1. **Network unreachable (timeout, DNS failure, connection refused)**
   - A10 catches timeout
   - Speaks: `"MARVIN's Mac mini isn't answering."`
   - Exits the loop

2. **Invalid JSON in response**
   - A12 catches parse failure
   - Treats as network error (A20), speaks: `"MARVIN's Mac mini isn't answering."`
   - Exits the loop

3. **API error responses (400, 403, 413, 500)**
   - A13 checks `ResponseData.ok == false`
   - A18 extracts and speaks the error message from `ResponseData.data.speech`
   - Loops to A4 (does NOT exit, so user can retry)

4. **Empty or silent dictation**
   - A5 checks for empty string
   - A6 exits the loop

5. **Garbled dictation (non-empty but not a stop phrase)**
   - A7 checks stop phrase match
   - If no match, forwards to endpoint (which may reject it if it's too short, but that's an API error handled by A18)

## Hardcoded Values

- Timeout: 10 seconds (A4, A10)
- Error message for network: `"MARVIN's Mac mini isn't answering."`
- Stop phrase: `"that's all"` (case-insensitive, punctuation-stripped)
- Default port: `"3000"`
- Default source: `"iphone"`

## User Configuration

**Input**: The user (or the installer) must provide:
- `tailscaleAddress`: The Tailscale address of the Mini (IP or `.ts.net` hostname)

This is NOT hardcoded in the Shortcut. It's either:
1. Asked on first run via Shortcut input field
2. Provided in iPhone Settings → Personal Requests → MARVIN

## Testing Checklist (Manual, on device)

1. Build the Shortcut in the GUI from this spec
2. Name it "MARVIN"
3. Import/sign/commit the `.shortcut` file
4. On iPhone:
   - `Settings → Siri & Search → All Shortcuts → MARVIN`
   - `Allow Siri to Suggest when Running Personally → ON`
5. Test with HomePod (via Personal Requests):
   - Set tailscaleAddress to the Mini's Tailscale IP
   - Say "Hey Siri, MARVIN"
   - Ask a question
   - Verify MARVIN's voice plays over AirPlay
   - Verify the exchange shows in the Thread on iPhone
6. Test stop phrase: say "that's all" mid-turn, verify loop exits
7. Test silence: stay silent for 10 seconds, verify loop exits
8. Kill the backend momentarily, test network error message: `"MARVIN's Mac mini isn't answering."`

## Notes

- **Statelessness**: Each invocation of "Hey Siri, MARVIN" runs the Shortcut from the start (A1–A4). No state persists across separate Siri calls.
- **Abilities narrowing**: The `/voice` endpoint supports `abilities` narrowing, but iPhone/HomePod have fixed abilities (`show`, `listen`, `speak` on iPhone; `listen`, `speak` on HomePod). The Shortcut does NOT send an `abilities` field, so the endpoint uses the registered defaults.
- **Latency**: The endpoint waits up to 8 seconds (by default, configurable) for the deep brain to respond. The Shortcut waits 10 seconds at the HTTP level to allow for this.
- **Multiple rounds**: The loop in A4–A17 supports a full multi-turn conversation until the stop phrase is detected or silence times out.
