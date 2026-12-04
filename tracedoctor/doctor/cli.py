
import argparse
import json

from doctor.parser import TraceParser
from doctor.engine import TraceDoctorEngine

def main():

    parser = argparse.ArgumentParser(
        description="QNX Trace Doctor"
    )

    subparsers = parser.add_subparsers(
        dest="command",
        required=True
    )

    analyze_parser = subparsers.add_parser(
        "analyze",
        help="Analyze a traceprinter text file"
    )

    analyze_parser.add_argument(
        "trace",
        help="Path to traceprinter text output"
    )

    analyze_parser.add_argument(
        "--metadata",
        default=None,
        help="Optional workload metadata JSON"
    )

    analyze_parser.add_argument(
        "--output",
        default="findings.json",
        help="Output findings JSON path"
    )

    args = parser.parse_args()

    if args.command == "analyze":

        trace_parser = TraceParser()

        events = trace_parser.parse_file(
            args.trace
        )

        metadata = {}

        if args.metadata:

            with open(
                args.metadata,
                "r",
                encoding="utf-8"
            ) as file:

                metadata = json.load(file)

        engine = TraceDoctorEngine()

        findings = engine.analyze(
            events,
            metadata
        )

        engine.save_findings(
            findings,
            args.output
        )

        print(
            f"Parsed events: {len(events)}"
        )

        print(
            f"Findings: {len(findings)}"
        )

        print(
            f"Saved report data to: {args.output}"
        )

if __name__ == "__main__":
    main()