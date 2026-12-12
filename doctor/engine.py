import json

from pathlib import Path

from doctor.detectors import (
    SchedulingLatencyDetector,
    PriorityInversionDetector,
    SlowServerDetector
)

class TraceDoctorEngine:

    # Fallback thresholds used when metadata does not specify them.
    DEFAULT_THRESHOLDS = {
        "scheduling_us": 200,
        "priority_inversion_us": 100,
        "slow_server_us": 500
    }

    def __init__(self):

        self.scheduling = SchedulingLatencyDetector(
            threshold_us=self.DEFAULT_THRESHOLDS["scheduling_us"]
        )

        self.priority_inversion = PriorityInversionDetector(
            threshold_us=self.DEFAULT_THRESHOLDS["priority_inversion_us"]
        )

        self.slow_server = SlowServerDetector(
            threshold_us=self.DEFAULT_THRESHOLDS["slow_server_us"]
        )

    def _resolve_thresholds(self, metadata):

        overrides = (
            metadata.get("detector_thresholds", {})
            if metadata
            else {}
        ) or {}

        resolved = dict(self.DEFAULT_THRESHOLDS)

        for key in resolved:
            value = overrides.get(key)
            if isinstance(value, (int, float)) and value > 0:
                resolved[key] = value

        return resolved

    def analyze(self, events, metadata=None):

        metadata = metadata or {}

        thresholds = self._resolve_thresholds(metadata)

        # Apply per-run thresholds (fall back to constructor defaults).
        self.scheduling.threshold_us = thresholds["scheduling_us"]
        self.priority_inversion.threshold_us = thresholds[
            "priority_inversion_us"
        ]
        self.slow_server.threshold_us = thresholds["slow_server_us"]

        findings = []

        findings.extend(
            self.scheduling.detect(events)
        )

        findings.extend(
            self.priority_inversion.detect(
                events,
                metadata
            )
        )

        findings.extend(
            self.slow_server.detect(events)
        )

        severity_order = {
            "critical": 0,
            "high": 1,
            "medium": 2,
            "low": 3
        }

        findings.sort(
            key=lambda f: (
                severity_order.get(f.severity, 4),
                -f.duration_us
            )
        )

        return findings

    def save_findings(self, findings, output_path):

        output = {
            "total_findings": len(findings),

            "findings": [
                finding.to_dict()
                for finding in findings
            ]
        }

        path = Path(output_path)

        path.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        path.write_text(
            json.dumps(output, indent=4),
            encoding="utf-8"
        )