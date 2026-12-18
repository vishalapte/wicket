#!/usr/bin/env bash
# schedule: 30 7 * * *
#
# Every day at 07:30: fetch every account whole, file what it got
# (scripts/fetch_accounts.sh), then rewrite every summary.txt.
# `make cron` schedules it only when `fetch_full = on` in ~/.config/wicket/config
# (scripts/schedule_jobs.sh); output is appended to ~/.local/state/wicket/cron.log. A
# failed run exits non-zero; unlike meridian's jobs it sends no email, since wicket never
# gains a send capability.
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
LOG="$HOME/.local/state/wicket/cron.log"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p "$(dirname "$LOG")"
cd "$REPO"
status=0
{
	printf '%s fetch_full\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
	bash scripts/fetch_accounts.sh || status=$?
	.venv/bin/python -m wicket.summary refresh || status=$?
} >>"$LOG" 2>&1 || status=$?
exit "$status"
