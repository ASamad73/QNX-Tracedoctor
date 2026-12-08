import json
from pathlib import Path

import pytest

import report
from doctor.parser import TraceParser

REPO = Path(__file__).resolve().parents[2]
TRACES = REPO / "role_a" / "traces"
METADATA = REPO / "tracedoctor"


def run(name, process, metadata=None, **kwargs):
    return report.analyze(TRACES / f"{name}.txt", process,
                          METADATA / metadata if metadata else None, **kwargs)


def by_type(result, kind):
    return [item for item in result["focus"] if item["finding"]["type"] == kind]


def roles(facts):
    return {t["role"]: t for t in facts["threads"]}


@pytest.fixture(scope="module")
def prio():
    return run("prio_inversion-buggy-1", "prio_inversion", "metadata-prio-buggy.json")


@pytest.fixture(scope="module")
def prio_fixed():
    return run("prio_inversion-fixed-1", "prio_inversion", "metadata-prio-fixed.json")


@pytest.fixture(scope="module")
def ipc_fixed():
    return run("slow_ipc-fixed-1", "slow_ipc")


def test_thread_names_come_from_the_trace(prio):
    assert [lane["name"] for lane in prio["lanes"]] == ["tid 1", "high", "mid", "low"]


def test_timeline_starts_at_exec_not_at_the_forked_shell(prio):
    events = TraceParser().parse_file(TRACES / "prio_inversion-buggy-1.txt")
    execs = [e.timestamp_us for e in events
             if e.event_type == "PROCCREATE_NAME" and e.attributes.get("pid") == 643091]
    assert len(execs) == 2
    assert prio["start"] == execs[-1]
    assert all(item["finding"]["end_timestamp"] >= prio["start"] for item in prio["focus"])
    before = [label for label in prio["other_labels"].values()
              if label.endswith("before prio_inversion started")]
    assert before


def test_findings_are_split_by_process(prio):
    assert prio["pids"] == [643091]
    assert all(any(t["pid"] == 643091 for t in item["finding"]["threads"])
               for item in prio["focus"])


def test_inversion_facts(prio):
    item = by_type(prio, "priority_inversion")[0]
    facts = item["facts"]
    assert round(facts["duration_us"]) == 76911
    assert facts["subject"] == "high"
    threads = roles(facts)
    assert {role: (t["name"], t["priority"], t["policy"]) for role, t in threads.items()} == {
        "high-priority waiter": ("high", 30, "FIFO"),
        "mutex owner": ("low", 10, "FIFO"),
        "interfering thread": ("mid", 20, "FIFO"),
    }
    assert facts["cpu_share"][0]["name"] == "mid"
    assert facts["cpu_share"][0]["in_program"] is True
    # low sat READY while mid ran for about 61 ms of the 77 ms wait
    assert 55_000 < facts["owner_ready_us"] < facts["duration_us"]
    assert "metadata" in facts["owner_source"]
    assert prio["inversion_checked"] is True


def test_fixed_run_shows_inherited_priority(prio_fixed):
    assert not by_type(prio_fixed, "priority_inversion")
    assert prio_fixed["inversion_checked"] is True
    mid_wait = next(item for item in by_type(prio_fixed, "scheduling_latency")
                    if item["facts"]["subject"] == "mid")
    low = next(t for t in mid_wait["facts"]["cpu_share"] if t["name"] == "low")
    assert (low["priority"], low["base_priority"]) == (30, 10)
    assert low["priority_cause"] is None  # raised while READY: mutex inheritance


def test_server_priority_is_read_inside_the_window():
    result = run("slow_ipc-buggy-1", "slow_ipc")
    item = by_type(result, "slow_server_reply")[0]
    server = roles(item["facts"])["server"]
    assert (server["priority"], server["base_priority"]) == (20, 25)
    # it dropped to 20 as it left RECEIVE with the client's message
    assert server["priority_cause"] == "message"
    assert 50_000 < item["facts"]["server_us"] < item["facts"]["duration_us"]


def test_a_priority_the_program_set_itself_is_the_base():
    # client calls pthread_setschedparam(20) after exec, so 20 is its own
    # setting; the server drops from 25 to 20 because it serves the client.
    result = run("slow_ipc-buggy-1", "slow_ipc")
    server_wait = next(item for item in by_type(result, "scheduling_latency")
                       if item["facts"]["subject"] == "server")
    client = next(t for t in server_wait["facts"]["cpu_share"] if t["name"] == "client")
    assert (client["priority"], client["base_priority"]) == (20, 20)
    assert "raised" not in server_wait["explanation"]


def test_system_threads_have_no_own_priority(prio):
    # they started before the trace, so their first priority may be inherited
    shares = [t for item in prio["focus"] for t in item["facts"]["cpu_share"]]
    assert any(not t["in_program"] for t in shares)
    assert all(t["base_priority"] is None for t in shares if not t["in_program"])


def test_cpu_time_stops_when_the_running_thread_exits(ipc_fixed):
    # worker logs THDESTROY 21 µs after it starts running; the gap that
    # follows must not be charged to it.
    item = next(item for item in ipc_fixed["focus"]
                if item["facts"]["subject"] == "client"
                and item["finding"]["type"] == "scheduling_latency"
                and round(item["finding"]["duration_us"]) == 901)
    worker = [t for t in item["facts"]["cpu_share"] if t["name"] == "worker"]
    assert not worker or worker[0]["running_us"] < 50
    assert item["facts"]["unattributed_us"] > 500


def test_cpu_runs_do_not_overlap():
    events = TraceParser().parse_file(TRACES / "sched_latency-buggy-1.txt")
    context = report.TraceContext(events)
    for runs in context.runs.values():
        for (start, end, _), (next_start, _, _) in zip(runs, runs[1:]):
            assert start <= end <= next_start


def test_evidence_is_tied_to_threads(prio):
    facts = by_type(prio, "priority_inversion")[0]["facts"]
    threads = {item["thread"] for item in facts["evidence"]}
    assert {"high", "mid", "low"} <= threads


def test_trace_without_clock_rate_is_rejected(tmp_path):
    text = (TRACES / "sched_latency-buggy-1.txt").read_text()
    trace = tmp_path / "noclock.txt"
    trace.write_text("\n".join(line for line in text.splitlines()
                               if "TRACE_CYCLES_PER_SEC" not in line))
    with pytest.raises(SystemExit, match="TRACE_CYCLES_PER_SEC"):
        report.analyze(trace, "sched_latency")


def test_metadata_from_another_run_is_reported():
    result = run("prio_inversion-buggy-1", "prio_inversion", "metadata-prio-fixed.json")
    assert result["inversion_checked"] is False
    assert "913427" in result["warnings"][0]
    assert "643091" in result["warnings"][0]


@pytest.mark.parametrize("text", ["[]", '{"threads": [1]}', "{nope"])
def test_malformed_metadata_is_rejected(tmp_path, text):
    path = tmp_path / "meta.json"
    path.write_text(text)
    with pytest.raises(SystemExit, match="meta.json"):
        report.analyze(TRACES / "slow_ipc-buggy-1.txt", "slow_ipc", path)


def test_no_metadata_means_inversion_not_checked(ipc_fixed):
    assert ipc_fixed["inversion_checked"] is False
    assert ipc_fixed["warnings"] == []


def test_process_argument_accepts_a_path():
    result = run("slow_ipc-buggy-1", "/tmp/slow_ipc ")
    assert result["process"] == "slow_ipc"


def test_unknown_process_lists_known_names():
    with pytest.raises(SystemExit, match="slow_ipc"):
        run("slow_ipc-buggy-1", "nope")


def test_clean_name_drops_control_and_bidi_characters():
    assert report.clean_name("lo‮w\x07") == "low"
    assert len(report.clean_name("x" * 200)) == 64


def test_llm_is_asked_only_for_the_worst_findings():
    class Recorder:
        disabled_reason = None

        def __init__(self):
            self.flags = []

        def explain(self, facts, use_llm=True):
            self.flags.append(use_llm)
            return {"explanation": "", "fix": "", "source": "template", "note": None}

    recorder = Recorder()
    run("prio_inversion-buggy-1", "prio_inversion", "metadata-prio-buggy.json",
        explainer=recorder, llm_limit=2)
    assert recorder.flags[:2] == [True, True]
    assert not any(recorder.flags[2:])


def test_summary_json_is_serializable(prio):
    data = json.loads(json.dumps(report.summary_json(prio)))
    assert data["findings"][0]["facts"]["type"] == "priority_inversion"
    assert data["qnx_release"] == "8.0.0"


def test_report_renders_both_runs(prio, prio_fixed):
    page = report.render(prio, prio_fixed)
    assert page.startswith("<!DOCTYPE html>")
    assert "prio_inversion-fixed-1.txt" in page
