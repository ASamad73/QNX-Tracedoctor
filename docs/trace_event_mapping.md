# Trace event mapping

Which QNX traceprinter events each detector uses, and why. All events below
were confirmed against real QNX 8.0 captures (`traces/*.txt`) and the
QNX 8.0 documentation (thread-state labels, `tracelogger` wide-capture
options, `traceprinter` cycle-timestamp format).

## Common

| Event / field | Used for |
|---|---|
| `TRACE_CYCLES_PER_SEC::<n>` header | Convert cycle timestamps to microseconds: `timestamp_us = timestamp / cycles_per_second × 1,000,000`. |
| `t:<timestamp> CPU:<n> <CLASS>:<TYPE> key:value…` | Every parsed event (`TraceEvent`): timestamp, CPU, class/type, `pid`/`tid` attributes, raw line. |
| `THRUNNING` (per CPU) | Parser tracks the running thread per CPU to infer missing `pid`/`tid` on later events. |

## SchedulingLatencyDetector

| Event | Role |
|---|---|
| `THREAD:THREADY` | Thread became runnable — start of the wait. |
| `THREAD:THRUNNING` | Thread dispatched — end of the wait. `latency = THRUNNING.timestamp_us − THREADY.timestamp_us`; finding when `latency > threshold_us` (default 200 µs). |

## PriorityInversionDetector

| Event | Role |
|---|---|
| `KER_CALL:SYNC_MUTEX_LOCK/80` (`sync_p`) | High thread's lock attempt; `sync_p` (mutex address) correlates the mutex across threads. |
| `THREAD:THMUTEX` | High thread blocked waiting on the mutex — interval start. |
| `THREAD:THRUNNING` (mid thread) | A mid-priority thread ran during the block — the interference that defines inversion. |
| `KER_CALL:SYNC_MUTEX_UNLOCK/81` (`sync_p`) | Low (owner) thread released the same mutex inside the interval. |
| `THREAD:THREADY` (fallback `THRUNNING`) | High thread became runnable again — interval end. `duration = end − start`; finding when `≥ threshold_us` (default 100 µs). |

Requires metadata identifying the high/medium/low threads and the mutex
owner; priority inheritance (`PTHREAD_PRIO_INHERIT`) in the fixed run makes
the check fail because the mid thread no longer runs during the block and the
owner runs at the high priority.

## SlowServerDetector

| Event | Role |
|---|---|
| `COMM:SND_MESSAGE` (`rcvid`) | Client sent a request — request keyed by `rcvid`. |
| `COMM:REC_MESSAGE` (`rcvid`) | Server received the request — start of server handling time. |
| `KER_CALL:MSG_REPLY*` (`rcvid`, e.g. `MSG_REPLYV/15`) | Server issued the reply call. |
| `THREAD:THREPLY` | Client blocked awaiting the reply — wait start. |
| `THREAD:THREADY` | Client runnable again — wait end. `total_wait = THREADY − THREPLY`; finding when `≥ threshold_us` (default 500 µs). `server_time = MSG_REPLY − REC_MESSAGE`. |

## Facts used by the explainer/report (Role C)

| Event | Role |
|---|---|
| `PROCESS:PROCTHREAD_NAME`, `PROCCREATE_NAME` | Thread/process names (e.g. `high`, `mid`) in findings. |
| `THRUNNING` until next runnable/block/exit on that CPU | Which threads ran during each finding, at what priority/policy. |
| `SCHED_SET` kernel call (`pthread_setschedparam`) | A thread's own requested priority; running above it shows priority inheritance / server-at-client-priority. |
| `THRECEIVE` | Server waiting to receive; a priority change on leaving receive indicates the server adopted the client's priority. |
