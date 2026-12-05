"""Processor registry for the processing engine.

A *processor* handles one whole record at a time and may return
several output columns (e.g. fetch a website URL and emit emails,
phones and social links). Tools whose work is a pure value→value
transformation use the operation *pipeline* instead; tools whose work
involves I/O or multi-field output declare a processor.

Processors register via module import side-effect, exactly like
operations — see `web_contacts`.
"""
from __future__ import annotations

from typing import Any, Callable

# row -> output row (dict), or a list of output rows (one input record
# expands into several, e.g. one location -> many business listings).
# Config is the job's config dict.
ProcessorFunc = Callable[
    [dict[str, Any], dict[str, Any]], "dict[str, Any] | list[dict[str, Any]]"
]

PROCESSOR_REGISTRY: dict[str, ProcessorFunc] = {}


def register_processor(name: str) -> Callable[[ProcessorFunc], ProcessorFunc]:
    """Decorator registering a whole-row processor function."""

    def wrapper(func: ProcessorFunc) -> ProcessorFunc:
        PROCESSOR_REGISTRY[name] = func
        return func

    return wrapper


def get_processor(name: str) -> ProcessorFunc:
    if name not in PROCESSOR_REGISTRY:
        raise KeyError(f"Unknown processor: {name}")
    return PROCESSOR_REGISTRY[name]


# Importing the package registers every built-in processor.
from app.engine.processors import bing_business_finder  # noqa: E402,F401  (side effect)
from app.engine.processors import careers_page_finder  # noqa: E402,F401  (side effect)
from app.engine.processors import company_url_finder  # noqa: E402,F401  (side effect)
from app.engine.processors import email_verify  # noqa: E402,F401  (side effect)
from app.engine.processors import english_translate  # noqa: E402,F401  (side effect)
from app.engine.processors import job_title_extractor  # noqa: E402,F401  (side effect)
from app.engine.processors import lead_discovery  # noqa: E402,F401  (side effect)
from app.engine.processors import linkedin_jobs  # noqa: E402,F401  (side effect)
from app.engine.processors import stock_prices  # noqa: E402,F401  (side effect)
from app.engine.processors import web_contacts  # noqa: E402,F401  (side effect)

__all__ = [
    "PROCESSOR_REGISTRY",
    "get_processor",
    "register_processor",
]
