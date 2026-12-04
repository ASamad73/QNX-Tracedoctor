from doctor.parser import TraceParser

def test_parser_reads_thread_events():

    parser = TraceParser()

    events = parser.parse_file(
        "tests/fixtures/scheduling_trace.txt"
    )

    assert len(events) == 3

    assert events[0].event_type == "THREADY"

    assert events[0].pid == 100

    assert events[0].tid == 1

    assert events[0].timestamp_us == 1000

def test_parser_extracts_cpu():

    parser = TraceParser()

    events = parser.parse_file(
        "tests/fixtures/scheduling_trace.txt"
    )

    assert events[0].cpu == 0

def test_parser_preserves_raw_event():

    parser = TraceParser()

    events = parser.parse_file(
        "tests/fixtures/scheduling_trace.txt"
    )

    assert "THREADY" in events[0].raw
    

def test_parser_reads_kernel_message_reply_event():

    text = """
    TRACE_CYCLES_PER_SEC:: 2609275506

    t:0x107cf699b2 CPU:00 KER_CALL        :MSG_REPLYV/15
                        rcvid:0x00000001
                        sparts:1
    """

    parser = TraceParser()

    events = parser.parse_text(text)

    assert len(events) == 1

    event = events[0]

    assert event.event_class == "KER_CALL"

    assert event.event_type == "MSG_REPLYV/15"

    assert event.attributes["rcvid"] == 1
