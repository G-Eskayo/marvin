# Workshop deny and section-move motion: mock-up (marvin#1738)

**Status: mock-up, round 2, for the owner's pick.** Nothing in `dashboard/src` changes until the PR's Decisions are
answered. Round 1 (an amber band sweeping like the merge, a "Rewind" stage bar, three #1655 arrival moves) was denied
with this direction: *the card for moving would lift up and move down to its new position, and the fade out from right
to left is for the deny.* Round 2 builds exactly that.

## The two motions

- **Deny fade:** the card's opacity wipes away from its right edge to its left, with a soft edge and no solid band. Then
  the gap closes, as merging does.
- **Section move:** the card lifts off the list (a little scale and a shadow), travels to its new place while the rows
  there make room (its old place closes and its new place opens over the same span), then sets down. It really
  crosses the list: it is not a fade at the destination. This replaces Slide, Lift and Land, and Crossfade with Trace
  for every section change in the Workshop.

## What the owner picks (each one is a toggle on the page)

- **Deny sequence.** A denied PR doesn't leave the page; it moves to "MARVIN is on it". Fading it out *and* moving it
  would be two motions for one event, so the page offers both readings:
  - *Lift and travel only:* the denied card travels to "MARVIN is on it". The right-to-left fade is kept for a PR that
    leaves the page (closed, or merged elsewhere): the "A PR leaves the page" scene.
  - *Fade out, then land:* the card fades out right to left in Your move, then appears lifted in "MARVIN is on it" and
    sets down there, with no travel across the list.
- **Fade pace:** the merge's pace (its fill plus the trailing third, about 0.78 s), or slower (1.2 s).
- **"↩ Sent back":** shown on the card while it fades or travels, or not shown.
- **Lift:** subtle (1.02 scale, a soft shadow, 2 px up), or pronounced (1.05, a deep shadow, 5 px up).
- **Path:** straight down, or a slight arc that bows 36 px out to the right and comes back.

## Reduce Motion

Whatever is picked: a plain fade where the card was, the 0.2 s close, a 0.2 s space at its new place and a fade in
there. Nothing wipes, lifts or travels. The "↩ Sent back" words still show if they are picked.

## Run it

Open `index.html` in Chrome (straight from Finder; no server, no build). Set the toggles, press **Play**, or drag the
scrubber.

## How it's made

- `deny_motion.js` holds the choreography with no DOM: each motion is a list of named phases with start and end times,
  and `frame(t)` says what each row looks like at any time. The close, gap and Reduce Motion timings match
  `dashboard/src/lib/merge_motion.js`, and a test holds them together. Tests: `dashboard/test/deny_motion.test.js`.
- `index.html` renders each frame as a pure function of time, so live play, the scrubber and the recording all match.
  The travel's start and end are measured from the page's own layout, so the card lands exactly in its slot.
- `record.mjs` seeks frame by frame in headless Chrome at 25 fps; ffmpeg writes an MP4, a GIF and a mid-motion PNG for
  each option: `node docs/design/1738-workshop-deny-motion/record.mjs <outDir>`.
