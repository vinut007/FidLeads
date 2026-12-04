"""Global stock price finder: one ticker/company -> one quote row."""
from __future__ import annotations

from typing import Any

from app.engine.processors import register_processor
from app.services import stock_prices


def _settings(config: dict[str, Any]) -> tuple[str, bool]:
    return (
        config.get("input_column") or "symbol",
        bool(config.get("resolve_names", True)),
    )


@register_processor("stock_price")
def process_stock_price(
    row: dict[str, Any], config: dict[str, Any]
) -> dict[str, Any]:
    """One record = one ticker (or company name). Keeps the input column."""
    input_column, resolve_names = _settings(config)
    result = stock_prices.lookup_one(
        row.get(input_column), resolve_names=resolve_names
    )
    new_row = dict(row)
    new_row.update(result)
    return new_row


def process_batch(
    rows: list[dict[str, Any]], config: dict[str, Any]
) -> list[dict[str, Any]]:
    """Batch entry point: one Yahoo call for the whole batch, then fallbacks.

    The engine hands us up to ``batch_size`` rows; quoting them together cuts
    the number of HTTP requests by ~50x compared with one call per ticker.
    """
    input_column, resolve_names = _settings(config)
    results = stock_prices.lookup_many(
        [row.get(input_column) for row in rows], resolve_names=resolve_names
    )
    out: list[dict[str, Any]] = []
    for row, result in zip(rows, results):
        new_row = dict(row)
        new_row.update(result)
        out.append(new_row)
    return out


# The engine looks for this attribute to batch a whole task payload.
process_stock_price.process_batch = process_batch  # type: ignore[attr-defined]
