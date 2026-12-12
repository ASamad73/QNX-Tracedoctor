import re

from doctor import render

PID = 643091
ORIGIN = 26_545_955.0


def thread(tid, name, role, priority, base=None, pid=PID, in_program=True):
    return {"pid": pid, "tid": tid, "role": role, "name": name,
            "priority": priority, "base_priority": priority if base is None else base,
            "policy": "FIFO", "in_program": in_program}


def share(tid, name, priority, running_us, pid=PID, in_program=True):
    fact = thread(tid, name, None, priority, pid=pid, in_program=in_program)
    del fact["role"]
    return {**fact, "running_us": running_us}


def event(name, offset_us, tid, pid=PID, thread_name=None):
    return {"event": name, "offset_us": offset_us, "pid": pid, "tid": tid,
            "thread": thread_name}


def item(finding_id, kind, start, duration, threads, evidence, subject=None,
         cpu_share=(), unattributed_us=0.0, **facts):
    finding = {
        "id": finding_id, "type": kind, "severity": "critical",
        "title": kind.replace("_", " ").capitalize(), "description": "description",
        "threads": [{"pid": t["pid"], "tid": t["tid"], "role": t["role"]}
                    for t in threads],
        "start_timestamp": ORIGIN + start, "end_timestamp": ORIGIN + start + duration,
        "duration_us": duration,
        "evidence": [{"event": e["event"], "timestamp": ORIGIN + e["offset_us"],
                      "raw": f"t:0x1 CPU:00 THREAD :{e['event']} pid:{e['pid']} "
                             f"tid:{e['tid']}"}
                     for e in evidence],
        "suggested_fix": "detector fix", "confidence": "medium",
    }
    return {
        "finding": finding,
        "facts": {"type": kind, "duration_us": duration, "process": "prio_inversion",
                  "cpu_count": 1, "subject": subject or threads[0]["name"],
                  "threads": threads, "cpu_share": list(cpu_share),
                  "unattributed_us": unattributed_us, "evidence": evidence, **facts},
        "explanation": f"{kind} explanation", "fix": f"{kind} fix",
        "source": "template", "note": None,
    }


def lane(tid, name):
    return {"thread": [PID, tid], "name": name,
            "segments": [[ORIGIN, ORIGIN + 50_000, "RUNNING"],
                         [ORIGIN + 50_000, ORIGIN + 80_000, "READY"],
                         [ORIGIN + 80_000, ORIGIN + 104_000, "MUTEX"]]}


def result(focus, **overrides):
    out = {
        "trace": "prio_inversion-buggy-1.txt", "process": "prio_inversion",
        "pids": [PID],
        "header": {"TRACE_SYS_RELEASE": "8.0.0", "TRACE_DATE": "Sun Nov 22 19:56:38 2026"},
        "cpu_count": 1, "event_count": 8671,
        "start": ORIGIN, "end": ORIGIN + 104_000,
        "lanes": [lane(1, "tid 1"), lane(2, "high"), lane(3, "mid"), lane(4, "low")],
        "focus": focus, "other": [], "other_labels": {}, "warnings": [],
        "inversion_checked": True,
    }
    out.update(overrides)
    return out


def inversion():
    return item(
        "priority-inversion-2-69373475696", "priority_inversion", 22_300, 76_910,
        [thread(2, "high", "high-priority waiter", 30),
         thread(4, "low", "mutex owner", 10),
         thread(3, "mid", "interfering thread", 20)],
        [event("THMUTEX", 22_300, 2, thread_name="high"),
         event("MEDIUM_THREAD_RUNNING", 22_320, 3, thread_name="mid"),
         event("HIGH_THREAD_RESUMED", 99_210, 2, thread_name="high")],
        cpu_share=[share(3, "mid", 20, 60_940.0),
                   share(4, "clock_cpu_0", 254, 300.0, pid=1, in_program=False)],
        unattributed_us=120.0, owner_ready_us=60_900.0,
    )


def latency():
    return item(
        "scheduling-643091-4-1", "scheduling_latency", 22_320, 61_720,
        [thread(4, "low", "delayed thread", 10)],
        [event("THREADY", 22_320, 4), event("THRUNNING", 84_040, 4)],
    )


def slow_reply():
    return item(
        "slow-reply-643091-1-1", "slow_server_reply", 500, 400,
        [thread(1, "tid 1", "client", 10),
         thread(2, "devb", "server", 21, pid=4100, in_program=False)],
        [event("SND_MESSAGE", 500, 1), event("REC_MESSAGE", 510, 2, pid=4100),
         event("MSG_REPLY", 900, 2, pid=4100)],
        server_us=390.0,
    )


def orphan():
    return item("scheduling-643091-9-1", "scheduling_latency", 1_000, 300,
                [thread(9, "worker", "delayed thread", 10)],
                [event("THREADY", 1_000, 9), event("THRUNNING", 1_300, 9)])


def svg_of(page):
    return page[page.index("<svg"):page.index("</svg>")]


def bands(svg):
    return re.findall(r'<a href="#([^"]+)"><rect [^>]*height="([\d.]+)" class="band"',
                      svg)


def test_bands_come_after_segments_longest_first_and_link_to_cards():
    page = render.render(result([slow_reply(), latency(), inversion(), orphan()]))
    svg = svg_of(page)
    last_segment = max(svg.rfind(f'fill="{c}"') for c in
                       (render.RUNNING_COLOR, render.READY_COLOR, render.BLOCKED_COLOR))
    assert svg.index('class="band"') > last_segment

    found = bands(svg)
    targets = [target for target, _ in found]
    assert targets == ["run-priority-inversion-2-69373475696",
                       "run-scheduling-643091-4-1",
                       "run-slow-reply-643091-1-1",
                       "run-scheduling-643091-9-1"]
    for target in targets:
        assert f'<article class="finding critical" id="{target}">' in page

    height = {target: float(h) for target, h in found}
    assert height["run-scheduling-643091-4-1"] < height["run-priority-inversion-2-69373475696"]
    assert height["run-priority-inversion-2-69373475696"] < height["run-scheduling-643091-9-1"]


def test_band_skips_lanes_between_threads():
    split = item("inv-1", "priority_inversion", 0, 100,
                 [thread(1, "tid 1", "high-priority waiter", 30),
                  thread(4, "low", "mutex owner", 10)], [])
    assert len(bands(svg_of(render.render(result([split]))))) == 2


def test_evidence_ticks_link_to_evidence_rows():
    page = render.render(result([inversion(), latency(), slow_reply()]))
    ticks = re.findall(r'<a href="#([^"]+-ev\d+)"><path class="ev" d="M[\d.]+,(-?[\d.]+) '
                       r'.*?<title>([^<]*)</title>', svg_of(page))
    assert len(ticks) == 8
    for target, _, _ in ticks:
        assert f'<tr id="{target}">' in page

    y = {title: float(y1) for _, y1, title in ticks}
    assert "THMUTEX at 22.30 ms, finding #1" in y
    axis = y.pop("REC_MESSAGE at 510.0 µs, finding #3")
    assert y.pop("MSG_REPLY at 900.0 µs, finding #3") == axis
    assert axis < min(y.values())
    assert "evidence event, click for its trace line" in page


def test_cpu_table_and_measured_facts():
    page = render.render(result([inversion()]))
    assert "<h4>Who ran during this interval</h4>" in page
    assert ('<tr><td>mid</td><td>priority 20, FIFO</td>'
            '<td class="num">60.94 ms</td></tr>') in page
    assert ('<tr><td>clock_cpu_0 <span class="sys">system thread</span></td>'
            '<td>priority 254, FIFO</td><td class="num">300.0 µs</td></tr>') in page
    assert ('<tr><td colspan="2">not attributed in the trace</td>'
            '<td class="num">120.0 µs</td></tr>') in page
    assert "The mutex owner was ready to run for 60.90 ms of this wait." in page


def test_unattributed_row_is_left_out_when_zero():
    page = render.render(result([latency()]))
    assert "not attributed in the trace" not in page
    assert "Who ran during this interval" not in page


def test_thread_list_shows_raised_priority_policy_and_priority_zero():
    raised = item("inv-1", "priority_inversion", 0, 100,
                  [thread(2, "high", "high-priority waiter", 30),
                   thread(4, "low", "mutex owner", 30, base=10),
                   thread(5, "idle", "interfering thread", 0)], [])
    page = render.render(result([raised]))
    assert ("<li><b>low</b> (643091/4), mutex owner (from the metadata file, "
            "confirmed by unlock); priority 30, up from 10, FIFO</li>") in page
    assert "<li><b>high</b> (643091/2), high-priority waiter; priority 30, FIFO</li>" in page
    assert "<li><b>idle</b> (643091/5), interfering thread; priority 0, FIFO</li>" in page


def test_warnings_and_summary_come_before_the_timeline():
    page = render.render(result([inversion(), latency()],
                                warnings=["Metadata pids are not in this trace"]))
    warn = page.index('<div class="warn"><p>Metadata pids are not in this trace</p></div>')
    worst = page.index('2 findings for prio_inversion. Worst: '
                       '<a href="#run-priority-inversion-2-69373475696">priority inversion, '
                       'critical, 76.91 ms</a>; <a href="#run-scheduling-643091-4-1">'
                       'scheduling latency, critical, 61.72 ms</a>.')
    assert warn < worst < page.index("<svg")
    assert "Times below count from the exec." in page
    assert '<div class="warn">' not in render.render(result([latency()]))


def test_clean_run_still_says_inversion_was_not_checked():
    page = render.render(result([], inversion_checked=False))
    assert "No findings for prio_inversion in this trace. Priority inversion was not checked" in page


def comparison_rows(page):
    table = page[page.index('<section class="compare">'):page.index("</section>")]
    return [re.sub(r"<a [^>]*>|</a>", "", row)
            for row in re.findall(r"<tr><td>.*?</tr>", table)]


def test_comparison_keys_by_subject():
    buggy = latency()
    buggy["facts"]["threads"][0]["name"] = "tid 4 of prio_inversion"
    fixed = latency()
    fixed["facts"]["threads"][0]["name"] = "low (pid 2)"
    page = render.render(result([buggy]), result([fixed]))
    assert comparison_rows(page) == [
        "<tr><td>scheduling latency</td><td>low</td>"
        "<td>1 (worst 61.72 ms)</td><td>1 (worst 61.72 ms)</td></tr>"]
    assert '<a href="#fixed-scheduling-643091-4-1">' in page


def test_comparison_sorts_new_problems_in_the_fixed_run_to_the_top():
    spinner = item("scheduling-643091-5-1", "scheduling_latency", 0, 90_000,
                   [thread(5, "spinner", "delayed thread", 10)], [])
    page = render.render(result([latency()]), result([spinner]))
    assert comparison_rows(page) == [
        "<tr><td>scheduling latency</td><td>spinner</td>"
        "<td>none</td><td>1 (worst 90.00 ms)</td></tr>",
        "<tr><td>scheduling latency</td><td>low</td>"
        "<td>1 (worst 61.72 ms)</td><td>none</td></tr>"]


def test_comparison_shows_unchecked_inversion():
    page = render.render(result([inversion()]),
                         result([latency()], inversion_checked=False))
    assert ("<tr><td>priority inversion</td><td>high</td>"
            "<td>1 (worst 76.91 ms)</td><td>not checked</td></tr>") in comparison_rows(page)

    page = render.render(result([latency()], inversion_checked=False),
                         result([latency()]))
    assert ("<tr><td>priority inversion</td><td>all threads</td>"
            "<td>not checked</td><td>none</td></tr>") in comparison_rows(page)

    page = render.render(result([latency()], inversion_checked=False),
                         result([latency()], inversion_checked=False))
    assert not any("priority inversion" in row for row in comparison_rows(page))


def test_zero_span_and_no_lanes_render():
    page = render.render(result([orphan()], lanes=[], end=ORIGIN))
    assert 'class="band"' in page
    assert "<svg" in page


def test_data_from_the_trace_is_escaped_everywhere():
    evil = "'\"><script>alert(1)</script>"
    bad = inversion()
    bad["finding"]["id"] = f"inv{evil}"
    bad["finding"]["title"] = evil
    bad["finding"]["severity"] = evil
    bad["finding"]["evidence"][0]["raw"] = evil
    bad["facts"]["subject"] = evil
    bad["facts"]["threads"][0].update(name=evil, pid=evil, role=evil, policy=evil)
    bad["facts"]["cpu_share"][0]["name"] = evil
    bad["facts"]["evidence"][0].update(event=evil, thread=evil)
    bad.update(explanation=evil, fix=evil, source=evil, note=evil)
    other = {"id": "x", "type": evil, "duration_us": 5.0,
             "threads": [{"pid": "<img src=x onerror=alert(1)>", "tid": evil}]}
    runs = [result([bad], trace=evil, process=evil, warnings=[evil],
                   header={"TRACE_SYS_RELEASE": evil, "TRACE_DATE": evil},
                   lanes=[lane(1, evil)], other=[other], other_labels={"x": evil}),
            result([latency()])]
    page = render.render(*runs)
    assert "<script" not in page
    assert "<img" not in page
    assert "'\">" not in page
    assert page.count("&#x27;&quot;&gt;&lt;script&gt;") > 15


def test_other_finding_without_threads_renders():
    other = {"id": "x", "type": "scheduling_latency", "duration_us": 5.0, "threads": []}
    page = render.render(result([], other=[other], other_labels={"x": "unknown"}))
    assert "<td>unknown</td>" in page
