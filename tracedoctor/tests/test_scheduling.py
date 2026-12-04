from doctor.parser import TraceParser

from doctor.detectors.scheduling import (
    SchedulingLatencyDetector
)

def test_detects_excessive_scheduling_latency():

    parser = TraceParser()

    events = parser.parse_file(
        "tests/fixtures/scheduling_trace.txt"
    )

    detector = SchedulingLatencyDetector(
        threshold_us=200
    )

    findings = detector.detect(events)

    assert len(findings) == 1

    finding = findings[0]

    assert finding.type == "scheduling_latency"

    assert finding.duration_us == 500

    assert finding.threads[0]["tid"] == 1

def test_ignores_latency_below_threshold():

    parser = TraceParser()

    events = parser.parse_text("""
TRACE_CYCLES_PER_SEC:: 1000000
t:0x64 CPU:00 THREAD :THREADY pid:100 tid:1
t:0xc8 CPU:00 THREAD :THRUNNING pid:100 tid:1
""")

    detector = SchedulingLatencyDetector(
        threshold_us=200
    )

    findings = detector.detect(events)

    assert len(findings) == 0