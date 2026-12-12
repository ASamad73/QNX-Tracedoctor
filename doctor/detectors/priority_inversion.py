
from doctor.models import Finding

class PriorityInversionDetector:

    def __init__(self, threshold_us=100):

        self.threshold_us = threshold_us

    def detect(self, events, metadata):

        findings = []

        # Require true microsecond timestamps for duration math.
        if any(
            event.time_unit != "us"
            for event in events
        ):
            return findings

        threads = metadata.get("threads", {})
        mutexes = metadata.get("mutexes", {})

        if not threads or not mutexes:
            return findings

        high = threads.get("high")
        medium = threads.get("medium")
        low = threads.get("low")

        if not all((high, medium, low)):
            return findings

        if not (
            high["priority"] >
            medium["priority"] >
            low["priority"]
        ):
            return findings

        low_id = (
            low["pid"],
            low["tid"]
        )

        high_id = (
            high["pid"],
            high["tid"]
        )

        medium_id = (
            medium["pid"],
            medium["tid"]
        )

        for mutex_name, mutex in mutexes.items():

            owner = mutex.get("owner", {})

            if (
                owner.get("pid"),
                owner.get("tid")
            ) != low_id:
                continue

            events_by_thread = {}

            for event in events:

                if event.pid is None or event.tid is None:
                    continue

                thread_id = (event.pid, event.tid)

                events_by_thread.setdefault(
                    thread_id, []
                ).append(event)

            high_events = events_by_thread.get(
                high_id, []
            )

            low_events = events_by_thread.get(
                low_id, []
            )

            medium_events = events_by_thread.get(
                medium_id, []
            )

            for wait_event in high_events:

                if (
                    wait_event.event_class != "THREAD"
                    or wait_event.event_type != "THMUTEX"
                ):
                    continue

                # The wait interval must be bounded by a
                # later event showing the high thread
                # becoming runnable.
                # Find the first event showing the high thread becoming runnable.
                resume_event = next(
                    (
                        e for e in high_events
                        if e.timestamp > wait_event.timestamp
                        and e.event_class == "THREAD"
                        and e.event_type == "THREADY"
                    ),
                    None
                )

                # Fall back to THRUNNING if no THREADY event exists.
                if resume_event is None:
                    resume_event = next(
                        (
                            e for e in high_events
                            if e.timestamp > wait_event.timestamp
                            and e.event_class == "THREAD"
                            and e.event_type == "THRUNNING"
                        ),
                        None
                    )

                if resume_event is None:
                    continue
                
                # Find the high thread's most recent mutex lock call
                # before the THMUTEX event.
                lock_event = max(
                    (
                        e for e in events
                        if e.pid == high_id[0]
                        and e.tid == high_id[1]
                        and e.event_class == "KER_CALL"
                        and e.event_type == "SYNC_MUTEX_LOCK/80"
                        and e.timestamp < wait_event.timestamp
                    ),
                    key=lambda e: e.timestamp,
                    default=None
                )

                if lock_event is None:
                    continue

                mutex_address = lock_event.attributes.get("sync_p")

                if mutex_address is None:
                    continue

                # Find the low thread's unlock call for the same mutex.
                unlock_event = next(
                    (
                        e for e in events
                        if e.pid == low_id[0]
                        and e.tid == low_id[1]
                        and e.event_class == "KER_CALL"
                        and e.event_type == "SYNC_MUTEX_UNLOCK/81"
                        and e.attributes.get("sync_p") == mutex_address
                        and wait_event.timestamp < e.timestamp < resume_event.timestamp
                    ),
                    None
                )

                if unlock_event is None:
                    continue

                start = wait_event.timestamp_us
                end = resume_event.timestamp_us

                duration = end - start

                if duration < self.threshold_us:
                    continue

                # Require the owner to have a real execution
                # interval that overlaps the wait interval.
                owner_running = any(
                    e.event_type == "THRUNNING"
                    and e.timestamp_us < end
                    and e.timestamp_us >= start
                    for e in low_events
                )

                medium_running = [
                    e for e in medium_events
                    if e.event_class == "THREAD"
                    and e.event_type == "THRUNNING"
                    and start < e.timestamp_us < end
                ]

                if not medium_running:
                    continue

                evidence = [
                    {
                        "event": "HIGH_MUTEX_LOCK",
                        "timestamp": lock_event.timestamp_us,
                        "raw": lock_event.raw
                    },
                    {
                        "event": "THMUTEX",
                        "timestamp": start,
                        "raw": wait_event.raw
                    }
                ]

                evidence.extend(
                    {
                        "event": "MEDIUM_THREAD_RUNNING",
                        "timestamp": e.timestamp_us,
                        "raw": e.raw
                    }
                    for e in medium_running
                )

                evidence.append(
                    {
                        "event": "LOW_MUTEX_UNLOCK",
                        "timestamp": unlock_event.timestamp_us,
                        "raw": unlock_event.raw
                    }
                )

                evidence.append(
                    {
                        "event": "HIGH_THREAD_RESUMED",
                        "timestamp": end,
                        "raw": resume_event.raw
                    }
                )

                findings.append(
                    Finding(
                        finding_id=(
                            f"priority-inversion-"
                            f"{high['tid']}-"
                            f"{wait_event.timestamp}"
                        ),

                        type="priority_inversion",

                        severity="critical",

                        title="Potential priority inversion",

                        description=(
                            f"High-priority thread {high['tid']} "
                            f"was blocked on a mutex associated "
                            f"with low-priority thread {low['tid']}. "
                            f"Medium-priority thread "
                            f"{medium['tid']} executed during "
                            f"the observed blocking interval."
                        ),

                        threads=[
                            {
                                "pid": high["pid"],
                                "tid": high["tid"],
                                "role": "high-priority waiter"
                            },
                            {
                                "pid": low["pid"],
                                "tid": low["tid"],
                                "role": "mutex owner"
                            },
                            {
                                "pid": medium["pid"],
                                "tid": medium["tid"],
                                "role": "interfering thread"
                            }
                        ],

                        start_timestamp=start,
                        end_timestamp=end,
                        duration_us=duration,

                        evidence=evidence,

                        suggested_fix=(
                            "Create the mutex with priority "
                            "inheritance using "
                            "PTHREAD_PRIO_INHERIT. Verify that "
                            "the owning thread inherits the "
                            "highest priority of its blocked "
                            "waiters."
                        ),

                        confidence="low" if not owner_running
                        else "medium"
                    )
                )

        return findings