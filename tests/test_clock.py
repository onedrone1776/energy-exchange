"""The clock that starts the data updates, run against a stand-in for GitHub's gh."""
import os
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / ".github" / "scripts"
GH = """#!/usr/bin/env bash
case "$*" in
  *dispatches*) echo "$*" | grep -o '[a-z]*\\.yml' >> "$STARTED" ;;
  *ingest.yml/runs*) echo "$INGEST" ;;
  *history.yml/runs*) [ "$HISTORY" = error ] && exit 1; echo "$HISTORY" ;;
  *clock.yml/runs*) echo "$WAITING" ;;
  *actions/runs/7*) echo "$RUN_STARTED" ;;
  *) exit 1 ;;
esac
"""


@pytest.fixture
def run(tmp_path):
    gh = tmp_path / "gh"
    gh.write_text(GH)
    gh.chmod(0o755)
    started = tmp_path / "started"

    def go(script, now, **env):
        started.write_text("")
        done = subprocess.run(
            [SCRIPTS / script], capture_output=True, text=True,
            env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}",
                 "NOW": str(int(datetime.fromisoformat(now + "+00:00").timestamp())),
                 "STARTED": str(started), "GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": "7", **env})
        return done.returncode, started.read_text().split()

    return go


@pytest.mark.parametrize("now, ingest, history, expected", [
    # An hour after the last grid run; trends already ran after 13:47.
    ("2026-12-27T15:00", "2026-12-27T14:00:00Z", "2026-12-27T14:00:05Z", ["ingest.yml"]),
    # Someone ran the grid update 20 minutes ago.
    ("2026-12-27T15:00", "2026-12-27T14:40:00Z", "2026-12-27T14:00:05Z", []),
    # 13:47 has passed since the last trends run.
    ("2026-12-27T14:00", "2026-12-27T13:00:00Z", "2026-12-26T23:00:00Z", ["ingest.yml", "history.yml"]),
    # Just before 13:47, last night's trends run still counts.
    ("2026-12-27T13:46", "2026-12-27T13:30:00Z", "2026-12-26T23:00:00Z", []),
    # After midnight, yesterday's 22:47 is still due.
    ("2026-12-28T00:10", "2026-12-28T00:00:00Z", "2026-12-27T14:00:00Z", ["history.yml"]),
    # Neither has ever run.
    ("2026-12-27T15:00", "", "", ["ingest.yml", "history.yml"]),
])
def test_starts_only_what_is_due(run, now, ingest, history, expected):
    assert run("start-due-updates.sh", now, INGEST=ingest, HISTORY=history) == (0, expected)


def test_one_failure_does_not_stop_the_other_update(run):
    code, started = run("start-due-updates.sh", "2026-12-27T15:00", INGEST="", HISTORY="error")
    assert code == 1 and started == ["ingest.yml"]


@pytest.mark.parametrize("run_started, waiting, expected", [
    ("2026-12-27T14:00:00Z", "0", ["clock.yml"]),
    ("2026-12-27T14:00:00Z", "1", []),  # a scheduled run is in line
    ("2026-12-27T14:59:50Z", "0", []),  # no wait timer: must not loop
])
def test_next_run_only_after_a_real_wait(run, run_started, waiting, expected):
    assert run("start-next-clock.sh", "2026-12-27T15:00",
               RUN_STARTED=run_started, WAITING=waiting) == (0, expected)
