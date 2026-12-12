import argparse
import json
import re
import unicodedata
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path

from doctor.engine import TraceDoctorEngine
from doctor.parser import TraceParser

from doctor.explainer import Explainer
from doctor.render import render

HEADER_LINE = re.compile(r"^\s*([A-Z_]+)::\s*(.*)$", re.M)
NAME_LINE = re.compile(r"^\s*name:(.*)$", re.M)
POLICIES = {1: "FIFO", 2: "RR", 3: "OTHER", 4: "SPORADIC"}
SUBJECT_ROLES = ("delayed thread", "high-priority waiter", "client")
OWNER_SOURCE = "metadata file, confirmed by an unlock of the same sync_p"


def read_header(text):
    header = {}
    for key, value in HEADER_LINE.findall(text.split("-- KERNEL EVENTS --")[0]):
        header[key] = value.strip()
    return header


def clean_name(name):
    # Names are chosen by the traced program and end up in the report and
    # the LLM prompt, so drop control and bidi characters and cap the length.
    name = "".join(c for c in name if not unicodedata.category(c).startswith("C"))
    return name.strip()[:64]


def event_name(event):
    # The attribute regex stops at spaces ("io-sock 163853 4"), so read the
    # name from its raw continuation line.
    match = NAME_LINE.search(event.raw)
    return clean_name(match.group(1)) if match else None


def policy_name(value):
    if value is None:
        return None
    return POLICIES.get(value, f"policy {value}")


class TraceContext:
    """Thread names, states and CPU use for one decoded trace."""

    def __init__(self, events):
        self.process_names = {}
        self.thread_names = {}
        self.exec_time = {}
        self.states = defaultdict(list)
        self.runs = defaultdict(list)
        self.priority_sets = defaultdict(list)

        running = {}
        for event in events:
            attributes = event.attributes
            if event.event_class == "PROCESS" and event.event_type in (
                "PROCCREATE_NAME", "PROCTHREAD_NAME"
            ):
                name = event_name(event)
                pid = attributes.get("pid")
                if name is None or not isinstance(pid, int):
                    continue
                if event.event_type == "PROCTHREAD_NAME":
                    if isinstance(attributes.get("tid"), int):
                        self.thread_names[(pid, attributes["tid"])] = name
                else:
                    # A forked sh logs one name, the exec logs the program's.
                    # The last one is the program and marks where it starts.
                    self.process_names[pid] = name.rsplit("/", 1)[-1]
                    self.exec_time[pid] = event.timestamp_us

            elif (event.event_class == "KER_CALL"
                  and event.event_type.startswith("SCHED_SET/")):
                # pthread_setschedparam(). pid and tid 0 mean the caller.
                priority = attributes.get("sched_priority")
                if isinstance(priority, int) and 0 <= priority <= 255:
                    thread = (attributes.get("pid") or event.pid,
                              attributes.get("tid") or event.tid)
                    self.priority_sets[thread].append((event.timestamp_us, priority))

            elif event.event_class == "THREAD":
                pid, tid = attributes.get("pid"), attributes.get("tid")
                if not isinstance(pid, int) or not isinstance(tid, int):
                    continue
                thread = (pid, tid)
                state = event.event_type.removeprefix("TH")
                self.states[thread].append(
                    (event.timestamp_us, state, attributes.get("priority"),
                     policy_name(attributes.get("policy")))
                )
                # A thread runs from its THRUNNING until the next thread
                # runs on that CPU or it changes state itself (blocks,
                # exits). Gaps between runs stay unattributed.
                current = running.get(event.cpu)
                if state == "RUNNING" or (current and current[1] == thread):
                    if current:
                        self.runs[event.cpu].append(
                            (current[0], event.timestamp_us, current[1]))
                    running[event.cpu] = (
                        (event.timestamp_us, thread) if state == "RUNNING" else None)

        end_us = events[-1].timestamp_us if events else 0
        for cpu, current in running.items():
            if current:
                self.runs[cpu].append((current[0], end_us, current[1]))
        self.run_ends = {cpu: [run[1] for run in runs]
                         for cpu, runs in self.runs.items()}

    def pids_named(self, name):
        return {pid for pid, process in self.process_names.items()
                if process == name}

    def label(self, thread):
        name = self.thread_names.get(thread)
        if name:
            return name
        return f"tid {thread[1]} of {self.process_names.get(thread[0], thread[0])}"

    def scheduling(self, thread, start, end):
        """Priority and policy the thread had during [start, end].

        A thread that ran in the window reports the highest priority it ran
        at, so a raised priority (inheritance, a server serving a client)
        shows. Otherwise the priority in effect when the window opened."""
        states = self.states.get(thread, [])
        first = max(bisect_right(states, start, key=lambda state: state[0]) - 1, 0)
        ran, at_start = [], None
        for index in range(first, len(states)):
            when, state, priority, policy = states[index]
            if when >= end:
                break
            until = states[index + 1][0] if index + 1 < len(states) else end
            if priority is None:
                continue
            if state == "RUNNING" and until > start:
                ran.append((priority, policy))
            if at_start is None:
                at_start = (priority, policy)
        if ran:
            return max(ran, key=lambda item: item[0])
        return at_start or (None, None)

    def base_priority(self, thread, at):
        """The priority the program chose for the thread: its last
        SCHED_SET before `at`, else the first priority it had after exec."""
        chosen = [priority for when, priority in self.priority_sets.get(thread, [])
                  if when <= at]
        if chosen:
            return chosen[-1]
        since = self.exec_time.get(thread[0], float("-inf"))
        return next((priority for when, _, priority, _ in self.states.get(thread, [])
                     if when >= since and priority is not None), None)

    def priority_cause(self, thread, end):
        """'message' when the thread's last priority change came as it left
        RECEIVE: QNX runs a server at the priority of the message it got."""
        states = [state for state in self.states.get(thread, [])
                  if state[0] <= end and state[2] is not None]
        for before, after in zip(reversed(states[:-1]), reversed(states[1:])):
            if before[2] != after[2]:
                return "message" if before[1] == "RECEIVE" else None
        return None

    def thread_fact(self, thread, start, end, pids):
        priority, policy = self.scheduling(thread, start, end)
        in_program = thread[0] in pids
        # A thread that started before the trace has no known own priority:
        # its first one in the trace may already be inherited.
        base = self.base_priority(thread, end) if in_program else None
        moved = base is not None and priority is not None and priority != base
        return {"pid": thread[0], "tid": thread[1], "name": self.label(thread),
                "priority": priority, "base_priority": base,
                "priority_cause": self.priority_cause(thread, end) if moved else None,
                "policy": policy, "in_program": in_program}

    def running_time(self, start, end):
        used = defaultdict(float)
        for cpu, runs in self.runs.items():
            index = bisect_right(self.run_ends[cpu], start)
            for run_start, run_end, thread in runs[index:]:
                if run_start >= end:
                    break
                used[thread] += min(end, run_end) - max(start, run_start)
        return used

    def time_in_state(self, thread, wanted, start, end):
        states = self.states.get(thread, [])
        total = 0.0
        for index, (when, state, _, _) in enumerate(states):
            until = states[index + 1][0] if index + 1 < len(states) else end
            if state == wanted:
                total += max(0.0, min(end, until) - max(start, when))
        return total

    def lanes(self, pids, start, end):
        lanes = []
        for thread in sorted(t for t in self.states if t[0] in pids):
            states = self.states[thread]
            segments = []
            for index, (when, state, _, _) in enumerate(states):
                until = states[index + 1][0] if index + 1 < len(states) else end
                when, until = max(when, start), min(until, end)
                # Exec logs DEAD and DESTROY for the forked sh's threads
                # while thread 1 carries on, so skip them instead of ending
                # the lane.
                if until > when and state not in ("CREATE", "DEAD", "DESTROY"):
                    segments.append([when, until, state])
            if not segments:
                continue
            name = self.label(thread) if thread in self.thread_names else f"tid {thread[1]}"
            if len(pids) > 1:
                name += f" (pid {thread[0]})"
            lanes.append({"thread": list(thread), "name": name, "segments": segments})
        return lanes


def subject_name(threads):
    for role in SUBJECT_ROLES:
        for thread in threads:
            if thread.get("role") == role:
                return thread["name"]
    return threads[0]["name"] if threads else None


def finding_facts(finding, context, result, sources):
    """What the explainer may use: detector output plus facts from the trace."""
    start, end = finding["start_timestamp"], finding["end_timestamp"]
    pids = set(result["pids"])

    threads = []
    for thread in finding["threads"]:
        fact = context.thread_fact((thread["pid"], thread["tid"]), start, end, pids)
        threads.append({"role": thread["role"], **fact})

    used = context.running_time(start, end)
    ranked = sorted(used.items(), key=lambda item: -item[1])[:3]
    cpu_share = [
        {**context.thread_fact(thread, start, end, pids), "running_us": round(us, 1)}
        for thread, us in ranked
    ]

    evidence = []
    for item in finding["evidence"]:
        source = sources.get(item["raw"])
        thread = (source.pid, source.tid) if source else None
        evidence.append({
            "event": item["event"],
            "offset_us": round(item["timestamp"] - result["start"], 1),
            "pid": thread[0] if thread else None,
            "tid": thread[1] if thread else None,
            "thread": context.label(thread) if thread and None not in thread else None,
        })

    facts = {
        "type": finding["type"],
        "title": finding["title"],
        "severity": finding["severity"],
        "confidence": finding["confidence"],
        "description": finding["description"],
        "detector_fix": finding["suggested_fix"],
        "duration_us": round(finding["duration_us"], 1),
        "process": result["process"],
        "cpu_count": result["cpu_count"],
        "subject": subject_name(threads),
        "threads": threads,
        "cpu_share": cpu_share,
        "unattributed_us": round(max(0.0, (end - start) - sum(used.values())), 1),
        "evidence": evidence,
    }

    if finding["type"] == "slow_server_reply":
        times = {item["event"]: item["timestamp"] for item in finding["evidence"]}
        reply = next((t for e, t in times.items() if e.startswith("MSG_REPLY")), None)
        if reply is not None and "REC_MESSAGE" in times:
            facts["server_us"] = round(reply - times["REC_MESSAGE"], 1)

    if finding["type"] == "priority_inversion":
        owner = next((t for t in threads if t["role"] == "mutex owner"), None)
        if owner:
            facts["owner_ready_us"] = round(context.time_in_state(
                (owner["pid"], owner["tid"]), "READY", start, end), 1)
        facts["owner_source"] = OWNER_SOURCE

    return facts


def check_metadata(metadata, pids, process):
    """Whether the inversion detector can run for this program, and why not."""
    threads = metadata.get("threads") or {}
    listed = {t.get("pid") for t in threads.values() if isinstance(t, dict)}
    if not threads or not metadata.get("mutexes"):
        return False, None
    if not listed <= pids:
        return False, (
            f"The metadata file lists pid {', '.join(map(str, sorted(listed, key=str)))}, "
            f"but {process} ran as pid {', '.join(map(str, sorted(pids)))} in this "
            f"trace, so priority inversion was not checked."
        )
    return True, None


def analyze(trace_path, process, metadata_path=None, explainer=None, llm_limit=5):
    explainer = explainer or Explainer(offline=True)
    process = Path(process.strip()).name

    text = Path(trace_path).read_text(encoding="utf-8", errors="replace")
    events = TraceParser().parse_text(text)
    if any(event.time_unit != "us" for event in events):
        raise SystemExit(
            f"{trace_path} has no TRACE_CYCLES_PER_SEC header, so its timestamps "
            f"can't be turned into time. Decode the .kev again with traceprinter."
        )
    metadata = {}
    if metadata_path:
        try:
            metadata = json.loads(Path(metadata_path).read_text(encoding="utf-8"))
        except ValueError as error:
            raise SystemExit(f"{metadata_path} is not valid JSON: {error}")
        sections = ("threads", "mutexes", "detector_thresholds")
        if not isinstance(metadata, dict) or not all(
                isinstance(metadata.get(key, {}), dict) for key in sections):
            raise SystemExit(f"{metadata_path} must be a JSON object whose threads, "
                             f"mutexes and detector_thresholds are objects")

    context = TraceContext(events)
    pids = context.pids_named(process)
    if not pids:
        names = ", ".join(sorted(set(context.process_names.values())))
        raise SystemExit(f"No process named {process!r} in {trace_path}. "
                         f"Programs in this trace: {names}")
    times = [state[0] for thread, states in context.states.items()
             if thread[0] in pids for state in states]
    if not times:
        raise SystemExit(f"{process} has no thread events in {trace_path}")
    start = min(context.exec_time[pid] for pid in pids)
    end = max(max(times), start + 1)

    header = read_header(text)
    cpu_count = header.get("TRACE_CPU_NUM")
    inversion_checked, warning = check_metadata(metadata, pids, process)
    result = {
        "trace": Path(trace_path).name,
        "process": process,
        "pids": sorted(pids),
        "header": header,
        "cpu_count": int(cpu_count) if cpu_count and cpu_count.isdigit() else None,
        "event_count": len(events),
        "start": start,
        "end": end,
        "lanes": context.lanes(pids, start, end),
        "focus": [],
        "other": [],
        "other_labels": {},
        "warnings": [warning] if warning else [],
        "inversion_checked": inversion_checked,
    }

    findings = [f.to_dict() for f in TraceDoctorEngine().analyze(events, metadata)]
    evidence_raw = {item["raw"] for f in findings for item in f["evidence"]}
    sources = {event.raw: event for event in events if event.raw in evidence_raw}

    for finding in findings:
        involved = any(t["pid"] in pids for t in finding["threads"])
        if involved and finding["end_timestamp"] >= start:
            facts = finding_facts(finding, context, result, sources)
            use_llm = len(result["focus"]) < llm_limit
            result["focus"].append({"finding": finding, "facts": facts,
                                    **explainer.explain(facts, use_llm=use_llm)})
            continue
        result["other"].append(finding)
        first = finding["threads"][0] if finding["threads"] else None
        label = context.label((first["pid"], first["tid"])) if first else "unknown"
        if involved:
            label += f", before {process} started"
        result["other_labels"][finding["id"]] = label

    if explainer.disabled_reason:
        result["warnings"].append(explainer.disabled_reason + ".")
    return result


def summary_json(result):
    keep = ("trace", "process", "pids", "cpu_count", "event_count", "warnings",
            "inversion_checked")
    return {
        **{key: result[key] for key in keep},
        "qnx_release": result["header"].get("TRACE_SYS_RELEASE"),
        "duration_us": round(result["end"] - result["start"], 1),
        "findings": result["focus"],
        "other_findings": len(result["other"]),
    }


def main():
    parser = argparse.ArgumentParser(
        description="Write an HTML report for a traceprinter text trace")
    parser.add_argument("trace", help="traceprinter text output")
    parser.add_argument("--process", required=True,
                        help="program to focus on, e.g. prio_inversion")
    parser.add_argument("--metadata", help="metadata JSON for the trace")
    parser.add_argument("--fixed", help="trace of the fixed program, for before/after")
    parser.add_argument("--fixed-metadata", help="metadata JSON for the fixed trace")
    parser.add_argument("--offline", action="store_true",
                        help="use template explanations even if LLM_API_KEY is set")
    parser.add_argument("--llm-limit", type=int, default=5,
                        help="explain at most this many findings per trace with "
                             "the LLM, worst first (default 5)")
    parser.add_argument("--llm-cache", help="JSON file that keeps LLM replies between runs")
    parser.add_argument("--json", help="also write the explained findings as JSON")
    parser.add_argument("-o", "--output", default="report.html")
    args = parser.parse_args()

    # Create output folders now, so a bad path doesn't fail after LLM calls.
    for path in filter(None, (args.output, args.json, args.llm_cache)):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    explainer = Explainer(offline=args.offline, cache_path=args.llm_cache)
    buggy = analyze(args.trace, args.process, args.metadata, explainer, args.llm_limit)
    fixed = None
    if args.fixed:
        fixed = analyze(args.fixed, args.process, args.fixed_metadata, explainer,
                        args.llm_limit)

    Path(args.output).write_text(render(buggy, fixed), encoding="utf-8")
    if args.json:
        runs = {"buggy" if fixed else "run": summary_json(buggy)}
        if fixed:
            runs["fixed"] = summary_json(fixed)
        Path(args.json).write_text(json.dumps(runs, indent=2), encoding="utf-8")

    for result in filter(None, (buggy, fixed)):
        sources = {item["source"] for item in result["focus"]}
        count = len(result["focus"])
        print(f"{result['trace']}: {count} finding{'' if count == 1 else 's'} for "
              f"{result['process']}, {len(result['other'])} elsewhere, "
              f"explained by {', '.join(sorted(sources)) or 'nothing'}")
        for warning in result["warnings"]:
            print(f"  warning: {warning}")
    print(f"Wrote {args.output}" + (f" and {args.json}" if args.json else ""))


if __name__ == "__main__":
    main()
