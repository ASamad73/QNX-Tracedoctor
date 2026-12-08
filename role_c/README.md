# Role C: explainer and HTML report

Turns Role B's findings into an HTML report for one program in a QNX trace. For each run the report shows a thread timeline, the findings ranked worst first with their evidence lines, and a plain-language explanation and fix for each. Given a fixed trace as well, it adds a before/after table.

It runs Role B's `TraceParser` and `TraceDoctorEngine` unchanged and adds facts it reads from the trace:

- Thread and process names from `PROCESS :PROCTHREAD_NAME` and `PROCCREATE_NAME`, so findings say `high` and `mid` instead of TID 2 and 3.
- Which threads ran during each finding, at what priority and policy. A thread runs from its `THRUNNING` until another thread runs on that CPU or it blocks or exits. Time the trace does not tie to a thread is shown as unattributed.
- Priority changes the program didn't ask for. A thread's own priority is the one it last set with `pthread_setschedparam()` (a `SCHED_SET` kernel call in the trace), or else its first priority after exec. Running at anything else shows as "priority 30, up from 10", which is how priority inheritance and a server taking its client's priority appear in a trace. When the change came as the thread left `RECEIVE`, the report says it is a server running at the priority of the message it received, which is how QNX message passing works. System threads started before the trace, so their own priority is unknown and only the priority they ran at is shown.

The detectors scan the whole system. `--process` keeps the report on the program you care about and lists the other findings (kernel, drivers, services) in a collapsed section. The timeline starts when the program is exec'd, so the forked shell that launched it is left out.

## Run it

Run it from this folder. It needs Python 3.11 or newer and nothing beyond the standard library, plus pytest for the tests.

```sh
./make_reports.sh --offline
```

This writes `out/sched_latency.html`, `out/prio_inversion.html` and `out/slow_ipc.html`, each with a `.json` file holding the same explained findings.

One trace, or a buggy/fixed pair:

```sh
export PYTHONPATH=../tracedoctor
python3 report.py TRACE.txt --process PROGRAM [--metadata M.json] \
    [--fixed FIXED.txt] [--fixed-metadata M.json] \
    [--offline] [--llm-limit 5] [--llm-cache FILE] [--json FILE] [-o report.html]
```

`PROGRAM` is the program's name as QNX logged it, for example `prio_inversion` (a path such as `/tmp/prio_inversion` also works). The trace must keep its `TRACE_CYCLES_PER_SEC` header line, or the tool stops, because the timestamps can't be converted to time without it.

The priority inversion detector only runs with a metadata file listing this run's high, medium and low threads (see Role B's README). Thread IDs change on every run. If the metadata lists other pids, the report says so and marks priority inversion "not checked" instead of reporting it as fixed.

## Explanations

Without a key, or with `--offline`, each finding gets a template explanation built from the finding and the trace facts above. With a key, the facts and that template text go to an LLM as JSON, and it rewrites the text for a developer new to QNX. It is told to keep the template's cause and fix. Given the facts alone, models wrote fluent advice that was sometimes wrong, such as turning off priority inheritance in the fixed prio_inversion run. The facts include thread and process names, priorities, durations and Role B's description. Raw trace lines are never sent.

- Only the worst 5 findings per trace go to the LLM (`--llm-limit`). The rest use templates. A make_reports.sh run makes at most 30 requests.
- `--llm-cache` keeps replies in a JSON file, so a rerun with the same facts makes no requests. make_reports.sh uses `out/llm-cache.json`.
- When the provider asks the tool to wait (HTTP 429 with a `retry-after` of up to 60 s), it waits and retries. Groq's free plan allows about 8000 tokens a minute, about four findings, so a full make_reports.sh run takes about four minutes.
- If a request fails otherwise (network error, HTTP error, a longer rate limit), that finding and every later one without a cached reply use templates, and the report says why under each finding and at the top of the run. A reply that isn't the expected JSON falls back for that finding only.

The default is Groq's free plan, through its OpenAI-compatible endpoint:

1. Create a key at https://console.groq.com/keys (free, no card).
2. `export LLM_API_KEY=...` and run `./make_reports.sh`.

`LLM_MODEL` (default `qwen/qwen3.8-27b`, which kept the template's diagnosis more reliably than `openai/gpt-oss-120b` on the demo traces) and `LLM_BASE_URL` (default `https://api.groq.com/openai/v1`) switch to another model or another OpenAI-compatible provider. The URL must use https, except on localhost.

## Tests

```sh
python3 -m pytest
```

`pytest.ini` puts this folder and `../tracedoctor` on the import path. The report tests run on Role A's committed traces. The explainer tests never touch the network.

## Limits

- Timings come from a QNX 8.0 guest under QEMU with one vCPU.
- In a priority inversion, the mutex owner comes from the metadata file. The trace confirms it only by an unlock of the same `sync_p` before the waiter resumed.
- "Who ran" adds up run time across all CPUs. That matches the single-CPU demo traces; on a multi-CPU trace a waiting thread may have been passed over on one CPU while others were busy.
- Scheduling findings use Role B's 200 µs threshold, which a metadata file can change with `detector_thresholds.scheduling_us`. Fixed runs therefore still list short waits; the demoted spinner in the fixed scheduling run waits up to 2.29 ms. The before/after table compares each thread so the planted problem stands out.
- The modules import each other as `explainer` and `render`. Moving them into Role B's `doctor` package means changing those imports to `doctor.explainer` and `doctor.render`.
