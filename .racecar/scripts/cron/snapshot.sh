#!/usr/bin/env bash
#
# snapshot.sh — commit each folder named in ~/.config/<repo>/snapshot, keeping one commit
# per UTC day (.racecar/scripts/snapshot.py --apply). Delivered by racecar, identical in
# every repo at .racecar/scripts/cron/snapshot.sh: a sync overwrites any edit made there.
#
# `make cron` schedules it at the `schedule` line of ~/.config/<repo>/snapshot (racecar's
# install_cron.sh); it runs only when `snapshot = on` in
# ~/.config/<repo>/cronjobs switches it on (install_cron.sh's header). Output is appended to
# ~/.local/state/<repo>/cron.log under a `<UTC time> snapshot` line. When the repo has an
# executable scripts/after_job.sh, it is called after every run with `snapshot` and the
# exit status, for whatever the repo does with a result (a failure email, a TODO item).
set -uo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)
NAME=$(basename "$REPO")
LOG="$HOME/.local/state/$NAME/cron.log"
# cron's PATH has neither Homebrew's git nor the user's tools.
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
PY="$REPO/.venv/bin/python"
[ -x "$PY" ] || PY=python3
mkdir -p "$(dirname "$LOG")"
cd "$REPO" || exit 1
status=0
{
	printf '%s snapshot\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
	"$PY" "$REPO/.racecar/scripts/snapshot.py" --repo "$NAME" --apply
} >>"$LOG" 2>&1 || status=$?
if [ -x "$REPO/scripts/after_job.sh" ]; then
	"$REPO/scripts/after_job.sh" snapshot "$status" >>"$LOG" 2>&1
fi
exit "$status"
