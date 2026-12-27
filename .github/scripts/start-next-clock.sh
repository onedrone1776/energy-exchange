#!/usr/bin/env bash
# Start the next run of clock.yml, after the hour's wait set on the "hourly-timer"
# environment. NOW (seconds since 1970) can be set for tests.
set -euo pipefail
now=${NOW:-$(date +%s)}
api="repos/$GITHUB_REPOSITORY/actions"

# If the timer is missing, this job starts at once, and the clock would start itself
# over and over. So go on only after a real wait.
started=$(date -u -d "$(gh api "$api/runs/$GITHUB_RUN_ID" --jq .run_started_at)" +%s)
if [ $((now - started)) -lt $((50 * 60)) ]; then
  echo "::warning::No hour's wait before this job, so the next run was not started. Set a 60 minute wait timer on the hourly-timer environment (Settings > Environments)."
  exit 0
fi

# A scheduled run already in line takes over when this one ends.
waiting=$(gh api "$api/workflows/clock.yml/runs?branch=main&per_page=10" \
  --jq "[.workflow_runs[] | select(.id != $GITHUB_RUN_ID and .status != \"completed\")] | length")
if [ "$waiting" -gt 0 ]; then
  echo "The next run is already in line."
  exit 0
fi
gh api -X POST "$api/workflows/clock.yml/dispatches" -f ref=main
echo "Next run started."
