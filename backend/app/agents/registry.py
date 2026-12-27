from __future__ import annotations

from app.agents.base import Agent
from app.agents.blueprint import BlueprintAgent
from app.agents.kubernetes_ops import KubernetesAgent
from app.agents.logs import LogsAgent
from app.agents.metrics import MetricsAgent
from app.agents.network import NetworkAgent
from app.agents.reliability import ReliabilityAgent
from app.agents.workload import WorkloadAgent
from app.models.domain import AgentName

AGENTS: dict[AgentName, Agent] = {
    a.name: a
    for a in (
        BlueprintAgent(),
        KubernetesAgent(),
        MetricsAgent(),
        NetworkAgent(),
        LogsAgent(),
        ReliabilityAgent(),
        WorkloadAgent(),
    )
}
