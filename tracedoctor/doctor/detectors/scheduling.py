
from doctor.models import Finding

class SchedulingLatencyDetector:

    def __init__(self, threshold_us=200, thread_filter=None):

        self.threshold_us = threshold_us

        # Optional allow-list to reduce system-wide noise. Accepts an
        # iterable of (pid, tid) tuples and/or bare pids. None (default)
        # preserves the original system-wide behavior.
        self.thread_filter = (
            set(thread_filter)
            if thread_filter is not None
            else None
        )

    def _filter_allows(self, pid, tid):

        if self.thread_filter is None:
            return True

        return (
            (pid, tid) in self.thread_filter
            or pid in self.thread_filter
        )

    def detect(self, events):

        findings = []

        ready_threads = {}

        for event in events:

            if event.pid is None or event.tid is None:
                continue

            # Skip events whose timestamps are not true microseconds;
            # latency math would be meaningless.
            if event.time_unit != "us":
                continue

            thread_id = (event.pid, event.tid)

            if not self._filter_allows(event.pid, event.tid):
                continue

            if event.event_class != "THREAD":
                continue

            if event.event_type == "THREADY":

                ready_threads[thread_id] = event

            elif event.event_type == "THRUNNING":

                ready_event = ready_threads.pop(
                    thread_id,
                    None
                )

                if ready_event is None:
                    continue

                latency = (
                    event.timestamp_us -
                    ready_event.timestamp_us
                )

                if latency <= self.threshold_us:
                    continue

                findings.append(
                    Finding(
                        finding_id=(
                            f"scheduling-{event.pid}-"
                            f"{event.tid}-"
                            f"{ready_event.timestamp}"
                        ),

                        type="scheduling_latency",

                        severity=(
                            "critical"
                            if latency > self.threshold_us * 3
                            else "high"
                        ),

                        title="Excessive scheduling latency",

                        description=(
                            f"Thread {event.tid} in process "
                            f"{event.pid} remained ready for "
                            f"{latency:.2f} microseconds "
                            f"before execution."
                        ),

                        threads=[
                            {
                                "pid": event.pid,
                                "tid": event.tid,
                                "role": "delayed thread"
                            }
                        ],

                        start_timestamp=(
                            ready_event.timestamp_us
                        ),

                        end_timestamp=(
                            event.timestamp_us
                        ),

                        duration_us=latency,

                        evidence=[
                            {
                                "event": "THREADY",
                                "timestamp": (
                                    ready_event.timestamp_us
                                ),
                                "raw": ready_event.raw
                            },
                            {
                                "event": "THRUNNING",
                                "timestamp": (
                                    event.timestamp_us
                                ),
                                "raw": event.raw
                            }
                        ],

                        suggested_fix=(
                            "Review the competing workload and "
                            "thread priorities. Consider reducing "
                            "CPU-intensive execution, introducing "
                            "appropriate blocking operations, or "
                            "splitting long-running work."
                        ),

                        confidence="medium"
                    )
                )

        return findings