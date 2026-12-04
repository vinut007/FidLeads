"""email-intelligence processor: 10-layer email verification."""
from __future__ import annotations

from typing import Any

from app.engine.processors import register_processor
from app.services.email_verify import verify_email

LAYER_KEYS = (
    "1_syntax", "2_domain_exists", "3_dns_ok", "4_mx_ok", "5_smtp_ok",
    "6_disposable", "7_role_based", "8_catch_all", "9_spam_trap",
    "10_actual_verification",
)


@register_processor("email_verify")
def process_email_verify(row: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """One record in -> same record out + `ev_*` verification columns."""
    input_column = config.get("input_column") or "value"
    allow_smtp = bool(config.get("smtp_check", True))
    raw = str(row.get(input_column) or "").strip()

    result = verify_email(raw, allow_smtp=allow_smtp)
    new_row = dict(row)
    layers = result["layers"]
    for key in LAYER_KEYS:
        status = layers[key]["status"]
        detail = layers[key].get("detail", "")
        new_row[f"ev_{key}"] = status if not detail else f"{status}: {detail}"
    new_row["ev_layers_passed"] = result["layers_passed"]
    new_row["ev_layers_total"] = result["layers_total"]
    # One glanceable cell: "6/10 pass · 3 unknown · 1 not_supported".
    # The host cannot test SMTP (Render Free blocks 25/465/587), so a
    # valid address tops out at 6 passes here — that is not a failure.
    new_row["ev_layers_summary"] = (
        f"{result['layers_passed']}/{result['layers_total']} pass"
        f" · {result['layers_unknown']} unknown"
        f" · {result['layers_not_supported']} not_supported"
    )
    new_row["ev_verdict"] = result["verdict"]
    new_row["ev_domain"] = result["domain"]
    return new_row
