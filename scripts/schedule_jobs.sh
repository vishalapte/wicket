#!/usr/bin/env bash
#
# schedule_jobs.sh — write the crontab lines of the jobs the owner switched on.
#
# Ported from meridian's scripts/schedule_jobs.sh, less its gaps settings. Each job in
# scripts/cron/ has an on/off switch named for it in the owner's settings,
# ~/.config/wicket/config, one `key = value` per line:
#
#     fetch_last2d = on           (any job: on, or off; no line or any other value is off)
#
# A job that is on gets one crontab line: the schedule its header declares. A job that is
# off gets none, so installing starts nothing. Other keys are left to their own readers.
# The lines go between this script's own markers, so racecar's install_cron.sh, which
# rebuilds only its own block, leaves them alone, and every other crontab line is kept.
# `make cron` runs it; after changing a setting, run `make cron` again.
#
# Usage:
#   bash scripts/schedule_jobs.sh [--dry-run]
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
CONFIG="$HOME/.config/wicket/config"
BEGIN="# BEGIN $(basename "$REPO") jobs (managed by make cron from $CONFIG)"
END="# END $(basename "$REPO") jobs"

refuse() {
	echo "schedule_jobs: $1" >&2
	exit 1
}

trim() {
	local s=$1
	s=${s#"${s%%[![:space:]]*}"}
	printf '%s' "${s%"${s##*[![:space:]]}"}"
}

# The value of `$1` in the settings; empty when the file or the line is absent.
setting() {
	local key value
	[ -f "$CONFIG" ] || return 0
	while IFS='=' read -r key value || [ -n "$key" ]; do
		if [ "$(trim "$key")" = "$1" ]; then
			trim "${value:-}"
			return 0
		fi
	done <"$CONFIG"
}

dry_run=0
while [ $# -gt 0 ]; do
	case $1 in
	--dry-run) dry_run=1 ;;
	*) refuse "unknown argument $1" ;;
	esac
	shift
done

lines=""
for job in "$REPO"/scripts/cron/*.sh; do
	name=$(basename "$job" .sh)
	if [ "$(setting "$name")" != on ]; then
		echo "$name: off"
		continue
	fi
	schedule=$(sed -n '1,40s/^# *schedule: *//p' "$job" | head -1)
	[ -n "$schedule" ] || refuse "$name is on but $job declares no '# schedule:'"
	echo "$name: $schedule"
	lines+="$schedule $job"$'\n'
done

current=$(crontab -l 2>/dev/null || true)
without=$(printf '%s\n' "$current" | awk -v b="$BEGIN" -v e="$END" '
  $0==b {skip=1; next} $0==e {skip=0; next} !skip {print}' | sed '/^$/d')

if [ "$dry_run" = 1 ]; then
	echo "(dry run — crontab not modified)"
	exit 0
fi
{
	[ -z "$without" ] || printf '%s\n' "$without"
	[ -z "$lines" ] || printf '%s\n%s%s\n' "$BEGIN" "$lines" "$END"
} | crontab -
