"""LinkedIn Job Finder: parsing, matching, rate-limit honesty, expansion."""
from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from app.engine.processors import linkedin_jobs as processor
from app.services import linkedin_jobs


@pytest.fixture(autouse=True)
def _clean_state():
    linkedin_jobs.reset_state()
    yield
    linkedin_jobs.reset_state()


SEARCH_HTML = """
<li>
  <div class="base-card" data-entity-urn="urn:li:jobPosting:3901234567">
    <a class="base-card__full-link"
       href="https://www.linkedin.com/jobs/view/senior-python-developer-at-acme-3901234567?refId=abc"></a>
    <h3 class="base-search-card__title">Senior Python Developer</h3>
    <h4 class="base-search-card__subtitle">
      <a class="hidden-nested-link" href="/company/acme">Acme Corp</a>
    </h4>
    <span class="job-search-card__location">Bengaluru, Karnataka, India</span>
    <time class="job-search-card__listdate" datetime="2026-12-01">2 days ago</time>
  </div>
</li>
<li>
  <div class="base-card" data-entity-urn="urn:li:jobPosting:3901234568">
    <a class="base-card__full-link"
       href="https://www.linkedin.com/jobs/view/data-engineer-at-other-3901234568"></a>
    <h3 class="base-search-card__title">Data Engineer</h3>
    <h4 class="base-search-card__subtitle">Other Company</h4>
    <span class="job-search-card__location">Remote</span>
    <time class="job-search-card__listdate" datetime="2026-11-29">4 days ago</time>
  </div>
</li>
<li>
  <div class="base-card" data-entity-urn="urn:li:jobPosting:3901234567">
    <a class="base-card__full-link"
       href="https://www.linkedin.com/jobs/view/senior-python-developer-at-acme-3901234567"></a>
    <h3 class="base-search-card__title">Senior Python Developer</h3>
    <h4 class="base-search-card__subtitle">Acme Corp</h4>
    <span class="job-search-card__location">Bengaluru</span>
  </div>
</li>
"""

DETAIL_HTML = """
<div class="top-card-layout__card">
  <h2 class="top-card-layout__title">Senior Python Developer</h2>
  <ul class="description__job-criteria-list">
    <li><h3>Seniority level</h3><span class="description__job-criteria-text">Mid-Senior level</span></li>
    <li><h3>Employment type</h3><span class="description__job-criteria-text">Full-time</span></li>
    <li><h3>Job function</h3><span class="description__job-criteria-text">Engineering</span></li>
    <li><h3>Industries</h3><span class="description__job-criteria-text">Software Development</span></li>
  </ul>
  <div class="show-more-less-html__markup">
    We need 5-8 years of experience with Python, AWS, Docker and SQL.
    Salary: $120,000 - $150,000 per year. Bachelor's degree in Computer Science.
    Skills: Python, AWS, Docker, SQL
  </div>
</div>
"""


def test_parse_search_html_extracts_and_deduplicates_cards():
    jobs = linkedin_jobs.parse_search_html(SEARCH_HTML)
    assert len(jobs) == 2
    first = jobs[0]
    assert first["job_title"] == "Senior Python Developer"
    assert first["company_name"] == "Acme Corp"
    assert first["job_location"] == "Bengaluru, Karnataka, India"
    assert first["job_id"] == "3901234567"
    assert first["job_url"] == (
        "https://www.linkedin.com/jobs/view/"
        "senior-python-developer-at-acme-3901234567"
    )
    assert first["posted_date"] == "2026-12-01"
    assert jobs[1]["company_name"] == "Other Company"


def test_company_match_normalizes_legal_suffixes_and_containment():
    assert linkedin_jobs.company_match_score("ACME Poland Sp. z o.o.", "Acme") == 100
    assert linkedin_jobs.company_match_score("Google", "Google India") == 100
    assert linkedin_jobs.company_match_score("Google", "Alphabet") < 80
    assert linkedin_jobs.company_match_score("", "Google") == 0


def test_http_get_falls_back_to_a_regional_host_on_429(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(linkedin_jobs, "MIN_INTERVAL", 0.0)
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        if "www.linkedin.com" in url:
            return SimpleNamespace(status_code=429, content=b"")
        return SimpleNamespace(
            status_code=200, content=b'<div class="base-card">ok</div>'
        )

    monkeypatch.setattr(linkedin_jobs.requests, "get", fake_get)
    response, status = linkedin_jobs._http_get(linkedin_jobs.SEARCH_URL)
    assert status == "OK"
    assert response is not None
    assert "uk.linkedin.com" in calls[1]
    # The throttled host is parked so the next call skips it entirely.
    linkedin_jobs._last_request = 0.0
    response, status = linkedin_jobs._http_get(linkedin_jobs.SEARCH_URL)
    assert status == "OK"
    assert all("www.linkedin.com" not in call for call in calls[2:])


def test_view_page_uses_worker_proxy_as_a_last_resort(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(linkedin_jobs, "MIN_INTERVAL", 0.0)
    monkeypatch.setattr(
        linkedin_jobs.settings, "LINKEDIN_PROXY_URL", "https://proxy.example"
    )
    monkeypatch.setattr(linkedin_jobs.settings, "LINKEDIN_PROXY_SECRET", "s3cret")
    calls: list[tuple[str, dict]] = []
    job_url = (
        "https://www.linkedin.com/jobs/view/"
        "senior-engineer-at-acme-3901234567"
    )

    def fake_get(url, **kwargs):
        calls.append((url, kwargs.get("headers") or {}))
        if url.startswith("https://proxy.example"):
            return SimpleNamespace(
                status_code=200, content=b'<div class="show-more-less-html__markup">ok</div>'
            )
        return SimpleNamespace(status_code=429, content=b"")

    monkeypatch.setattr(linkedin_jobs.requests, "get", fake_get)

    # Search and guest-detail requests are never forced through the proxy.
    assert linkedin_jobs._proxy_url(linkedin_jobs.SEARCH_URL) is None
    assert (
        linkedin_jobs._proxy_url(linkedin_jobs.DETAIL_URL.format(job_id="3901234567"))
        is None
    )
    assert linkedin_jobs._proxy_url("https://www.linkedin.com/feed/") is None
    assert (
        linkedin_jobs._proxy_url(job_url)
        == "https://proxy.example/internal/linkedin/view/3901234567"
    )

    _, status = linkedin_jobs._http_get(job_url)
    assert status == "OK"
    # Direct LinkedIn hosts are tried first; the Worker proxy comes last.
    assert calls[0][0].startswith("https://www.linkedin.com/jobs/view/")
    assert calls[-1][0] == "https://proxy.example/internal/linkedin/view/3901234567"
    assert calls[-1][1]["x-fidleads-proxy"] == "s3cret"


def test_detail_falls_back_to_the_posting_page_when_guest_detail_is_throttled(
    monkeypatch,
):
    from types import SimpleNamespace

    def fake_get(url, params=None, timeout=20.0):
        if "jobPosting" in url:
            return None, "RATE LIMITED"
        return SimpleNamespace(content=DETAIL_HTML.encode()), "OK"

    monkeypatch.setattr(linkedin_jobs, "_http_get", fake_get)
    parsed, status = linkedin_jobs.fetch_job_detail(
        "3901234567",
        "https://www.linkedin.com/jobs/view/senior-engineer-at-acme-3901234567",
    )
    assert status == "OK"
    assert parsed["seniority_level"] == "Mid-Senior level"
    assert parsed["salary"] == "120000-150000"


def test_challenge_page_is_not_mistaken_for_empty_results():
    challenge = (
        b'<html><head><meta http-equiv="refresh" '
        b'content="1;url=https://www.linkedin.com" /></head></html>'
    )
    assert linkedin_jobs._is_challenge(challenge) is True
    assert linkedin_jobs._is_challenge(b'<li><div class="base-card"></div></li>') is False
    assert linkedin_jobs.clean_text("Microsoft\ufffds cloud") == "Microsoft's cloud"


def test_parse_detail_html_extracts_criteria_salary_skills_and_experience():
    detail = linkedin_jobs.parse_detail_html(DETAIL_HTML)
    assert detail["job_title"] == "Senior Python Developer"
    assert detail["seniority_level"] == "Mid-Senior level"
    assert detail["employment_type"] == "Full-time"
    assert detail["job_function"] == "Engineering"
    assert detail["industries"] == "Software Development"
    assert detail["currency"] == "$"
    assert detail["min_salary"] == "120000"
    assert detail["max_salary"] == "150000"
    assert detail["experience_min"] == "5"
    assert detail["experience_max"] == "8"
    assert "Python" in detail["skills"]
    assert "AWS" in detail["skills"]
    assert "Python" in detail["job_description"]
    assert "Bachelor" in detail["education"]


def test_search_jobs_filters_other_companies_and_paginates(monkeypatch):
    pages: list[tuple[int, str]] = []

    def fake_page(keywords, location, start=0, **kwargs):
        pages.append((start, keywords))
        if start == 0:
            # LinkedIn normally serves 10 cards per page; duplicates are
            # collapsed by the service.
            return linkedin_jobs.parse_search_html(SEARCH_HTML)[:1] * 10, "OK"
        if start == 10:
            return linkedin_jobs.parse_search_html(SEARCH_HTML)[1:] * 3, "OK"
        return [], "OK"

    monkeypatch.setattr(linkedin_jobs, "fetch_search_page", fake_page)

    jobs, status, note = linkedin_jobs.search_jobs(
        company="Acme", location="India", max_jobs=5
    )
    assert status == "OK"
    assert [job["job_id"] for job in jobs] == ["3901234567"]
    assert jobs[0]["match_percentage"] == "100.0"
    # LinkedIn's other-company card is filtered out, and pagination stopped
    # after the short second page.
    assert pages == [(0, "Acme"), (10, "Acme")]
    assert "1 job" in note


def test_successful_search_is_cached_and_returned_copies(monkeypatch):
    calls: list[int] = []

    def fake_page(keywords, location, start=0, **kwargs):
        calls.append(start)
        if start == 0:
            return linkedin_jobs.parse_search_html(SEARCH_HTML)[:1] * 10, "OK"
        return [], "OK"

    monkeypatch.setattr(linkedin_jobs, "fetch_search_page", fake_page)
    first, status, _ = linkedin_jobs.search_jobs(company="Acme", max_jobs=5)
    assert status == "OK"
    assert len(calls) == 2
    first[0]["job_title"] = "mutated"

    second, status, _ = linkedin_jobs.search_jobs(company="Acme", max_jobs=5)
    assert status == "OK"
    assert len(calls) == 2  # cache hit, no new requests
    assert second[0]["job_title"] == "Senior Python Developer"


def test_search_jobs_reports_rate_limit_without_inventing_rows(monkeypatch):
    def fake_page(*args, **kwargs):
        return [], linkedin_jobs.STATUS_RATE_LIMITED

    monkeypatch.setattr(linkedin_jobs, "fetch_search_page", fake_page)
    jobs, status, note = linkedin_jobs.search_jobs(company="Acme")
    assert jobs == []
    assert status == linkedin_jobs.STATUS_RATE_LIMITED
    assert "429" in note


def test_processor_parses_piped_text_and_expands_jobs(monkeypatch):
    seen: list[dict] = []

    def fake_search(**kwargs):
        seen.append(kwargs)
        return (
            [
                {
                    "job_id": "1",
                    "job_title": "Software Engineer",
                    "company_name": "Google",
                    "job_location": "India",
                    "posted_date": "2026-12-01",
                    "posted_text": "2 days ago",
                    "job_url": "https://linkedin.com/jobs/view/1",
                    "match_percentage": "100.0",
                }
            ],
            "OK",
            "1 job found.",
        )

    monkeypatch.setattr(linkedin_jobs, "search_jobs", fake_search)
    row = {"company": "Google | Software Engineer | India"}
    out = processor.process_linkedin_jobs(row, {})
    assert isinstance(out, list) and len(out) == 1
    assert out[0]["search_company"] == "Google"
    assert out[0]["search_title"] == "Software Engineer"
    assert out[0]["search_location"] == "India"
    assert out[0]["job_title"] == "Software Engineer"
    assert out[0]["status"] == "OK"
    assert seen[0]["company"] == "Google"
    assert seen[0]["title"] == "Software Engineer"
    assert seen[0]["location"] == "India"


def test_processor_returns_honest_status_row_when_rate_limited():
    row = {"company": "Acme"}
    out = processor._status_row(
        row,
        "Acme",
        "",
        "",
        linkedin_jobs.STATUS_RATE_LIMITED,
        "rate limited",
    )
    assert out["company"] == "Acme"
    assert out["status"] == "RATE LIMITED"
    assert out["job_title"] == ""
    assert out["note"] == "rate limited"


def _wait(client: TestClient, job_id: str, attempts: int = 200) -> dict:
    detail: dict = {}
    for _ in range(attempts):
        detail = client.get(f"/api/v1/jobs/{job_id}").json()
        if detail.get("status") in ("completed", "failed", "canceled"):
            return detail
        time.sleep(0.05)
    return detail


def test_linkedin_job_finder_api_expands_rows_and_bills_per_search(
    auth_client, monkeypatch
):
    def fake_search(**kwargs):
        company = kwargs["company"]
        if company == "Acme":
            return (
                [
                    {
                        "job_id": "1",
                        "job_title": "Backend Engineer",
                        "company_name": "Acme",
                        "job_location": "Berlin",
                        "posted_date": "2026-12-01",
                        "posted_text": "2 days ago",
                        "job_url": "https://linkedin.com/jobs/view/1",
                        "match_percentage": "100.0",
                        "detail_status": "SKIPPED",
                    },
                    {
                        "job_id": "2",
                        "job_title": "Data Engineer",
                        "company_name": "Acme",
                        "job_location": "Berlin",
                        "posted_date": "2026-11-30",
                        "posted_text": "3 days ago",
                        "job_url": "https://linkedin.com/jobs/view/2",
                        "match_percentage": "100.0",
                        "detail_status": "SKIPPED",
                    },
                ],
                "OK",
                "2 job(s) found.",
            )
        return [], "NO JOBS", "LinkedIn returned no postings for this search."

    monkeypatch.setattr(linkedin_jobs, "search_jobs", fake_search)
    res = auth_client.post(
        "/api/v1/tools/linkedin-job-finder/run",
        data={
            "input_text": "Acme\nGlobex",
            "config": json.dumps({"batch_size": 2}),
        },
    )
    assert res.status_code == 202, res.text
    job = res.json()["job"]
    assert job["total_records"] == 2

    detail = _wait(auth_client, job["id"])
    assert detail["status"] == "completed", detail.get("error")
    assert detail["processed_records"] == 3
    # 1:N tool bills the two submitted searches, not the three output rows.
    assert detail["credits_consumed"] == 2

    results = auth_client.get(
        f"/api/v1/jobs/{job['id']}/results?limit=10"
    ).json()
    assert results["total"] == 3
    assert {"job_title", "company_name", "status", "search_company"} <= set(
        results["columns"]
    )
    assert results["items"][0]["status"] == "OK"
    assert results["items"][-1]["status"] == "NO JOBS"

    csv_res = auth_client.get(f"/api/v1/jobs/{job['id']}/download?format=csv")
    assert csv_res.status_code == 200
