from doctor.models import TraceEvent

from doctor.detectors.priority_inversion import (
    PriorityInversionDetector
)

def make_event(timestamp, tid, event_type, event_class="THREAD", attributes=None):
    return TraceEvent(
        timestamp=timestamp,
        timestamp_us=float(timestamp),
        cpu=0,
        event_class=event_class,
        event_type=event_type,
        pid=100,
        tid=tid,
        attributes=attributes or {}
    )
    
def test_detects_priority_inversion():

    events = [
        make_event(
            50, 1, "SYNC_MUTEX_LOCK/80",
            event_class="KER_CALL",
            attributes={"sync_p": 12345}
        ),
        make_event(100, 1, "THMUTEX"),
        make_event(200, 2, "THRUNNING"),
        make_event(300, 2, "THRUNNING"),
        make_event(
            450, 3, "SYNC_MUTEX_UNLOCK/81",
            event_class="KER_CALL",
            attributes={"sync_p": 12345}
        ),
        make_event(500, 1, "THREADY")
    ]

    metadata = {
        "threads": {
            "high": {
                "pid": 100,
                "tid": 1,
                "priority": 30
            },
            "medium": {
                "pid": 100,
                "tid": 2,
                "priority": 20
            },
            "low": {
                "pid": 100,
                "tid": 3,
                "priority": 10
            }
        },
        "mutexes": {
            "shared_mutex": {
                "owner": {
                    "pid": 100,
                    "tid": 3
                }
            }
        }
    }

    detector = PriorityInversionDetector(
        threshold_us=100
    )

    findings = detector.detect(
        events,
        metadata
    )

    assert len(findings) == 1

    assert findings[0].type == "priority_inversion"