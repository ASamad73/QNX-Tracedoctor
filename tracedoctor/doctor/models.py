from dataclasses import dataclass, field
from typing import Any, Optional

@dataclass
class TraceEvent:
    timestamp: int
    timestamp_us: float
    cpu: Optional[int]

    event_class: str
    event_type: str

    pid: Optional[int] = None
    tid: Optional[int] = None

    attributes: dict[str, Any] = field(default_factory=dict)
    raw: str = ""

    # "us" when timestamp_us is a true microsecond value (clock
    # frequency known), "raw" when the clock frequency was absent and
    # timestamp_us preserves the raw timestamp value.
    time_unit: str = "us"

@dataclass
class Finding:
    finding_id: str
    type: str
    severity: str

    title: str
    description: str

    threads: list[dict[str, Any]]

    start_timestamp: float
    end_timestamp: float
    duration_us: float

    evidence: list[dict[str, Any]]

    suggested_fix: str

    confidence: str = "medium"

    def to_dict(self):
        return {
            "id": self.finding_id,
            "type": self.type,
            "severity": self.severity,
            "title": self.title,
            "description": self.description,
            "threads": self.threads,
            "start_timestamp": self.start_timestamp,
            "end_timestamp": self.end_timestamp,
            "duration_us": self.duration_us,
            "evidence": self.evidence,
            "suggested_fix": self.suggested_fix,
            "confidence": self.confidence
        }