"""Statistics per node, calculated from the evidence of one scan. Nothing is estimated: gaps are listed as notes."""

from __future__ import annotations

from typing import Any

from app.agents.base import fmt, stat, trend
from app.models.domain import EvidenceItem, Finding
from app.models.policy import AnalysisPolicy

NODE_METRICS = (
    "node_cpu_utilization",
    "node_memory_utilization",
    "node_disk_utilization",
    "node_network_receive",
    "node_network_transmit",
    "packet_drop_ratio",
    "tcp_retransmit_ratio",
)
_EXPECTED = {
    "node_cpu_utilization": "CPU use",
    "node_memory_utilization": "memory use",
    "node_disk_utilization": "disk use",
    "node_network_receive": "network traffic",
}
_PER_NODE = {"cpu_usage_by_node": "cpu", "memory_usage_by_node": "memory"}
_LOW_USE = 0.5  # Peak use below this share of what is reserved counts as over-reserved.
_BUSY = 0.05  # Below this share of the CPU of a node, it does not matter who uses most.


def _host(name: str) -> str:
    """Drops the port of a scrape target: 10.0.0.5:9100 becomes 10.0.0.5."""
    head, _, port = name.rpartition(":")
    return head.strip("[]") if head and port.isdigit() else name


def _statistics(item: EvidenceItem) -> dict[str, Any]:
    names = ("min", "avg", "p95", "max", "last", "early_avg", "recent_avg")
    values = {n: stat(item, n) for n in names}
    return {
        **values,
        "text": {n: fmt(v, item.unit) for n, v in values.items()},
        "change": trend(item),
        "samples": int(stat(item, "samples")),
        "coverage": stat(item, "coverage"),
    }


def node_statistics(
    evidence: list[EvidenceItem], findings: list[Finding], ids: dict[str, str], policy: AnalysisPolicy
) -> list[dict[str, Any]]:
    """One entry per node. `ids` maps the fingerprint of a finding to its number in the report."""
    states = {e.component: e for e in evidence if e.kind == "node"}
    alias = {a: name for name, e in states.items() for a in e.data.get("addresses") or []}

    def node_name(raw: str) -> str:
        return raw if raw in states else alias.get(_host(raw), raw)

    series: dict[str, dict[str, EvidenceItem]] = {}
    use: dict[str, dict[str, dict[str, EvidenceItem]]] = {}
    for e in evidence:
        if e.kind != "timeseries":
            continue
        if e.metric in NODE_METRICS and e.resource.startswith("node/"):
            series.setdefault(node_name(e.resource.removeprefix("node/")), {})[e.metric] = e
        elif e.metric in _PER_NODE and (host := e.data["labels"].get("node")):
            use.setdefault(node_name(host), {}).setdefault(e.component, {})[_PER_NODE[e.metric]] = e
    workloads = [e for e in evidence if e.kind == "workload"]
    limits = {
        "node_cpu_utilization": policy.saturation,
        "node_memory_utilization": policy.saturation,
        "node_disk_utilization": policy.disk,
    }
    result = []
    for name in sorted({*states, *series, *use}):
        state, measured, used = states.get(name), series.get(name, {}), use.get(name, {})
        entry: dict[str, Any] = {
            "name": name,
            "ref": state.ref if state else None,
            "status": "unknown",
            "roles": [],
            "problems": [],
            "kubelet": None,
            "capacity": None,
            "metrics": [],
            "workloads": [],
            "findings": [
                ids[f.fingerprint]
                for f in findings
                if f.resource.startswith("node/") and node_name(f.component) == name and f.fingerprint in ids
            ],
            "advice": [],
            "notes": [],
        }
        for key in NODE_METRICS:
            if item := measured.get(key):
                band = limits.get(key)
                entry["metrics"].append(
                    {
                        "metric": key,
                        "title": item.title.split(" for ", 1)[0],
                        "unit": item.unit,
                        "ref": item.ref,
                        "threshold": band.medium if band else None,
                        "stats": _statistics(item),
                    }
                )
        if state:
            _add_state(entry, state)
        placed = [
            (w, pods) for w in workloads if (pods := [p for p in w.data["pods"] if p.get("node") == name])
        ]
        for w, pods in placed:
            entry["workloads"].append(
                {
                    "name": w.component,
                    "namespace": w.data["namespace"],
                    "kind": w.data["kind"],
                    "ref": w.ref,
                    "pods": pods,
                    "pods_elsewhere": len(w.data["pods"]) - len(pods),
                    **_use(used.get(w.component, {})),
                }
            )
        known = {w["name"] for w in entry["workloads"]}
        for component in sorted(set(used) - known):  # Seen in metrics only.
            entry["workloads"].append(
                {
                    "name": component,
                    "namespace": None,
                    "kind": None,
                    "ref": None,
                    "pods": [],
                    "pods_elsewhere": 0,
                    **_use(used[component]),
                }
            )
        entry["workloads"].sort(key=lambda w: (-(w["cpu"] or {"avg": 0})["avg"], w["name"]))
        _add_advice(entry, measured)
        missing = [label for key, label in _EXPECTED.items() if key not in measured]
        if missing:
            entry["notes"].append(f"Not measured for this node: {', '.join(missing)}.")
        if not state:
            entry["notes"].append(
                "No Kubernetes connection describes this node, so its conditions, capacity and placement of workloads are "
                "unknown."
            )
        elif entry["workloads"] and not used:
            entry["notes"].append(
                "Use of CPU and memory per workload on this node is not measured. It needs the container metrics of the "
                "kubelet in Prometheus."
            )
        result.append(entry)
    return result


def _use(items: dict[str, EvidenceItem]) -> dict[str, Any]:
    return {
        resource: {
            "ref": items[resource].ref,
            "unit": items[resource].unit,
            **_statistics(items[resource]),
        }
        if resource in items
        else None
        for resource in ("cpu", "memory")
    }


def _add_state(entry: dict[str, Any], state: EvidenceItem) -> None:
    data = state.data
    conditions = data["conditions"]
    entry["status"] = "ready" if conditions.get("Ready") == "True" else "not_ready"
    entry["roles"] = data.get("roles") or []
    entry["problems"] = sorted(c for c, value in conditions.items() if c != "Ready" and value == "True")
    if data["unschedulable"]:
        entry["problems"].append("Unschedulable")
    entry["kubelet"] = data["kubelet"]
    entry["capacity"] = {
        resource: {
            "unit": unit,
            "allocatable": data[f"allocatable_{resource}"],
            "requested": data[f"requested_{resource}"],
            "ratio": data[f"requested_{resource}"] / data[f"allocatable_{resource}"]
            if data[f"allocatable_{resource}"]
            else None,
            "allocatable_text": fmt(data[f"allocatable_{resource}"], unit),
            "requested_text": fmt(data[f"requested_{resource}"], unit),
        }
        for resource, unit in (("cpu", "cores"), ("memory", "bytes"))
    }
    if data["requests_scope"]:
        entry["notes"].append(
            f"Reserved CPU and memory count only pods in {', '.join(data['requests_scope'])}, the namespaces of the "
            "connection."
        )


def _add_advice(entry: dict[str, Any], measured: dict[str, EvidenceItem]) -> None:
    """Optimization hints that follow directly from two measured figures."""
    capacity = entry["capacity"]
    if capacity and entry["workloads"]:
        for resource, unit, label in (("cpu", "cores", "CPU"), ("memory", "bytes", "memory")):
            reserved = capacity[resource]["requested"]
            tracked = [w[resource] for w in entry["workloads"] if w["ref"] and w[resource]]
            if not reserved or len(tracked) != sum(bool(w["ref"]) for w in entry["workloads"]):
                continue
            peak = sum(t["max"] for t in tracked)  # Peaks rarely coincide, so this is the cautious figure.
            if peak < reserved * _LOW_USE:
                entry["advice"].append(
                    {
                        "text": f"Workloads reserve {fmt(reserved, unit)} of {label} here, but their peaks add up to "
                        f"{fmt(peak, unit)}. Lower requests would free capacity for other pods.",
                        "refs": [entry["ref"], *[t["ref"] for t in tracked]],
                    }
                )
            elif peak > reserved:
                entry["advice"].append(
                    {
                        "text": f"The peaks of the workloads here add up to {fmt(peak, unit)} of {label}, more than the "
                        f"{fmt(reserved, unit)} they reserve. Raise the requests, so that the scheduler plans with real use.",
                        "refs": [entry["ref"], *[t["ref"] for t in tracked]],
                    }
                )
    for key, label in (("node_cpu_utilization", "CPU"), ("node_memory_utilization", "Memory")):
        item = measured.get(key)
        change = trend(item) if item else None
        if item and change and change >= 1.5 and stat(item, "recent_avg") >= 0.3:
            entry["advice"].append(
                {
                    "text": f"{label} use rose to {change:.1f} times its level at the start of the window. Scan a longer range "
                    "to see whether it keeps rising.",
                    "refs": [item.ref],
                }
            )
    used = [w["cpu"] for w in entry["workloads"]]
    if capacity and len(used) > 1 and all(used):  # A share needs every workload to be measured.
        heaviest, total = entry["workloads"][0], sum(u["avg"] for u in used)
        share = heaviest["cpu"]["avg"] / total if total else 0
        busy = total >= (capacity["cpu"]["allocatable"] or float("inf")) * _BUSY
        if share >= 0.5 and busy:
            entry["advice"].append(
                {
                    "text": f"{heaviest['name']} uses {share * 100:.0f}% of the CPU time that workloads use on this node. Look there "
                    "first when the node gets busy, and keep latency-sensitive services on other nodes.",
                    "refs": [u["ref"] for u in used],
                }
            )
