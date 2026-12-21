# MARVIN's spoken voice

MARVIN has its own voice. It was made from a written description with Qwen3-TTS VoiceDesign (Apache-2.0), not from
anyone's recording, and the owner picked it by ear over four rounds (voice 8, 2026-12-21).

**How it stays the same voice.** A described voice comes out a little different each time. So the chosen take is kept as
a short sample, and the smaller Qwen3-TTS Base model speaks every line from that sample (`lib/marvin_voice_out.py`).

**Where it lives.** `~/.claude/marvin-voice/` holds `sample.wav`, `sample.txt` (its words) and `design.txt` (the
description and seed). It is private, and not in this repo. `~/.claude/marvin-voice-out.json` points to it. That folder
isn't synced; the master copy is in the outbox, `marvin-2026-12-21-voice-8-master`.

**Changing it**
- Describe qualities: depth, age, pace, melody, attitude. Never name or sample a real person who hasn't agreed.
- Don't slow a voice down for gravity: it sounds robotic. Words flow together; the pauses go between thoughts.
- No "intimate", "breathy" or "close to the microphone", and test with plain briefing lines.
- Judge by ear, on the speaker it will be heard on.

**When it's down**, the Dot speaks in the Mac's own voice.
