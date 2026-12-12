import http.client
import io
import json
import urllib.error
import urllib.request

import pytest

from doctor import explainer


def refuse(request, timeout):
    raise AssertionError("tried to use the network")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    for name in ("LLM_API_KEY", "LLM_MODEL", "LLM_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)


def thread(tid, name, priority, base=None, policy="RR", in_program=True, **extra):
    return {"pid": 7, "tid": tid, "name": name, "priority": priority,
            "base_priority": priority if base is None else base,
            "policy": policy, "in_program": in_program, **extra}


def spinner(priority=30, **extra):
    return thread(3, "spinner", priority, running_us=44230.0, **extra)


def scheduling_facts(other=None, unattributed_us=500.0, **delayed):
    waiter = thread(2, "periodic", delayed.pop("priority", 20),
                    role="delayed thread", **delayed)
    return {
        "type": "scheduling_latency",
        "description": "detector description",
        "detector_fix": "detector fix",
        "duration_us": 44998.9,
        "process": "sched_latency",
        "cpu_count": 1,
        "subject": "periodic",
        "threads": [waiter],
        "cpu_share": [other] if other else [],
        "unattributed_us": unattributed_us,
        "evidence": [],
    }


def inversion_facts(owner_ready_us=70100.0, mid_running_us=75800.0):
    mid = thread(3, "mid", 20, policy="FIFO", role="interfering thread")
    facts = {
        "type": "priority_inversion",
        "description": "detector description",
        "detector_fix": "detector fix",
        "duration_us": 76910.8,
        "process": "prio_inversion",
        "subject": "high",
        "threads": [
            thread(2, "high", 30, policy="FIFO", role="high-priority waiter"),
            thread(4, "low", 10, policy="FIFO", role="mutex owner"),
            mid,
        ],
        "cpu_share": [],
        "unattributed_us": 0.0,
        "owner_source": "metadata file, confirmed by an unlock of the same sync_p",
    }
    if owner_ready_us is not None:
        facts["owner_ready_us"] = owner_ready_us
    if mid_running_us:
        facts["cpu_share"].append({k: v for k, v in mid.items() if k != "role"}
                                  | {"running_us": mid_running_us})
    return facts


def slow_server_facts(server_priority=20, server_base=25):
    return {
        "type": "slow_server_reply",
        "description": "detector description",
        "detector_fix": "detector fix",
        "duration_us": 50936.0,
        "server_us": 50870.0,
        "threads": [
            thread(1, "client", 20, role="client"),
            thread(2, "server", server_priority, base=server_base, role="server"),
        ],
    }


def test_scheduling_without_another_thread_states_the_wait_only():
    text, fix = explainer.template_explain(scheduling_facts())
    assert text == ("periodic (priority 20) was ready to run for 45.00 ms "
                    "before the scheduler dispatched it.")
    assert fix == "detector fix"


def test_scheduling_names_the_busy_thread():
    text, fix = explainer.template_explain(scheduling_facts(spinner()))
    assert "During that wait spinner (priority 30) ran for 44.23 ms." in text
    assert "keeps the CPU until it blocks, whatever its scheduling policy" in text
    assert "FIFO" not in text
    assert "the CPU ran" not in text
    assert "lower priority than the delayed thread" in fix


def test_scheduling_skips_the_delayed_thread_in_cpu_share():
    facts = scheduling_facts(spinner())
    facts["cpu_share"].insert(0, {**facts["threads"][0], "running_us": 50000.0})
    text, _ = explainer.template_explain(facts)
    assert "spinner (priority 30) ran for 44.23 ms" in text


def test_scheduling_blames_no_program_code_for_a_system_thread():
    clock = thread(1, "clock_cpu_0", 254, policy="FIFO", in_program=False,
                   pid=1, running_us=40000.0)
    text, fix = explainer.template_explain(scheduling_facts(clock))
    assert "system thread outside sched_latency" in text
    assert "check that driver or service and its priority" in fix
    assert "lower" not in fix.lower()


def test_a_system_thread_does_not_clear_the_program_when_most_time_is_unknown():
    clock = thread(1, "clock (0)", 21, in_program=False, pid=1, running_us=150.0)
    text, fix = explainer.template_explain(scheduling_facts(clock, unattributed_us=700.0))
    assert "system thread outside sched_latency" in text
    assert fix == "detector fix"


@pytest.mark.parametrize("busy, delayed, sentence", [
    (spinner(30, base=10), {}, "The busy thread ran above its own priority."),
    (spinner(20, base=25, policy="FIFO"), {}, "The busy thread ran below its own priority."),
    (spinner(20, policy="FIFO"), {"base_priority": 25},
     "The delayed thread waited below its own priority."),
])
def test_a_priority_the_thread_did_not_set_changes_the_advice(busy, delayed, sentence):
    text, fix = explainer.template_explain(scheduling_facts(busy, **delayed))
    assert sentence in text
    assert "priority inheritance" in fix
    assert "Changing a thread's own priority may not change this wait." in fix
    assert "SCHED_RR" not in fix and "lower priority than" not in fix


@pytest.mark.parametrize("busy, delayed, who", [
    (spinner(20, base=25, policy="FIFO", priority_cause="message"), {}, "busy"),
    (spinner(20, policy="FIFO"), {"base_priority": 25, "priority_cause": "message"},
     "delayed"),
])
def test_a_server_at_its_message_priority_is_named(busy, delayed, who):
    text, fix = explainer.template_explain(scheduling_facts(busy, **delayed))
    assert f"The {who} thread is a server" in text
    assert "MsgReceive() and MsgReply()" in fix
    assert "mutex" not in text + fix


def test_a_changed_priority_is_shown_next_to_the_thread():
    text, _ = explainer.template_explain(scheduling_facts(spinner(30, base=10)))
    assert "spinner (priority 30, up from 10)" in text


def test_equal_priority_round_robin_threads_share_time_slices():
    text, fix = explainer.template_explain(scheduling_facts(spinner(20)))
    assert "share the CPU in time slices" in text
    assert "SCHED_RR" not in fix
    assert "higher priority" in fix


def test_equal_priority_fifo_thread_keeps_the_cpu():
    text, fix = explainer.template_explain(scheduling_facts(spinner(20, policy="FIFO")))
    assert "SCHED_FIFO, so it keeps the CPU until it blocks or yields" in text
    assert "SCHED_RR" in fix


def test_equal_priority_with_unknown_policy_stays_generic():
    text, fix = explainer.template_explain(scheduling_facts(spinner(20, policy=None)))
    assert "same priority, so the delayed thread had to wait its turn" in text
    assert fix == "If this delay matters, raise the delayed thread's priority."


@pytest.mark.parametrize("other, delayed", [
    (spinner(10), {}),
    (spinner(None), {}),
    (spinner(), {"priority": None}),
])
def test_scheduling_without_a_priority_story_uses_the_detector_fix(other, delayed):
    text, fix = explainer.template_explain(scheduling_facts(other, **delayed))
    assert "spinner" in text
    assert fix == "detector fix"


def test_scheduling_mentions_time_the_trace_does_not_attribute():
    text, _ = explainer.template_explain(scheduling_facts(spinner(), unattributed_us=30000.0))
    assert text.endswith("The trace does not show which thread used 30.00 ms of the wait.")
    text, _ = explainer.template_explain(scheduling_facts(spinner(), unattributed_us=20000.0))
    assert "does not show which thread" not in text


def test_inversion_with_a_ready_owner_is_called_an_inversion():
    text, fix = explainer.template_explain(inversion_facts())
    assert "high (priority 30) was blocked on a mutex for 76.91 ms." in text
    assert "metadata file" in text and "(sync_p)" in text
    assert "ready to run for 70.10 ms while mid (priority 20) ran for 75.80 ms" in text
    assert "which is a priority inversion" in text
    assert "PTHREAD_PRIO_INHERIT" in fix


@pytest.mark.parametrize("facts", [
    inversion_facts(owner_ready_us=0.0),
    inversion_facts(owner_ready_us=None),
    inversion_facts(mid_running_us=None),
])
def test_inversion_without_full_evidence_is_only_likely(facts):
    text, fix = explainer.template_explain(facts)
    assert "likely but not proven" in text
    assert "kept the owner off the CPU" not in text
    assert "PTHREAD_PRIO_INHERIT" in fix


def test_slow_server_uses_server_time_and_shows_a_changed_priority():
    text, fix = explainer.template_explain(slow_server_facts())
    assert "client (priority 20) sent a message to server (priority 20, down from 25)" in text
    assert "reply-blocked for 50.94 ms" in text
    assert "spent 50.87 ms before calling MsgReply()" in text
    assert "worker thread" in fix


@pytest.mark.parametrize("facts", [
    scheduling_facts(spinner()),
    inversion_facts(),
    slow_server_facts(),
])
def test_missing_role_falls_back_to_the_detector_text(facts):
    facts["threads"] = facts["threads"][1:]
    assert explainer.template_explain(facts) == ("detector description", "detector fix")


def test_unknown_type_uses_the_detector_text():
    facts = {"type": "something_new", "description": "d", "detector_fix": "f"}
    assert explainer.template_explain(facts) == ("d", "f")


def test_template_text_avoids_dashes_and_curly_quotes():
    cases = [scheduling_facts(), scheduling_facts(spinner()),
             scheduling_facts(spinner(30, base=10)), scheduling_facts(spinner(20)),
             scheduling_facts(spinner(20, policy="FIFO")),
             inversion_facts(), inversion_facts(owner_ready_us=0.0), slow_server_facts()]
    for facts in cases:
        for part in explainer.template_explain(facts):
            assert not set(part) & set("\u2013\u2014\u2018\u2019\u201c\u201d")


def reply(content):
    return {"choices": [{"message": {"content": content}}]}


GOOD = reply(json.dumps({"explanation": "spinner held the CPU.", "fix": "lower the spinner."}))


def serve(monkeypatch, *replies):
    """Answer each urlopen call with the next reply and keep the requests."""
    seen = []
    queue = list(replies)

    def fake_urlopen(request, timeout):
        seen.append(request)
        return io.BytesIO(json.dumps(queue.pop(0)).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return seen


def test_without_key_uses_the_template():
    result = explainer.Explainer().explain(scheduling_facts(spinner()))
    assert result["source"] == "template"
    assert result["note"] is None


def test_offline_or_use_llm_false_skips_the_llm(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test")
    facts = scheduling_facts(spinner())
    assert explainer.Explainer(offline=True).explain(facts)["source"] == "template"
    assert explainer.Explainer().explain(facts, use_llm=False)["source"] == "template"


def test_reads_the_llm_json_reply(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test")
    monkeypatch.setenv("LLM_MODEL", "some-model")
    seen = serve(monkeypatch, GOOD)
    result = explainer.Explainer().explain(scheduling_facts(spinner()))

    assert result == {"explanation": "spinner held the CPU.", "fix": "lower the spinner.",
                      "source": "some-model", "note": None}
    request = seen[0]
    assert request.full_url == explainer.DEFAULT_BASE_URL + "/chat/completions"
    body = json.loads(request.data)
    assert body["model"] == "some-model"
    assert body["messages"][0]["content"] == explainer.SYSTEM_PROMPT
    sent = json.loads(body["messages"][1]["content"])
    assert sent["facts"]["duration_us"] == 44998.9
    assert sent["draft"] == dict(zip(("explanation", "fix"),
                                     explainer.template_explain(scheduling_facts(spinner()))))


def test_key_is_not_forwarded_on_redirects(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test")
    seen = serve(monkeypatch, GOOD)
    explainer.Explainer().explain(scheduling_facts(spinner()))
    assert seen[0].unredirected_hdrs == {"Authorization": "Bearer test"}
    assert "Authorization" not in seen[0].headers


@pytest.mark.parametrize("content", [
    '```json\n{"explanation": "spinner held the CPU.", "fix": "lower the spinner."}\n```',
    '```\n{"explanation": "spinner held the CPU.", "fix": "lower the spinner."}\n```',
])
def test_fenced_json_reply_is_accepted(monkeypatch, content):
    monkeypatch.setenv("LLM_API_KEY", "test")
    serve(monkeypatch, reply(content))
    result = explainer.Explainer().explain(scheduling_facts(spinner()))
    assert result["source"] == explainer.DEFAULT_MODEL
    assert result["fix"] == "lower the spinner."


@pytest.mark.parametrize("bad", [
    reply(None),
    {"choices": [{"message": {}}]},
    {"choices": [{"message": None}]},
    {"choices": []},
    {"error": {"message": "model overloaded"}},
    reply("not json"),
    reply("[]"),
    reply('"text"'),
    reply(42),
    reply('{"explanation": "only half"}'),
    reply('{"explanation": "", "fix": "x"}'),
    reply("[" * 200000),
])
def test_bad_reply_falls_back_for_that_finding_only(monkeypatch, bad):
    monkeypatch.setenv("LLM_API_KEY", "test")
    seen = serve(monkeypatch, bad, GOOD)
    llm = explainer.Explainer()

    first = llm.explain(scheduling_facts(spinner()))
    assert first["source"] == "template"
    assert first["note"].startswith("LLM reply unusable (")
    assert llm.disabled_reason is None

    assert llm.explain(scheduling_facts(spinner(25)))["source"] == explainer.DEFAULT_MODEL
    assert len(seen) == 2


@pytest.mark.parametrize("error, label", [
    (urllib.error.URLError(ConnectionRefusedError(111, "Connection refused")), "URLError"),
    (urllib.error.HTTPError("https://llm.internal.example/v1/chat/completions", 429,
                            "Too Many Requests", {}, io.BytesIO()), "HTTPError 429"),
    (http.client.RemoteDisconnected("Remote end closed connection"), "RemoteDisconnected"),
    (http.client.IncompleteRead(b"{"), "IncompleteRead"),
    (TimeoutError("timed out"), "TimeoutError"),
])
def test_network_failure_disables_the_llm_for_the_run(monkeypatch, error, label):
    calls = []

    def broken(request, timeout):
        calls.append(request)
        raise error

    monkeypatch.setenv("LLM_API_KEY", "sk-secret")
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.internal.example/v1")
    monkeypatch.setattr(urllib.request, "urlopen", broken)
    llm = explainer.Explainer()

    first = llm.explain(scheduling_facts(spinner()))
    second = llm.explain(scheduling_facts(spinner(25)))

    assert len(calls) == 1
    assert first["source"] == second["source"] == "template"
    assert first["note"] == f"LLM call failed ({label}), used template"
    assert second["note"] == "LLM skipped after an earlier failure, used template"
    assert label in llm.disabled_reason
    for text in (first["note"], second["note"], llm.disabled_reason):
        assert "llm.internal" not in text
        assert "sk-secret" not in text


def too_many(wait):
    headers = {"retry-after": str(wait)} if wait is not None else {}
    return urllib.error.HTTPError("https://api.example/v1", 429, "Too Many Requests",
                                  headers, io.BytesIO())


def test_a_short_rate_limit_wait_is_waited_out(monkeypatch):
    waits, answers = [], [too_many(2), too_many(3), GOOD]

    def limited(request, timeout):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps(answer).encode())

    monkeypatch.setenv("LLM_API_KEY", "test")
    monkeypatch.setattr(urllib.request, "urlopen", limited)
    monkeypatch.setattr(explainer.time, "sleep", waits.append)
    result = explainer.Explainer().explain(scheduling_facts(spinner()))
    assert result["source"] == explainer.DEFAULT_MODEL
    assert waits == [2.0, 3.0]


@pytest.mark.parametrize("wait, sleeps", [(None, []), (3600, []), (25, [25.0, 25.0])])
def test_a_long_or_unknown_rate_limit_wait_disables_the_llm(monkeypatch, wait, sleeps):
    def limited(request, timeout):
        raise too_many(wait)

    waits = []
    monkeypatch.setenv("LLM_API_KEY", "test")
    monkeypatch.setattr(urllib.request, "urlopen", limited)
    monkeypatch.setattr(explainer.time, "sleep", waits.append)
    llm = explainer.Explainer()
    assert llm.explain(scheduling_facts(spinner()))["source"] == "template"
    assert "HTTPError 429" in llm.disabled_reason
    assert waits == sleeps


def test_typographic_punctuation_is_made_plain(monkeypatch):
    text = "low\u2011priority thread\u2019s wait \u2014 10\u201320 ms"
    serve(monkeypatch, reply(json.dumps({"explanation": text, "fix": "\u201cfix\u201d"})))
    monkeypatch.setenv("LLM_API_KEY", "test")
    result = explainer.Explainer().explain(scheduling_facts(spinner()))
    assert result["explanation"] == "low-priority thread's wait, 10 to 20 ms"
    assert result["fix"] == '"fix"'


@pytest.mark.parametrize("url", [
    "http://api.example.com/v1",
    "http://localhost.example.com/v1",
    "ftp://localhost/v1",
    "file:///tmp/v1",
])
def test_base_url_without_https_is_refused_when_a_key_is_set(monkeypatch, url):
    monkeypatch.setenv("LLM_API_KEY", "sk-secret")
    monkeypatch.setenv("LLM_BASE_URL", url)
    with pytest.raises(SystemExit) as exit_info:
        explainer.Explainer()
    message = str(exit_info.value)
    assert "LLM_BASE_URL" in message
    assert "sk-secret" not in message


@pytest.mark.parametrize("url", [
    "https://api.example.com/v1",
    "http://localhost:8080/v1",
    "http://127.0.0.1:8080/v1",
    "http://[::1]:8080/v1",
])
def test_https_or_local_base_url_is_accepted(monkeypatch, url):
    monkeypatch.setenv("LLM_API_KEY", "test")
    monkeypatch.setenv("LLM_BASE_URL", url)
    assert explainer.Explainer().base_url == url


def test_base_url_is_not_checked_without_a_key_or_offline(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "http://api.example.com/v1")
    explainer.Explainer()
    monkeypatch.setenv("LLM_API_KEY", "test")
    explainer.Explainer(offline=True)


def test_cache_serves_a_later_run_without_the_network(monkeypatch, tmp_path):
    cache = tmp_path / "llm-cache.json"
    monkeypatch.setenv("LLM_API_KEY", "test")
    serve(monkeypatch, GOOD)
    first = explainer.Explainer(cache_path=cache).explain(scheduling_facts(spinner()))

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    second = explainer.Explainer(cache_path=cache).explain(scheduling_facts(spinner()))

    assert second == first
    assert second["source"] == explainer.DEFAULT_MODEL
    assert second["note"] is None
    assert list(tmp_path.iterdir()) == [cache]


def test_cache_misses_on_other_facts_or_model(monkeypatch, tmp_path):
    cache = tmp_path / "llm-cache.json"
    monkeypatch.setenv("LLM_API_KEY", "test")
    seen = serve(monkeypatch, GOOD, GOOD, GOOD)
    explainer.Explainer(cache_path=cache).explain(scheduling_facts(spinner()))
    explainer.Explainer(cache_path=cache).explain(scheduling_facts(spinner(25)))
    monkeypatch.setenv("LLM_MODEL", "other-model")
    explainer.Explainer(cache_path=cache).explain(scheduling_facts(spinner()))
    assert len(seen) == 3
    assert len(json.loads(cache.read_text())) == 3


def test_cache_is_not_used_offline(monkeypatch, tmp_path):
    cache = tmp_path / "llm-cache.json"
    monkeypatch.setenv("LLM_API_KEY", "test")
    serve(monkeypatch, GOOD)
    explainer.Explainer(cache_path=cache).explain(scheduling_facts(spinner()))

    result = explainer.Explainer(offline=True, cache_path=cache).explain(
        scheduling_facts(spinner()))
    assert result["source"] == "template"


@pytest.mark.parametrize("junk", ["not json{", "[1, 2]"])
def test_unreadable_cache_is_replaced(monkeypatch, tmp_path, junk):
    cache = tmp_path / "llm-cache.json"
    cache.write_text(junk)
    monkeypatch.setenv("LLM_API_KEY", "test")
    serve(monkeypatch, GOOD)
    result = explainer.Explainer(cache_path=cache).explain(scheduling_facts(spinner()))
    assert result["source"] == explainer.DEFAULT_MODEL
    assert len(json.loads(cache.read_text())) == 1
