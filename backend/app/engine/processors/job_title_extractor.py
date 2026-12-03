"""LinkedIn Job Title Extractor processor (Phase 4 · Job Intelligence).

Port of the reference Titles pipeline (`run_single_file.py`): one raw
LinkedIn-format headline in -> one enriched row out with

- `Primary Title` — literal title span from the headline (rules; C-suite
  abbreviations expanded, junk/URLs/emails stripped)
- `Skills`        — skill phrases listed outside the title segment
                    (built-in + ESCO lexicons)
- `Department`    — one of 32 departments (regex rules first, O*NET
                    embedding nearest-neighbour fallback)
- `Similarity`    — cosine similarity to the nearest O*NET title
- `Status`        — title >= 0.75, review >= 0.60, else noise

The regex stages always run. Similarity/Status and the department NN
fallback engage only when the local model and O*NET data files are
present — otherwise those columns stay empty, never fabricated.
"""
from __future__ import annotations

import logging
from typing import Any

from app.engine.processors import register_processor
from app.services.title_extraction import scoring
from app.services.title_extraction.departments import apply_context, rule_dept
from app.services.title_extraction.rules import extract
from app.services.title_extraction.skills import extract_skills

logger = logging.getLogger(__name__)

OUTPUT_COLUMNS = ("Primary Title", "Skills", "Department", "Similarity", "Status")


@register_processor("job_title_extractor")
def process_job_title(row: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """One record = one raw headline/position string."""
    input_column = config.get("input_column") or "value"
    raw = str(row.get(input_column) or "")
    want_skills = bool(config.get("extract_skills", True))
    want_score = bool(config.get("score_similarity", True))

    out = dict(row)
    if not raw.strip():
        out.update({col: "" for col in OUTPUT_COLUMNS})
        return out

    try:
        title = (extract(raw) or [""])[0]
        skills = extract_skills(raw, title) if want_skills else ""

        dept: Any = ""
        sim: Any = ""
        status = ""
        if title:
            if want_score:
                dept, _conf = scoring.department(title, raw)
                sim_f = scoring.similarity(title)
                if sim_f is not None:
                    sim = round(float(sim_f), 4)
                status = scoring.status_of(sim_f)
            else:
                dept = apply_context(rule_dept(title) or "", raw)

        out.update(
            {
                "Primary Title": title,
                "Skills": skills,
                "Department": dept,
                "Similarity": sim,
                "Status": status,
            }
        )
    except Exception as exc:  # noqa: BLE001 - isolate one record
        logger.exception("job title extraction failed")
        out.update({col: "" for col in OUTPUT_COLUMNS})
        out["Status"] = f"ERROR: {type(exc).__name__}"
    return out
