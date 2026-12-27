from __future__ import annotations

from app.agents.base import Agent, AgentContext, describe_findings, make_finding
from app.models.domain import (
    AgentName,
    AgentOutput,
    BlueprintComponent,
    Category,
    EvidenceItem,
    Finding,
    Priority,
)


def mutable_tag(image: str | None) -> bool:
    if not image or "@sha256:" in image or "$" in image:
        return False
    tail = image.rsplit("/", 1)[-1]
    return ":" not in tail or tail.endswith(":latest")


def running(ctx: AgentContext, declared: BlueprintComponent) -> EvidenceItem | None:
    """The live workload that a blueprint component describes, if a connection saw it."""
    return next(
        (
            w
            for w in ctx.of_kind("workload")
            if w.component == declared.name
            and (not declared.namespace or declared.namespace == w.data["namespace"])
        ),
        None,
    )


class BlueprintAgent(Agent):
    name = AgentName.BLUEPRINT
    title = "Blueprint Analysis Agent"
    focus = "what the uploaded files declare about resources, availability, scaling and dependencies"

    def applies(self, ctx: AgentContext) -> str | None:
        return None if ctx.blueprint.documents else "No blueprint was selected for this scan."

    def analyze(self, ctx: AgentContext) -> AgentOutput:
        by_ref = {e.ref: e for e in ctx.evidence}
        findings: list[Finding] = []
        for component in ctx.blueprint.workloads():
            evidence = [by_ref[component.evidence_ref]] if component.evidence_ref in by_ref else []
            live = running(ctx, component)
            if evidence and component.containers and component.kind != "HelmValues":
                findings += self._containers(component, evidence, live)
            if evidence and component.replicas == 1 and not (live and live.data["desired"] > 1):
                dependents = ctx.dependents_of(component.name)
                if dependents:
                    findings.append(
                        make_finding(
                            self.name,
                            "single_instance",
                            Category.AVAILABILITY,
                            Priority.MEDIUM,
                            component.name,
                            evidence,
                            title=f"{component.name} is a single instance that others depend on",
                            description=f"{component.source} declares one replica of {component.name}, and "
                            f"{', '.join(dependents)} depend{'s' if len(dependents) == 1 else ''} on it.",
                            impact="A restart or node failure interrupts every dependent service until the instance returns.",
                            action=f"Run at least two replicas of {component.name}, or document the accepted downtime if it "
                            "cannot be replicated.",
                            facts=["Declared replicas: 1.", f"Declared dependents: {', '.join(dependents)}."],
                            confidence=0.85,
                        )
                    )
        names = {c.name for c in ctx.blueprint.components}
        external = sorted({e.target for e in ctx.blueprint.edges} - names)
        workloads = ctx.blueprint.workloads()
        nothing = (
            f"{len(workloads)} declared workloads were read and no configuration gaps were found."
            if workloads
            else "No workloads could be read from the selected files."
        )
        return AgentOutput(
            agent=self.name,
            summary=describe_findings(findings, nothing),
            findings=findings,
            missing_data=list(ctx.blueprint.warnings),
            highlights={
                "documents": len(ctx.blueprint.documents),
                "workloads": len(workloads),
                "services": sum(c.role == "service" for c in ctx.blueprint.components),
                "relationships": len(ctx.blueprint.edges),
                "autoscaled": sum(c.autoscaling is not None for c in workloads),
                "undeclared_dependencies": external,
            },
        )

    def _containers(
        self, component: BlueprintComponent, evidence: list[EvidenceItem], live: EvidenceItem | None
    ) -> list[Finding]:
        """Gaps in the file. Those already closed in the running workload are left to the comparison of both, because
        reporting the workload as unprotected would be wrong."""
        findings = []
        actual = {c["name"]: c for c in live.data["containers"]} if live else {}

        def closed(name: str, *settings: str) -> bool:
            return name in actual and all(actual[name][s] for s in settings)

        no_limits = [
            c.name
            for c in component.containers
            if (c.memory_limit is None or c.cpu_limit is None)
            and not closed(c.name, "cpu_limit", "memory_limit")
        ]
        no_probes = [
            c.name
            for c in component.containers
            if (c.readiness_probe is False or c.liveness_probe is False)
            and not closed(c.name, "readiness_probe", "liveness_probe")
        ]
        mutable = [
            c.image
            for c in component.containers
            if c.image
            and mutable_tag(c.image)
            and not (closed(c.name, "image") and not mutable_tag(actual[c.name]["image"]))
        ]
        batch = component.kind in ("Job", "CronJob")
        if no_limits:
            findings.append(limits_finding(self.name, component.name, no_limits, evidence, "declares"))
        if no_probes and not batch:
            findings.append(probes_finding(self.name, component.name, no_probes, evidence, "declares"))
        if mutable:
            findings.append(
                make_finding(
                    self.name,
                    "mutable_image_tag",
                    Category.CONFIGURATION,
                    Priority.LOW,
                    component.name,
                    evidence,
                    title=f"{component.name} uses an image tag that can change",
                    description=f"{component.source} references {', '.join(map(str, mutable))} without a fixed version.",
                    impact="Two instances can run different code, and a rollback may not restore the previous version.",
                    action="Pin the image to a version tag or digest.",
                    facts=[f"Declared image: {image}." for image in mutable],
                    confidence=0.95,
                )
            )
        return findings


def limits_finding(
    agent: AgentName, name: str, containers: list[str], evidence: list[EvidenceItem], verb: str
) -> Finding:
    return make_finding(
        agent,
        "missing_limits",
        Category.CONFIGURATION,
        Priority.LOW,
        name,
        evidence,
        title=f"{name} has no complete resource limits",
        description=f"{name} {verb} no CPU or memory limit for: {', '.join(containers)}.",
        impact="One busy instance can take resources from its neighbours, and saturation cannot be measured against a limit.",
        action="Set CPU and memory requests and limits from observed usage, then review them after a week.",
        facts=[f"Containers without a complete limit: {', '.join(containers)}."],
        confidence=0.95,
    )


def probes_finding(
    agent: AgentName, name: str, containers: list[str], evidence: list[EvidenceItem], verb: str
) -> Finding:
    return make_finding(
        agent,
        "missing_probes",
        Category.RELIABILITY,
        Priority.LOW,
        name,
        evidence,
        title=f"{name} is missing health checks",
        description=f"{name} {verb} no complete health checks for: {', '.join(containers)}.",
        impact="Traffic can reach an instance that is not ready, and a hung process may not be restarted.",
        action="Add a readiness check for traffic and a liveness check for recovery.",
        facts=[f"Containers without complete health checks: {', '.join(containers)}."],
        confidence=0.95,
    )
