import html
import re
from collections import defaultdict

from doctor.explainer import fmt_us, priority_words

RUNNING_COLOR = "#2f8f46"
READY_COLOR = "#e8a317"
BLOCKED_COLOR = "#a9b4c0"


def esc(value):
    return html.escape(str(value), quote=True)


def anchor(run, finding):
    return f"{run}-" + re.sub(r"[^A-Za-z0-9_-]", "-", finding["id"])


def color(state):
    if state == "RUNNING":
        return RUNNING_COLOR
    if state == "READY":
        return READY_COLOR
    return BLOCKED_COLOR


def kind(finding_type):
    return finding_type.replace("_", " ")


def nice_step(span_us):
    for step in (100, 200, 500, 1000, 2000, 5000, 10_000, 20_000, 50_000,
                 100_000, 200_000, 500_000, 1_000_000):
        if span_us / step <= 10:
            return step
    return 2_000_000


def band_rows(threads, lane_row, rows):
    """Runs of adjacent lanes that belong to the finding's own threads."""
    picked = sorted({lane_row[(t["pid"], t["tid"])] for t in threads
                     if t["in_program"] and (t["pid"], t["tid"]) in lane_row})
    if not picked:
        return [(0, rows - 1)]
    runs = [[picked[0], picked[0]]]
    for row in picked[1:]:
        if row == runs[-1][1] + 1:
            runs[-1][1] = row
        else:
            runs.append([row, row])
    return runs


def timeline_svg(result, span_us, run):
    label_w, plot_w, lane_h, top = 140, 820, 24, 34
    lanes = result["lanes"]
    rows = max(len(lanes), 1)
    height = top + lane_h * rows + 6
    origin = result["start"]
    span_us = max(span_us, 1)
    lane_row = {tuple(lane["thread"]): row for row, lane in enumerate(lanes)}

    def x(time_us):
        return label_w + max(0.0, min(1.0, (time_us - origin) / span_us)) * plot_w

    parts = [f'<svg viewBox="0 0 {label_w + plot_w + 30} {height}" '
             f'class="timeline" role="img" aria-label="Thread states over time">']

    step = nice_step(span_us)
    tick = 0
    while tick <= span_us:
        tx = x(origin + tick)
        parts.append(f'<line x1="{tx:.1f}" y1="{top - 18}" x2="{tx:.1f}" '
                     f'y2="{height - 4}" class="grid"/>')
        parts.append(f'<text x="{tx:.1f}" y="{top - 22}" class="tick">'
                     f'{esc(fmt_us(tick))}</text>')
        tick += step

    for row, lane in enumerate(lanes):
        y = top + row * lane_h
        name = str(lane["name"])
        short = name if len(name) <= 20 else name[:19] + "…"
        parts.append(f'<text x="{label_w - 8}" y="{y + 15}" class="lane">'
                     f'{esc(short)}<title>{esc(name)}</title></text>')
        for seg_start, seg_end, state in lane["segments"]:
            x1, x2 = x(seg_start), x(seg_end)
            if x2 - x1 < 0.2:
                continue
            parts.append(
                f'<rect x="{x1:.1f}" y="{y + 3}" width="{x2 - x1:.1f}" '
                f'height="{lane_h - 8}" fill="{color(state)}"><title>'
                f'{esc(name)} {esc(state)} {esc(fmt_us(seg_end - seg_start))}'
                f'</title></rect>'
            )

    # Longest first, so shorter bands sit on top and stay clickable.
    focus = sorted(enumerate(result["focus"], 1),
                   key=lambda pair: -pair[1]["finding"]["duration_us"])
    for rank, item in focus:
        finding = item["finding"]
        x1, x2 = x(finding["start_timestamp"]), x(finding["end_timestamp"])
        title = f"#{rank} {finding['title']}, {fmt_us(finding['duration_us'])}"
        for first, last in band_rows(item["facts"]["threads"], lane_row, rows):
            y1, y2 = top + first * lane_h + 1, top + last * lane_h + lane_h - 3
            parts.append(
                f'<a href="#{anchor(run, finding)}"><rect x="{x1:.1f}" y="{y1}" '
                f'width="{max(x2 - x1, 2):.1f}" height="{y2 - y1}" class="band">'
                f'<title>{esc(title)}</title></rect></a>'
            )

    for rank, item in focus:
        card = anchor(run, item["finding"])
        for index, event in enumerate(item["facts"]["evidence"]):
            row = lane_row.get((event["pid"], event["tid"]))
            if row is None:
                y1, y2 = top - 17, top - 6
            else:
                y1, y2 = top + row * lane_h - 3, top + row * lane_h + lane_h - 5
            tx = x(origin + event["offset_us"])
            title = (f"{event['event']} at {fmt_us(event['offset_us'])}, "
                     f"finding #{rank}")
            parts.append(
                f'<a href="#{card}-ev{index}"><path class="ev" '
                f'd="M{tx - 3.5:.1f},{y1} h7 l-3.5,6 z M{tx:.1f},{y1 + 6} V{y2}">'
                f'<title>{esc(title)}</title></path></a>'
            )

    parts.append("</svg>")
    return "".join(parts)


def thread_name(thread):
    return thread.get("name") or f"tid {thread['tid']}"


def priority_text(thread):
    words = (priority_words(thread), thread.get("policy"))
    return ", ".join(str(word) for word in words if word)


def thread_item(thread):
    role = thread["role"]
    if role == "mutex owner":
        role += " (from the metadata file, confirmed by unlock)"
    priority = priority_text(thread)
    return (f"<li><b>{esc(thread_name(thread))}</b> "
            f"({esc(thread['pid'])}/{esc(thread['tid'])}), {esc(role)}"
            + (f"; {esc(priority)}" if priority else "") + "</li>")


def cpu_table(facts):
    rows = "".join(
        f'<tr><td>{esc(thread_name(t))}'
        + ("" if t["in_program"] else ' <span class="sys">system thread</span>')
        + f'</td><td>{esc(priority_text(t))}</td>'
        f'<td class="num">{esc(fmt_us(t["running_us"]))}</td></tr>'
        for t in facts["cpu_share"]
    )
    if facts["unattributed_us"] > 0:
        rows += ('<tr><td colspan="2">not attributed in the trace</td>'
                 f'<td class="num">{esc(fmt_us(facts["unattributed_us"]))}</td></tr>')
    if not rows:
        return ""
    cpus = facts["cpu_count"]
    note = (f'<p class="meta">Counted on all {esc(cpus)} CPUs, so the times can add '
            f'up to more than the interval.</p>' if cpus and cpus > 1 else "")
    return f"""
  <h4>Who ran during this interval</h4>
  <table class="cpu"><tr><th>Thread</th><th>Priority</th><th>Running time</th></tr>
  {rows}</table>{note}"""


def measured(facts):
    lines = []
    if "owner_ready_us" in facts:
        lines.append(f"The mutex owner was ready to run for "
                     f"{fmt_us(facts['owner_ready_us'])} of this wait.")
    if "server_us" in facts:
        lines.append(f"The server took {fmt_us(facts['server_us'])} from "
                     f"receiving the message to replying.")
    return "".join(f'<p class="meta">{esc(line)}</p>' for line in lines)


def finding_card(item, run, origin, rank):
    finding, facts = item["finding"], item["facts"]
    card = anchor(run, finding)
    rows = "".join(
        f'<tr id="{card}-ev{index}"><td class="num">{esc(fmt_us(event["offset_us"]))}</td>'
        f'<td>{esc(event["thread"] or "")}</td><td>{esc(event["event"])}</td>'
        f'<td><code>{esc(line["raw"])}</code></td></tr>'
        for index, (event, line) in enumerate(zip(facts["evidence"], finding["evidence"]))
    )
    threads = "".join(thread_item(t) for t in facts["threads"])
    source = ("Template explanation" if item["source"] == "template"
              else f"Written by {item['source']} from the rule-based explanation "
                   f"and the measured facts")
    note = f'<p class="note">{esc(item["note"])}</p>' if item.get("note") else ""
    return f"""
<article class="finding {esc(finding['severity'])}" id="{card}">
  <header>
    <span class="rank">#{rank}</span>
    <h3>{esc(finding['title'])}</h3>
    <span class="badge">{esc(finding['severity'])}</span>
    <span class="duration">{esc(fmt_us(finding['duration_us']))}</span>
  </header>
  <p class="meta">{esc(kind(finding['type']))}, confidence {esc(finding['confidence'])},
  from {esc(fmt_us(finding['start_timestamp'] - origin))} to
  {esc(fmt_us(finding['end_timestamp'] - origin))}</p>
  <ul class="threads">{threads}</ul>
  <h4>What happened</h4>
  <p>{esc(item['explanation'])}</p>{cpu_table(facts)}{measured(facts)}
  <h4>Suggested fix</h4>
  <p>{esc(item['fix'])}</p>
  <p class="source">{esc(source)}</p>{note}
  <details>
    <summary>Evidence: {len(finding['evidence'])} trace events</summary>
    <table class="evidence">
      <tr><th>Time</th><th>Thread</th><th>Event</th><th>traceprinter line</th></tr>{rows}
    </table>
  </details>
</article>"""


def other_section(result):
    other = result["other"]
    if not other:
        return ""
    worst = sorted(other, key=lambda f: -f["duration_us"])[:10]
    rows = ""
    for finding in worst:
        label = result["other_labels"][finding["id"]]
        if finding["threads"]:
            thread = finding["threads"][0]
            label += f" ({thread['pid']}/{thread['tid']})"
        rows += (f'<tr><td>{esc(kind(finding["type"]))}</td><td>{esc(label)}</td>'
                 f'<td class="num">{esc(fmt_us(finding["duration_us"]))}</td></tr>')
    return f"""
<details class="other">
  <summary>{len(other)} finding{'' if len(other) == 1 else 's'} outside
  {esc(result['process'])}</summary>
  <p>The detectors scan the whole system. These findings are in other processes
  (kernel, drivers, services) or happened before {esc(result['process'])} started.
  The longest ten:</p>
  <table><tr><th>Type</th><th>Thread</th><th>Duration</th></tr>{rows}</table>
</details>"""


def summary(result, run):
    process = esc(result["process"])
    unchecked = ("" if result["inversion_checked"] else
                 " Priority inversion was not checked: the detector needs a "
                 "metadata file that matches this trace.")
    if not result["focus"]:
        return f'<p class="clean">No findings for {process} in this trace.{unchecked}</p>'
    worst = {}
    for item in result["focus"]:
        finding = item["finding"]
        if (finding["type"] not in worst
                or finding["duration_us"] > worst[finding["type"]]["duration_us"]):
            worst[finding["type"]] = finding
    links = "; ".join(
        f'<a href="#{anchor(run, f)}">{esc(kind(f["type"]))}, {esc(f["severity"])}, '
        f'{esc(fmt_us(f["duration_us"]))}</a>'
        for f in sorted(worst.values(), key=lambda f: -f["duration_us"])
    )
    count = len(result["focus"])
    return (f'<p class="summary">{count} finding{"" if count == 1 else "s"} for '
            f'{process}. Worst: {links}.{unchecked}</p>')


def run_section(result, span_us, run, heading):
    header = result["header"]
    warnings = "".join(f"<p>{esc(warning)}</p>" for warning in result["warnings"])
    if warnings:
        warnings = f'<div class="warn">{warnings}</div>'
    cpus = result["cpu_count"]
    cpus = "CPU count unknown" if cpus is None else f"{cpus} CPU{'' if cpus == 1 else 's'}"
    pids = result["pids"]
    cards = "".join(finding_card(item, run, result["start"], rank)
                    for rank, item in enumerate(result["focus"], 1))
    if cards:
        cards = (f'<h3 class="list">Findings for {esc(result["process"])}, '
                 f'worst first</h3>{cards}')
    return f"""
<section class="run">
  <h2>{esc(heading)}: {esc(result['trace'])}</h2>
  {warnings}
  <p class="meta">QNX {esc(header.get('TRACE_SYS_RELEASE', '?'))}, {esc(cpus)},
  captured {esc(header.get('TRACE_DATE', '?'))}. {esc(result['event_count'])} events.
  Process {esc(result['process'])} (pid{'s' if len(pids) > 1 else ''}
  {esc(', '.join(map(str, pids)))}) ran for {esc(fmt_us(result['end'] - result['start']))}
  from its exec to its last event. Times below count from the exec.</p>
  {summary(result, run)}
  {timeline_svg(result, span_us, run)}
  <p class="legend"><span style="background:{RUNNING_COLOR}"></span>running
  <span style="background:{READY_COLOR}"></span>ready, waiting for the CPU
  <span style="background:{BLOCKED_COLOR}"></span>blocked (hover for the state)
  <span class="bandkey"></span>finding, click to open
  <span class="evkey"></span>evidence event, click for its trace line</p>
  {cards}
  {other_section(result)}
</section>"""


def comparison(buggy, fixed):
    # Thread IDs change between runs but names don't, so match rows by the
    # finding type and the thread the finding is about.
    def by_subject(result):
        out = defaultdict(list)
        for item in result["focus"]:
            out[(item["finding"]["type"], item["facts"]["subject"])].append(
                item["finding"])
        return out

    def worst_us(findings):
        return max((f["duration_us"] for f in findings), default=0)

    sides = [("buggy", buggy, by_subject(buggy)), ("fixed", fixed, by_subject(fixed))]
    keys = set().union(*(side for _, _, side in sides))
    # Only worth a row when one run was checked; with no metadata for either
    # run, the run summaries already say inversion wasn't checked.
    checked = [buggy["inversion_checked"], fixed["inversion_checked"]]
    if any(checked) and not all(checked) and not any(
            key[0] == "priority_inversion" for key in keys):
        keys.add(("priority_inversion", "all threads"))
    keys = sorted(keys, key=lambda key: (
        -max(worst_us(side.get(key, [])) for _, _, side in sides), key))

    rows = ""
    for key in keys:
        cells = []
        for run, result, side in sides:
            findings = side.get(key, [])
            if findings:
                top = max(findings, key=lambda f: f["duration_us"])
                cells.append(f'<a href="#{anchor(run, top)}">{len(findings)} '
                             f'(worst {esc(fmt_us(top["duration_us"]))})</a>')
            elif key[0] == "priority_inversion" and not result["inversion_checked"]:
                cells.append("not checked")
            else:
                cells.append("none")
        rows += (f"<tr><td>{esc(kind(key[0]))}</td><td>{esc(key[1])}</td>"
                 f"<td>{cells[0]}</td><td>{cells[1]}</td></tr>")
    return f"""
<section class="compare">
  <h2>Before and after the fix</h2>
  <table><tr><th>Finding type</th><th>Thread</th><th>Buggy run</th><th>Fixed run</th></tr>
  {rows}</table>
  <p class="meta">Only findings that involve {esc(buggy['process'])} are counted,
  matched by type and by the thread each finding is about. A count links to the
  worst finding in that row. Both timelines use the same scale.</p>
</section>"""


CSS = """
body{font:15px/1.5 system-ui,sans-serif;margin:0;background:#f6f7f9;color:#1d232b}
main{max-width:1020px;margin:0 auto;padding:24px}
h1{margin:0 0 4px}h2{margin-top:32px;border-bottom:1px solid #d5dbe1;padding-bottom:4px}
.meta,.legend,.source,.note{color:#5b6672;font-size:13px}
.timeline{width:100%;background:#fff;border:1px solid #d5dbe1;border-radius:6px}
.timeline .grid{stroke:#e6eaee}.timeline .tick{font-size:10px;fill:#5b6672;text-anchor:middle}
.timeline .lane{font-size:12px;text-anchor:end;fill:#1d232b}
.timeline .band{fill:#d6336c;fill-opacity:.12;stroke:#d6336c;stroke-width:1.5}
.timeline a:hover .band{fill-opacity:.3}
.timeline .ev{fill:#1d232b;stroke:#1d232b;stroke-width:1.2}
.timeline a:hover .ev{fill:#d6336c;stroke:#d6336c}
.legend span{display:inline-block;width:12px;height:10px;margin:0 4px 0 12px;vertical-align:middle}
.legend .bandkey{background:#d6336c1f;border:1.5px solid #d6336c}
.legend .evkey{width:2px;height:13px;background:#1d232b}
.warn{background:#fff4e5;border:1px solid #f0b37e;border-radius:6px;padding:6px 12px;margin:12px 0}
.warn p{margin:2px 0}
.finding{background:#fff;border:1px solid #d5dbe1;border-left:5px solid #a9b4c0;
border-radius:6px;padding:12px 16px;margin:14px 0}
.finding:target{box-shadow:0 0 0 2px #d6336c80}
.finding.critical{border-left-color:#c92a2a}.finding.high{border-left-color:#e8590c}
.finding header{display:flex;gap:10px;align-items:baseline}
.finding h3{margin:0;font-size:17px}.finding h4{margin:10px 0 2px;font-size:14px}
.finding p{margin:4px 0}.rank{color:#5b6672}
.badge{font-size:12px;text-transform:uppercase;color:#fff;background:#5b6672;padding:1px 6px;border-radius:3px}
.critical .badge{background:#c92a2a}.high .badge{background:#e8590c}
.duration{margin-left:auto;font-weight:600}
.threads{margin:4px 0;padding-left:20px;font-size:14px}
table{border-collapse:collapse;width:100%;font-size:13px;background:#fff}
td,th{border:1px solid #e1e5ea;padding:3px 6px;text-align:left;vertical-align:top}
td.num{text-align:right;white-space:nowrap}code{font-size:12px;white-space:pre-wrap}
table.cpu{width:auto;min-width:55%}
.sys{font-size:11px;color:#5b6672;border:1px solid #c3cad2;border-radius:3px;padding:0 4px;margin-left:4px}
tr:target td{background:#fff3bf}
.clean{background:#e6f4ea;border:1px solid #9fd3ad;padding:10px;border-radius:6px}
details{margin-top:8px}summary{cursor:pointer;color:#33508a}a{color:#33508a}
"""


def render(buggy, fixed=None):
    span = buggy["end"] - buggy["start"]
    if fixed:
        span = max(span, fixed["end"] - fixed["start"])
    body = run_section(buggy, span, "buggy" if fixed else "run",
                       "Buggy run" if fixed else "Trace")
    if fixed:
        body = comparison(buggy, fixed) + body + run_section(fixed, span, "fixed",
                                                             "Fixed run")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Trace Doctor: {esc(buggy['process'])}</title><style>{CSS}</style></head>
<body><main>
<h1>Trace Doctor report: {esc(buggy['process'])}</h1>
<p class="meta">Rule-based detectors found these problems in QNX kernel traces.
Explanations are written from each finding plus facts measured in the trace, such
as thread names, priorities and which threads ran. When an LLM writes them, it
rewrites the rule-based explanation from those facts, keeping its cause and fix,
and never sees raw trace lines. Timings come from a QNX guest
under QEMU and will differ on real hardware.</p>
{body}
</main></body></html>
"""
