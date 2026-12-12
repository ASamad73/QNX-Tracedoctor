#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

case ${1:-} in
    sched_latency|prio_inversion|slow_ipc) scenario=$1 ;;
    *) echo "usage: $0 {sched_latency|prio_inversion|slow_ipc} [--fixed]" >&2; exit 2 ;;
esac
if (( $# > 2 )) || [[ ${2:-} != "" && $2 != --fixed ]]; then
    echo "Expected --fixed or no second argument" >&2
    exit 2
fi
command -v traceprinter >/dev/null
make -C workload "$scenario"
mkdir -p traces
run_dir=$(mktemp -d "traces/$scenario-${2:+fixed-}run.XXXXXX")
printf 'Capture directory %s\n' "$run_dir"
python3 capture/serial.py "$scenario" "$run_dir" "${2:-}"
printf 'Decoding %s with traceprinter\n' "$run_dir/trace.kev"
traceprinter -f "$run_dir/trace.kev" -o "$run_dir/trace.txt"
test -s "$run_dir/trace.txt"
