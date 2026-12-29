#!/usr/bin/env bash
#
# job.sh — run one of racecar's delivered cron jobs: `.racecar/scripts/<job>.py --apply`, where
# <job> is this file's own name. Delivered by racecar, identical in every repo, as each job's
# wrapper at .racecar/scripts/cron/<job>.sh (CANONICAL_FILES in racecar's catalogue.py): a sync
# overwrites any edit made there. What each job does is its .py's docstring.
#
# `make cron` schedules it at the `schedule` line of ~/.config/<repo>/cronjobs/<job>, and only
# while its `switch = on` (racecar's install_cron.sh, whose header says the rule). Output is
# appended to ~/.local/state/<repo>/cron.log under a `<UTC time> <job>` line. When the repo has
# an executable scripts/after_job.sh, it is called after every run with the job's name and the
# exit status, for whatever the repo does with a result (a failure email, a TODO item).
set -uo pipefail
JOB=$(basename "${BASH_SOURCE[0]}" .sh)
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)
# cron's PATH has neither Homebrew's git nor the user's tools.
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
PY="$REPO/.venv/bin/python"
[ -x "$PY" ] || PY=python3
# The repo's name, as make cron names it: lib/shared/_checkout.py's rule, the last line it prints.
# Where there is none, there is no log to write: the reason goes to stderr, and the hook still runs.
status=0
LOG=/dev/stderr
if checkout=$("$PY" -B -c 'import sys; sys.path.insert(0, sys.argv[1])
from lib.shared._checkout import print_checkout
sys.exit(print_checkout(sys.argv[2], sys.argv[3]))' "$REPO/.racecar/scripts" "$JOB" "$REPO"); then
	NAME=${checkout##*$'\n'}
	LOG="$HOME/.local/state/$NAME/cron.log"
	mkdir -p "$(dirname "$LOG")"
	cd "$REPO" || exit 1
	{
		printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$JOB"
		"$PY" "$REPO/.racecar/scripts/$JOB.py" --repo "$NAME" --apply
	} >>"$LOG" 2>&1 || status=$?
else
	status=1
fi
if [ -x "$REPO/scripts/after_job.sh" ]; then
	"$REPO/scripts/after_job.sh" "$JOB" "$status" >>"$LOG" 2>&1
fi
exit "$status"
