
from doctor.models import Finding


class SlowServerDetector:

    def __init__(self, threshold_us=500):
        self.threshold_us = threshold_us

    def detect(self, events):

        findings = []

        # Require true microsecond timestamps for wait math.
        if any(
            event.time_unit != "us"
            for event in events
        ):
            return findings

        requests = {}
        blocked_threads = {}
        blocked_intervals = []

        events = sorted(
            events,
            key=lambda event: event.timestamp
        )

        for event in events:

            # Track requests sent by clients.
            if (
                event.event_class == "COMM"
                and event.event_type == "SND_MESSAGE"
            ):

                rcvid = event.attributes.get("rcvid")

                if rcvid is not None:

                    requests.setdefault(
                        rcvid, {}
                    )["send"] = event

            # Track requests received by servers.
            elif (
                event.event_class == "COMM"
                and event.event_type == "REC_MESSAGE"
            ):

                rcvid = event.attributes.get("rcvid")

                if rcvid is not None:

                    requests.setdefault(
                        rcvid, {}
                    )["receive"] = event

            # Track server reply calls.
            elif (
                event.event_class == "KER_CALL"
                and event.event_type.startswith("MSG_REPLY")
            ):

                rcvid = event.attributes.get("rcvid")

                if rcvid is not None:

                    requests.setdefault(
                        rcvid, {}
                    )["reply_call"] = event

            # A client has become blocked waiting for a reply.
            elif (
                event.event_class == "THREAD"
                and event.event_type == "THREPLY"
            ):

                thread_id = (
                    event.pid,
                    event.tid
                )

                blocked_threads[thread_id] = event

            # A client has become ready after receiving its reply.
            elif (
                event.event_class == "THREAD"
                and event.event_type == "THREADY"
            ):

                thread_id = (
                    event.pid,
                    event.tid
                )

                start = blocked_threads.pop(
                    thread_id,
                    None
                )

                if start is not None:

                    blocked_intervals.append({
                        "thread_id": thread_id,
                        "start": start,
                        "end": event
                    })

        # Match each request with its client's blocking interval.
        used_intervals = set()

        ordered_requests = sorted(
            requests.items(),
            key=lambda item: (
                item[1].get("send").timestamp
                if item[1].get("send") is not None
                else float("inf")
            )
        )

        for rcvid, request in ordered_requests:

            send = request.get("send")
            receive = request.get("receive")
            reply_call = request.get("reply_call")

            if not all((send, receive, reply_call)):
                continue

            if send.pid is None or send.tid is None:
                continue

            client_thread = (
                send.pid,
                send.tid
            )

            matching_interval = None

            for index, interval in enumerate(
                blocked_intervals
            ):

                if index in used_intervals:
                    continue

                if interval["thread_id"] != client_thread:
                    continue

                start = interval["start"]
                end = interval["end"]

                # The client must block after sending
                # and become ready after the server reply call.
                if start.timestamp < send.timestamp:
                    continue

                if end.timestamp < reply_call.timestamp:
                    continue

                matching_interval = (
                    index,
                    start,
                    end
                )

                break

            if matching_interval is None:
                continue

            interval_index, blocked, ready = matching_interval

            used_intervals.add(interval_index)

            total_wait = (
                ready.timestamp_us -
                blocked.timestamp_us
            )

            server_time = (
                reply_call.timestamp_us -
                receive.timestamp_us
            )

            if total_wait < self.threshold_us:
                continue

            findings.append(
                Finding(
                    finding_id=f"slow-server-{rcvid}",

                    type="slow_server_reply",

                    severity=(
                        "critical"
                        if total_wait > self.threshold_us * 3
                        else "high"
                    ),

                    title="Slow server response",

                    description=(
                        f"A client remained blocked for "
                        f"{total_wait:.2f} microseconds "
                        f"while waiting for a server reply. "
                        f"The observed server-side interval "
                        f"was {server_time:.2f} microseconds."
                    ),

                    threads=[
                        {
                            "pid": send.pid,
                            "tid": send.tid,
                            "role": "client"
                        },
                        {
                            "pid": reply_call.pid,
                            "tid": reply_call.tid,
                            "role": "server"
                        }
                    ],

                    start_timestamp=blocked.timestamp_us,

                    end_timestamp=ready.timestamp_us,

                    duration_us=total_wait,

                    evidence=[
                        {
                            "event": "SND_MESSAGE",
                            "timestamp": send.timestamp_us,
                            "raw": send.raw
                        },
                        {
                            "event": "REC_MESSAGE",
                            "timestamp": receive.timestamp_us,
                            "raw": receive.raw
                        },
                        {
                            "event": reply_call.event_type,
                            "timestamp": reply_call.timestamp_us,
                            "raw": reply_call.raw
                        },
                        {
                            "event": "THREPLY",
                            "timestamp": blocked.timestamp_us,
                            "raw": blocked.raw
                        },
                        {
                            "event": "THREADY",
                            "timestamp": ready.timestamp_us,
                            "raw": ready.raw
                        }
                    ],

                    suggested_fix=(
                        "Move expensive processing out of "
                        "the server's message-handling path "
                        "into a worker thread. Reply to the "
                        "client as soon as the required "
                        "response is available."
                    ),

                    confidence="medium"
                )
            )

        return findings
