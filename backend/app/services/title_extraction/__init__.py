"""LinkedIn-format job title extraction (ported from the Titles pipeline).

Reference implementation: `C:\\Users\\vinut\\Downloads\\Titles`
(`run_single_file.py` orchestrating `full_rules_run.py`,
`skills_extract.py`, `department_classify.py`), kept faithful but split
into importable modules with no file I/O and no hard model dependency:

- `rules`        — literal title-span extraction, C-suite expansion, junk
                   stripping (pure regex/stdlib)
- `skills`       — skill phrases from the non-title segments (built-in
                   lexicon + generated ESCO lexicon)
- `departments`  — 32-department ordered rules + context correction
- `scoring`      — O*NET nearest-title similarity (0.75/0.60 status bands)
                   and the embedding department fallback; optional, degrades
                   to rules-only when the local model/data are unavailable
- `lexicon`      — generated ESCO skill phrases (data)
"""
from __future__ import annotations

from app.services.title_extraction.departments import (
    DEPARTMENTS,
    apply_context,
    rule_dept,
)
from app.services.title_extraction.rules import extract
from app.services.title_extraction.scoring import (
    department,
    diagnostics,
    similarity,
    status_of,
)
from app.services.title_extraction.skills import extract_skills


def extract_title(raw: object) -> str:
    """First primary title found in a raw headline ('' when none)."""
    return (extract(str(raw or "")) or [""])[0]


__all__ = [
    "DEPARTMENTS",
    "department",
    "diagnostics",
    "apply_context",
    "extract",
    "extract_skills",
    "extract_title",
    "rule_dept",
    "similarity",
    "status_of",
]
