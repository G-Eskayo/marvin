# Workshop deny motion: mock-up (marvin#1738)

**Status: mock-up for the owner's pick.** Nothing in `dashboard/src` changes until one way of leaving and one way of
arriving are chosen.

A denied PR goes back for rework: it leaves its row in **Your move** and arrives under **MARVIN is on it**. The motion
should say "back", not "gone", and sit in the same family as the merge motion (#757, built in #838).

## Leaving (pick one)

- **Return sweep**: the merge motion in reverse. An amber fill crosses the card **right to left** with the words
  "↩ Sent back" on it, the closing sweep a third of a card behind, then the gap closes. Same pace as merging (about
  0.78 s across).
- **Rewind**: the row's stage bar empties right to left back to the start, in amber, while the verb reads "↩ Sent back";
  then the card fades and the gap closes. It ties the deny to the pipeline, but only works on rows that show the bar.

Amber is the Workshop's own (`amber-500` for the bar's "stalled", `amber-400` for Your move's verbs). Red would read as
"error" or "deleted"; a deny is neither. The words are always there too, so colour is never the only signal.

## Arriving (pick one: the three #1655 section moves)

Starts the moment the card has gone from Your move, so the trip reads as one path with no pause.

- **Slide**: the space opens and the row comes in with it.
- **Lift and Land**: the space opens, then the row drops into it from above, fading in.
- **Crossfade with Trace**: a dashed outline marks the spot, then the row fades in.

One pick here also answers #1655 for every section move in the Workshop.

## Reduce Motion

All options collapse to what merging does: a fade, then the 0.2 s gap close; the arriving row gets a 0.2 s space and a
fade. The "↩ Sent back" words still show.

## Run it

Open `index.html` in Chrome (straight from Finder; no server, no build). Pick a way of leaving and arriving, press
**Play**, or drag the scrubber.

## How it's made

- `deny_motion.js` holds the choreography with no DOM: each motion is a list of named phases with start and end times,
  and `frame(t)` says what a row looks like at any time. Its timings match `dashboard/src/lib/merge_motion.js`, and a
  test holds them together. Tests: `dashboard/test/deny_motion.test.js`.
- `index.html` renders each frame as a pure function of time, so live play, the scrubber and the recording all match.
- `record.mjs` seeks frame by frame in headless Chrome at 25 fps; ffmpeg writes an MP4, a GIF and a mid-motion PNG per
  variant: `node docs/design/1738-workshop-deny-motion/record.mjs <outDir>`.
