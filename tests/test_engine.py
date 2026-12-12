from doctor.engine import TraceDoctorEngine

def test_engine_returns_findings_list():

    engine = TraceDoctorEngine()

    findings = engine.analyze(
        events=[],
        metadata={}
    )

    assert isinstance(findings, list)

def test_engine_handles_empty_trace():

    engine = TraceDoctorEngine()

    findings = engine.analyze(
        events=[],
        metadata={}
    )

    assert len(findings) == 0