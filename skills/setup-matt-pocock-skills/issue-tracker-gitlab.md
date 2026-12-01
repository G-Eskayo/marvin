# Issue Tracker: GitLab

Seed template for `docs/agents/issue-tracker.md` when the repo uses GitLab Issues.

```markdown
# Issue Tracker

**Type**: GitLab Issues
**Repo**: [owner/repo or group/project, from `git remote -v`]
**CLI**: `glab` (must be authenticated — `glab auth status` to check)

## Conventions

- Create an issue: `glab issue create --title "..." --description "$(cat <path>)" [--label ...]`
- Read an issue: `glab issue view <number>`
- Comment on an issue: `glab issue note <number> --message "$(cat <path>)"`
- List open issues: `glab issue list`
- Apply/remove labels: `glab issue update <number> --label "..." / --unlabel "..."`

## Consumer rules

- Write the body to a file and pass it with `--description "$(cat <path>)"` / `--message "$(cat <path>)"`; command-substitution output isn't re-parsed, so backticks/`$(` in the file content stay literal. Argv-list calls are already safe.
- A title containing backticks goes in single quotes.
- `to-issues` creates new issues via `glab issue create`; note here if this repo also expects
  issues attached to a milestone or epic by default.
- `triage` reads open issues via `glab issue list` and applies labels from
  `docs/agents/triage-labels.md` — it does not invent label names not defined there.
- Never force-push, close, or delete issues without explicit user confirmation — these skills
  only create/comment/label by default.
```
