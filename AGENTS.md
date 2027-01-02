## In-place development

Work in the existing primary checkout on its current branch. Treat staged,
unstaged and untracked changes as part of the authoritative project state.
Inspect and integrate them while preserving their intent. Do not create
branches, worktrees, clones or stashes to avoid local changes. Use a
different checkout or branch only when the user explicitly requests it.
Stage selectively when separate commit scope is needed. Leave unrelated
changes and secrets out of commits.
