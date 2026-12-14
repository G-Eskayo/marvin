# Workshop deny and section-move motion: mock-up (marvin#1738)

**Status: mock-up, round 3, for the owner's pick.** Nothing in `dashboard/src` changes until the PR's Decisions are
answered. Round 2 had mixed the two motions up. The owner's answer: *they are two different things for two different
actions, a move from one section to another (like Approve to waiting on another PR), and the fade when something is
denied, which needs the light effect, like the merge's, in amber.* Round 3 keeps them apart.

## The two motions

- **Deny:** the blue merge motion's mirror (`dashboard/src/lib/merge_motion.js`, `index.css .mm-band`). An amber fill
  with the light bar on its leading edge crosses the card **right to left**, with the closing sweep a third of a card
  behind clearing the card as it goes. Then the gap closes. Nothing travels or arrives anywhere.
- **Section move:** for an item changing section within the Workshop, e.g. a PR going from Your move (Approve) to
  Waiting on something else (waiting on another PR in the same project). The card lifts off the list (a little scale
  and a shadow), travels to its new place while the rows there make room, then sets down. It has nothing to do with
  a deny.

## What the owner picks (each one is a toggle on the page)

- **Deny pace:** the merge's own pace (fill plus the trailing third, about 0.78 s), or slower (1.2 s, the same lag).
- **"↩ Sent back" on the amber band:** shown, or not shown.
- **Lift (section move):** subtle (1.02 scale, a soft shadow, 2 px up), or pronounced (1.05, a deep shadow, 5 px up).
- **Path (section move):** straight down, or a slight arc that bows 36 px out to the right and comes back.

## Reduce Motion

- Deny: a plain fade (the verb reads "↩ Sent back" if picked), then the 0.2 s close.
- Section move: a fade where it was, 0.2 s moves, and a fade in at its new place. Nothing lifts or travels.

## Run it

Open `index.html` in Chrome (straight from Finder; no server, no build). Pick a scene and the toggles, press **Play**,
or drag the scrubber.

## How it's made

- `deny_motion.js` holds the choreography with no DOM: each motion is a list of named phases with start and end times,
  and `frame(t)` says what each row looks like at any time. The deny's sweep, lag and close are the merge motion's own
  numbers, and a test holds them together. Tests: `dashboard/test/deny_motion.test.js`.
- `index.html` renders each frame as a pure function of time, so live play, the scrubber and the recording all match.
  The band is `.mm-band`'s style in amber. The travel's start and end are measured from the page's own layout, so the
  card lands exactly in its slot.
- `record.mjs` seeks frame by frame in headless Chrome at 25 fps; ffmpeg writes an MP4, a GIF and a mid-motion PNG per
  variant: `node docs/design/1738-workshop-deny-motion/record.mjs <outDir>`.
