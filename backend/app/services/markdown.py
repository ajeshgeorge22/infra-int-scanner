"""Markdown rendering of a stored report."""

from __future__ import annotations

import re
from typing import Any

from app.models.domain import Priority


def _text(value: Any) -> str:
    """Escape text that came from scanned systems so that it cannot add markup, links or images."""
    text = re.sub(r"\s+", " ", str(value))
    return re.sub(r"([\\`*_\[\]<>|#])", r"\\\1", text)


def _code(value: Any) -> str:
    return "`" + re.sub(r"\s+", " ", str(value)).replace("`", "'").replace("|", "\\|") + "`"


def _table(headers: list[str], rows: list[list[str]]) -> list[str]:
    return [
        "| " + " | ".join(headers) + " |",
        "|" + "---|" * len(headers),
        *["| " + " | ".join(row) + " |" for row in rows],
        "",
    ]


_OUTCOMES = {
    "still_present": "Still present",
    "returned": "Came back",
    "more_urgent": "More urgent now",
    "confirmed": "Confirmed fixed",
    "not_checked": "Not checked",
    "still_not_needed": "Still present, not needed",
    "gone": "No longer found",
    "known": "Still present, acknowledged",
}


def _follow_up(items: list[dict[str, Any]]) -> list[str]:
    if not items:
        return []
    return [
        "## Follow-up on marked findings",
        "",
        *_table(
            ["Finding", "Marked as", "Marked at", "Result of this scan", "Details"],
            [
                [
                    (f"{i['finding']}: " if i["finding"] else "") + _text(i["title"]),
                    i["marked_as"].replace("_", " "),
                    i["marked_at"],
                    f"**{_OUTCOMES[i['outcome']]}**",
                    _text(i["message"] + (f" Note: {i['note']}" if i["note"] else "")),
                ]
                for i in items
            ],
        ),
    ]


def _nodes(nodes: list[dict[str, Any]]) -> list[str]:
    if not nodes:
        return []
    out = ["## Statistics per node", ""]
    for n in nodes:
        out += [f"### Node {_text(n['name'])}", ""]
        about = [f"Status: {n['status'].replace('_', ' ')}"]
        if n["problems"]:
            about.append(f"Conditions: {', '.join(_text(p) for p in n['problems'])}")
        for resource, label in (("cpu", "CPU"), ("memory", "Memory")):
            if c := (n["capacity"] or {}).get(resource):
                share = f" ({c['ratio'] * 100:.0f}%)" if c["ratio"] is not None else ""
                about.append(f"{label} reserved: {c['requested_text']} of {c['allocatable_text']}{share}")
        if n["findings"]:
            about.append(f"Findings: {', '.join(n['findings'])}")
        out += [*[f"- {a}" for a in about], ""]
        if n["metrics"]:
            out += _table(
                ["Measurement", "Min", "Average", "p95", "Peak", "Recent", "Evidence"],
                [
                    [
                        m["title"],
                        *[m["stats"]["text"][k] for k in ("min", "avg", "p95", "max", "recent_avg")],
                        m["ref"],
                    ]
                    for m in n["metrics"]
                ],
            )
        if n["workloads"]:

            def use(value: dict[str, Any] | None) -> str:
                return f"{value['text']['avg']} (peak {value['text']['max']})" if value else "Not measured"

            out += _table(
                ["Workload on this node", "Pods here", "Restarts", "CPU average", "Memory average"],
                [
                    [
                        _text(w["name"]),
                        str(len(w["pods"])) if w["ref"] else "Unknown",
                        str(sum(p["restarts"] for p in w["pods"])) if w["ref"] else "Unknown",
                        use(w["cpu"]),
                        use(w["memory"]),
                    ]
                    for w in n["workloads"]
                ],
            )
        out += [*[f"- Optimization: {_text(a['text'])}" for a in n["advice"]]]
        out += [*[f"- {_text(x)}" for x in n["notes"]], ""]
    return out


def _remediation(guide: dict[str, Any] | None) -> list[str]:
    if not guide:
        return []
    out = [
        "**How to correct it.**",
        "",
        *[f"{i}. {_text(s)}" for i, s in enumerate(guide["steps"], 1)],
        "",
    ]
    if guide["commands"]:
        out += ["Checks that change nothing:", "", "```sh", *guide["commands"], "```", ""]
    if guide["example"]:
        out += ["Example change:", "", "```yaml", guide["example"], "```", ""]
        out += [*[_text(n) for n in guide["example_notes"]], ""] if guide["example_notes"] else []
    if guide["optimization"]:
        out += [f"**Optimization.** {_text(guide['optimization'])}", ""]
    return [*out, f"**Done when.** {_text(guide['verify'])}", ""]


def render_markdown(report: dict[str, Any]) -> str:
    scan, coverage = report["scan"], report["data_coverage"]
    out = [f"# Infrastructure report: {_text(scan['environment'])}", ""]
    if scan["fixture_data"]:
        out += [
            "> **Fixture data.** Some or all of this evidence came from recorded test fixtures, not a live system.",
            "",
        ]
    out += [
        f"- Scan: {_code(scan['id'])}",
        f"- Window: {scan['window_start']} to {scan['window_end']}",
        f"- Overall health: **{report['health']['status'].replace('_', ' ')}**. {_text(report['health']['reason'])}",
        f"- Generated: {report['generated_at']}",
        "",
        "## Executive summary",
        "",
        _text(report["executive_summary"]),
        "",
    ]
    if report["key_risks"]:
        out += ["Key risks:", "", *[f"- {_text(r)}" for r in report["key_risks"]], ""]

    out += _follow_up(report.get("follow_up", []))

    overview = report["infrastructure_overview"]
    out += ["## Infrastructure overview", ""]
    out += _table(
        ["Item", "Count"],
        [
            [k.capitalize(), str(overview[k]) if overview[k] is not None else "Not collected"]
            for k in ("workloads", "services", "nodes")
        ],
    )
    if overview["dashboards"]:
        out += [
            "Related dashboards:",
            "",
            *[f"- {_text(d['title'])}: {_code(d['url'])}" for d in overview["dashboards"]],
            "",
        ]

    arch = report["observed_architecture"]
    out += ["## Observed architecture", ""]
    if arch["workloads"]:
        out += _table(
            ["Workload", "Kind", "Namespace", "Ready", "Restarts", "Evidence"],
            [
                [
                    _text(w["name"]),
                    w["kind"],
                    _text(w["namespace"]),
                    f"{w['ready']}/{w['desired']}",
                    str(w["restarts"]),
                    w["ref"],
                ]
                for w in arch["workloads"]
            ],
        )
    elif arch["components"]:
        out += ["Components seen in telemetry: " + ", ".join(_text(c) for c in arch["components"]) + ".", ""]
    else:
        out += ["No running components were observed.", ""]
    if arch["relationships"]:
        out += _table(
            ["From", "To", "Relationship", "Basis"],
            [
                [_text(r["source"]), _text(r["target"]), r["kind"].replace("_", " "), r["nature"]]
                for r in arch["relationships"]
            ],
        )

    comparison = report["blueprint_comparison"]
    out += ["## Blueprint comparison", ""]
    if comparison["available"]:

        def names(key: str) -> str:
            return ", ".join(_text(n) for n in comparison[key]) or "none"

        out += [
            f"- Files: {', '.join(_text(d) for d in comparison['documents'])}",
            f"- Declared and observed: {names('matched')}",
            f"- Declared but not observed: {names('declared_not_observed')}",
            f"- Observed but not declared: {names('observed_not_declared')}",
            f"- Drift findings: {', '.join(comparison['drift_findings']) or 'none'}",
            "",
        ]
    else:
        out += ["No blueprint was selected for this scan.", ""]

    for section in report["sections"]:
        out += [f"## {section['title']}", "", section["summary"], ""]
        if section["findings"]:
            out += [f"See {', '.join(section['findings'])}.", ""]
        if section["measurements"]:
            out += _table(
                ["Measurement", "Recent average", "Peak", "Evidence"],
                [
                    [_text(m["title"]), m["recent_text"], m["max_text"], m["ref"]]
                    for m in section["measurements"]
                ],
            )

    out += _nodes(report.get("nodes", []))

    out += ["## Findings", ""]
    if not report["findings"]:
        out += ["No findings were raised.", ""]
    for f in report["findings"]:
        confidence = "high" if f["confidence"] >= 0.8 else "medium" if f["confidence"] >= 0.5 else "low"
        out += [
            f"### {f['id']}: {_text(f['title'])}",
            "",
            f"- Priority: **{f['priority']}**",
            f"- Category: {f['category'].replace('_', ' ')}",
            f"- Affected resource: {_code(f['resource'])}",
            f"- Observed: {f['observed_from']} to {f['observed_to']}",
            f"- Confidence: {confidence} ({f['confidence']:.2f})",
            f"- Evidence: {', '.join(f['evidence_refs'])}",
            "",
            f"**What happened.** {_text(f['description'])}",
            "",
            *[f"- {_text(x)}" for x in f["facts"]],
            "",
            f"**Why it matters.** {_text(f['impact'])}",
            "",
            f"**Recommended action.** {_text(f['recommended_action'])}",
            "",
            *_remediation(f.get("remediation")),
        ]
        if f["inferences"]:
            out += ["**Inferred, not measured.** " + " ".join(_text(x) for x in f["inferences"]), ""]
        if f["limitations"]:
            out += ["**Limitations.** " + " ".join(_text(x) for x in f["limitations"]), ""]

    if report["correlations"] or report["hypotheses"]:
        out += [
            "## Possible relationships",
            "",
            "These are inferences. Check them before acting on them.",
            "",
        ]
        out += [
            f"- {_text(c['statement'])} Evidence: {', '.join(c['evidence_refs'])}."
            for c in report["correlations"]
        ]
        out += [
            f"- {_text(h['statement'])} Evidence: {', '.join(h['evidence_refs'])}."
            for h in report["hypotheses"]
        ]
        out.append("")
    if report["conflicts"]:
        out += ["## Conflicting observations", ""]
        out += [
            f"- {_text(c['statement'])} Evidence: {', '.join(c['evidence_refs'])}."
            for c in report["conflicts"]
        ]
        out.append("")

    out += ["## Prioritized recommendations", ""]
    if report["recommendations"]:
        out += _table(
            ["#", "Priority", "Action", "Why", "Findings"],
            [
                [str(i), r["priority"], _text(r["action"]), _text(r["rationale"]), ", ".join(r["findings"])]
                for i, r in enumerate(report["recommendations"], 1)
            ],
        )
    else:
        out += ["None.", ""]

    out += [
        "## Evidence references",
        "",
        "Evidence cited by a finding or relationship. The JSON export lists all collected evidence.",
        "",
    ]
    out += _table(
        ["Ref", "Evidence", "Basis", "Source", "Observed at", "Query"],
        [
            [
                e["ref"],
                _text(e["title"]),
                e["nature"],
                _text(e["connection"] or e["source"]),
                e["observed_at"],
                _code(e["query"] or e["location"] or "-"),
            ]
            for e in report["evidence"]
            if e["cited"]
        ],
    )

    out += ["## Data coverage", ""]
    if coverage["sources"]:
        out += _table(
            ["Source", "Type", "Status", "Evidence items", "Notes"],
            [
                [_text(s["name"]), s["kind"], s["status"], str(s["evidence_count"]), _text(s["message"])]
                for s in coverage["sources"]
            ],
        )
    else:
        out += ["No live source was connected.", ""]
    if coverage["missing"]:
        out += ["Missing data:", "", *[f"- {_text(m)}" for m in coverage["missing"]], ""]
    if coverage["issues"]:
        out += [
            "Collection problems:",
            "",
            *[f"- {_text(i['source'])}: {_text(i['message'])}" for i in coverage["issues"]],
            "",
        ]

    out += ["## Limitations", "", *[f"- {_text(x)}" for x in report["limitations"]], ""]
    out += [
        "## Priority definitions",
        "",
        *[f"- **{p.value}**: {report['priority_criteria'][p.value]}" for p in Priority],
        "",
    ]
    usage = report["llm_usage"]
    cost = "unknown" if usage["cost_usd"] is None else f"${usage['cost_usd']:.4f}"
    out += [
        f"_Narrative: {report['narrative_source']}. Model: {usage['provider']}/{usage['model']}, {usage['calls']} calls, "
        f"{usage['input_tokens']} input and {usage['output_tokens']} output tokens, estimated cost {cost}._",
        "",
    ]
    return "\n".join(out)
