#!/usr/bin/env bash
# schedule: 50 * * * *
#
# Every hour at :50: commit the mail root's changes, keeping one commit per local
# day (scripts/data_snapshot.py --apply); every .eml is kept out by the root's .gitignore.
# `make cron` schedules it only when `snapshot = on` in ~/.config/wicket/config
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
	printf '%s snapshot\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
	.venv/bin/python scripts/data_snapshot.py --apply
} >>"$LOG" 2>&1 || status=$?
exit "$status"
