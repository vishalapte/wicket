#!/bin/bash
# Fetch every account (owner, 2026-10-28), run by scripts/cron/fetch_last2d.sh and
# fetch_full.sh. Clears every HALT older than 720 minutes, then for each account runs fetch
# with this script's arguments, then ingest --staged. Each step appends cron.run and cron.exit
# to wicket.log in wicket's line shape; wicket logs its own events there. wicket's stdout and
# stderr go to /dev/null. One account's failed fetch or ingest does not stop the next
# account; the script exits 1 when any step failed, else 0.

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1  # the repo this script sits in
WICKET_LOG="${XDG_STATE_HOME:-$HOME/.local/state}/wicket/log/wicket.log"

value() {  # a logfmt value: quoted when it holds a space, =, " or a control character
  case "$1" in
    *[[:space:][:cntrl:]=\"]*)
      v=${1//\\/\\\\}; v=${v//\"/\\\"}; v=${v//$'\n'/\\n}; v=${v//$'\t'/\\t}
      printf '"%s"' "$v" ;;
    *) printf '%s' "$1" ;;
  esac
}

log() {  # log ACCOUNT|- EVENT [KEY VALUE]...; an empty value is left out
  local account=$1 event=$2 line z
  shift 2
  z=$(date +%z)
  line="$(date +%Y-%m-%dT%H:%M:%S)${z:0:3}:${z:3:2} $(hostname -s) wicket[$$]:"
  [ "$account" != - ] && line="$line account=$(value "$account")"
  line="$line level=info event=$event"
  while [ $# -ge 2 ]; do
    [ -n "$2" ] && line="$line $1=$(value "$2")"
    shift 2
  done
  mkdir -p -m 700 "${WICKET_LOG%/*}"
  (umask 077; printf '%s\n' "$line" >> "$WICKET_LOG")
}

log - cron.run verb "halt clear" args "--all --min 720"
.venv/bin/python -m wicket.halt clear --all --min 720 >/dev/null 2>&1
log - cron.exit verb "halt clear" code $?
# macOS keeps the machine awake through each fetch; a system without caffeinate (Linux) runs
# it as is.
awake=""
[ -x /usr/bin/caffeinate ] && awake="/usr/bin/caffeinate -i"
failed=0
for f in "$HOME"/.config/wicket/accounts/*/imap.json; do
  d=$(dirname "$f"); a=${d##*/}
  log "$a" cron.run verb fetch args "$*"
  $awake .venv/bin/python -m wicket fetch --mail-account "$a" --non-interactive "$@" >/dev/null 2>&1
  code=$?
  log "$a" cron.exit verb fetch code $code
  [ $code -eq 0 ] || failed=1
  log "$a" cron.run verb "ingest --staged"
  .venv/bin/python -m wicket ingest --staged --mail-account "$a" >/dev/null 2>&1
  code=$?
  log "$a" cron.exit verb "ingest --staged" code $code
  [ $code -eq 0 ] || failed=1
done
exit $failed
