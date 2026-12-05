"""Lead Discovery processors (Phase 4 · Lead Discovery).

Four tools, one shared public-web data layer
(``app.services.lead_discovery``):

1. **Prospect Finder** — one input record = one people search. Queries
   are built from your columns (name / company / title / location) or
   taken from a free-text line, run through the public web index, and
   every ``linkedin.com/in/...`` hit is resolved to its public profile
   page (name, headline, employer, location). No login, ever: if
   LinkedIn refuses an anonymous request the row says ``BLOCKED`` /
   ``RATE LIMITED`` and the fields that *are* public (the search
   result) are still returned, labelled ``PARTIAL``.
2. **Decision-Maker Extractor** — one input record = one company.
   Searches each requested role (CEO, HR, IT, Sales…) against public
   profiles and the company's own team/about page, and emits one row
   per role with the person found — or an honest ``NOT FOUND``.
3. **Company Prospect List** — one input record = one audience
   (industry + location + hiring title). Returns the company websites
   the public index knows for that audience, each verified against its
   own homepage. Directories, job boards and social networks are
   filtered out: a directory is not a prospect.
4. **Audience Scorer** — fully offline. Scores every row against your
   target titles / industries / locations / keywords and labels the
   segment. No network, no API, deterministic.

Billing is per submitted search (one input row), never per returned
row, so a 1,000-company audience costs 1,000 credits no matter how
many prospects come back.
"""
from __future__ import annotations

import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from app.core.net_safety import UnsafeURLError
from app.engine.processors import register_processor
from app.services import lead_discovery as ld

# Per-batch worker pools (network tools overlap the waits; the scorer is
# CPU-only and runs serially — the GIL would not help a thread pool).
PROSPECT_WORKERS = 6
MAX_PROSPECT_WORKERS = 20
DECISION_WORKERS = 4
MAX_DECISION_WORKERS = 12
COMPANY_WORKERS = 6
MAX_COMPANY_WORKERS = 20

DEFAULT_ROLES = "CEO, Founder, HR Manager, IT Manager, Sales Manager"

# Statuses this module emits on top of the shared ones.
STATUS_NOT_FOUND = "NOT FOUND"


# --------------------------------------------------------------------------
# shared helpers
# --------------------------------------------------------------------------


def _clamp(v: Any, lo: float, hi: float, default: float) -> float:
    try:
        val = float(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, val))


def _int(v: Any, default: int, low: int, high: int) -> int:
    return int(_clamp(v, low, high, default))


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _first_value(row: dict[str, Any]) -> str:
    """First non-empty column (plain-text input has a single column)."""
    for value in row.values():
        text = _clean(value)
        if text:
            return text
    return ""


def _pick(row: dict[str, Any], *candidates: str) -> str:
    """First configured-or-alias column that actually exists and has data."""
    for name in candidates:
        if not name:
            continue
        text = _clean(row.get(name))
        if text:
            return text
    return ""


def _blank(row: dict[str, Any], columns: tuple[str, ...]) -> dict[str, Any]:
    """Copy the input row and give every output column a stable value."""
    out = dict(row)
    out.update({column: "" for column in columns})
    return out


def _polite(delay: float) -> None:
    if delay > 0:
        time.sleep(random.uniform(delay * 0.6, delay * 1.4))


def _workers(config: dict[str, Any], key: str, default: int, maximum: int) -> int:
    return _int(config.get(key), default, 1, maximum)


def _run_pool(
    rows: list[dict[str, Any]],
    config: dict[str, Any],
    worker_count: int,
    fn: Any,
) -> list[dict[str, Any]]:
    """Map ``fn`` over a batch concurrently, keeping the input order.

    One bad record must never fail a whole batch: the failing row comes
    back as an ``ERROR`` status row instead of raising.
    """
    if len(rows) <= 1 or worker_count <= 1:
        out: list[dict[str, Any]] = []
        for row in rows:
            out.extend(_safe(fn, row, config))
        return out
    with ThreadPoolExecutor(max_workers=min(worker_count, len(rows))) as pool:
        out = []
        for produced in pool.map(lambda r: _safe(fn, r, config), rows):
            out.extend(produced)
        return out


def _safe(fn: Any, row: dict[str, Any], config: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        produced = fn(row, config)
    except Exception as exc:  # noqa: BLE001 - isolate one record
        return [_error_row(row, exc)]
    return list(produced) if isinstance(produced, list) else [produced]


def _error_row(row: dict[str, Any], exc: Exception) -> dict[str, Any]:
    """Every tool in this module shares `status` + `note`, so an isolated
    failure keeps the batch's column set stable."""
    out = dict(row)
    out.update(
        status=f"{ld.STATUS_ERROR}: {type(exc).__name__}",
        note=ld.note(str(exc)),
    )
    return out


# ==========================================================================
# 1 · Prospect Finder
# ==========================================================================

PROSPECT_COLUMNS = (
    "search_name",
    "search_company",
    "search_title",
    "search_location",
    "name",
    "headline",
    "current_company",
    "location",
    "profile_url",
    "source",
    "status",
    "note",
)


def build_prospect_queries(
    name: str, company: str, title: str, location: str, raw: str
) -> list[str]:
    """Searches for one prospect, best-first (max two per record).

    Everything is scoped to public profile pages so the results are
    people, not job ads or company directories.
    """
    queries: list[str] = []
    if name and company:
        queries.append(f'"{name}" "{company}" site:linkedin.com/in')
    elif name:
        queries.append(f'"{name}" site:linkedin.com/in')
    if title and company:
        queries.append(f'"{title}" "{company}" site:linkedin.com/in')
    elif title and location:
        queries.append(f'"{title}" "{location}" site:linkedin.com/in')
    elif title:
        queries.append(f'"{title}" site:linkedin.com/in')
    if not queries and raw:
        base = raw.strip()
        # Scope free-text lines to public profile pages too: appending the
        # bare word "linkedin" lets Wikipedia/YouTube crowd the results
        # out and the search comes back with no profile at all.
        if "site:" not in base:
            base = f"{base} site:linkedin.com/in"
        queries.append(base)
    # De-duplicate while keeping the order.
    return list(dict.fromkeys(queries))[:2]


def _serp_fields(hits: list[dict[str, str]], url: str) -> dict[str, str]:
    """Public name/headline for a profile URL from the search result."""
    target = url.rstrip("/").lower()
    for hit in hits:
        if hit.get("url", "").rstrip("/").lower() == target:
            return ld.parse_serp_profile(hit)
    # Bing sometimes wraps the profile link in a redirect: match on slug.
    slug = ld.profile_url(url).rsplit("/", 1)[-1].lower()
    if slug:
        for hit in hits:
            if slug in hit.get("url", "").lower():
                return ld.parse_serp_profile(hit)
    return {}


@register_processor("prospect_finder")
def process_prospect_finder(
    row: dict[str, Any], config: dict[str, Any]
) -> dict[str, Any] | list[dict[str, Any]]:
    """One record = one people search -> one row per public profile."""
    name = _clean(row.get(config.get("name_column") or "name"))
    company = _clean(row.get(config.get("company_column") or "company"))
    title = _clean(row.get(config.get("title_column") or "title"))
    location = _clean(row.get(config.get("location_column") or "location"))

    raw = _clean(row.get(config.get("input_column") or "query"))
    if not raw:
        raw = _first_value(row)
    # Plain-text lines use the documented "Name | Company | Title | Location"
    # shape; CSV users normally have real columns instead.
    if "|" in raw and not any((name, company, title, location)):
        parts = [p.strip() for p in raw.split("|")]
        name = parts[0] if len(parts) > 0 else ""
        company = parts[1] if len(parts) > 1 else ""
        title = parts[2] if len(parts) > 2 else ""
        location = parts[3] if len(parts) > 3 else ""

    def base() -> dict[str, Any]:
        out = _blank(row, PROSPECT_COLUMNS)
        out.update(
            search_name=name,
            search_company=company,
            search_title=title,
            search_location=location,
        )
        return out

    queries = build_prospect_queries(name, company, title, location, raw)
    if not queries:
        out = base()
        out.update(status=ld.STATUS_NO_QUERY, note="Provide a name, title or company.")
        return [out]

    timeout = _clamp(config.get("timeout", 15.0), 3.0, 60.0, 15.0)
    delay = _clamp(config.get("delay_ms", 600), 0.0, 5000.0, 600) / 1000.0
    max_prospects = _int(config.get("max_prospects"), 10, 1, 50)
    fetch_profiles = bool(config.get("fetch_profiles", True))

    session = ld.checkout_session()
    try:
        hits: list[dict[str, str]] = []
        rate_limited = False
        urls: list[str] = []
        for query in queries:
            found, rl = ld.search(session, query, timeout)
            rate_limited = rate_limited or rl
            if found:
                hits.extend(found)
            urls = ld.profile_urls(hits)
            if urls:
                break
            _polite(delay)
        urls = urls[:max_prospects]

        if not urls:
            out = base()
            if rate_limited:
                out.update(
                    status=ld.STATUS_RATE_LIMITED,
                    note="The search engine throttled this query — nothing was guessed.",
                )
            elif not hits:
                out.update(
                    status=ld.STATUS_NO_RESULT,
                    note="The search engine returned no results for this query.",
                )
            else:
                hosts: list[str] = []
                for hit in hits:
                    host = ld.host_of(hit.get("url", ""))
                    if host and host not in hosts:
                        hosts.append(host)
                where = f" ({', '.join(hosts[:3])})" if hosts else ""
                out.update(
                    status=ld.STATUS_NO_RESULT,
                    note=(
                        f"The search returned {len(hits)} web results but none "
                        f"were public profile pages{where}."
                    ),
                )
            return [out]

        results: list[dict[str, Any]] = []
        for url in urls:
            out = base()
            out["profile_url"] = url
            serp = _serp_fields(hits, url)

            if fetch_profiles:
                fields, status, detail = ld.fetch_public_profile(session, url, timeout)
                if status == ld.STATUS_OK:
                    out.update(
                        name=fields.get("name", ""),
                        headline=fields.get("headline", ""),
                        current_company=fields.get("current_company", ""),
                        location=fields.get("location", "") or location,
                        source=ld.SOURCE_PROFILE,
                        status=ld.STATUS_OK,
                        note="",
                    )
                else:
                    # LinkedIn refused the anonymous fetch: keep whatever the
                    # public search index shows and say so plainly.
                    if serp:
                        row_status = (
                            ld.STATUS_PARTIAL_RATE_LIMITED
                            if status == ld.STATUS_RATE_LIMITED
                            else ld.STATUS_PARTIAL
                        )
                    else:
                        row_status = status
                    out.update(
                        name=serp.get("name", ""),
                        headline=serp.get("headline", ""),
                        current_company=serp.get("current_company", ""),
                        location=serp.get("location", "") or location,
                        source=ld.SOURCE_SEARCH,
                        status=row_status,
                        note=detail or "Profile page not readable anonymously.",
                    )
            else:
                out.update(
                    name=serp.get("name", ""),
                    headline=serp.get("headline", ""),
                    current_company=serp.get("current_company", ""),
                    location=serp.get("location", "") or location,
                    source=ld.SOURCE_SEARCH,
                    status=ld.STATUS_OK if serp else ld.STATUS_PARTIAL,
                    note="" if serp else "Only the profile URL came back from the search.",
                )
            results.append(out)
        return results
    except UnsafeURLError:
        out = base()
        out.update(status=ld.STATUS_BLOCKED, note="Blocked by URL safety rules.")
        return [out]
    except Exception as exc:  # noqa: BLE001 - isolate one search
        out = base()
        out.update(status=f"{ld.STATUS_ERROR}: {type(exc).__name__}", note=ld.note(exc))
        return [out]
    finally:
        ld.checkin_session(session)


def process_batch_prospect(
    rows: list[dict[str, Any]], config: dict[str, Any]
) -> list[dict[str, Any]]:
    if not rows:
        return []
    workers = _workers(config, "workers", PROSPECT_WORKERS, MAX_PROSPECT_WORKERS)
    return _run_pool(rows, config, workers, process_prospect_finder)


process_prospect_finder.process_batch = process_batch_prospect  # type: ignore[attr-defined]


# ==========================================================================
# 2 · Decision-Maker Extractor
# ==========================================================================

DECISION_COLUMNS = (
    "search_company",
    "search_domain",
    "role",
    "name",
    "headline",
    "location",
    "profile_url",
    "page_url",
    "source",
    "status",
    "note",
)


@register_processor("decision_maker")
def process_decision_maker(
    row: dict[str, Any], config: dict[str, Any]
) -> dict[str, Any] | list[dict[str, Any]]:
    """One record = one company -> one row per requested role."""
    company = _pick(
        row,
        config.get("input_column") or "company",
        "company",
        "company_name",
        "COMPANY_NAME",
        "organization",
    )
    if not company:
        company = _first_value(row)
    domain_raw = _pick(
        row, config.get("domain_column") or "domain", "domain", "website", "url"
    )
    domain = ld.host_of(domain_raw) if domain_raw else ""
    site = ld.site_base(domain_raw)

    roles = ld.split_terms(config.get("roles")) or ld.split_terms(DEFAULT_ROLES)
    roles = roles[: _int(config.get("max_roles"), len(roles) or 5, 1, 10)]

    def base(role: str) -> dict[str, Any]:
        out = _blank(row, DECISION_COLUMNS)
        out.update(search_company=company, search_domain=domain, role=role)
        return out

    if not company:
        out = base("")
        out.update(status=ld.STATUS_NO_QUERY, note="Provide a company name.")
        return [out]

    timeout = _clamp(config.get("timeout", 15.0), 3.0, 60.0, 15.0)
    delay = _clamp(config.get("delay_ms", 500), 0.0, 5000.0, 500) / 1000.0
    max_per_role = _int(config.get("max_per_role"), 1, 1, 5)
    fetch_profiles = bool(config.get("fetch_profiles", True))
    use_pages = bool(config.get("use_company_pages", True))

    session = ld.checkout_session()
    try:
        rate_limited = False
        persons: list[dict[str, str]] = []
        page_url = ""
        page_note = ""

        # One crawl of the company's own site feeds every role below.
        if use_pages:
            if not site:
                site, rl = ld.resolve_domain(session, company, timeout)
                rate_limited = rate_limited or rl
                domain = ld.host_of(site) if site else domain
            if site:
                persons, page_url, page_note = ld.fetch_company_people(
                    session, site, timeout
                )

        results: list[dict[str, Any]] = []
        for role in roles:
            out = base(role)
            out["page_url"] = page_url
            hits, rl = ld.search(
                session, f'"{role}" "{company}" site:linkedin.com/in', timeout
            )
            rate_limited = rate_limited or rl
            urls = ld.profile_urls(hits)[:max_per_role]
            _polite(delay)

            found = False
            for url in urls:
                row_out = dict(out)
                row_out["profile_url"] = url
                serp = _serp_fields(hits, url)
                if fetch_profiles:
                    fields, status, detail = ld.fetch_public_profile(
                        session, url, timeout
                    )
                    if status == ld.STATUS_OK:
                        row_out.update(
                            name=fields.get("name", ""),
                            headline=fields.get("headline", ""),
                            location=fields.get("location", ""),
                            source=ld.SOURCE_PROFILE,
                            status=ld.STATUS_OK,
                            note="",
                        )
                    else:
                        if serp:
                            row_status = (
                                ld.STATUS_PARTIAL_RATE_LIMITED
                                if status == ld.STATUS_RATE_LIMITED
                                else ld.STATUS_PARTIAL
                            )
                        else:
                            row_status = status
                        row_out.update(
                            name=serp.get("name", ""),
                            headline=serp.get("headline", ""),
                            location=serp.get("location", ""),
                            source=ld.SOURCE_SEARCH,
                            status=row_status,
                            note=detail or "Profile page not readable anonymously.",
                        )
                else:
                    row_out.update(
                        name=serp.get("name", ""),
                        headline=serp.get("headline", ""),
                        location=serp.get("location", ""),
                        source=ld.SOURCE_SEARCH,
                        status=ld.STATUS_OK if serp else ld.STATUS_PARTIAL,
                        note="" if serp else "Only the profile URL came back.",
                    )
                results.append(row_out)
                found = True

            if not found:
                # Fallback: a person published on the company's own page.
                for person in persons:
                    if ld.role_matches(role, person.get("title", "")):
                        out.update(
                            name=person.get("name", ""),
                            headline=person.get("title", ""),
                            source=ld.SOURCE_COMPANY_PAGE,
                            status=ld.STATUS_OK,
                            note="Published on the company's own website.",
                        )
                        results.append(out)
                        found = True
                        break

            if not found:
                if rate_limited:
                    out.update(
                        status=ld.STATUS_RATE_LIMITED,
                        note="Search was throttled — no person was guessed.",
                    )
                else:
                    out.update(
                        status=STATUS_NOT_FOUND,
                        note=page_note
                        or "No public profile or company page listed this role.",
                    )
                results.append(out)
        return results
    except UnsafeURLError:
        out = base(roles[0] if roles else "")
        out.update(status=ld.STATUS_BLOCKED, note="Blocked by URL safety rules.")
        return [out]
    except Exception as exc:  # noqa: BLE001 - isolate one company
        out = base(roles[0] if roles else "")
        out.update(status=f"{ld.STATUS_ERROR}: {type(exc).__name__}", note=ld.note(exc))
        return [out]
    finally:
        ld.checkin_session(session)


def process_batch_decision(
    rows: list[dict[str, Any]], config: dict[str, Any]
) -> list[dict[str, Any]]:
    if not rows:
        return []
    workers = _workers(config, "workers", DECISION_WORKERS, MAX_DECISION_WORKERS)
    return _run_pool(rows, config, workers, process_decision_maker)


process_decision_maker.process_batch = process_batch_decision  # type: ignore[attr-defined]


# ==========================================================================
# 3 · Company Prospect List
# ==========================================================================

COMPANY_COLUMNS = (
    "search_industry",
    "search_location",
    "search_title",
    "company",
    "domain",
    "url",
    "site_title",
    "industry",
    "location",
    "source",
    "status",
    "note",
)


def build_company_query(
    industry: str, location: str, title: str, raw: str
) -> str:
    """Audience columns -> one web query for companies serving it."""
    parts: list[str] = []
    if industry:
        parts.append(f'"{industry}"')
    if location:
        parts.append(f"in {location}")
    if parts:
        query = " ".join(parts) + " companies"
    else:
        query = raw.strip() or ""
    if title:
        query = f"{query} hiring {title}".strip()
    if not query:
        query = raw.strip()
    return query


@register_processor("company_prospect")
def process_company_prospect(
    row: dict[str, Any], config: dict[str, Any]
) -> dict[str, Any] | list[dict[str, Any]]:
    """One record = one audience -> one row per discovered company site."""
    industry = _clean(row.get(config.get("industry_column") or "industry"))
    location = _clean(row.get(config.get("location_column") or "location"))
    title = _clean(row.get(config.get("title_column") or "title"))
    raw = _clean(row.get(config.get("input_column") or "query"))
    if not raw:
        raw = _first_value(row)

    def base() -> dict[str, Any]:
        out = _blank(row, COMPANY_COLUMNS)
        out.update(
            search_industry=industry,
            search_location=location,
            search_title=title,
            industry=industry,
            location=location,
        )
        return out

    query = build_company_query(industry, location, title, raw)
    if not query:
        out = base()
        out.update(
            status=ld.STATUS_NO_QUERY,
            note="Provide an industry, a location or a free-text audience.",
        )
        return [out]

    timeout = _clamp(config.get("timeout", 12.0), 3.0, 60.0, 12.0)
    delay = _clamp(config.get("delay_ms", 600), 0.0, 5000.0, 600) / 1000.0
    max_companies = _int(config.get("max_companies"), 10, 1, 50)
    verify = bool(config.get("verify_website", True))

    session = ld.checkout_session()
    try:
        hits, rate_limited = ld.search(session, query, timeout)
        _polite(delay)

        candidates: list[dict[str, str]] = []
        seen: set[str] = set()
        for hit in hits:
            url = hit.get("url", "")
            if not ld.ok_company_domain(url):
                continue  # directory / job board / social — not a prospect
            host = ld.host_of(url)
            if not host or host in seen:
                continue
            seen.add(host)
            candidates.append(hit)
            if len(candidates) >= max_companies:
                break

        if not candidates:
            out = base()
            if rate_limited:
                out.update(
                    status=ld.STATUS_RATE_LIMITED,
                    note="The search engine throttled this query — nothing was guessed.",
                )
            else:
                out.update(
                    status=ld.STATUS_NO_RESULT,
                    note="No company website matched this audience.",
                )
            return [out]

        results: list[dict[str, Any]] = []
        for hit in candidates:
            out = base()
            url = hit.get("url", "")
            site = ld.site_base(url)
            host = ld.host_of(url)
            out.update(
                company=host,
                domain=host,
                url=f"{site}/" if site else url,
                source=ld.SOURCE_SEARCH,
            )
            if verify:
                try:
                    got = ld.fetch_page(site, timeout, session) if site else None
                except UnsafeURLError:
                    got = None
                if got and got[0] < 400 and got[2]:
                    identity = ld.page_identity(got[2])
                    out.update(
                        company=identity.get("site_name") or host,
                        site_title=identity.get("title", ""),
                        status=ld.STATUS_OK,
                        note="",
                    )
                else:
                    out.update(
                        status=ld.STATUS_PARTIAL,
                        note="Domain from the search index; homepage not reachable.",
                    )
            else:
                out.update(status=ld.STATUS_OK, note="Not verified (verification off).")
            results.append(out)
        return results
    except UnsafeURLError:
        out = base()
        out.update(status=ld.STATUS_BLOCKED, note="Blocked by URL safety rules.")
        return [out]
    except Exception as exc:  # noqa: BLE001 - isolate one audience
        out = base()
        out.update(status=f"{ld.STATUS_ERROR}: {type(exc).__name__}", note=ld.note(exc))
        return [out]
    finally:
        ld.checkin_session(session)


def process_batch_company(
    rows: list[dict[str, Any]], config: dict[str, Any]
) -> list[dict[str, Any]]:
    if not rows:
        return []
    workers = _workers(config, "workers", COMPANY_WORKERS, MAX_COMPANY_WORKERS)
    return _run_pool(rows, config, workers, process_company_prospect)


process_company_prospect.process_batch = process_batch_company  # type: ignore[attr-defined]


# ==========================================================================
# 4 · Audience Scorer (offline — no network at all)
# ==========================================================================

SCORER_COLUMNS = (
    "audience_score",
    "audience_segment",
    "matched_signals",
    "score_breakdown",
    "status",
    "note",
)

# Column aliases tried when the configured column is absent, so a CSV
# with `headline` instead of `title` still scores its title signal.
TITLE_ALIASES = ("title", "headline", "position", "job_title", "Primary Title",
                 "designation", "role", "job title")
INDUSTRY_ALIASES = ("industry", "sector", "vertical", "category", "segment")
LOCATION_ALIASES = ("location", "city", "country", "region", "address", "state")

# Signal weights (only signals with criteria *and* row data take part).
WEIGHTS = (("title", 40.0), ("industry", 25.0), ("location", 20.0),
           ("keywords", 15.0))


@register_processor("audience_scorer")
def process_audience_scorer(
    row: dict[str, Any], config: dict[str, Any]
) -> dict[str, Any] | list[dict[str, Any]]:
    """Score one record against the target audience — computed locally."""
    targets = {
        "title": ld.split_terms(config.get("target_titles")),
        "industry": ld.split_terms(config.get("target_industries")),
        "location": ld.split_terms(config.get("target_locations")),
        "keywords": ld.split_terms(config.get("target_keywords")),
    }

    def base() -> dict[str, Any]:
        out = _blank(row, SCORER_COLUMNS)
        return out

    if not any(targets.values()):
        out = base()
        out.update(
            status="NO TARGET CRITERIA",
            note="Set at least one of target titles / industries / locations / keywords.",
        )
        return [out]

    full_text = " ".join(_clean(v) for v in row.values() if _clean(v))
    picked = {
        "title": _pick(row, config.get("title_column") or "title", *TITLE_ALIASES),
        "industry": _pick(
            row, config.get("industry_column") or "industry", *INDUSTRY_ALIASES
        ),
        "location": _pick(
            row, config.get("location_column") or "location", *LOCATION_ALIASES
        ),
    }
    if not any(picked.values()) and len([v for v in row.values() if _clean(v)]) == 1:
        # Plain-text input is a single field: that field *is* the record,
        # so every configured signal is matched against it.
        picked = {signal: full_text for signal in picked}
    # Keywords are looked up in every column: a CSV may carry them
    # anywhere (`skills`, `about`, `notes`, …).
    texts = {**picked, "keywords": full_text}

    min_score = _clamp(config.get("min_score"), 0.0, 100.0, 60.0)
    # Only signals that have criteria *and* row data take part, so a CSV
    # without an `industry` column is not silently penalised for it.
    weighted: list[tuple[str, list[str], float]] = []
    for signal, weight in WEIGHTS:
        terms = targets[signal]
        if terms and texts[signal]:
            weighted.append((signal, terms, weight))

    out = base()
    if not weighted:
        out.update(
            status="NO DATA",
            note="None of the target signals exists in this row's columns.",
        )
        return [out]

    total_weight = sum(weight for _, _, weight in weighted)
    earned = 0.0
    matched: list[str] = []
    breakdown: list[str] = []
    for signal, terms, weight in weighted:
        value, term = ld.score_signal(texts[signal], terms)
        points = value * weight
        earned += points
        breakdown.append(f"{signal}={points:.0f}")
        if value >= 0.8 and term:
            matched.append(f"{signal}: {term}")

    score = int(round(100.0 * earned / total_weight))
    if score >= 80:
        segment = "A"
    elif score >= 60:
        segment = "B"
    elif score >= 30:
        segment = "C"
    else:
        segment = "D"

    out.update(
        audience_score=score,
        audience_segment=segment,
        matched_signals="; ".join(matched),
        score_breakdown="; ".join(breakdown),
        status="QUALIFIED" if score >= min_score else "BELOW THRESHOLD",
        note="",
    )
    return [out]


def process_batch_scorer(
    rows: list[dict[str, Any]], config: dict[str, Any]
) -> list[dict[str, Any]]:
    """Serial on purpose: scoring is local and must stay order-stable."""
    out: list[dict[str, Any]] = []
    for row in rows:
        try:
            produced = process_audience_scorer(row, config)
            out.extend(produced if isinstance(produced, list) else [produced])
        except Exception as exc:  # noqa: BLE001 - isolate one record
            out.append(_error_row(row, exc))
    return out


process_audience_scorer.process_batch = process_batch_scorer  # type: ignore[attr-defined]
