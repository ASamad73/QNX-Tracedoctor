
import re
from pathlib import Path

from doctor.models import TraceEvent

EVENT_PATTERN = re.compile(
    r"t:(0x[0-9a-fA-F]+|\d+)"
    r"\s+CPU:(\d+)"
    r"\s+([A-Z_]+)\s*:\s*"
    r"([A-Z0-9_/]+)"
    r"(?:\s+(.*))?"
)

ATTRIBUTE_PATTERN = re.compile(
    r"([a-zA-Z_][a-zA-Z0-9_]*)"
    r":\s*"
    r"(\"[^\"]*\"|0x[0-9a-fA-F]+|-?\d+|[^,\s]+)"
)

def parse_value(value):
    value = value.strip()

    if value.startswith('"') and value.endswith('"'):
        return value[1:-1]

    try:
        if value.startswith("0x"):
            return int(value, 16)

        if re.fullmatch(r"-?\d+", value):
            return int(value)

    except ValueError:
        pass

    return value

class TraceParser:

    def __init__(self):
        self.cycles_per_second = None

    def parse_file(self, file_path):

        path = Path(file_path)

        if not path.exists():
            raise FileNotFoundError(path)

        text = path.read_text(
            encoding="utf-8",
            errors="replace"
        )

        return self.parse_text(text)

    def parse_text(self, text):

        events = []

        pending = None

        current_thread = {}

        self.cycles_per_second = self._get_clock_frequency(text)

        for line in text.splitlines():

            match = EVENT_PATTERN.search(line)

            if match:

                if pending is not None:
                    events.append(pending)

                timestamp_raw = match.group(1)
                cpu = int(match.group(2))

                event_class = match.group(3).strip()
                event_type = match.group(4).strip()

                attributes = {}

                extra = match.group(5) or ""

                for key, value in ATTRIBUTE_PATTERN.findall(extra):
                    attributes[key] = parse_value(value)

                timestamp = int(
                    timestamp_raw,
                    16 if timestamp_raw.startswith("0x") else 10
                )

                pid = attributes.get("pid")
                tid = attributes.get("tid")

                # Track the currently running thread per CPU.
                if (
                    event_class == "THREAD"
                    and event_type == "THRUNNING"
                    and pid is not None
                    and tid is not None
                ):
                    current_thread[cpu] = (pid, tid)

                # Some events omit PID/TID.
                if (
                    pid is None or tid is None
                ) and cpu in current_thread:

                    inferred_pid, inferred_tid = current_thread[cpu]

                    if pid is None:
                        pid = inferred_pid

                    if tid is None:
                        tid = inferred_tid

                timestamp_us = self._convert_timestamp(timestamp)

                pending = TraceEvent(
                    timestamp=timestamp,
                    timestamp_us=timestamp_us,
                    cpu=cpu,
                    event_class=event_class,
                    event_type=event_type,
                    pid=pid,
                    tid=tid,
                    attributes=attributes,
                    raw=line.strip(),
                    time_unit=(
                        "us"
                        if self.cycles_per_second
                        else "raw"
                    )
                )

            elif pending is not None:

                # traceprinter can put event arguments
                # on subsequent lines.
                for key, value in ATTRIBUTE_PATTERN.findall(line):
                    pending.attributes[key] = parse_value(value)

                pending.raw += "\n" + line.strip()

        if pending is not None:
            events.append(pending)

        return sorted(
            events,
            key=lambda event: event.timestamp
        )

    def _get_clock_frequency(self, text):

        match = re.search(
            r"TRACE_CYCLES_PER_SEC::\s*(\d+)",
            text
        )

        if match:
            return int(match.group(1))

        return None

    def _convert_timestamp(self, timestamp):

        if self.cycles_per_second:

            return (
                timestamp /
                self.cycles_per_second
            ) * 1_000_000

        # Without the clock frequency, preserve the
        # raw value rather than inventing a time unit.
        return float(timestamp)