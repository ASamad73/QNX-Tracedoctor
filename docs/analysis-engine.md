# TraceDoctor: analysis engine

Rule-based QNX kernel trace analysis for the QNX Hackathon. The engine
consumes `traceprinter` text output from QNX captures, parses it into
structured `TraceEvent` objects, runs three independent detectors, and emits
a findings JSON report describing scheduling latency, priority inversion, and
slow server-reply behavior.

> Scope note: This document covers only the analysis layer (`doctor/`,
> `tests/`, and the validation runs against the committed traces). Items that
> could not be verified are called out explicitly.

---

## 1. Project Overview

TraceDoctor answers a single question for a captured QNX trace: *did the
workload exhibit scheduling latency, priority inversion, or a slow server
reply, and where in the trace did it happen?*

The analysis layer's responsibilities:

- Parse `traceprinter` text traces into `TraceEvent` records (timestamp,
  CPU, event class/type, PID/TID, attributes, raw line).
- Run three detectors over the parsed events (plus optional metadata).
- Correlate events into findings with start/end timestamps, duration,
  threads involved, evidence, a suggested fix, severity, and confidence.
- Serialize findings to a JSON report for downstream consumption (the
  explainer/report layer in `doctor/report.py`; see `docs/reporting.md`).

The analysis layer does **not** generate traces, define the workload, or
modify the trace format. It is a pure analysis stage.

---

## 2. Architecture

Pipeline:

```text
Trace file (.txt) → TraceParser → list[TraceEvent] → TraceDoctorEngine
    → {SchedulingLatencyDetector, PriorityInversionDetector, SlowServerDetector}
    → list[Finding] → save_findings() → findings JSON report
```

```mermaid
flowchart TD
    A[Trace file .txt] --> B[TraceParser.parse_file]
    B --> C[list of TraceEvent]
    C --> D[TraceDoctorEngine.analyze]
    M[Metadata JSON optional] --> D
    D --> E[SchedulingLatencyDetector]
    D --> F[PriorityInversionDetector]
    D --> G[SlowServerDetector]
    E --> H[list of Finding]
    F --> H
    G --> H
    H --> I[severity sort]
    I --> J[save_findings -> JSON report]
```

The engine runs all three detectors on every trace, concatenates their
findings, sorts by severity (critical → high → medium → low) then by
descending duration, and writes the report. Detectors are independent and do
not share state.

---

## 3. Project Structure

```text
.
├── README.md                 # common entry point (see root)
├── pyproject.toml            # package + console-script + pytest config
├── requirements.txt          # pytest>=8.0
├── doctor/                   # the analysis package
│   ├── __init__.py
│   ├── cli.py                # `tracedoctor analyze` entry point
│   ├── parser.py             # TraceParser: text -> TraceEvent
│   ├── models.py             # TraceEvent, Finding dataclasses
│   ├── engine.py             # TraceDoctorEngine: orchestration + save
│   ├── explainer.py          # LLM explainer + offline templates (see reporting.md)
│   ├── render.py             # HTML rendering
│   ├── report.py             # explained-report CLI
│   └── detectors/
│       ├── __init__.py       # re-exports the three detectors
│       ├── scheduling.py     # SchedulingLatencyDetector
│       ├── priority_inversion.py  # PriorityInversionDetector
│       └── slow_server.py    # SlowServerDetector
├── tests/                    # pytest suite
│   ├── test_parser.py
│   ├── test_engine.py
│   ├── test_scheduling.py
│   ├── test_priority_inversion.py
│   ├── test_slow_server.py
│   ├── test_explainer.py
│   ├── test_render.py
│   ├── test_report.py
│   └── fixtures/             # small synthetic traces used by tests
│       ├── scheduling_trace.txt
│       ├── priority_inversion_trace.txt
│       └── slow_server_trace.txt
├── traces/                   # committed QNX captures + priority-inversion metadata
│   ├── *.kev / *.txt         # traceprinter output per scenario run
│   ├── *.expected.json       # independently measured intervals
│   └── metadata-prio-*.json  # high/medium/low thread metadata per run
├── workload/                 # QNX C workload (planted bugs) + Makefile
├── capture/                  # QEMU/tracelogger capture scripts
└── docs/                     # this document and companions
    ├── capture.md
    ├── reporting.md
    └── trace_event_mapping.md
```

`pyproject.toml` declares the console script `tracedoctor = "doctor.cli:main"`
and sets `testpaths = ["tests"]`.

---

## 4. Trace Parser

`doctor/parser.py` — `TraceParser`.

**Event line format.** Each event line is matched by `EVENT_PATTERN`:

```text
t:<timestamp> CPU:<n> <CLASS> : <TYPE> [key:value ...]
```

- `timestamp` is hex (`0x...`) or decimal.
- `CPU` is parsed as an integer.
- `CLASS` and `TYPE` are upper-case tokens (e.g. `THREAD`, `KER_CALL`,
  `COMM`; `THREADY`, `THRUNNING`, `THMUTEX`, `SYNC_MUTEX_LOCK/80`,
  `MSG_REPLYV/15`, `SND_MESSAGE`, `REC_MESSAGE`).
- Trailing `key:value` pairs are parsed by `ATTRIBUTE_PATTERN` into an
  `attributes` dict. Values may be quoted strings, hex, decimal, or bare
  tokens (`parse_value` coerces them).

**Multi-line events.** If a line does not match a new event but the previous
event is still "pending", the line's `key:value` pairs are appended to that
event's `attributes` and the raw text is concatenated. This supports
`traceprinter` argument continuation lines (e.g. `MSG_REPLYV/15` with
`rcvid`/`sparts` on following lines).

**Timestamps.** The parser reads `TRACE_CYCLES_PER_SEC::<n>` from the trace
header. `timestamp_us = timestamp / cycles_per_second * 1_000_000`. If the
clock frequency is absent, the raw timestamp is preserved as a float rather
than inventing a unit. Events are returned sorted by raw `timestamp`.

**PID/TID handling.** `pid`/`tid` come from attributes when present. The
parser tracks the currently running thread per CPU on `THRUNNING` events and
uses it to infer missing `pid`/`tid` on subsequent events on that CPU. Events
with neither an explicit nor inferable PID/TID are kept but skipped by
detectors that require thread identity.

---

## 5. Detection Modules

All detectors are constructed by `TraceDoctorEngine` with fixed thresholds
(see `doctor/engine.py`). They return `list[Finding]`.

### 5.1 SchedulingLatencyDetector (`scheduling.py`)

- **Threshold:** `threshold_us=200` (overridable via metadata
  `detector_thresholds.scheduling_us`; see §11).
- **Optional `thread_filter`:** an iterable of `(pid, tid)` tuples and/or
  bare pids. When `None` (default) the detector is system-wide (original
  behavior); when set, only matching threads are analyzed.
- **Events used:** `THREAD:THREADY` and `THREAD:THRUNNING`.
- **Logic:** For each `(pid, tid)`, remember the most recent `THREADY` and,
  on the next `THRUNNING` for the same thread, compute
  `latency = running.timestamp_us - ready.timestamp_us`. If
  `latency > threshold_us`, emit a finding. The pending ready entry is popped
  so each ready/running pair produces at most one finding.
- **Severity:** `critical` if `latency > threshold_us * 3`, else `high`.
- **Confidence:** `medium`.
- **Evidence:** the `THREADY` and `THRUNNING` raw events with timestamps.
- **Suggested fix:** review competing workload and thread priorities; reduce
  CPU-intensive execution, add blocking, or split long-running work.
- **Threads:** the delayed thread (`role: "delayed thread"`).

This detector is system-wide: it reports latency for **all** threads,
including kernel/idle and infrastructure processes, not only the scenario
workload.

### 5.2 PriorityInversionDetector (`priority_inversion.py`)

- **Threshold:** `threshold_us=100`.
- **Requires metadata** with `threads` (`high`, `medium`, `low`, each with
  `pid`/`tid`/`priority`) and `mutexes` (each with an `owner`). If metadata
  is missing or `high.priority <= medium.priority <= low.priority` is not a
  strict ordering, the detector returns no findings.
- **Events used:** `KER_CALL:SYNC_MUTEX_LOCK/80`,
  `THREAD:THMUTEX`, `THREAD:THREADY`, `THREAD:THRUNNING`,
  `KER_CALL:SYNC_MUTEX_UNLOCK/81`.
- **Mutex correlation via `sync_p`:**
  1. For each mutex whose `owner` is the low-priority thread, scan the high
     thread's events.
  2. For each high-thread `THMUTEX` (wait) event, find the high thread's most
     recent `SYNC_MUTEX_LOCK/80` before it and read its `sync_p` attribute
     (the mutex address).
  3. Find the low thread's `SYNC_MUTEX_UNLOCK/81` with the **same `sync_p`**
     occurring between the wait and resume.
  4. Find the high thread's resume (`THREADY`, falling back to `THRUNNING`)
     after the wait.
  5. Require at least one `medium`-thread `THRUNNING` strictly between start
     and end (the interfering execution that defines inversion).
  6. `duration = resume.timestamp_us - wait.timestamp_us`; emit only if
     `duration >= threshold_us`.
- **Severity:** `critical`.
- **Confidence:** `medium` if the low thread was observed running during the
  wait interval, else `low`.
- **Evidence:** high lock call, `THMUTEX`, every medium `THRUNNING` in the
  interval, low unlock, high resume.
- **Suggested fix:** create the mutex with `PTHREAD_PRIO_INHERIT` and verify
  the owner inherits the highest blocked waiter's priority.
- **Threads:** high waiter, low owner (mutex owner), medium interferer.

### 5.3 SlowServerDetector (`slow_server.py`)

- **Threshold:** `threshold_us=500`.
- **Events used:** `COMM:SND_MESSAGE`, `COMM:REC_MESSAGE`,
  `KER_CALL:MSG_REPLY*` (reply call), `THREAD:THREPLY` (client blocks),
  `THREAD:THREADY` (client resumes).
- **Logic:** Requests are keyed by `rcvid`. For each request that has a send,
  receive, and reply call, find the client's blocked interval
  (`THREPLY` → `THREADY`) that starts after send and ends after the reply
  call. `total_wait = ready.timestamp_us - blocked.timestamp_us`; emit only
  if `total_wait >= threshold_us`. Intervals are matched at most once
  (`used_intervals`), and requests are processed in send order, so
  out-of-order replies are handled.
- **Severity:** `critical` if `total_wait > threshold_us * 3`, else `high`.
- **Confidence:** `medium`.
- **Evidence:** send, receive, reply call, `THREPLY`, `THREADY`.
- **Suggested fix:** move expensive processing out of the server's
  message-handling path into a worker thread; reply as soon as the response
  is available.
- **Threads:** client and server.

---

## 6. Metadata

Priority inversion requires a metadata JSON describing the three workload
threads and the mutex owner. The schema actually used by the detector
(`metadata.get("threads")`, `metadata.get("mutexes")`):

```json
{
  "threads": {
    "high":   {"pid": 643091, "tid": 2, "priority": 30},
    "medium": {"pid": 643091, "tid": 3, "priority": 20},
    "low":    {"pid": 643091, "tid": 4, "priority": 10}
  },
  "mutexes": {
    "prio_mutex": {
      "owner": {"pid": 643091, "tid": 4}
    }
  }
}
```

Example files in `traces/`: `metadata-prio-buggy.json`,
`metadata-prio-fixed.json`. These **are** used — but only when passed to the
CLI via `--metadata`; they are not auto-loaded. A metadata file may also
carry a `detector_thresholds` object (`scheduling_us`,
`priority_inversion_us`, `slow_server_us`); the engine reads it (see §11)
when present, falling back to the defaults 200/100/500 µs.

The detector requires `high.priority > medium.priority > low.priority` and a
mutex whose `owner` matches the low thread; otherwise it emits nothing.

---

## 7. Findings and JSON Output

`doctor/models.py` — `Finding` dataclass. `to_dict()` produces:

```json
{
  "id": "priority-inversion-2-69373475696",
  "type": "priority_inversion",
  "severity": "critical",
  "title": "Potential priority inversion",
  "description": "High-priority thread 2 was blocked on a mutex ...",
  "threads": [
    {"pid": 643091, "tid": 2, "role": "high-priority waiter"},
    {"pid": 643091, "tid": 4, "role": "mutex owner"},
    {"pid": 643091, "tid": 3, "role": "interfering thread"}
  ],
  "start_timestamp": 26568255.361,
  "end_timestamp": 26645166.157,
  "duration_us": 76910.796,
  "evidence": [
    {"event": "HIGH_MUTEX_LOCK", "timestamp": 26568223.621, "raw": "t:0x... KER_CALL :SYNC_MUTEX_LOCK/80 ..."},
    {"event": "THMUTEX", "timestamp": 26568255.361, "raw": "t:0x... THREAD :THMUTEX ..."}
  ],
  "suggested_fix": "Create the mutex with priority inheritance ...",
  "confidence": "medium"
}
```

The report wrapper written by `engine.save_findings`:

```json
{
  "total_findings": 1,
  "findings": [ { /* Finding objects as above */ } ]
}
```

Reports are written with `json.dumps(..., indent=4)` (UTF-8). The engine
creates the output file's parent directory if needed.

---

## 8. Installation and Usage

Tested on Windows PowerShell with Python 3.11+ (validated with 3.13).

```powershell
# From the repository root
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .            # installs the `tracedoctor` console script
pip install pytest          # for the test suite (dev extra: pip install -e ".[dev]")
```

Run the analyzer (module form works without activation):

```powershell
# Basic
python -m doctor.cli analyze <trace.txt> --output <report.json>

# With priority-inversion metadata
python -m doctor.cli analyze <trace.txt> `
    --metadata traces/metadata-prio-buggy.json `
    --output <report.json>
```

CLI arguments (`doctor/cli.py`):

| Argument       | Required | Default           | Meaning                          |
| -------------- | -------- | ----------------- | -------------------------------- |
| `trace`      | yes      | —                | Path to traceprinter text output |
| `--metadata` | no       | `None`          | Workload metadata JSON           |
| `--output`   | no       | `findings.json` | Output findings JSON path        |

The CLI prints parsed-event count, finding count, and the output path.

---

## 9. Testing

The suite is `pytest`-based (`pyproject.toml` → `testpaths = ["tests"]`).
119 tests across eight files:

- `test_parser.py` — event parsing, CPU extraction, raw preservation,
  multi-line `MSG_REPLYV/15` attributes.
- `test_engine.py` — engine returns a list; empty trace yields no findings.
- `test_scheduling.py` — detects 500 µs latency; ignores sub-threshold.
- `test_priority_inversion.py` — detects inversion from synthetic events +
  metadata.
- `test_slow_server.py` — detects slow reply (800 µs), ignores fast reply,
  matches out-of-order replies.
- `test_explainer.py` — template/LLM explanation building, caching, retries.
- `test_render.py` — HTML rendering of findings and timelines.
- `test_report.py` — end-to-end report generation on the committed traces.

Commands (from the repository root):

```powershell
# Full suite
python -m pytest -v

# Single file / single test
python -m pytest tests/test_scheduling.py -v
python -m pytest tests/test_slow_server.py::test_matches_out_of_order_server_replies -v
```

> Note: `pytest` is not part of the runtime install; install the dev extra
> (`pip install -e ".[dev]"`) or use a system interpreter with pytest.

---

## 10. End-to-End Validation

All six committed traces in `traces/` were run through the unmodified CLI
(`doctor.cli:main`); reports were written to a temporary folder outside the
repo. No source, config, threshold, metadata, or test files were changed.

| Trace                  | Total findings | Findings by type                               |
| ---------------------- | -------------: | ---------------------------------------------- |
| sched_latency-buggy-1  |            119 | scheduling_latency: 119                        |
| sched_latency-fixed-1  |             98 | scheduling_latency: 98                         |
| prio_inversion-buggy-1 |            122 | scheduling_latency: 121, priority_inversion: 1 |
| prio_inversion-fixed-1 |            120 | scheduling_latency: 120                        |
| slow_ipc-buggy-1       |            116 | scheduling_latency: 115, slow_server_reply: 1  |
| slow_ipc-fixed-1       |            107 | scheduling_latency: 107                        |

Verified results:

- Scheduling buggy workload: **44,998.9 µs** (expected 44,998.933 µs).
- Priority inversion buggy workload: **76,910.8 µs** (expected 76,910.796 µs).
- Slow IPC buggy workload: **50,936.0 µs** (expected 50,936.036 µs).
- Fixed traces correctly produce **no** corresponding scenario-specific
  finding (no priority_inversion on the fixed prio trace; no
  slow_server_reply on the fixed slow-IPC trace; no large periodic-thread
  latency on the fixed sched trace).
- All **1,377** evidence entries matched actual parsed trace events.
- All six CLI executions succeeded.
- The full pytest suite passed (119/119).
- After the §11 fixes (optional `thread_filter`, metadata-driven thresholds,
  `time_unit` guard), the suite still passes 119/119 and the six traces produce
  **identical** counts and scenario findings (default behavior preserved).

Scheduling findings also occur on fixed traces because the detector performs
system-wide analysis. Many involve kernel/idle (pid 1) and infrastructure
processes. They are supported by actual trace events and are **not**
automatically classified as false positives.

---

## 11. Known Limitations

- **Scheduling noise (opt-in filter available).**
  `SchedulingLatencyDetector` reports every ready→running gap over 200 µs
  across all processes. In the validated traces this yields ~100–120
  findings per trace, dominated by kernel/idle (pid 1) and infrastructure
  PIDs, not the scenario workload. The detector accepts an optional
  `thread_filter` (iterable of `(pid, tid)` tuples and/or bare pids); when
  `None` (default) the original system-wide behavior is preserved, so
  existing results are unchanged. Noise is reduced only when a filter is
  supplied. This is verified behavior, not a bug in the trace.
- **Thresholds (overridable via metadata).** Defaults (200/100/500 µs) are
  defined in `TraceDoctorEngine.DEFAULT_THRESHOLDS`. The engine reads an
  optional `detector_thresholds` object from metadata (`scheduling_us`,
  `priority_inversion_us`, `slow_server_us`) and applies per-run overrides;
  when the key is absent the defaults are used, so existing behavior is
  unchanged.
- **Metadata required for priority inversion.** Without `threads`+`mutexes`
  metadata (or with non-strict priority ordering), the priority-inversion
  detector emits nothing by design. This is intended behavior, not a defect.
- **Timestamp unit depends on header (guarded).** If
  `TRACE_CYCLES_PER_SEC` is absent, `timestamp_us` falls back to the raw
  value and `TraceEvent.time_unit` is set to `"raw"`. All three detectors
  skip duration math when `time_unit != "us"`, preventing bogus microsecond
  results on header-less traces. When the clock frequency is present (all
  validated traces and tests), `time_unit` is `"us"` and behavior is
  unchanged.
- **Unverified items.** Behavior on non-`traceprinter` formats was not
  validated and is not documented as supported.

---

## 12. Downstream integration (explainer/report layer)

`doctor/report.py` (with `doctor/explainer.py` and `doctor/render.py`)
consumes the findings JSON produced by `engine.save_findings` / the CLI
`--output`:

- Top-level object: `{ "total_findings": <int>, "findings": [ ... ] }`.
- Each finding is a `Finding.to_dict()` object (see §7) with stable keys:
  `id`, `type`, `severity`, `title`, `description`, `threads`,
  `start_timestamp`, `end_timestamp`, `duration_us`, `evidence`,
  `suggested_fix`, `confidence`.
- Findings are pre-sorted by severity then descending duration, so consumers
  can render highest-severity/longest findings first without re-sorting.
- `type` is one of `scheduling_latency`, `priority_inversion`,
  `slow_server_reply`. `severity` is one of `critical`, `high`, `medium`,
  `low`. `confidence` is one of `medium`, `low`.
- `evidence[].raw` preserves the original trace line(s), enabling
  drill-down from a finding back to the source trace.

Downstream code treats the JSON as the integration contract and avoids
parsing trace files directly; see `docs/reporting.md` for the report layer.
