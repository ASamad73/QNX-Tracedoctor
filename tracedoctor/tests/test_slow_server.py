
from doctor.models import TraceEvent

from doctor.detectors.slow_server import (
    SlowServerDetector
)


def make_event(
    timestamp,
    event_class,
    event_type,
    pid=100,
    tid=1,
    attributes=None
):

    return TraceEvent(
        timestamp=timestamp,
        timestamp_us=float(timestamp),
        cpu=0,
        event_class=event_class,
        event_type=event_type,
        pid=pid,
        tid=tid,
        attributes=attributes or {}
    )


def test_detects_slow_server_reply():

    events = [
        make_event(
            100,
            "COMM",
            "SND_MESSAGE",
            pid=200,
            tid=1,
            attributes={"rcvid": 50}
        ),

        make_event(
            120,
            "THREAD",
            "THREPLY",
            pid=200,
            tid=1
        ),

        make_event(
            200,
            "COMM",
            "REC_MESSAGE",
            pid=200,
            tid=2,
            attributes={"rcvid": 50}
        ),

        make_event(
            900,
            "KER_CALL",
            "MSG_REPLYV/15",
            pid=200,
            tid=2,
            attributes={"rcvid": 50}
        ),

        make_event(
            910,
            "COMM",
            "REPLY_MESSAGE",
            pid=200,
            tid=1
        ),

        make_event(
            920,
            "THREAD",
            "THREADY",
            pid=200,
            tid=1
        )
    ]

    detector = SlowServerDetector(
        threshold_us=500
    )

    findings = detector.detect(events)

    assert len(findings) == 1

    assert findings[0].type == "slow_server_reply"

    assert findings[0].duration_us == 800


def test_ignores_fast_server_reply():

    events = [
        make_event(
            100,
            "COMM",
            "SND_MESSAGE",
            pid=200,
            tid=1,
            attributes={"rcvid": 50}
        ),

        make_event(
            110,
            "THREAD",
            "THREPLY",
            pid=200,
            tid=1
        ),

        make_event(
            120,
            "COMM",
            "REC_MESSAGE",
            pid=200,
            tid=2,
            attributes={"rcvid": 50}
        ),

        make_event(
            200,
            "KER_CALL",
            "MSG_REPLYV/15",
            pid=200,
            tid=2,
            attributes={"rcvid": 50}
        ),

        make_event(
            210,
            "THREAD",
            "THREADY",
            pid=200,
            tid=1
        )
    ]

    detector = SlowServerDetector(
        threshold_us=500
    )

    findings = detector.detect(events)

    assert len(findings) == 0


def test_matches_out_of_order_server_replies():

    events = [

        # Client 1 sends request 1.
        make_event(
            100,
            "COMM",
            "SND_MESSAGE",
            pid=200,
            tid=1,
            attributes={"rcvid": 50}
        ),

        # Client 2 sends request 2.
        make_event(
            110,
            "COMM",
            "SND_MESSAGE",
            pid=200,
            tid=3,
            attributes={"rcvid": 60}
        ),

        make_event(
            120,
            "THREAD",
            "THREPLY",
            pid=200,
            tid=1
        ),

        make_event(
            130,
            "THREAD",
            "THREPLY",
            pid=200,
            tid=3
        ),

        make_event(
            150,
            "COMM",
            "REC_MESSAGE",
            pid=200,
            tid=2,
            attributes={"rcvid": 50}
        ),

        make_event(
            160,
            "COMM",
            "REC_MESSAGE",
            pid=200,
            tid=2,
            attributes={"rcvid": 60}
        ),

        # Request 2 is replied to first.
        make_event(
            500,
            "KER_CALL",
            "MSG_REPLYV/15",
            pid=200,
            tid=2,
            attributes={"rcvid": 60}
        ),

        make_event(
            510,
            "THREAD",
            "THREADY",
            pid=200,
            tid=3
        ),

        # Request 1 is replied to second.
        make_event(
            700,
            "KER_CALL",
            "MSG_REPLYV/15",
            pid=200,
            tid=2,
            attributes={"rcvid": 50}
        ),

        make_event(
            710,
            "THREAD",
            "THREADY",
            pid=200,
            tid=1
        )
    ]

    detector = SlowServerDetector(
        threshold_us=300
    )

    findings = detector.detect(events)

    assert len(findings) == 2

    durations = {
        finding.finding_id: finding.duration_us
        for finding in findings
    }

    assert durations["slow-server-50"] == 590

    assert durations["slow-server-60"] == 380
