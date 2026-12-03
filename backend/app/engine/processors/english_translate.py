"""English Translation processor (Phase 3 · Text Intelligence).

One record in -> the same record out with an English translation added.

Inherits the keyless Edge/clients5 Google Translate engine from the VModel
project (`app/services/translation/edge_translate.py`): per-record source
language auto-detection, batched HTTP requests, a retry with a guessed
explicit source for texts Google echoed back untranslated, and never-wipe
semantics — a failed translation keeps the original text.

Two entry points:

- `process_english_translate(row, config)` — the registered per-row
  processor (fallback, one record at a time).
- `process_batch(rows, config)` — attached to the processor so the engine
  can hand over a whole task payload at once. Translation is HTTP-bound,
  so batching is the difference between one request per record and a few
  requests per task.
"""
from __future__ import annotations

import logging
from typing import Any

from app.engine.processors import register_processor
from app.services.translation import edge_translate

logger = logging.getLogger(__name__)

OUTPUT_COLUMNS = ("Status",)

# Status values are factual, not guessed: `unchanged` means the output
# equals the input (already English, or Google had nothing to say).
STATUS_TRANSLATED = "translated"
STATUS_UNCHANGED = "unchanged"
STATUS_FAILED = "failed"


def _translate_rows(rows: list[dict[str, Any]], config: dict[str, Any]) -> list[dict[str, Any]]:
    """Translate every row's text to English; returns one output per input.

    The English text overwrites the input column in place (no separate
    output column); only Status is added next to it."""
    input_column = config.get("input_column") or "value"

    texts = [str(row.get(input_column) or "") for row in rows]
    try:
        # source is auto-detected per text; target is always English.
        results = edge_translate.translate_batch(texts, target="en")
    except Exception:  # noqa: BLE001 - never let one batch kill the task
        logger.exception("translation batch failed")
        results = [{"text": t, "ok": False} for t in texts]

    # translate_batch guarantees one result per input, but be defensive:
    # a short/long result list must not drop or invent records.
    if len(results) != len(texts):
        logger.error(
            "translation returned %d results for %d texts", len(results), len(texts)
        )
        results = (results + [{"text": "", "ok": False}] * len(texts))[: len(texts)]

    out: list[dict[str, Any]] = []
    for row, source_text, result in zip(rows, texts, results):
        new_row = dict(row)
        translated = str(result.get("text") or "")
        ok = bool(result.get("ok"))

        if not source_text.strip():
            new_row[input_column] = ""
            new_row["Status"] = ""
        elif not ok or not translated.strip():
            # Keep the original — a failed row must never be wiped.
            new_row[input_column] = source_text
            new_row["Status"] = STATUS_FAILED
        elif translated.strip().casefold() == source_text.strip().casefold():
            new_row[input_column] = translated
            new_row["Status"] = STATUS_UNCHANGED
        else:
            new_row[input_column] = translated
            new_row["Status"] = STATUS_TRANSLATED

        out.append(new_row)
    return out


def process_batch(rows: list[dict[str, Any]], config: dict[str, Any]) -> list[dict[str, Any]]:
    """Whole-task entry point (see module docstring)."""
    return _translate_rows(rows, config)


@register_processor("english_translate")
def process_english_translate(row: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """One record = one text to translate into English."""
    return _translate_rows([row], config)[0]


# The engine looks for this attribute to batch a whole task payload.
process_english_translate.process_batch = process_batch  # type: ignore[attr-defined]
