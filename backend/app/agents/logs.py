from __future__ import annotations

from datetime import datetime

from app.agents.base import Agent, AgentContext, describe_findings, make_finding
from app.models.domain import AgentName, AgentOutput, Category, Finding, Hypothesis, Priority

_SYMPTOMS: dict[str, tuple[Category, str, str, str]] = {
    "application_error": (
        Category.RELIABILITY,
        "Application errors",
        "Some operations did not finish as intended.",
        "Start with the most frequent message template and trace it to the code path that logs it.",
    ),
    "timeout": (
        Category.PERFORMANCE,
        "Timeouts",
        "Callers gave up waiting, so users saw failures or long delays.",
        "Compare the timeout setting with the actual latency of the operation, and find what made it slow.",
    ),
    "dependency_failure": (
        Category.RELIABILITY,
        "Dependency failures",
        "The service could not reach something it needs.",
        "Check the health of the dependency at these times, and add retries with backoff if they are missing.",
    ),
    "resource_exhaustion": (
        Category.CAPACITY,
        "Resource exhaustion messages",
        "The service ran out of memory, queue space or connections.",
        "Compare the named resource with its limit, then raise the limit or reduce demand.",
    ),
    "crash": (
        Category.RELIABILITY,
        "Crashes",
        "Work in progress is lost on each crash.",
        "Collect the stack trace from the first crash in the window and fix that error first.",
    ),
    "deployment_failure": (
        Category.AVAILABILITY,
        "Deployment failures",
        "The intended version may not be running.",
        "Check the image reference, registry access and migration output, and roll back if needed.",
    ),
}
_SERIOUS = {"resource_exhaustion", "crash", "deployment_failure"}


class LogsAgent(Agent):
    name = AgentName.LOGS
    title = "Logs Analysis Agent"
    focus = "errors, timeouts, dependency failures and crashes reported in application logs"

    def applies(self, ctx: AgentContext) -> str | None:
        if ctx.of_kind("log_summary") or {"elasticsearch", "splunk"} & ctx.sources:
            return None
        return "No log source is connected."

    def analyze(self, ctx: AgentContext) -> AgentOutput:
        findings: list[Finding] = []
        spans: dict[str, list[tuple[str, datetime, datetime, str]]] = {}
        logs = ctx.of_kind("log_summary")
        for item in logs:
            for symptom, seen in item.data["symptoms"].items():
                category, label, impact, action = _SYMPTOMS[symptom]
                priority = ctx.policy.log_errors_per_minute.classify(seen["per_minute"])
                if priority is None:
                    priority = Priority.MEDIUM if symptom in _SERIOUS else Priority.LOW
                templates = [t for t in item.data["templates"] if t["symptom"] == symptom][:3]
                findings.append(
                    make_finding(
                        self.name,
                        f"log_{symptom}",
                        category,
                        priority,
                        item.resource,
                        [item],
                        title=f"{label} in {item.component} logs",
                        description=f"{seen['count']} matching log lines from {item.component} "
                        f"({seen['per_minute']:.2f} per minute over the window).",
                        impact=impact,
                        action=action,
                        facts=[f"Seen {t['count']} times: {t['template']}" for t in templates],
                        confidence=0.6 if symptom == "application_error" else 0.75,
                    )
                )
                spans.setdefault(symptom, []).append(
                    (
                        item.component,
                        datetime.fromisoformat(seen["first_seen"]),
                        datetime.fromisoformat(seen["last_seen"]),
                        item.ref,
                    )
                )
        hypotheses = []
        related = [
            s
            for name in ("timeout", "dependency_failure", "resource_exhaustion", "crash")
            for s in spans.get(name, [])
        ]
        services = sorted({s[0] for s in related})
        if len(services) > 1 and max(s[1] for s in related) <= min(s[2] for s in related):
            hypotheses.append(
                Hypothesis(
                    statement=f"Problems were logged by {', '.join(services)} during overlapping periods, "
                    "so they may belong to one incident.",
                    evidence_refs=sorted({s[3] for s in related}),
                )
            )
        lines = sum(i.data["records"] for i in logs)
        return AgentOutput(
            agent=self.name,
            summary=describe_findings(findings, "No error patterns were found in the collected logs."),
            findings=findings,
            hypotheses=hypotheses,
            missing_data=[
                f"Logs of {i.component}: the result limit was reached, so counts are lower bounds."
                for i in logs
                if i.data["truncated"]
            ],
            highlights={"lines_analyzed": lines, "services": sorted(i.component for i in logs)},
        )
