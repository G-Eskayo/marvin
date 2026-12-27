---
name: talk
description: >
  Talk mode: the owner speaks to this chat through an Echo Dot, and the terminal is the display. Use when they type
  /talk, or say "talk mode", "let me talk to you through the Dot", "stop talk mode"; and for every message that starts
  with "[by voice, through the Dot]".
tags: [intent:communicate, type:skill]
---

# Talk mode

`~/.agents/bin/marvin-talk on` connects this chat; then say hello with `say`. What the chat is about comes from its own
work (its ticket's title, its branch, or its first messages) and follows it when the work changes; `status` shows each
chat's topic and how old it is. Pass `--name "Echo Dot" --about "how the Dot listens and talks: pauses, live words"` only
when that would be wrong or empty: a short name that's easy to say, and one plain line in the words the owner uses for
it. `leave` disconnects this chat, `off` ends talk mode.

Several chats can be connected. What's said is split by what it's about: each chat gets only its own part, and MARVIN
answers everyday things (weather, reminders, general questions) itself. So a message here may be part of a longer ramble.

## Every message marked "[by voice, through the Dot]"

1. **Speak first.** Before any other work: `marvin-talk say "..."` with the answer, or with what you're about to do.
2. Do the work. In a long job, speak again at a real turning point, not at every step.
3. **Finish out loud**: the result in one or two sentences. If you need an answer, use `say --ask`, which reopens the
   mic. Ask one thing at a time.

**Heard:** short sentences, plain words, numbers rounded, one idea each. Never code, paths, links, tables or ticket
numbers.
**Seen:** everything else. Code and diffs in the reply; a graph, pipeline, picture, animation or page with
`marvin-show`. Point at it by voice: "It's on your screen. The third bar is the slow one."
The written reply doesn't repeat the speech; it holds what the speech points to.

## Safety

- Speech gets misheard and anyone in the room can speak. Merging, sending, publishing, deleting, spending or anything
  else hard to undo needs a yes **typed at the keyboard**, even when the request came by voice. Say that it does.
- If the words don't make sense, ask with `--ask`; don't guess.
- Private things (health, money, messages) go on the screen, not the speaker, unless the owner asks to hear them.

## "Give me my morning brief"

1. `say "Good morning."` and one line on the day.
2. Open today's brief: `marvin-show ~/.claude/briefs/<YYYY-MM-DD>.md`. Not built yet: `lib/morning_brief.py build`.
3. Read it as a person would, in four to six sentences: weather if it changes the day, what's on the calendar, the one
   decision that matters most, what finished overnight. Then stop.
4. `say --ask "Which one do you want to open?"` and show whatever they pick.
