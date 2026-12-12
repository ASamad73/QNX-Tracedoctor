# QNX Trace Doctor

**Point it at a QNX kernel trace and get a ranked, explained list of timing
problems — each backed by evidence from the trace.**

QNX Trace Doctor is a host tool for **Developer Tooling & Host Tools**. It
reads a QNX 8.0 kernel event trace (`.kev`), converts it with `traceprinter`,
parses the text into structured events, runs rule-based detectors for known
timing problems, explains each finding (LLM with a template fallback), and
renders a static HTML report with a thread timeline and a before/after view.
The rules find the problems and the explainer explains them, so every
explanation stays tied to trace evidence and the tool works fully offline —
no LLM key required.

Timings come from a QNX 8.0 guest under QEMU, so exact durations are
emulator timings, not real hardware timings.

---

## QNX connection (evidence)

This project genuinely builds for and runs on **QNX 8.0**, in QEMU:

| Evidence | Where |
|---|---|
| QNX C workload with three planted timing bugs + fixed versions (built with `qcc -Vgcc_ntox86_64`, GCC 12.2.0, QNX SDP 8.0) | [`workload/`](workload/) — `sched_latency.c`, `prio_inversion.c`, `slow_ipc.c`, `Makefile` |
| Capture scripts that boot the QEMU guest, run `tracelogger`, and collect the `.kev` over serial | [`capture/`](capture/) — `run.sh`, `serial.py`, `target.sh` |
| Real `.kev` captures from QNX 8.0.0 in QEMU (x86-64, Ubuntu QEMU 8.2.2, 1 vCPU, 1 GiB RAM) with matching `traceprinter` text output and `.expected.json` measurements | [`traces/`](traces/) |
| Host parser + detectors that understand QNX trace events (`THREADY`, `THMUTEX`, `SYNC_MUTEX_LOCK/80`, `MSG_REPLYV/15`, `SND_MESSAGE`, …) and cycle-timestamp conversion via `TRACE_CYCLES_PER_SEC` | [`doctor/`](doctor/) |
| Generated HTML reports with thread timelines from the real QNX traces | [`out/`](out/) |
| Guest boot + capture footage | [`footage/`](footage/) |

Capture and workload reproduction notes: [`docs/capture.md`](docs/capture.md).

---

## How it works

```text
QNX 8.0 guest (QEMU) ──tracelogger──▶ trace.kev ──traceprinter──▶ trace.txt
                                                                      │
workload/ + capture/ ─────────────────────────────────────────────────┘
                                                                      ▼
                                    doctor/: parse → detect → findings.json
                                                                      │
                                                                      ▼
                                    doctor/: explain → render HTML report
```

| Stage | What it does |
|---|---|
| **Capture** (`workload/`, `capture/`) | Builds the C workload with the QNX toolchain, boots QEMU, runs `tracelogger`, transfers the `.kev` over serial, decodes with `traceprinter`. |
| **Detect** (`doctor/parser.py`, `doctor/engine.py`, `doctor/detectors/`) | Parses traceprinter text into structured events; three detectors scan for scheduling latency, priority inversion, and slow server replies; emits a findings JSON with evidence, severity, and suggested fixes. |
| **Explain & report** (`doctor/explainer.py`, `doctor/render.py`, `doctor/report.py`) | Enriches findings with thread/process names and run facts from the trace, generates plain-language explanations (LLM, or offline templates with no key), and renders a static HTML report. |

### Detectors

| Detector | Looks for | Planted bug | Suggested fix |
|---|---|---|---|
| Scheduling latency | A thread stays `THREADY` longer than a threshold (200 µs) before `THRUNNING` | High-priority busy-loop spinner starves a periodic thread | Lower the spinner's priority, add a blocking call, or split the work |
| Priority inversion | A high-priority thread blocked in `THMUTEX` on a mutex (`sync_p`) held by a low-priority thread while a mid-priority thread runs | Three threads sharing a plain mutex | Create the mutex with priority inheritance (`PTHREAD_PRIO_INHERIT`) |
| Slow server reply | A client blocked in `THREPLY` while a server takes long between `REC_MESSAGE` and `MSG_REPLY*` | Server does slow work inside its message handler | Hand slow work to a worker thread and reply sooner |

Measured on the committed traces (buggy → fixed):

| Interval | Buggy | Fixed |
|---|---:|---:|
| Periodic thread ready→running (scheduling latency) | 44,998.9 µs | none (≤ 44 µs) |
| High-priority thread blocked on mutex (priority inversion) | 76,910.8 µs | no inversion |
| IPC client blocked awaiting reply (slow server) | 50,936.0 µs | none (≤ 145 µs) |

---

## Build and run

### Requirements

- **QNX target:** QNX SDP 8.0 (`qcc -Vgcc_ntox86_64`, GCC 12.2.0), QEMU 8.2.2 (TCG or KVM), x86-64 guest, 1 vCPU, 1 GiB RAM. Capture additionally needs GNU Make and Python 3 with `pexpect` on the host.
- **Host analysis:** Python 3.11+ (standard library only; `pytest` for tests). Windows, macOS, or Linux.

### 1. Capture a trace

From a licensed Ubuntu host with the QNX SDP installed, at the repository
root:

```sh
source ~/qnx800/qnxsdp-env.sh
make -C workload
./capture/run.sh sched_latency            # buggy
./capture/run.sh sched_latency --fixed    # fixed
./capture/run.sh prio_inversion
./capture/run.sh prio_inversion --fixed
./capture/run.sh slow_ipc
./capture/run.sh slow_ipc --fixed
```

Each run boots a disposable QEMU disk copy, starts `tracelogger -w -s 2` in the guest, runs the workload, and decodes the capture with `traceprinter` into `traces/<scenario>-run.XXXXXX/trace.txt`. See [`docs/capture.md`](docs/capture.md) for the full reproduction notes (including the license-configuration workaround).

### 2. Analyze a trace

From the repository root:

```powershell
# Basic analysis
python -m doctor.cli analyze traces/sched_latency-buggy-1.txt --output findings.json

# Priority inversion needs run-specific metadata (thread IDs change per run)
python -m doctor.cli analyze traces/prio_inversion-buggy-1.txt `
    --metadata traces/metadata-prio-buggy.json `
    --output findings.json
```

Or `pip install -e .` to get the `tracedoctor` console script. The CLI prints
parsed-event and finding counts and writes
`{ "total_findings": N, "findings": [ … ] }` JSON — see
[`docs/analysis-engine.md`](docs/analysis-engine.md) for the full detector and
output documentation.

### 3. Generate explained reports

```sh
./make_reports.sh --offline    # template explanations, no LLM key needed
```

This writes `out/sched_latency.html`, `out/prio_inversion.html`, and
`out/slow_ipc.html` (each with a `.json`). With an LLM key set (`LLM_API_KEY`,
OpenAI-compatible endpoint), the same command produces LLM-written
explanations — see [`docs/reporting.md`](docs/reporting.md).

---

## Project structure

```text
.
├── README.md            # this file — common entry point
├── DESCRIPTION.md       # submission description text
├── LICENSE              # MIT
├── workload/            # C programs with planted timing bugs + Makefile
├── capture/             # QEMU/tracelogger capture scripts
├── traces/              # committed .kev/.txt captures + .expected.json + metadata
├── footage/             # guest boot/capture footage
├── doctor/              # parser, detectors, engine, CLI, explainer, report
│   ├── parser.py        # traceprinter text → TraceEvent
│   ├── engine.py        # orchestration + findings JSON
│   ├── models.py        # TraceEvent, Finding
│   ├── cli.py           # `tracedoctor analyze`
│   ├── explainer.py     # LLM explainer + offline templates
│   ├── render.py        # HTML rendering
│   ├── report.py        # explained-report CLI
│   └── detectors/       # scheduling, priority_inversion, slow_server
├── tests/               # pytest suite (parser, detectors, explainer, report)
├── docs/                # capture notes, analysis engine, reporting, event mapping
├── out/                 # generated HTML/JSON reports (make_reports.sh)
└── make_reports.sh      # one-command report generation
```

---

## Tests

```powershell
python -m pytest -v        # full suite from the repository root
```

End-to-end validation against the six committed traces: all three scenario
findings detected on buggy traces at the expected durations (44,998.9 µs /
76,910.8 µs / 50,936.0 µs), none on fixed traces, every evidence entry
matched to a real parsed trace event.

## License

MIT — see [`LICENSE`](LICENSE).
