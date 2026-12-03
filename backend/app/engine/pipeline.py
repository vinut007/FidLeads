"""Pipeline composition: run a list of operations over one value."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.engine.registry import get_operation


@dataclass
class StepOutcome:
    operation: str
    changed: bool
    note: str | None = None


@dataclass
class PipelineResult:
    value: Any
    steps: list[StepOutcome] = field(default_factory=list)
    quality_before: float = 100.0
    quality_after: float = 100.0
    recommendations: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return any(s.changed for s in self.steps)


class Pipeline:
    def __init__(self, steps: list[dict]):
        """steps: [{"op": "text.fix_mojibake", "config": {...}}, ...]"""
        self.steps = steps

    def run(self, value: Any) -> PipelineResult:
        from app.engine.operations.text import text_quality_score

        quality_before = text_quality_score(value) if isinstance(value, str) else 100.0
        result = PipelineResult(value=value, quality_before=quality_before)
        current = value
        for step in self.steps:
            op = get_operation(step["op"])
            before = current
            current = op.run(current, step.get("config"))
            note = None
            if isinstance(before, str) and isinstance(current, str) and before != current:
                note = f"{op.name}: {len(before)} -> {len(current)} chars"
            result.steps.append(
                StepOutcome(operation=op.id, changed=before != current, note=note)
            )
        result.value = current
        if isinstance(current, str):
            result.quality_after = text_quality_score(current)
        if result.quality_after < 80:
            result.recommendations.append(
                "Quality score is below 80 — inspect remaining non-ASCII or control characters."
            )
        if result.quality_before - result.quality_after > 5:
            result.recommendations.append(
                "A cleaning step reduced the quality score; consider disabling it for this dataset."
            )
        return result


def build_pipeline(operation_ids: list[str], configs: dict[str, dict] | None = None) -> Pipeline:
    configs = configs or {}
    steps = [{"op": op_id, "config": configs.get(op_id, {})} for op_id in operation_ids]
    return Pipeline(steps)
