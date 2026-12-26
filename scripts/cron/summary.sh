#!/usr/bin/env bash
# schedule: 40 * * * *
#
# Every hour at :40: rewrite every account's summary.txt
# (python -m wicket.summary refresh), after the :00 fetch.
# `make cron` (racecar's install_cron.sh) schedules it only when
# ~/.config/wicket/cronjobs/summary holds `switch = on`, at its `schedule =` time. The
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
	printf '%s summary\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
	.venv/bin/python -m wicket.summary refresh
} >>"$LOG" 2>&1 || status=$?
exit "$status"
