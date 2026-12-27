from __future__ import annotations

from collections import defaultdict
from typing import Any

from app.llm.base import LLMTask, T
from app.models.domain import LLMUsage


class MockProvider:
    """Deterministic stand-in that rephrases the payload. It makes no network calls."""

    name = "mock"
    model = "deterministic"

    async def generate(self, task: LLMTask, schema: type[T]) -> tuple[T, LLMUsage]:
        payload = task.payload
        data: dict[str, Any]
        if task.name == "report_narrative":
            data = {
                "executive_summary": payload["deterministic_summary"],
                "key_risks": [
                    f["title"] for f in payload["findings"] if f["priority"] in ("critical", "high")
                ][:5],
            }
        elif task.name == "connectivity_check":
            data = {"ok": True}
        else:
            data = {
                "summary": payload["deterministic_summary"],
                "hypotheses": self._hypotheses(payload["findings"]),
            }
        return schema.model_validate(data), LLMUsage(
            provider=self.name, model=self.model, calls=1, cost_usd=0.0
        )

    @staticmethod
    def _hypotheses(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for finding in findings:
            if finding["priority"] in ("critical", "high", "medium"):
                grouped[finding["resource"]].append(finding)
        return [
            {
                "statement": f"The findings on {resource} were observed in the same window and may share a cause. "
                "Timing alone does not establish which came first.",
                "evidence_refs": sorted({ref for f in items for ref in f["evidence_refs"]}),
            }
            for resource, items in sorted(grouped.items())
            if len(items) > 1
        ]

    async def aclose(self) -> None:
        return None
