#!/usr/bin/env bash
# Optional convenience for the maintainer: merge the current branch's PR and
# return to an updated main. Keeps the remote branch (no --delete-branch).
# Never run by the AI assistant.
set -euo pipefail

branch="$(git branch --show-current)"
if [[ "$branch" == "main" ]]; then
  echo "Already on main; nothing to finish." >&2
  exit 1
fi

echo "Merging PR for '$branch'..."
gh pr merge "$branch" --merge

git checkout main
git pull origin main
git branch -d "$branch"
echo "Done: '$branch' merged; local branch deleted, remote branch kept."
