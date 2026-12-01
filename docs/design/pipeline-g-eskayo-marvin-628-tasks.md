1. **`skills/setup-matt-pocock-skills/issue-tracker-github.md`** (inside the fenced template, current lines 10, 14, 16, 20-28):
   - Line 10: append a sentence to the `**CLI**` line noting that on MARVIN machines `gh` resolves to the `~/.agents/bin/gh` gate and should be called as `gh`, not `/opt/homebrew/bin/gh` directly.
   - Line 14: `gh issue create --title "..." --body "..." [--label ...]` → `gh issue create --title "..." --body-file <path> [--label ...]`.
   - Line 16: `gh issue comment <number> --body "..."` → `gh issue comment <number> --body-file <path>`.
   - In **Consumer rules**: add one bullet — write markdown bodies to a temp file and pass `--body-file`; never `--body "..."` or `--body "$(cat <<EOF …)"` (backticks/`$(` in double quotes run as commands); a call that passes argv as a list, not a shell string, is already safe.
   - Add one more bullet: a title containing backticks goes in single quotes.

2. **`skills/setup-matt-pocock-skills/issue-tracker-gitlab.md`** (current lines 14, 16, 20-27):
   - Line 14: `--description "..."` → `--description "$(cat <path>)"`.
   - Line 16: `--message "..."` → `--message "$(cat <path>)"`.
   - In **Consumer rules**: add the equivalent bullet worded for `glab` — `glab` has no `--body-file` equivalent, so write the body to a file and pass it with `--description "$(cat <path>)"` / `--message "$(cat <path>)"`; command-substitution output isn't re-parsed, so backticks/`$(` in the file content stay literal; argv-list calls are already safe.
   - Add the same single-quote-title bullet.

3. **`docs/agents/issue-tracker.md`** (current lines 9, 11, 15-39):
   - Line 9: `gh issue create --title "..." --body "..." [--label ...]` → `--body-file <path>`.
   - Line 11: `gh issue comment <number> --body "..."` → `--body-file <path>`.
   - In **Consumer rules**: add the same two bullets as the GitHub seed (body-file/never-inline/argv-safe, and backtick-title-single-quotes), placed with the other CLI-usage rules near the top of the section.

4. Read-check all three files after editing: fenced code blocks in the two seed templates still close correctly, flag/line numbers mentioned in the ticket match what was actually changed, and no other file is touched.