"""Operation registry.

An *operation* is a single, independently testable transformation
(fix mojibake, normalize accents, remove emoji, validate email, ...).
Tools and workflows compose them into pipelines.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class OperationSpec:
    id: str
    name: str
    module: str
    description: str
    func: Callable[[Any, dict], Any]
    default_config: dict = field(default_factory=dict)
    cost_per_record: int = 0

    def run(self, value: Any, config: dict | None = None) -> Any:
        merged = {**self.default_config, **(config or {})}
        return self.func(value, merged)


OPERATION_REGISTRY: dict[str, OperationSpec] = {}


def register_operation(
    op_id: str,
    *,
    name: str,
    module: str,
    description: str,
    default_config: dict | None = None,
    cost_per_record: int = 0,
) -> Callable:
    """Decorator registering a transformation function as an operation."""

    def wrapper(func: Callable) -> Callable:
        OPERATION_REGISTRY[op_id] = OperationSpec(
            id=op_id,
            name=name,
            module=module,
            description=description,
            func=func,
            default_config=default_config or {},
            cost_per_record=cost_per_record,
        )
        return func

    return wrapper


def get_operation(op_id: str) -> OperationSpec:
    if op_id not in OPERATION_REGISTRY:
        raise KeyError(f"Unknown operation: {op_id}")
    return OPERATION_REGISTRY[op_id]
