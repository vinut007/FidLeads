"""LinkedIn Job Finder: company/title/location -> live LinkedIn postings.

Ported from the reference repo
`vinut007/Linkedin-Job-Scrapper-By-Company-Name` (`scraper_20_merged.py`),
adapted for FIDLEADS:

* one input record = one LinkedIn search (company, optional title,
  optional location);
* one matched posting = one output row, so a 10-company list can expand
  into hundreds of jobs;
* billing is per submitted search (`bill_per_input`), not per returned
  job;
* the public guest endpoint is throttled through a single global gate,
  and a 429 is reported as ``RATE LIMITED`` — never as an invented job.

Text lines accept ``company | title | location`` for convenience, so a
single pasted line can carry all three search fields.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from itertools import repeat
from typing import Any

from app.engine.processors import register_processor
from app.services import linkedin_jobs

LINKEDIN_BATCH_WORKERS = 4

# Columns every output row carries, even when a search fails, so the CSV
# header is stable across a mixed batch.
_OUTPUT_COLUMNS = (
    "search_company",
    "search_title",
    "search_location",
    "job_title",
    "company_name",
    "job_location",
    "posted_date",
    "posted_text",
    "job_id",
    "job_url",
    "match_percentage",
    "detail_status",
    "seniority_level",
    "employment_type",
    "job_function",
    "industries",
    "skills",
    "job_description",
    "education",
    "salary",
    "currency",
    "min_salary",
    "max_salary",
    "experience_min",
    "experience_max",
    "status",
    "note",
    "source",
)


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _split_query(raw: str) -> tuple[str, str, str]:
    """``Company | Title | Location`` -> three fields (reference CSV shape)."""
    if "|" not in raw:
        return raw, "", ""
    parts = [part.strip() for part in raw.split("|")]
    return (
        parts[0] if parts else "",
        parts[1] if len(parts) > 1 else "",
        parts[2] if len(parts) > 2 else "",
    )


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _clamp_float(value: Any, default: float, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _status_row(
    row: dict[str, Any],
    company: str,
    title: str,
    location: str,
    status: str,
    note: str,
) -> dict[str, Any]:
    out = dict(row)
    out.update({column: "" for column in _OUTPUT_COLUMNS})
    out.update(
        {
            "search_company": company,
            "search_title": title,
            "search_location": location,
            "status": status,
            "note": note,
            "source": linkedin_jobs.SOURCE,
        }
    )
    return out


@register_processor("linkedin_jobs")
def process_linkedin_jobs(
    row: dict[str, Any], config: dict[str, Any]
) -> dict[str, Any] | list[dict[str, Any]]:
    """One record = one LinkedIn search; returns one row per posting."""
    company_column = config.get("input_column") or "company"
    title_column = config.get("title_column") or "title"
    location_column = config.get("location_column") or "location"

    raw_company = _clean(row.get(company_column))
    title = _clean(row.get(title_column))
    location = _clean(row.get(location_column))
    if "|" in raw_company and not title and not location:
        raw_company, title, location = _split_query(raw_company)

    title = title or _clean(config.get("default_title"))
    location = location or _clean(config.get("default_location"))

    if not raw_company and not title:
        return [
            _status_row(
                row,
                raw_company,
                title,
                location,
                linkedin_jobs.STATUS_NO_QUERY,
                "Provide a company name or a job title.",
            )
        ]

    try:
        jobs, status, note = linkedin_jobs.search_jobs(
            company=raw_company,
            title=title,
            location=location,
            max_jobs=_clamp_int(config.get("max_jobs"), 25, 1, 100),
            match_company=bool(config.get("match_company", True)),
            company_threshold=_clamp_float(
                config.get("company_threshold"), 80.0, 0.0, 100.0
            ),
            posted_within=_clamp_int(config.get("posted_within"), 0, 0, 365),
            remote_only=bool(config.get("remote_only", False)),
            fetch_details=bool(config.get("fetch_details", False)),
        )
    except Exception as exc:  # noqa: BLE001 - isolate one search
        return [
            _status_row(
                row,
                raw_company,
                title,
                location,
                f"{linkedin_jobs.STATUS_ERROR}: {type(exc).__name__}",
                str(exc)[:300],
            )
        ]

    if not jobs:
        return [_status_row(row, raw_company, title, location, status, note)]

    out: list[dict[str, Any]] = []
    for job in jobs:
        result = dict(row)
        result.update({column: "" for column in _OUTPUT_COLUMNS})
        result.update(job)
        result.update(
            {
                "search_company": raw_company,
                "search_title": title,
                "search_location": location,
                "status": status,
                "note": note,
                "source": linkedin_jobs.SOURCE,
            }
        )
        out.append(result)
    return out


def process_batch(
    rows: list[dict[str, Any]], config: dict[str, Any]
) -> list[dict[str, Any]]:
    """Run a whole batch, expanding each search into its matching jobs.

    Requests themselves are serialised by the service's global gate; the
    workers overlap parsing and detail extraction so a batch does not wait
    on BeautifulSoup one search at a time.
    """
    if not rows:
        return []
    if len(rows) == 1:
        return list(process_linkedin_jobs(rows[0], config))

    workers = min(LINKEDIN_BATCH_WORKERS, len(rows))
    out: list[dict[str, Any]] = []

    def run(row: dict[str, Any]) -> list[dict[str, Any]]:
        try:
            produced = process_linkedin_jobs(row, config)
            return list(produced) if isinstance(produced, list) else [produced]
        except Exception:  # noqa: BLE001 - one search must not kill a batch
            return [
                _status_row(
                    row,
                    "",
                    "",
                    "",
                    linkedin_jobs.STATUS_ERROR,
                    "Unexpected processor error.",
                )
            ]

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for produced in pool.map(run, rows):
            out.extend(produced)
    return out


# The engine looks for this attribute to batch a whole task payload.
process_linkedin_jobs.process_batch = process_batch  # type: ignore[attr-defined]
