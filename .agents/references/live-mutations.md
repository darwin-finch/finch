# Live mutations land first

A live mutation changes a running system rather than a file: infrastructure apply, import, or state move; cluster apply, patch, or delete; a cloud console or CLI change; a DNS change; a secret write.

- Mutate live systems only from a landed commit on a clean checkout of the default branch. Not from a worktree, a feature branch, a dirty tree, or a saved plan built from either.
- Landing comes first (`$review`); apply from the default branch follows.
- A break-glass mutation is allowed when waiting would cause harm. Open the landing ticket or PR that captures it the same day.
- Applied-but-unlanded configuration is a defect: live state that no default-branch commit reproduces. File it; do not leave it as drift.
- State files and saved plans are never committed. The consuming repo's ignore rules cover them.

Which tools, accounts, and state backends this covers is product lore; it belongs in the consuming repo's `AGENTS.md`.
