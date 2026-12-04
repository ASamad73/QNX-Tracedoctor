from doctor.parser import TraceParser
from doctor.detectors.slow_server import SlowServerDetector

trace_path = (
    "../role_a/traces/"
    "slow_ipc-fixed-1.txt"
)

parser = TraceParser()

events = parser.parse_file(trace_path)

print("Total events:", len(events))

for event in events:

    if event.event_type in (
        "THREPLY",
        "THREADY",
        "SND_MESSAGE",
        "REC_MESSAGE",
        "MSG_REPLYV/15"
    ):

        print(
            event.timestamp,
            event.timestamp_us,
            event.event_class,
            event.event_type,
            event.pid,
            event.tid,
            event.attributes
        )

detector = SlowServerDetector(
    threshold_us=500
)

findings = detector.detect(events)

print("\nFindings:")

for finding in findings:

    print(finding.to_dict())
# import os

# path = os.path.join("..", "parent_folder", "child_folder", "file.txt")
# print(os.path.abspath(path))