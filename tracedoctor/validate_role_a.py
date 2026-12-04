
from pathlib import Path
from doctor.parser import TraceParser

TRACE_ROOT = Path("../role_a/traces")

parser = TraceParser()

trace_files = sorted(TRACE_ROOT.rglob("*.txt"))

if not trace_files:
    raise SystemExit("No trace files found. Check TRACE_ROOT.")

print(f"Found {len(trace_files)} trace files\n")

for trace_path in trace_files:

    try:
        events = parser.parse_file(trace_path)

        counts = {}

        for event in events:
            key = f"{event.event_class}:{event.event_type}"
            counts[key] = counts.get(key, 0) + 1

        print("=" * 70)
        print(trace_path)
        print("Parsed events:", len(events))
        print("Event types:", len(counts))

        if not events:
            print("ERROR: No events parsed")

        for event_type, count in sorted(counts.items()):
            print(f"  {event_type}: {count}")

    except Exception as error:
        print("=" * 70)
        print(trace_path)
        print("PARSER ERROR:", error)
