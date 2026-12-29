#!/usr/bin/env bash
#
# install_cron.sh — write the repo's cron jobs into the user crontab.
#
# A job is an executable in the repo's scripts/cron/ (`scripts/cron/summary.sh` is the job
# `summary`), or one of racecar's delivered jobs (DELIVERED below: snapshot and syncdata, in
# .racecar/scripts/cron/). On each machine every job has one file of its own,
# ~/.config/<repo>/cronjobs/<job>, one `key = value` per line, holding all of its cron task:
#
#     switch = on                  (on or off; without `switch = on` the job is off)
#     schedule = 40 * * * *        (when it runs; it stays here while the job is off)
#     location = ~/.data/<repo>    (any other setting the job's own script reads)
#
# A setting belongs in that file when it is related to the cron task: the program that reads it
# exists to be the task (snapshot.py, syncdata.py, a repo's own scripts/cron/ job). A setting of
# an application the task only calls goes with that application, in
# ~/.config/<repo>/<job>/settings, whose name and format are the job's own. make cron reads
# `switch` and `schedule`; the job's own script reads the rest. Every job follows one rule:
#
#   - a line whose first non-space character is `#` is a comment, and so is a `#` after a space
#     or a tab, to the end of the line, as bash reads it: `switch = off  # until June` is `off`.
#     An empty value is skipped, and a key's last value counts. lib/shared/_job_settings.py
#     reads the file by the same rule;
#   - make cron reads only the files named for a job. Any other file there (`mailjobs~`) is read
#     by nothing and named in --list; a hidden file (`.swp`) is neither read nor named;
#   - a job with no file, no `switch` line, or a switch that is not on is off, with the reason in
#     --list. A switch written and not on, a job on with no schedule, and a script missing or not
#     executable each also leave a `# off:` line in the managed block, so the crontab itself
#     says why an entry is absent. No time is read from a script;
#   - a repo job named like a delivered one is skipped: racecar's job owns that name and file;
#   - a switch, time or setting anywhere else is read by nothing, and is named as stale, with
#     the fix that moves it into the job's file, or deletes it. Those places: the flat
#     ~/.config/<repo>/cronjobs file this folder replaced; the `<job> = on|off` lines of
#     ~/.config/<repo>/config, where the switches sat before 0.212.0, and a script's `# cron:`
#     line, both read by nothing since then, so they are only deleted; the whole
#     ~/.config/<repo>/snapshot and syncdata files; and, for the time, the `schedule =` line of a
#     repo job's ~/.config/<repo>/<job> file, then a script's `# schedule:` line. A schedule
#     moves only where the job's file, or a place before it, holds none, so no fix overrides a
#     value the owner set. Where the folder is new, the moves print as one `&&` chain behind the
#     guard that makes it; where it exists, as lines to add or compare by hand, and an old
#     snapshot or syncdata file is to be deleted only once the job's file holds each of its
#     lines, value and all. A stale line changes nothing: the job stays as its file says;
#   - while ~/.config/<repo>/cronjobs is still a file, every mode refuses (exit 1), leaves the
#     crontab as it is, and prints the conversion: the chain moves the file aside only while it
#     is a file, makes the folder and writes each job's switch and time into it, so a second
#     paste stops before it appends anything.
#
# Writes only between its own markers, with a blank line before and after, and leaves every
# other crontab line alone, so this is safe to run on a machine with unrelated jobs and
# safe to run repeatedly: the block is rebuilt from scratch each time, so removing a file
# or switching it off removes the entry.
#
# It prints what changes in this repo's lines, every earlier block of this repo against the new
# block, one line per job: `created <job>: <line>`, `updated <job>: <old line> -> <new line>`
# (a new schedule, or a job switched on or off) or `deleted <job>: <line>`. The job is named
# as above: the file name, without its directory or `.sh`, of the script a `<schedule>
# <command>` line runs (the first word after the schedule that holds a `/`, else the first
# word), or of the script a `# off: <script> (<reason>)` line names. Markers and blank lines are not compared, and any other line of an
# earlier block is its own job, printed as `deleted: <line>`. A job whose line matches prints
# nothing. When none differs it prints `crontab unchanged`, or, where the write still changes
# the table (an old marker, a block moved to the end, blank lines), `no job changed; markers
# or blank lines rewritten`. A line outside this repo's blocks is never printed.
#
# Usage:
#   bash install_cron.sh            # print what changes, then apply
#   bash install_cron.sh --dry-run  # print what would change; write nothing
#   bash install_cron.sh --list     # each job, on or off, and why
set -euo pipefail

# The repo is the git work tree this script sits in, asked of git rather than counted in
# `..` hops. The script lives at `scripts/shell/` in racecar and at `.racecar/scripts/` in
# every adopter, so a fixed hop count names a different directory in each (`.racecar`, or
# racecar's `scripts/`), finds no `scripts/cron/` there, and installs none of the repo's
# jobs with exit 0: `make cron` doing nothing, silently, everywhere. Outside a work tree there
# is no repo to install for, and that is said rather than guessed.
#
# It is the repo's main checkout, the first entry of `git worktree list`, even when the script
# runs in a linked worktree. Every name below comes from it: the block, the cronjobs and
# settings files, and each job's path. Named after a worktree instead, a `make cron` there would
# read another cronjobs file, write a second block that the repo's own run never removes, and
# point it into a folder that is deleted with the worktree. The crontab runs the main
# checkout's code. Asked of `git worktree list` and not of `--git-common-dir`, whose parent in
# a submodule is `.git/modules/<name>`. A bare repo has no main checkout, and that is said.
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
git -C "$HERE" rev-parse --show-toplevel >/dev/null 2>&1 || {
	echo "install_cron: $HERE is not inside a git work tree; cannot tell which repo's scripts/cron/ to install" >&2
	exit 1
}
worktrees=$(git -C "$HERE" worktree list --porcelain)
REPO=$(printf '%s\n' "$worktrees" | sed -n '1s/^worktree //p')
if [ "$(printf '%s\n' "$worktrees" | sed -n 2p)" = bare ]; then
	echo "install_cron: $REPO is a bare repository; there is no main checkout to install from" >&2
	exit 1
fi
CRON_DIR=$REPO/scripts/cron
# Namespaced by repo so two governed checkouts on one machine own separate
# blocks instead of silently overwriting each other's. Keyed on the directory
# name because that is what an adopter sees in the crontab and can match back
# to a tree.
REPO_NAME=$(basename "$REPO")
CONFIG="$HOME/.config/$REPO_NAME"
CRONJOBS="$CONFIG/cronjobs"
BEGIN="# BEGIN $REPO_NAME jobs (managed by make cron from $CRONJOBS)"
END="# END $REPO_NAME"
# The same folder as the owner types it, in a printed fix.
TILDE='~'
SHOWN="$TILDE/.config/$REPO_NAME"
# Where the switches sat before cronjobs; read only to name a line left behind as stale.
OLD_SWITCHES="$CONFIG/config"
# racecar's delivered jobs, one entry each: name|delivered script.
DELIVERED=(
	"snapshot|$REPO/.racecar/scripts/cron/snapshot.sh"
	"syncdata|$REPO/.racecar/scripts/cron/syncdata.sh"
)
FOLDER="cronjobs became a folder"
# The layout before the folder: cronjobs a file, one `<job> = on|off` per line.
flat=""
[ -f "$CRONJOBS" ] && flat=1

mode=${1:-apply}

trim() {
	local s=$1
	s=${s#"${s%%[![:space:]]*}"}
	printf '%s' "${s%"${s##*[![:space:]]}"}"
}

# Every `key = value` line of file $1, one `<line number> <key> <value>` per line, after the
# comment is cut: `#` as the first non-space character, or after a space or a tab, to the end.
# Split at the first `=`; a line with no key or no value is skipped. Nothing when the file is
# absent.
pairs() {
	local line key value n=0
	[ -f "$1" ] || return 0
	while IFS= read -r line || [ -n "$line" ]; do
		n=$((n + 1))
		line=$(trim "$line")
		case "$line" in '#'*) continue ;; esac
		line=${line%%[[:space:]]#*}
		case "$line" in *=*) ;; *) continue ;; esac
		key=$(trim "${line%%=*}")
		value=$(trim "${line#*=}")
		if [ -n "$key" ] && [ -n "$value" ]; then
			printf '%s %s %s\n' "$n" "$key" "$value"
		fi
	done <"$1"
}

# The last value file $1 gives key $2, as `<line number> <value>`: a job file's rule.
last_value() {
	local n key value found=""
	while read -r n key value; do
		[ "$key" = "$2" ] && found="$n $value"
	done < <(pairs "$1")
	printf '%s' "$found"
}

# Every on or off value file $1 gives key $2, one `<line number> <value>` per line: the old
# layouts' lines, the flat cronjobs file's and the old config's, where the first one counted.
switch_lines() {
	local n key value
	while read -r n key value; do
		if [ "$key" = "$2" ] && { [ "$value" = on ] || [ "$value" = off ]; }; then
			printf '%s %s\n' "$n" "$value"
		fi
	done < <(pairs "$1")
}

# Read a `# key: value` declaration from the header. Header-only on purpose:
# scanning the whole file would match any line that merely talks about cron.
decl() { sed -n "1,40p" "$1" | sed -n "s/^# *$2: *//p" | head -1 | sed 's/[[:space:]]*$//'; }

# The line number of that declaration, for naming it.
decl_line() { sed -n "1,40{/^# *$2: */=;}" "$1" | head -1; }

# Every job, one entry each, as DELIVERED holds them: name|script. The repo's own come first,
# every file in scripts/cron/ but notes (*.md).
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
	jobs+=("$job|$f")
done
jobs+=("${DELIVERED[@]}")

# What is read by nothing: one `stale:` line each, the moves into a job's file, and what to
# delete once they are made. Where the folder is new (cronjobs a file, or absent), each move is
# an append printed in one `&&` chain behind the guard that makes the folder, so every append
# goes to a new file and a second paste stops at the guard. Where the folder exists, each move
# is a line the owner adds by hand: an append to a file the owner wrote is never printed.
stales=""
chain=()
adds=()
compares=()
deletes=()
fresh=""
[ -d "$CRONJOBS" ] || fresh=1
stale() { stales+="stale: $1 is read by nothing since $2"$'\n'; }

# $1 as one single-quoted word for a pasted line: each `'` in it becomes `'\''`.
SQ="'"
quote() { printf "'%s'" "${1//$SQ/$SQ\\$SQ$SQ}"; }

# Move key $1 = value $2 into the job file the owner types as $shown (stale_places' local).
move() {
	if [ -n "$fresh" ]; then
		chain+=("printf '%s\n' $(quote "$1 = $2") >> $shown")
	else
		adds+=("$(quote "$1 = $2") to $shown")
	fi
}

# The line numbers at which file $1 gives key $2, joined by commas.
key_lines() {
	local n key value at=""
	while read -r n key value; do
		[ "$key" = "$2" ] && at+="${at:+,}$n"
	done < <(pairs "$1")
	printf '%s' "$at"
}

# Whether file $1 has a line giving key $2 the value $3.
has_pair() {
	local n key value
	while read -r n key value; do
		[ "$key" = "$2" ] && [ "$value" = "$3" ] && return 0
	done < <(pairs "$1")
	return 1
}

# Job $1, whose script is $2: name each place that still holds its switch, time or settings,
# with the fix that moves it. A switch moves only from the flat cronjobs file, the one place it
# was read from; a switch in the old config or a `# cron:` line was read by nothing, so the job
# is off, and moving it would switch the job on: it is named, and only deleted. A schedule
# moves only where neither the job's file nor a place before it holds one.
stale_places() {
	local job=$1 script=$2 file="$CRONJOBS/$1" shown="$SHOWN/cronjobs/$1" old="$CONFIG/$1"
	local have_schedule="" n value line key at moved
	if [ -n "$flat" ]; then
		read -r n value <<<"$(switch_lines "$CRONJOBS" "$job" | head -1)" || true
		if [ -n "$value" ]; then
			stale "$CRONJOBS:$n: $job = $value" "$FOLDER"
			move switch "$value"
		fi
	else
		[ -z "$(last_value "$file" schedule)" ] || have_schedule=1
	fi
	while read -r n value; do
		[ -n "$value" ] || continue
		stale "$OLD_SWITCHES:$n: $job = $value" "0.212.0"
		deletes+=("line $n of $OLD_SWITCHES")
	done < <(switch_lines "$OLD_SWITCHES" "$job")
	value=""
	[ ! -f "$script" ] || value=$(decl "$script" cron)
	if [ "$value" = on ] || [ "$value" = off ]; then
		line=$(decl_line "$script" cron)
		stale "$script:$line: # cron: $value" "0.212.0"
		deletes+=("line $line of $script")
	fi
	case " ${DELIVERED[*]} " in
	*" $job|"*)
		# racecar's job: its whole old settings file is read by nothing.
		if [ -f "$old" ]; then
			stale "$old" "$FOLDER"
			moved=1
			if [ -n "$fresh" ]; then
				chain+=("cat $SHOWN/$job >> $shown")
			else
				# Each line the job's file does not already hold, value and all, is named;
				# the old file is to be deleted only once it holds every one.
				while read -r n key value; do
					has_pair "$file" "$key" "$value" && continue
					moved=""
					at=$(key_lines "$file" "$key")
					if [ -z "$at" ]; then
						adds+=("line $n of $old ($key) to $shown")
					else
						compares+=("line $n of $old and line $at of $shown set $key to other values: keep what you want in $shown")
					fi
				done < <(pairs "$old")
			fi
			[ -z "$(last_value "$old" schedule)" ] || have_schedule=1
			[ -z "$moved" ] || deletes+=("$old")
		fi
		;;
	*)
		read -r n value <<<"$(last_value "$old" schedule)" || true
		if [ -n "$value" ]; then
			stale "$old:$n: schedule = $value" "$FOLDER"
			[ -n "$have_schedule" ] || move schedule "$value"
			have_schedule=1
			deletes+=("each schedule line of $old")
		fi
		;;
	esac
	value=""
	[ ! -f "$script" ] || value=$(decl "$script" schedule)
	if [ -n "$value" ]; then
		line=$(decl_line "$script" schedule)
		stale "$script:$line: # schedule: $value" "$FOLDER"
		[ -n "$have_schedule" ] || move schedule "$value"
		deletes+=("line $line of $script, once every machine that runs $job holds its schedule")
	fi
}

for entry in "${jobs[@]}"; do
	IFS='|' read -r job script <<<"$entry"
	stale_places "$job" "$script"
done

# The guard that makes the new folder: it moves the flat file aside only while it is a file.
if [ -n "$flat" ]; then
	aside="$SHOWN/cronjobs.flat"
	chain=("[ -f $SHOWN/cronjobs ]"
		"{ [ ! -e $aside ] || { echo $(quote "install_cron: $aside exists; move it away, then paste again") >&2; false; }; }"
		"mv -n $SHOWN/cronjobs $aside" "mkdir $SHOWN/cronjobs" "${chain[@]}")
	deletes+=("$SHOWN/cronjobs.flat, once make cron-list lists each job as you want")
elif [ "${#chain[@]}" -gt 0 ]; then
	chain=("mkdir -p $SHOWN" "mkdir $SHOWN/cronjobs" "${chain[@]}")
fi

if [ -n "$flat" ]; then
	echo "install_cron: $CRONJOBS is a file; it is now a folder, one file per job. Crontab not modified."
fi
if [ -n "$stales" ] || [ -n "$flat" ]; then
	printf '%s' "$stales"
	if [ "${#chain[@]}" -gt 0 ]; then
		echo "fix, then make cron-list:"
		fix=${chain[0]}
		for step in "${chain[@]:1}"; do
			fix+=" && $step"
		done
		printf '  %s\n' "$fix"
	fi
	if [ "${#adds[@]}" -gt 0 ]; then
		echo "then add:"
		printf '  - %s\n' "${adds[@]}"
	fi
	if [ "${#compares[@]}" -gt 0 ]; then
		echo "then compare:"
		printf '  - %s\n' "${compares[@]}"
	fi
	if [ "${#deletes[@]}" -gt 0 ]; then
		echo "then delete:"
		printf '  - %s\n' "${deletes[@]}"
	fi
	echo
fi
[ -z "$flat" ] || exit 1

# Job $name is off for reason $1; a second argument also writes a `# off:` line to the block.
off() {
	listing+=$(printf '  %-28s %s\n' "$name" "off  ($1)")$'\n'
	[ -z "${2:-}" ] || offs+="# off: $name ($1)"$'\n'
}

rows=()
offs=""
for entry in "${jobs[@]}"; do
	IFS='|' read -r job script <<<"$entry"
	name=$(basename "$script")
	file="$CRONJOBS/$job"
	if [ ! -f "$file" ]; then
		off "no $file"
		continue
	fi
	read -r at state <<<"$(last_value "$file" switch)" || true
	if [ -z "$state" ]; then
		off "no 'switch = on' in $file"
		continue
	fi
	if [ "$state" != on ]; then
		off "switch = $state at $file:$at" block
		continue
	fi
	read -r _ sched <<<"$(last_value "$file" schedule)" || true
	if [ -z "$sched" ]; then
		off "no schedule in $file" block
		continue
	fi
	if [ ! -x "$script" ]; then
		off "$script is missing or not executable" block
		continue
	fi
	rows+=("$sched $script")
	listing+=$(printf '  %-28s %s\n' "$name" "on   $sched (from $file)")$'\n'
done

# A file in cronjobs/ that names no job is read by nothing, and named.
for f in "$CRONJOBS"/*; do
	[ -e "$f" ] || continue
	stray=$(basename "$f")
	known=""
	for entry in "${jobs[@]}"; do
		[ "${entry%%|*}" = "$stray" ] && known=1
	done
	if [ -z "$known" ]; then
		listing+=$(printf '  %-28s %s\n' "cronjobs/$stray" "ignored  (no job is named $stray)")$'\n'
	fi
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

# `crontab -l` fails both when the user has no crontab and when it cannot read the one there.
# Only the first is an empty crontab: read as empty, any other failure would write a table that
# drops every line this script does not own. So only "no crontab for <user>" reads as empty, as
# cronie and Debian's cron word it and as macOS and BSD do after "crontab: ", and anything else
# leaves the crontab alone.
read_err=$(mktemp)
trap 'rm -f "$read_err"' EXIT
if ! current=$(LC_ALL=C crontab -l 2>"$read_err"); then
	case "$(cat "$read_err")" in
	"no crontab for "* | "crontab: no crontab for "*) current="" ;;
	*)
		echo "error: crontab -l failed without saying there is no crontab; crontab not modified" >&2
		sed 's/^/  /' "$read_err" >&2
		exit 1
		;;
	esac
fi
# Strip every earlier block of this repo, keeping every other line in order: a line that is
# `# BEGIN <repo>` or starts `# BEGIN <repo> `, through `# END <repo>` or `# END <repo> jobs`.
# That takes this block from any earlier run, the block racecar wrote under its old marker,
# and the `<repo> jobs` block a repo's own scheduler wrote before cronjobs switched its jobs,
# so each repo's jobs sit in one block and none runs twice. A BEGIN with no END would take
# every line after it, so the crontab is left alone instead. Each line comes out tagged `k `
# (kept) or `o ` (stripped): the stripped lines are the old block the new one is compared with.
if ! tagged=$(printf '%s\n' "$current" | awk -v r="$REPO_NAME" '
  !skip && ($0 == "# BEGIN " r || index($0, "# BEGIN " r " ") == 1) {skip=1; print "o " $0; next}
  skip && ($0 == "# END " r || $0 == "# END " r " jobs") {skip=0; print "o " $0; next}
  {print (skip ? "o " : "k ") $0}
  END {exit skip}'); then
	echo "error: a '# BEGIN $REPO_NAME' line in the crontab has no '# END $REPO_NAME' after it; crontab not modified" >&2
	exit 1
fi
without=$(printf '%s\n' "$tagged" | sed -n 's/^k //p')
old=$(printf '%s\n' "$tagged" | sed -n 's/^o //p')
# Every block in the crontab, this repo's or another's, has one blank line before its BEGIN
# and one after its END, as a margin: two blocks side by side share one, a run of blank
# lines becomes one, and none is kept at the top.
without=$(printf '%s\n' "$without" | awk '/^# BEGIN / {print ""} {print} /^# END / {print ""}' |
	cat -s | sed '/./,$!d')

# A blank line before and after the block, so each repo's block stands apart.
proposed=${without:+$without$'\n'}$'\n'$block$'\n'

# What changes, job by job, old block against new (the header's rule). Only lines of this
# repo's blocks go in, so no other crontab line can come out.
changes=$({
	printf '%s\n' "$old" | sed 's/^/o /'
	printf '%s\n' "$block" | sed 's/^/n /'
} | awk '
  # The key of a line: `j<job>` for a job, `l<line>` for any other line, "" for none.
  function key(l,   c, i, n, w) {
    if (l ~ /^[ \t]*$/ || l ~ /^# (BEGIN|END) /) return ""
    if (index(l, "# off: ") == 1) {
      c = substr(l, 8); i = index(c, " (")
      return named(i ? substr(c, 1, i - 1) : c)
    }
    if (l ~ /^#/) return "l" l
    c = l
    n = (c ~ /^[ \t]*@/) ? 1 : 5
    for (i = 0; i < n; i++) if (!sub(/^[ \t]*[^ \t]+[ \t]+/, "", c)) return "l" l
    n = split(c, w, /[ \t]+/)
    for (i = 1; i <= n; i++) if (index(w[i], "/")) return named(w[i])
    return named(w[1])
  }
  # The job a program path names: its file name without the directory or `.sh`.
  function named(c) { sub(/.*\//, "", c); sub(/\.sh$/, "", c); return "j" c }
  function label(verb, k) { return substr(k, 1, 1) == "j" ? verb " " substr(k, 2) ":" : verb ":" }
  { l = substr($0, 3); k = key(l) }
  k == "" { next }
  /^o / { no++; ol[no] = l; ok[no] = k; next }
  { nn++; nl[nn] = l; nk[nn] = k }
  END {
    for (i = 1; i <= nn; i++)
      for (j = 1; j <= no; j++)
        if (!used[j] && ok[j] == nk[i] && ol[j] == nl[i]) { used[j] = 1; same[i] = 1; break }
    for (i = 1; i <= nn; i++) {
      if (same[i]) continue
      for (j = 1; j <= no; j++) if (!used[j] && ok[j] == nk[i]) break
      if (j <= no) { used[j] = 1; print label("updated", nk[i]) " " ol[j] " -> " nl[i] }
      else print label("created", nk[i]) " " nl[i]
    }
    for (j = 1; j <= no; j++) if (!used[j]) print label("deleted", ok[j]) " " ol[j]
  }')
if [ -n "$changes" ]; then
	printf '%s\n' "$changes"
elif [ "$current" = "$(printf '%s\n' "$proposed")" ]; then
	echo "crontab unchanged"
else
	echo "no job changed; markers or blank lines rewritten"
fi

if [ "$mode" = "--dry-run" ]; then
	echo
	echo "(dry run — crontab not modified)"
	exit 0
fi

printf '%s\n' "$proposed" | crontab -
echo
echo "installed. verify with: crontab -l"
