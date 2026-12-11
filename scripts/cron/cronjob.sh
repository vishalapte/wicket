#!/bin/bash
# wicket cron job (owner, 2026-10-28). Clears every HALT older than 720 minutes, then for each
# account runs fetch with this script's arguments, then ingest --staged. Each step appends
# cron.run and cron.exit to wicket.log in wicket's line shape; wicket logs its own events there.
# wicket's stdout and stderr go to /dev/null.
# The crontab calls it twice: hourly with --last 2d, and daily at 07:30 with no arguments.

# This run's switch, a `name = on` line in ~/.config/wicket/config. Anything else is off:
# no file, no line, an empty value. An off run does nothing and is not a failure.
case "$*" in
  "")          switch=fetch_full ;;
  "--last 2d") switch=fetch_last2d ;;
  *) echo "cronjob.sh: no switch for arguments: $*" >&2; exit 2 ;;
esac
value=$(sed -n "s/^[[:space:]]*$switch[[:space:]]*=[[:space:]]*//p" "$HOME/.config/wicket/config" 2>/dev/null | tail -1)
[ "${value%"${value##*[![:space:]]}"}" = on ] || exit 0

export SSL_CERT_FILE=/etc/ssl/cert.pem
cd "$(dirname "${BASH_SOURCE[0]}")/../.." || exit 1  # the repo this script sits in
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
for f in "$HOME"/.config/wicket/accounts/*/imap.json; do
  d=$(dirname "$f"); a=${d##*/}
  log "$a" cron.run verb fetch args "$*"
  /usr/bin/caffeinate -i .venv/bin/python -m wicket fetch --mail-account "$a" --non-interactive "$@" >/dev/null 2>&1
  log "$a" cron.exit verb fetch code $?
  log "$a" cron.run verb "ingest --staged"
  .venv/bin/python -m wicket ingest --staged --mail-account "$a" >/dev/null 2>&1
  log "$a" cron.exit verb "ingest --staged" code $?
done
