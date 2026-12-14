# Workshop section transitions: mock-up (marvin#1655)

**Status: mock-up for the owner's sign-off on three motion options.** The real dashboard (`dashboard/src`) is unchanged until one option is chosen and wired in.

Three alternatives for how sections move when the Workshop ▸ Now view reorders them:
- **Slide**: sections slide up/down in place, the simplest and most direct.
- **Lift and Land**: a section lifts out of view, others rise/fall around it, then it lands back in its new place.
- **Crossfade with Trace**: the section fades out while a ghost outline appears at the destination, then fades in there.

Each can be watched at normal motion or under Reduce Motion.

## Run it

Open `index.html` in Chrome (straight from Finder; no server, no build). Pick a style and scenario, then press **Play**, or drag the scrubber to step through. Toggle Reduce Motion to see the accessible variant.

## The motion

All options run in parallel (every section that's moving, entering or leaving starts at the same time).

- **Slide**: sections slide into place, about 0.33 s. Coming in and leaving use the same pace.
- **Lift and Land**: a section fades out and lifts (0.4 s), others move around it (0.28 s), then it fades back in and lands (0.4 s). Total about 1.1 s.
- **Crossfade with Trace**: the section fades out (0.24 s), a ghost outline shows the destination (0.16 s), then the section fades in (0.24 s). Total about 0.64 s, the fastest.
- **Reduce Motion**: all options collapse to a 0.2 s move (matching the merge-motion standard), so none distract from the work.

## The scenarios

| Scenario | What it shows |
|---|---|
| Simultaneous | 10 items shifting between sections at once |
| Flip and Back | An item moves twice, forward then back |
| No Op | Same data before and after (no motion) |
| Collapsed Destination | Sections collapse and expand |
| Mid Merge | Items locked during a merge (excludeKeys test) |

## How it's made

- `section_motion.js` holds the choreography with no DOM: every motion is a list of named phases with start and end times. Tests are in `dashboard/test/section_motion.test.js`.
- `index.html` renders each frame as a pure function of time, so live play, the scrubber and the recording all match.
- `record.mjs` seeks frame by frame in headless Chrome at 25 fps, and ffmpeg assembles one MP4 and GIF per style: `node docs/design/1655-workshop-section-motion/record.mjs <outDir>`.

## Open the PR

`marvin-show docs/design/1655-workshop-section-motion/index.html --pr <N>` (from MARVIN).

Or, the **Try the mock-up** button on PR #1655.

## Decisions

**Pick one motion style** (Slide / Lift and Land / Crossfade with Trace), or propose a different direction. The choice applies to all future section transitions in the Workshop, unless a future ticket specifies otherwise for a particular interaction.

The real implementation (wiring the chosen `section_motion.js` plan into `WorkshopTab.jsx`) will follow in a separate ticket, together with real dashboard screenshots and recordings.
