#!/usr/bin/env bash
# Start the data updates that are due. Run once an hour by clock.yml.
#
#   grid data           when the last run started 50 minutes ago or more
#   trends and alerts   once after each time in TRENDS_AT
#
# A run started by hand or by a merge counts, so nothing is fetched twice.
# NOW (seconds since 1970) can be set for tests.
set -euo pipefail

# UTC, after the day-ahead auctions: Europe, then the Americas.
TRENDS_AT="13:47 22:47"
now=${NOW:-$(date +%s)}

# When the newest run of a workflow on main was started; 0 if there is none.
last_run() {
  local created
  created=$(gh api "repos/$GITHUB_REPOSITORY/actions/workflows/$1/runs?branch=main&per_page=1" \
    --jq '.workflow_runs[0].created_at // empty') || return 1
  if [ -n "$created" ]; then date -u -d "$created" +%s; else echo 0; fi
}

# Start a workflow if its newest run is older than the given time.
start_if_older() {
  local last
  last=$(last_run "$1") || return 1  # set -e does not apply inside "||" below
  if [ "$last" -lt "$2" ]; then
    gh api -X POST "repos/$GITHUB_REPOSITORY/actions/workflows/$1/dispatches" -f ref=main || return 1
    echo "$1: started"
  else
    echo "$1: not due, last started $(date -u -d "@$last" +%FT%TZ)"
  fi
}

# The latest time in TRENDS_AT that has passed, today or yesterday.
due=0
for day in "$(date -u -d "@$((now - 86400))" +%F)" "$(date -u -d "@$now" +%F)"; do
  for time in $TRENDS_AT; do
    at=$(date -u -d "$day $time" +%s)
    if [ "$at" -le "$now" ] && [ "$at" -gt "$due" ]; then due=$at; fi
  done
done

# Try both, even if the first cannot be started.
failed=0
start_if_older ingest.yml $((now - 50 * 60 + 1)) || failed=1
start_if_older history.yml "$due" || failed=1
exit $failed
