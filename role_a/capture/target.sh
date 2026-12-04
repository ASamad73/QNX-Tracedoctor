#!/bin/sh
set -eu

trace=$1
shift
tracelogger -w -s 2 -f "$trace" &
logger=$!
sleep 1
status=0
"$@" || status=$?
wait "$logger"
test -s "$trace"
exit "$status"
