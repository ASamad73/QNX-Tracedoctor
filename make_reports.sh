#!/usr/bin/env bash
# Writes the three before/after demo reports, and their findings as JSON,
# into out/ from the committed traces. Extra arguments go to doctor.report,
# for example --offline to skip the LLM even when LLM_API_KEY is set.
set -euo pipefail
cd "$(dirname "$0")"

repo=$(realpath .)
traces=$repo/traces
export PYTHONPATH="$repo${PYTHONPATH:+:$PYTHONPATH}"
mkdir -p out

report() {
    local name=$1
    shift
    python3 -m doctor.report "$@" --process "$name" --llm-cache out/llm-cache.json \
        -o "out/$name.html" --json "out/$name.json" "${extra[@]}"
}
extra=("$@")

report sched_latency "$traces/sched_latency-buggy-1.txt" \
    --fixed "$traces/sched_latency-fixed-1.txt"

report prio_inversion "$traces/prio_inversion-buggy-1.txt" \
    --metadata "$traces/metadata-prio-buggy.json" \
    --fixed "$traces/prio_inversion-fixed-1.txt" \
    --fixed-metadata "$traces/metadata-prio-fixed.json"

report slow_ipc "$traces/slow_ipc-buggy-1.txt" \
    --fixed "$traces/slow_ipc-fixed-1.txt"
