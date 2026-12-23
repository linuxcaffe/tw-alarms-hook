#!/bin/sh
# Try tw-alarms on scratch data: your ~/.task isn't touched, but the alarms really ring.
#   ./try.sh task add Tea alarm:2min
#   ./try.sh alarms
#   ./try.sh --clean      removes the scratch data and its timers
here=$(cd "$(dirname "$0")" && pwd)
dir="${XDG_CACHE_HOME:-$HOME/.cache}/tw-alarms-try"
export TW_TASK_DIR="$dir/task" TASKRC="$dir/task/taskrc" XDG_STATE_HOME="$dir/state"
unset TASKDATA
if [ "$1" = --clean ]; then
    [ -f "$TASKRC" ] && task rc.hooks=off rc.confirmation=no rc.bulk=0 rc.verbose=nothing alarm.any: modify alarm: 2>/dev/null
    "$here/alarms" arm
    rm -rf "$dir"
    exit
fi
mkdir -p "$TW_TASK_DIR/hooks" "$TW_TASK_DIR/config" "$XDG_STATE_HOME"
rm -f "$TW_TASK_DIR"/hooks/*
for h in "$here"/on-*.py; do ln -sf "$h" "$TW_TASK_DIR/hooks/"; done
ln -sf "$here/alarm.rc" "$TW_TASK_DIR/config/alarm.rc"
[ -f "$TASKRC" ] || printf 'data.location=%s\nhooks.location=%s/hooks\ninclude %s/config/alarm.rc\n' \
    "$TW_TASK_DIR" "$TW_TASK_DIR" "$TW_TASK_DIR" > "$TASKRC"
PATH="$here:$PATH"
exec "$@"
