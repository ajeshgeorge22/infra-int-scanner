from helpers import RecordingSink, item, scan_request, series, workload

from app.llm.mock import MockProvider
from app.models.domain import ConnectionKind
from app.models.policy import AnalysisPolicy
from app.orchestration.graph import Supervisor
from app.orchestration.nodes import node_statistics
from app.services.markdown import render_markdown

STATE = {
    "conditions": {"Ready": "True", "DiskPressure": "True"},
    "allocatable_cpu": 4.0,
    "allocatable_memory": 8.0 * 2**30,
    "requested_cpu": 2.0,
    "requested_memory": 1.0 * 2**30,
    "requests_scope": ["demo"],
    "usage": None,
    "unschedulable": True,
    "kubelet": "v1",
    "addresses": ["10.0.0.5"],
    "roles": ["worker"],
}


def by_name(evidence):
    return {n["name"]: n for n in node_statistics(evidence, [], {}, AnalysisPolicy())}


def on(metric, component, node, *values):
    entry = series(metric, component, *values, labels={"service": component, "node": node})
    entry.unit = "cores" if metric.startswith("cpu") else "bytes"
    return entry


def cpu(node, *values):
    entry = series("node_cpu_utilization", f"node/{node}", *values)
    return entry.model_copy(update={"unit": "ratio", "title": f"Node CPU utilization for {node}"})


def test_exporter_address_and_kubernetes_name_are_one_node() -> None:
    nodes = by_name([item("node", "node/n1", STATE), cpu("10.0.0.5:9100", 0.2, 0.6)])
    assert list(nodes) == ["n1"]
    node = nodes["n1"]
    assert node["status"] == "ready" and node["problems"] == ["DiskPressure", "Unschedulable"]
    assert node["capacity"]["cpu"]["ratio"] == 0.5
    stats = node["metrics"][0]["stats"]
    assert (stats["min"], stats["max"], stats["text"]["max"]) == (0.2, 0.6, "60.0%")
    assert abs(stats["avg"] - 0.4) < 1e-9 and node["metrics"][0]["threshold"] == 0.75
    assert "memory use" in node["notes"][-1] or any("memory use" in n for n in node["notes"])


def test_node_without_kubernetes_says_what_is_unknown() -> None:
    node = by_name([cpu("host", 0.2)])["host"]
    assert node["status"] == "unknown" and node["capacity"] is None and node["workloads"] == []
    assert any("No Kubernetes connection" in n for n in node["notes"])


def test_workload_use_is_split_by_node_and_never_guessed() -> None:
    pods = [
        {"name": "a", "phase": "Running", "node": "n1", "restarts": 1},
        {"name": "b", "phase": "Running", "node": "n2", "restarts": 0},
    ]
    evidence = [
        item("node", "node/n1", STATE),
        item("node", "node/n2", {**STATE, "addresses": []}),
        workload("api", pods=pods),
        workload("web", pods=[{**pods[0], "name": "c"}]),
        on("cpu_usage_by_node", "api", "n1", 0.3),
        on("memory_usage_by_node", "api", "n1", 100.0),
    ]
    nodes = by_name(evidence)
    api, web = nodes["n1"]["workloads"]
    assert (api["name"], api["cpu"]["avg"], api["pods_elsewhere"]) == ("api", 0.3, 1)
    assert [p["name"] for p in api["pods"]] == ["a"]
    assert web["cpu"] is None  # Placed here, but not measured.
    assert nodes["n2"]["workloads"][0]["cpu"] is None
    assert nodes["n1"]["advice"] == []  # Incomplete figures give no advice about requests.


def test_heaviest_workload_is_named_on_a_busy_node() -> None:
    pods = [{"name": "a", "phase": "Running", "node": "n1", "restarts": 0}]

    def texts(heavy):
        evidence = [
            item("node", "node/n1", STATE),
            workload("model", pods=pods),
            workload("web", pods=pods),
            on("cpu_usage_by_node", "model", "n1", heavy),
            on("cpu_usage_by_node", "web", "n1", heavy / 9),
        ]
        return " ".join(a["text"] for a in by_name(evidence)["n1"]["advice"])

    assert "model uses 90% of the CPU time" in texts(1.8)
    assert "CPU time" not in texts(0.09)


def test_advice_compares_reserved_with_used() -> None:
    pods = [{"name": "a", "phase": "Running", "node": "n1", "restarts": 0}]

    def advice(peak):
        evidence = [
            item("node", "node/n1", STATE),
            workload("api", pods=pods),
            on("cpu_usage_by_node", "api", "n1", 0.1, peak),
        ]
        return " ".join(a["text"] for a in by_name(evidence)["n1"]["advice"])

    assert "Lower requests would free capacity" in advice(0.4) and "400" not in advice(0.4)
    assert "Raise the requests" in advice(2.5)
    assert advice(1.5) == ""


async def test_nodes_of_a_scan(fixture_server) -> None:
    fixture_server.scenario = "degraded"
    state = await Supervisor(RecordingSink(), MockProvider()).run({"request": scan_request(fixture_server)})
    nodes = {n["name"]: n for n in state["report"]["nodes"]}
    assert set(nodes) == {"demo-node-1", "demo-node-2"}  # One of them is scraped by address.
    first, second = nodes["demo-node-1"], nodes["demo-node-2"]
    assert {w["name"] for w in second["workloads"]} == {"chat-gateway", "inference-engine", "vector-store"}
    assert first["workloads"][0]["name"] == "inference-engine" and first["workloads"][0]["cpu"]["max"] > 0.3
    raised = {f["issue"] for f in state["report"]["findings"] if f["id"] in first["findings"]}
    assert "node_cpu_high" in raised and second["findings"] == []
    markdown = render_markdown(state["report"])
    assert "### Node demo-node-1" in markdown and "Workload on this node" in markdown

    only_metrics = scan_request(fixture_server, (ConnectionKind.PROMETHEUS,))
    state = await Supervisor(RecordingSink(), MockProvider()).run({"request": only_metrics})
    assert {n["status"] for n in state["report"]["nodes"]} == {"unknown"}
