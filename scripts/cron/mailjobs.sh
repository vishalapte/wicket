#!/usr/bin/env bash
# schedule: 30 * * * *
#
# Hourly at :30, after the :00 fetch has filed its mail: test the mail wicket filed in the
# last 2 days (each .eml modified on or after the day before yesterday, 00:00 UTC) against the mailjobs.json rows of every package
# ~/.config/wicket/mailjobs/settings.json lists, and start each matching row's handler
# once, detached, through wicket.mailjobs.exit, which logs its exit
# (python -m wicket.mailjobs run --last 2d --apply; docs/MAILJOBS.md). wicket keeps no
# record of what it handed out, so each match reaches its handler on every run whose
# window covers its filing time, so every handler must be idempotent.
# `make cron` schedules it only when `mailjobs = on` in ~/.config/wicket/cronjobs
# (racecar's install_cron.sh), at the schedule above: ~/.config/wicket/mailjobs is a folder,
# so it holds no `schedule =` override. wicket's stdout goes to /dev/null, since a run's
# text names the messages it matched; its stderr is appended to
# ~/.local/state/wicket/cron.log. A failed run exits non-zero; it sends no email, since
# wicket never gains a send capability.
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
LOG="$HOME/.local/state/wicket/cron.log"
mkdir -p "$(dirname "$LOG")"
cd "$REPO"
status=0
{
	printf '%s mailjobs\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
	.venv/bin/python -m wicket.mailjobs run --last 2d --apply >/dev/null
} >>"$LOG" 2>&1 || status=$?
exit "$status"
