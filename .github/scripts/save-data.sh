#!/usr/bin/env bash
# Commit data files that an earlier job made. Runs in a job that can write to the
# repository, so it takes only the files named here, and runs none of the
# pipeline's code or packages.
#
#   save-data.sh <from dir> <to dir> <commit message> <file>...
#
# OPTIONAL   path of one more file, which may be missing (the outlook, when the
#            forecast failed)
# COMMIT_IF  commit only when this file changed
set -euo pipefail
from=$1 to=$2 message=$3
shift 3

take() {
  if [ -L "$1" ] || [ ! -f "$1" ]; then
    echo "::error::$1 is missing or is not a plain file"; exit 1
  fi
  cp --no-preserve=mode "$1" "$to/$(basename "$1")"
  git add -- "$to/$(basename "$1")"
}

for f in "$@"; do take "$from/$f"; done
if [ -n "${OPTIONAL:-}" ]; then
  if [ -e "$OPTIONAL" ]; then take "$OPTIONAL"; else echo "$OPTIONAL was not made: keeping the last one"; fi
fi

if git diff --cached --quiet -- ${COMMIT_IF:+"$COMMIT_IF"}; then
  echo "changed=false" >> "$GITHUB_OUTPUT"
  exit 0
fi
git config user.name "energy-exchange-bot"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git commit -m "$message"
git pull --rebase origin "$GITHUB_REF_NAME"
git push origin "HEAD:$GITHUB_REF_NAME"
echo "changed=true" >> "$GITHUB_OUTPUT"
