# Submission description — QNX Trace Doctor

**Category:** Developer Tooling & Host Tools

## What it is

QNX Trace Doctor turns a QNX kernel trace into an explained report. Point it
at a trace and it tells you, in plain language, *why* a real-time system
missed its deadlines — with every finding backed by evidence from the trace
itself (threads, timestamps, durations, raw event lines).

The pipeline has five steps:

1. **Capture (Role A).** A demo C workload with three planted timing bugs
   runs on QNX 8.0 in QEMU while `tracelogger` records a `.kev` file.
2. **Parse (Role B).** `traceprinter` converts the `.kev` to text; our parser
   turns it into structured events, converting cycle timestamps to
   microseconds using each trace's `TRACE_CYCLES_PER_SEC` header.
3. **Detect (Role B).** Three rule-based detectors scan the events:
   - *Scheduling latency* — a thread stays ready (`THREADY`) longer than
     200 µs before running (`THRUNNING`) because a busy thread holds the CPU.
   - *Priority inversion* — a high-priority thread blocks in `THMUTEX` on a
     mutex (`sync_p`) held by a low-priority thread while a mid-priority
     thread runs.
   - *Slow server reply* — a client stays blocked in `THREPLY` while a server
     takes long between `REC_MESSAGE` and `MSG_REPLY*`.
4. **Explain (Role C).** An LLM receives the structured findings (never the
   raw trace) and writes a plain-language explanation and suggested fix. A
   template-based fallback produces the same explanations offline, with no
   API key, so judges can run everything.
5. **Report (Role C).** A static HTML page shows a thread timeline and the
   severity-ranked findings, each linked to its evidence — plus a
   before/after comparison against a fixed trace.

The rules find the problems and the LLM explains them. That split keeps
explanations tied to evidence (the explainer is constrained to preserve the
template diagnosis) and keeps the tool useful even without an LLM.

## Evidence of QNX 8.0 use

For reviewers verifying the QNX connection (see also the root `README.md`):

- **QNX C workload, built with the QNX toolchain:** `workload/` —
  `sched_latency.c`, `prio_inversion.c`, `slow_ipc.c`, `common.h`, and
  `Makefile` (`qcc -Vgcc_ntox86_64`, GCC 12.2.0, QNX SDP 8.0).
- **Capture from a real QNX guest:** `capture/` — `run.sh`,
  `serial.py`, `target.sh` boot Ubuntu QEMU 8.2.2, run `tracelogger` in the
  QNX 8.0.0 (x86-64, 1 vCPU, 1 GiB) guest, and transfer the `.kev` over
  serial.
- **Real traces committed to the repo:** `traces/` — six primary
  workload samples, each with the `.kev` capture, unedited `traceprinter`
  text output, and an `.expected.json` of independently measured intervals
  (e.g. `prio_inversion-buggy-1.expected.json`: high thread blocked
  76,910.796 µs; `slow_ipc-buggy-1.expected.json`: client reply-blocked
  50,936.036 µs).
- **Event semantics from real QNX traces:** detectors key on
  `THREADY`/`THRUNNING`/`THMUTEX`, `SYNC_MUTEX_LOCK/80` /
  `SYNC_MUTEX_UNLOCK/81` with the `sync_p` mutex address, `SND_MESSAGE` /
  `REC_MESSAGE` / `MSG_REPLYV/15` with `rcvid`, and `PROCESS` name events —
  all exercised end-to-end in `doctor/` against the committed
  `traces/` files.
- **Generated reports from those traces:** `out/` —
  `sched_latency.html`, `prio_inversion.html`, `slow_ipc.html`.
- **Guest footage:** `footage/priority-inversion.webm` shows the actual
  QNX guest boot, both runs, and the host transfer/decode.

## Results

On the committed traces, the tool detects:

- **Scheduling latency (buggy):** periodic thread ready for 44,998.9 µs
  before running (expected 44,998.933 µs); on the fixed trace, no large
  dispatch delay.
- **Priority inversion (buggy):** high thread blocked 76,910.8 µs (expected
  76,910.796 µs) while the mid thread ran; on the fixed trace (mutex created
  with `PTHREAD_PRIO_INHERIT`), no inversion.
- **Slow server reply (buggy):** client blocked 50,936.0 µs (expected
  50,936.036 µs); on the fixed trace (server replies immediately, work handed
  to a worker), no slow reply.

Every evidence entry in the generated findings was verified against actual
parsed trace events. The repository ships a passing unit-test suite covering
the parser, detectors, explainer, and report (no network required).

## Build and run

- **QNX version / target / toolchain:** QNX SDP 8.0, QEMU 8.2.2 (x86-64,
  1 vCPU, 1 GiB RAM), `qcc -Vgcc_ntox86_64`. Capture details and the full
  one-command flows are in the root `README.md` and
  `docs/capture.md`.
- **Host tool:** Python 3.11+, standard library only; `pytest` for tests.
  Analysis works on Windows, macOS, or Linux; capture runs on a licensed
  Ubuntu host with the SDK.

Timings come from QEMU emulation, so exact durations are not representative
of real hardware — the structural problems (inversion, starvation, ordering)
are what the report demonstrates.
