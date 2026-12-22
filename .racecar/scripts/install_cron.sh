#!/usr/bin/env bash
#
# install_cron.sh — write the repo's cron jobs into the user crontab.
#
# A job is an executable in the repo's scripts/cron/ (`scripts/cron/summary.sh` is the job
# `summary`), or one of racecar's delivered jobs (DELIVERED below: snapshot and syncdata, in
# .racecar/scripts/cron/). Every job follows one rule:
#
#   - on or off: a `<job> = on` line in the owner's ~/.config/<repo>/cronjobs, one
#     `<job> = on|off` per line, the first such line naming the job counting. Without one
#     the job is off, so a job runs only where it was switched on on purpose, machine by
#     machine. make cron is that file's only reader; the jobs never read it;
#   - when: the `schedule = <cron expression>` line of ~/.config/<repo>/<job>, the job's own
#     settings file, when it holds one; otherwise the script's `# schedule:` line near its
#     top, committed with the code it runs. Racecar's jobs declare none, since each repo runs
#     them at its own time.
#
#     # schedule: 40 * * * *        (scripts/cron/summary.sh)
#     summary = on                  (~/.config/<repo>/cronjobs)
#
#   - a job switched on that has no schedule, or whose script is missing or not executable,
#     is off, with the reason in --list and a `# off:` line in the managed block; so is a job
#     switched off, so the crontab itself says why an entry is absent. A job off only for
#     want of an `on` line is said in --list alone, since nothing was written;
#   - a cronjobs line naming no job, or whose value is not on or off, is a no-op: make cron
#     goes on to the next line, so one bad line never stops the others;
#   - a repo job named like a delivered one is skipped: racecar's job owns that name, its
#     settings file and its switch;
#   - a `# cron: on|off` line, the switch before cronjobs, is ignored, and --list says so.
#
# Comments in cronjobs are read as bash reads them: `#` at the start of a word begins one. A
# line whose first non-space character is `#` is skipped, and `snapshot = off  # until June`
# is `off`. The switches once sat in ~/.config/<repo>/config; with no cronjobs file, a
# delivered job's switch line still there is an error naming the line to move.
#
# Writes only between its own markers, with a blank line before and after, and leaves every
# other crontab line alone, so this is safe to run on a machine with unrelated jobs and
# safe to run repeatedly: the block is rebuilt from scratch each time, so removing a file
# or switching it off removes the entry.
#
# Usage:
#   bash install_cron.sh            # show what would change, then apply
#   bash install_cron.sh --dry-run  # show only
#   bash install_cron.sh --list     # each job, on or off, and why
set -euo pipefail

# The repo is the git work tree this script sits in, asked of git rather than counted in
# `..` hops. The script lives at `scripts/shell/` in racecar and at `.racecar/scripts/` in
# every adopter, so a fixed hop count names a different directory in each (`.racecar`, or
# racecar's `scripts/`), finds no `scripts/cron/` there, and installs none of the repo's
# jobs with exit 0: `make cron` doing nothing, silently, everywhere. Outside a work tree there
# is no repo to install for, and that is said rather than guessed.
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(git -C "$HERE" rev-parse --show-toplevel 2>/dev/null) || {
	echo "install_cron: $HERE is not inside a git work tree; cannot tell which repo's scripts/cron/ to install" >&2
	exit 1
}
CRON_DIR=$REPO/scripts/cron
# Namespaced by repo so two governed checkouts on one machine own separate
# blocks instead of silently overwriting each other's. Keyed on the directory
# name because that is what an adopter sees in the crontab and can match back
# to a tree.
REPO_NAME=$(basename "$REPO")
CRONJOBS="$HOME/.config/$REPO_NAME/cronjobs"
BEGIN="# BEGIN $REPO_NAME jobs (managed by make cron from $CRONJOBS)"
END="# END $REPO_NAME"
# Where the switches sat before cronjobs; read only to name a line left behind.
OLD_SWITCHES="$HOME/.config/$REPO_NAME/config"
# racecar's delivered jobs, one entry each: name|settings file|delivered script.
DELIVERED=(
	"snapshot|$HOME/.config/$REPO_NAME/snapshot|$REPO/.racecar/scripts/cron/snapshot.sh"
	"syncdata|$HOME/.config/$REPO_NAME/syncdata|$REPO/.racecar/scripts/cron/syncdata.sh"
)

mode=${1:-apply}

trim() {
	local s=$1
	s=${s#"${s%%[![:space:]]*}"}
	printf '%s' "${s%"${s##*[![:space:]]}"}"
}

# The switch for job $1 in $CRONJOBS, as `<line number> <value>`: the first line naming the
# job whose value is on or off. Nothing when the file or such a line is absent; a line with
# any other value is a no-op. The line format is `key = value`, split at the first `=`,
# after the comment is cut: `#` at the start of the line, or after a space, to its end.
switch() {
	local line key value n=0
	[ -f "$CRONJOBS" ] || return 0
	while IFS= read -r line || [ -n "$line" ]; do
		n=$((n + 1))
		line=$(trim "$line")
		case "$line" in '#'*) continue ;; esac
		line=${line%%[[:space:]]#*}
		case "$line" in *=*) ;; *) continue ;; esac
		key=$(trim "${line%%=*}")
		value=$(trim "${line#*=}")
		if [ "$key" = "$1" ] && { [ "$value" = on ] || [ "$value" = off ]; }; then
			printf '%s %s' "$n" "$value"
			return 0
		fi
	done <"$CRONJOBS"
}

# Read a `# key: value` declaration from the header. Header-only on purpose:
# scanning the whole file would match any line that merely talks about cron.
decl() { sed -n "1,40p" "$1" | sed -n "s/^# *$2: *//p" | head -1; }

# Switch lines left in the old file, with no cronjobs file to hold them, are moved by hand.
if [ ! -f "$CRONJOBS" ] && [ -f "$OLD_SWITCHES" ]; then
	left=""
	for entry in "${DELIVERED[@]}"; do
		job=${entry%%|*}
		while IFS=: read -r n _; do
			left+="  $OLD_SWITCHES:$n: $job"$'\n'
		done < <(grep -n -E "^[[:space:]]*$job[[:space:]]*=" "$OLD_SWITCHES" || true)
	done
	if [ -n "$left" ]; then
		echo "error: the on/off switches now live in $CRONJOBS; move these lines there:" >&2
		printf '%s' "$left" >&2
		exit 1
	fi
fi

# Every job, one entry each, as DELIVERED holds them: name|settings file|script. The repo's
# own come first, every file in scripts/cron/ but notes (*.md).
listing=""
jobs=()
for f in "$CRON_DIR"/*; do
	[ -f "$f" ] || continue
	case "$f" in *.md) continue ;; esac
	name=$(basename "$f")
	job=${name%.sh}
	taken=""
	for entry in "${DELIVERED[@]}"; do
		[ "${entry%%|*}" = "$job" ] && taken=1
	done
	if [ -n "$taken" ]; then
		listing+=$(printf '  %-28s %s\n' "$name" "skipped  (racecar's $job job owns the name)")$'\n'
		continue
	fi
	jobs+=("$job|$HOME/.config/$REPO_NAME/$job|$f")
done
jobs+=("${DELIVERED[@]}")

# Job $name is off for reason $1; a second argument also writes a `# off:` line to the block.
off() {
	listing+=$(printf '  %-28s %s\n' "$name" "off  ($1$note)")$'\n'
	[ -z "${2:-}" ] || offs+="# off: $name ($1)"$'\n'
}

rows=()
offs=""
for entry in "${jobs[@]}"; do
	IFS='|' read -r job settings script <<<"$entry"
	name=$(basename "$script")
	note=""
	if [ -f "$script" ] && [ -n "$(decl "$script" cron)" ]; then
		note="; its '# cron:' line is ignored"
	fi
	read -r at state <<<"$(switch "$job")" || true
	if [ "$state" = off ]; then
		off "$job = off at $CRONJOBS:$at" block
		continue
	fi
	if [ "$state" != on ]; then
		off "no '$job = on' in $CRONJOBS"
		continue
	fi
	# The last non-empty `schedule =` value wins, the rule of lib/shared/_job_settings.py.
	sched=""
	from="from $settings"
	if [ -f "$settings" ]; then
		sched=$(sed -n 's/^[[:space:]]*schedule[[:space:]]*=[[:space:]]*//p' "$settings" | sed 's/[[:space:]]*$//' | sed -n '/./p' | tail -1)
	fi
	if [ -z "$sched" ] && [ -f "$script" ]; then
		sched=$(decl "$script" schedule)
		from="from its '# schedule:' line"
	fi
	if [ -z "$sched" ]; then
		off "no schedule in $settings or a '# schedule:' line in $name" block
		continue
	fi
	if [ ! -x "$script" ]; then
		off "$script is missing or not executable" block
		continue
	fi
	rows+=("$sched $script")
	listing+=$(printf '  %-28s %s\n' "$name" "on   $sched ($from$note)")$'\n'
done

if [ "$mode" = "--list" ]; then
	printf '%s\n' "$listing"
	exit 0
fi

block=$BEGIN$'\n'
for r in "${rows[@]:-}"; do
	[ -n "$r" ] && block+="$r"$'\n'
done
block+=$offs$END

current=$(crontab -l 2>/dev/null || true)
# Strip every earlier block of this repo, keeping every other line in order: a line that is
# `# BEGIN <repo>` or starts `# BEGIN <repo> `, through `# END <repo>` or `# END <repo> jobs`.
# That takes this block from any earlier run, the block racecar wrote under its old marker,
# and the `<repo> jobs` block a repo's own scheduler wrote before cronjobs switched its jobs,
# so each repo's jobs sit in one block and none runs twice. A BEGIN with no END would take
# every line after it, so the crontab is left alone instead.
if ! without=$(printf '%s\n' "$current" | awk -v r="$REPO_NAME" '
  !skip && ($0 == "# BEGIN " r || index($0, "# BEGIN " r " ") == 1) {skip=1; next}
  skip && ($0 == "# END " r || $0 == "# END " r " jobs") {skip=0; next}
  !skip {print}
  END {exit skip}'); then
	echo "error: a '# BEGIN $REPO_NAME' line in the crontab has no '# END $REPO_NAME' after it; crontab not modified" >&2
	exit 1
fi
# Every block in the crontab, this repo's or another's, has one blank line before its BEGIN
# and one after its END, as a margin: two blocks side by side share one, a run of blank
# lines becomes one, and none is kept at the top.
without=$(printf '%s\n' "$without" | awk '/^# BEGIN / {print ""} {print} /^# END / {print ""}' |
	cat -s | sed '/./,$!d')

# A blank line before and after the block, so each repo's block stands apart.
proposed=${without:+$without$'\n'}$'\n'$block$'\n'

echo "managed block:"
printf '%s\n' "$block" | sed 's/^/  /'

if [ "$mode" = "--dry-run" ]; then
	echo
	echo "(dry run — crontab not modified)"
	exit 0
fi

printf '%s\n' "$proposed" | crontab -
echo
echo "installed. verify with: crontab -l"
