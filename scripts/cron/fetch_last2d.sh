#!/usr/bin/env bash
# schedule: 0 * * * *
#
# Every hour: fetch the last two days of every account, file what it got
# (scripts/fetch_accounts.sh --last 2d), then rewrite every summary.txt.
# `make cron` (racecar's install_cron.sh) schedules it only when
# ~/.config/wicket/cronjobs/fetch_last2d holds `switch = on`, at its `schedule =` time. The
# `# schedule:` line above is read only by the cronjobs conversion and is deleted after it.
# Output is appended to ~/.local/state/wicket/cron.log. A
# failed run exits non-zero; unlike meridian's jobs it sends no email, since wicket never
# gains a send capability.
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
LOG="$HOME/.local/state/wicket/cron.log"
mkdir -p "$(dirname "$LOG")"
cd "$REPO"
status=0
{
	printf '%s fetch_last2d\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
	bash scripts/fetch_accounts.sh --last 2d || status=$?
	.venv/bin/python -m wicket.summary refresh || status=$?
} >>"$LOG" 2>&1 || status=$?
exit "$status"
