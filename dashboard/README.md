# MARVIN dashboard

The Electron app that shows MARVIN's work: Workshop, Vitals, Docs and the rest. `npm run dev` starts it, `npm test` runs its unit tests (vitest).

## Code style

Single quotes, no semicolons, and double quotes in JSX attributes:

```jsx
import { useState } from 'react'

export function Badge({ label }) {
  const [open, setOpen] = useState(false)
  return <button className="badge" onClick={() => setOpen(!open)}>{label}</button>
}
```

That is what the code already does. Measured on 2026-12-10, 480 of the 490 dashboard JS/JSX files follow these three rules. A whole-file formatter (prettier, at any width or comma setting) matched only 54 of them, so it was not adopted: it would rewrite whole files on any change and cause merge conflicts.

**Only the lines a PR adds are judged.** The required Rules check (`lib/rule_checks.py`, step `style`) runs `scripts/style_check.mjs` against the PR's base. Untouched lines, deleted files and vendored code (`src/vendor/`) are never judged, so there is no repo-wide reformat. The rules are in `eslint.style.config.mjs`.

To check or fix your branch before pushing:

```bash
node dashboard/scripts/style_check.mjs            # against origin/main
node dashboard/scripts/style_check.mjs --fix      # fixes only the lines you added
```

The pipeline's builder runs `--fix` on the files it changed before it commits (`lib/mr_raiser.py`).
