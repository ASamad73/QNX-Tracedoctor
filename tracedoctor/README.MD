# TraceDoctor — Role B

Rule-based QNX kernel trace analysis for the QNX Hackathon. Role B consumes
`traceprinter` text output produced by Role A, parses it into structured
`TraceEvent` objects, runs three independent detectors, and emits a findings
JSON report describing scheduling latency, priority inversion, and slow
server-reply behavior.

> Scope note: This README documents only functionality confirmed in the Role B
> source under `doctor/`, the tests under `tests/`, and the validation runs
> performed against the Role A traces. Items that could not be verified are
> called out explicitly.

---

## 1. Project Overview

TraceDoctor answers a single question for a captured QNX trace: *did the
workload exhibit scheduling latency, priority inversion, or a slow server
reply, and where in the trace did it happen?*

Role B's responsibilities:

- Parse `traceprinter` text traces into `TraceEvent` records (timestamp,
  CPU, event class/type, PID/TID, attributes, raw line).
- Run three detectors over the parsed events (plus optional metadata).
- Correlate events into findings with start/end timestamps, duration,
  threads involved, evidence, a suggested fix, severity, and confidence.
- Serialize findings to a JSON report for downstream consumption (Role C).

Role B does **not** generate traces, define the workload, or modify the
trace format. It is a pure analysis stage.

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
tracedoctor/
├── README.md
├── pyproject.toml            # package + console-script + pytest config
├── requirements.txt          # pytest>=8.0
├── .gitignore                # .venv, __pycache__, .pytest_cache, outputs, *.log
├── doctor/                   # the package
│   ├── __init__.py
│   ├── cli.py                # `tracedoctor analyze` entry point
│   ├── parser.py             # TraceParser: text -> TraceEvent
│   ├── models.py             # TraceEvent, Finding dataclasses
│   ├── engine.py             # TraceDoctorEngine: orchestration + save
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
│   └── fixtures/             # small synthetic traces used by tests
│       ├── scheduling_trace.txt
│       ├── priority_inversion_trace.txt
│       └── slow_server_trace.txt
├── traces/                   # sample workload traces + metadata
│   ├── buggy/                # workload.txt, workload.kev
│   ├── fixed/                # workload.txt, workload.kev
│   └── metadata/             # workload.json
├── docs/                     # trace_event_mapping.md (currently empty)
├── metadata-prio-buggy.json  # priority-inversion metadata (buggy run)
├── metadata-prio-fixed.json  # priority-inversion metadata (fixed run)
├── findings.json             # generated report (sample/output)
├── findings-prio-buggy.json  # generated report (sample/output)
├── findings-prio-fixed.json  # generated report (sample/output)
├── validate_role_a.py        # helper: parse all Role A traces, print counts
├── test.py                   # helper: dump mutex events from prio traces
├── test_role_a_ipc.py        # helper: dump IPC events + slow-server findings
└── out.txt                   # captured console output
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

Example files in the repo root: `metadata-prio-buggy.json`,
`metadata-prio-fixed.json`. These **are** used — but only when passed to the
CLI via `--metadata`; they are not auto-loaded. A sample with an extra
`detector_thresholds` key exists at `traces/metadata/workload.json`; the
engine now reads `detector_thresholds` (see §11) when present, falling back
to the defaults 200/100/500 µs.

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
# From E:\QNX Hackathon\tracedoctor
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .            # installs the `tracedoctor` console script
pip install pytest          # for the test suite (dev extra: pip install -e ".[dev]")
```

Run the analyzer (module form works without activation):

```powershell
# Basic
.\.venv\Scripts\python.exe -m doctor.cli analyze <trace.txt> --output <report.json>

# With priority-inversion metadata
.\.venv\Scripts\python.exe -m doctor.cli analyze <trace.txt> `
    --metadata .\metadata-prio-buggy.json `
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
12 tests across five files:

- `test_parser.py` — event parsing, CPU extraction, raw preservation,
  multi-line `MSG_REPLYV/15` attributes.
- `test_engine.py` — engine returns a list; empty trace yields no findings.
- `test_scheduling.py` — detects 500 µs latency; ignores sub-threshold.
- `test_priority_inversion.py` — detects inversion from synthetic events +
  metadata.
- `test_slow_server.py` — detects slow reply (800 µs), ignores fast reply,
  matches out-of-order replies.

Commands (from `tracedoctor/`):

```powershell
# Full suite
python -m pytest -v

# Single file / single test
python -m pytest tests/test_scheduling.py -v
python -m pytest tests/test_slow_server.py::test_matches_out_of_order_server_replies -v
```

> Note: the project `.venv` used for the CLI runs did not have `pytest`
> installed; the suite was run with the system interpreter
> (`E:\Python313\python.exe -m pytest -v`), which passed 12/12.

---

## 10. End-to-End Validation

All six Role A traces were run through the unmodified CLI
(`doctor.cli:main`); reports were written to a temporary folder outside the
repo. No source, config, threshold, metadata, or test files were changed.
(The Role A traces now live under `role_a/traces/` after an external rename
from `A/tracedoctor/traces/`; the same six files were used.)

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
- The full pytest suite passed (12/12).
- After the §11 fixes (optional `thread_filter`, metadata-driven thresholds,
  `time_unit` guard), the suite still passes 12/12 and the six traces produce
  **identical** counts and scenario findings (default behavior preserved).

Scheduling findings also occur on fixed traces because the detector performs
system-wide analysis. Many involve kernel/idle (pid 1) and infrastructure
processes. They are supported by actual trace events and are **not**
automatically classified as false positives.

---
