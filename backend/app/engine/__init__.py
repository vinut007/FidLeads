"""Reusable processing engine.

Lifecycle: create job -> split into batches -> queue tasks -> execute ->
collect -> merge -> report -> download.

Every tool in FIDLEADS is a pipeline of registered *operations*, so a
user can run many fixes in one shot (e.g. mojibake + accents + invisible
characters) via a single job.
"""
from app.engine.pipeline import Pipeline, PipelineResult, build_pipeline
from app.engine.registry import OPERATION_REGISTRY, get_operation, register_operation

__all__ = [
    "OPERATION_REGISTRY",
    "Pipeline",
    "PipelineResult",
    "build_pipeline",
    "get_operation",
    "register_operation",
]
