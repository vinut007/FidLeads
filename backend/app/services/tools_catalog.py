"""Tool catalog: every tool in FIDLEADS is described here.

Phase 1 ships the tool template with one fully working tool
(text-clean) to prove the architecture. Remaining tools are registered
with `available: False` and activated phase by phase — the frontend and
API both read this catalog, so navigation and docs stay in sync.
"""
from __future__ import annotations

from typing import Any

from app.engine.operations.text import TEXT_OPERATIONS

MODULES: list[dict[str, Any]] = [
    {"id": "business-intelligence", "name": "Business Intelligence", "phase": 2, "icon": "radar",
     "description": "Find, count, map and analyze businesses by location and industry."},
    {"id": "lead-generation", "name": "Lead Generation", "phase": 2, "icon": "magnet",
     "description": "Discover companies and websites, extract public contact data."},
    {"id": "lead-discovery", "name": "Lead Discovery", "phase": 4, "icon": "crosshair",
     "description": "Find people and companies from the public web: prospects, decision makers, company lists and audience scoring."},
    {"id": "email-intelligence", "name": "Email Intelligence", "phase": 3, "icon": "mail",
     "description": "Validate syntax, domains, MX records and clean email lists."},
    {"id": "phone-intelligence", "name": "Phone Intelligence", "phase": 3, "icon": "phone",
     "description": "Validate, standardize and classify phone numbers globally."},
    {"id": "text-intelligence", "name": "Text Intelligence", "phase": 3, "icon": "type",
     "description": "Mojibake repair, Unicode cleaning, accents, emoji, quality scoring and English translation."},
    {"id": "job-intelligence", "name": "Job Intelligence", "phase": 4, "icon": "briefcase",
     "description": "Extract, normalize and classify job titles and descriptions."},
    {"id": "company-intelligence", "name": "Company Intelligence", "phase": 4, "icon": "building",
     "description": "Enrich companies: official websites, global stock quotes, firmographics and deduplication."},
    {"id": "data-extraction", "name": "Data Extraction", "phase": 4, "icon": "scan",
     "description": "Extract text, tables and structured data from files and websites."},
    {"id": "file-conversion", "name": "File Conversion", "phase": 4, "icon": "repeat",
     "description": "Convert, split, merge and standardize datasets."},
    {"id": "ai-intelligence", "name": "AI Intelligence", "phase": 5, "icon": "sparkles",
     "description": "Language detection, sentiment, NER, summarization and translation."},
    {"id": "data-analytics", "name": "Data Analytics", "phase": 5, "icon": "bar-chart",
     "description": "Profile datasets, score quality, detect outliers and report."},
    {"id": "distributed-processing", "name": "Distributed Processing", "phase": 6, "icon": "cpu",
     "description": "Parallel batch processing with workers, retries and monitoring."},
    {"id": "workflow-automation", "name": "Workflow Automation", "phase": 6, "icon": "workflow",
     "description": "Multi-step pipelines, schedules, execution history and recovery."},
    {"id": "developer-api", "name": "Developer API", "phase": 6, "icon": "code",
     "description": "REST APIs, API keys, webhooks and usage analytics."},
    {"id": "saas-management", "name": "Billing and Settings", "phase": 1, "icon": "settings",
     "description": "Authentication, subscriptions, credits, projects, teams and audit logs."},
]

TEXT_CLEAN_DEFAULT_OPS = [
    "text.fix_mojibake",
    "text.normalize_accents",
    "text.remove_invisible",
    "text.remove_emoji",
    "text.collapse_whitespace",
]

TOOLS: list[dict[str, Any]] = [
    {
        "id": "email-verify",
        "module": "email-intelligence",
        "name": "Email Verification · 10-layer",
        "phase": 3,
        "available": True,
        "credits_per_record": 1,
        "processor": "email_verify",
        "description": (
            "10-layer email verification with honest per-layer results "
            "(pass/fail/unknown/not_supported — nothing fabricated): "
            "1 syntax · 2 domain exists · 3 DNS config · 4 MX records · "
            "5 best-effort SMTP (unknown when outbound SMTP is blocked) · "
            "6 disposable · 7 role-based · 8 catch-all (best-effort) · "
            "9 spam-trap (known lists only) · 10 actual mailbox verification "
            "(not_supported — needs a real email-sending provider + recipient "
            "confirmation). Keyless DNS-over-HTTPS; per-domain caching."
        ),
        "input": {"types": ["text", "csv", "xlsx"], "max_lines": 1000000},
        "config_schema": {
            "input_column": {"type": "text", "label": "Email column", "default": "value"},
            "smtp_check": {
                "type": "boolean",
                "label": "Attempt SMTP check (layers 5 & 8)",
                "default": True,
            },
        },
    },
    {
        "id": "text-clean",
        "module": "text-intelligence",
        "name": "Text Cleaner (one-shot)",
        "phase": 1,
        "available": True,
        "credits_per_record": 1,
        "description": (
            "Run the full text-cleaning pipeline in one shot: mojibake repair, "
            "accent normalization, invisible character removal, emoji cleaning and "
            "whitespace collapsing — with a quality score before/after."
        ),
        "input": {"types": ["text", "csv", "xlsx"], "max_lines": 1000000},
        "config_schema": {
            "operations": {
                "type": "multiselect",
                "label": "Cleaning operations",
                "options": [
                    {"value": op, "label": op.replace("text.", "").replace("_", " ")}
                    for op in TEXT_OPERATIONS
                ],
                "default": TEXT_CLEAN_DEFAULT_OPS,
            },
            "input_column": {
                "type": "text",
                "label": "Input column (CSV)",
                "default": "value",
            },
            "include_report": {
                "type": "boolean",
                "label": (
                    "Include quality report columns "
                    "(adds _quality_before, _quality_after, _recommendations)"
                ),
                "default": False,
            },
            "batch_size": {"type": "number", "label": "Batch size", "default": 500, "min": 1},
        },
    },
    {
        "id": "english-translate",
        "module": "text-intelligence",
        "name": "English Translation",
        "phase": 3,
        "available": True,
        "processor": "english_translate",
        "credits_per_record": 1,
        "description": (
            "Translate text into English, one record per line. The source "
            "language is detected automatically per record (Portuguese, "
            "Spanish, French, German, Italian, Dutch, Polish, Turkish, "
            "Vietnamese, Indonesian and more), then translated through a "
            "keyless Google Translate endpoint — no API key, no account. "
            "Each output row carries the English text plus a Status "
            "('translated', 'unchanged' when it was already English, or "
            "'failed' when the request did not go through — in which case "
            "the original text is kept, never wiped)."
        ),
        "input": {
            "types": ["text", "csv", "xlsx"],
            "max_lines": 1000000,
            "placeholder": (
                "Gerente de Projetos Seniorexperiência em Agile\n"
                "Analista de Marketing Digital | Social Media\n"
                "Directeur Commercial - France"
            ),
        },
        "config_schema": {
            "input_column": {
                "type": "text",
                "label": "Text column (CSV)",
                "default": "value",
            },
            "batch_size": {
                "type": "number",
                "label": "Batch size (records per batch)",
                "default": 500,
                "min": 1,
            },
        },
    },
    {
        "id": "website-contacts",
        "module": "business-intelligence",
        "name": "Website Contact Finder",
        "phase": 2,
        "available": True,
        "processor": "web_contacts",
        "credits_per_record": 1,
        "description": (
            "Give it website URLs and get each site's public business contacts back in "
            "one run: emails, phone numbers and social media links (Facebook, LinkedIn, "
            "Instagram, X/Twitter, YouTube, Telegram, WhatsApp, TikTok, Pinterest, …). "
            "Crawls the homepage plus contact/about pages over plain HTTP — no browser "
            "needed (the --no-browser mode) — with SSRF-safe fetching."
        ),
        "input": {
            "types": ["text", "csv", "xlsx"],
            "max_lines": 1000000,
            "placeholder": "https://example.com\nhttps://company.org",
        },
        "config_schema": {
            "input_column": {
                "type": "text",
                "label": "URL column (CSV)",
                "default": "website",
            },
            "max_pages": {"type": "number", "label": "Max pages per site", "default": 3},
            "timeout": {"type": "number", "label": "Timeout per request (s)", "default": 8},
            "max_secs": {"type": "number", "label": "Hard time cap per site (s)", "default": 40},
            "guess": {
                "type": "boolean",
                "label": "Probe /contact, /about pages when nothing is found",
                "default": True,
            },
            "split_social_columns": {
                "type": "boolean",
                "label": "Split social links into one column per network",
                "default": False,
            },
            "respect_robots": {
                "type": "boolean",
                "label": "Respect robots.txt",
                "default": False,
            },
            "browser_fallback": {
                "type": "boolean",
                "label": "Headless browser fallback (needs Playwright; off = no-browser)",
                "default": False,
            },
            "batch_size": {"type": "number", "label": "Batch size (URLs per batch)", "default": 10, "min": 1},
        },
    },
    {
        "id": "company-url-finder",
        "module": "business-intelligence",
        "name": "Company URL Finder",
        "phase": 2,
        "available": True,
        "processor": "company_url_finder",
        "credits_per_record": 1,
        "description": (
            "Give it company names and get each company's official website URL back: "
            "Bing Maps business listing first (plain HTTP, no browser), then the "
            "Wikidata official-website record when its name matches yours exactly, "
            "then a Bing web-search top-3 fallback scored by domain-name match. "
            "Directory and social domains (Wikipedia, LinkedIn, Crunchbase, JustDial, "
            "…) are never accepted, and every hit ships with a 0-1 match score and "
            "high/low verdict."
        ),
        "input": {
            "types": ["text", "csv", "xlsx"],
            "max_lines": 1000000,
            "placeholder": "Acme Industries Pvt Ltd\nGlobex Corporation",
        },
        "config_schema": {
            "input_column": {
                "type": "text",
                "label": "Company column (CSV)",
                "default": "company_name",
            },
            "use_search_fallback": {
                "type": "boolean",
                "label": "Fall back to Bing web search when Maps has no listing",
                "default": True,
            },
            "use_wikidata": {
                "type": "boolean",
                "label": "Last-resort fallback: Wikidata official website (P856)",
                "default": True,
            },
            "threshold": {
                "type": "number",
                "label": "Min domain match score to accept a URL (0-1)",
                "default": 0.55,
            },
            "min_match": {
                "type": "number",
                "label": "Score required for a 'high' verdict (0-1)",
                "default": 0.7,
            },
            "delay_ms": {
                "type": "number",
                "label": "Polite delay between lookups (ms)",
                "default": 500,
            },
            "workers": {
                "type": "number",
                "label": "Parallel lookups (1-40)",
                "default": 16,
                "min": 1,
                "max": 40,
            },
            "timeout": {"type": "number", "label": "Request timeout (s)", "default": 15},
            "batch_size": {"type": "number", "label": "Batch size", "default": 200, "min": 1},
        },
    },
    {
        "id": "careers-page-finder",
        "module": "lead-generation",
        "name": "Careers Page Finder",
        "phase": 2,
        "available": True,
        "processor": "careers_page_finder",
        "credits_per_record": 1,
        "description": (
            "Give it company domains and get each company's real job-listings page "
            "back: probes common careers paths (/careers, /jobs, /open-positions, …) "
            "and careers./jobs. subdomains in parallel, scans the homepage for "
            "careers links, then follows 'View Jobs' / 'Current Openings' CTA "
            "buttons (140+ labels, data-href and onclick patterns) until it reaches "
            "the page that actually lists openings (JobPosting markup or listing "
            "signals). Same-domain rule only — external ATS boards (Greenhouse, "
            "Lever, Workday, Indeed, LinkedIn) are rejected. Companies that are "
            "hiring are your hottest leads."
        ),
        "input": {
            "types": ["text", "csv", "xlsx"],
            "max_lines": 1000000,
            "placeholder": "example.com\ncompany.org\nhttps://acme.in/about",
        },
        "config_schema": {
            "input_column": {
                "type": "text",
                "label": "Domain column (CSV)",
                "default": "web_domain",
            },
            "max_path_probes": {
                "type": "number",
                "label": "Common careers paths to probe",
                "default": 20,
            },
            "drill_hops": {
                "type": "number",
                "label": "CTA drill-down hops from landing to listings page",
                "default": 2,
            },
            "timeout": {"type": "number", "label": "Request timeout (s)", "default": 6},
            "max_secs": {
                "type": "number",
                "label": "Hard time cap per domain (s)",
                "default": 40,
            },
            "delay_ms": {
                "type": "number",
                "label": "Polite delay between domains (ms)",
                "default": 500,
            },
            "batch_size": {"type": "number", "label": "Batch size", "default": 10, "min": 1},
        },
    },
    {
        "id": "bing-business-finder",
        "module": "business-intelligence",
        "name": "Bing Map Business Finder",
        "phase": 2,
        "available": True,
        "processor": "bing_business_finder",
        "credits_per_record": 1,
        "bill_per_input": True,
        "description": (
            "Give it locations (one per line) plus a business type — e.g. "
            "'coffee shop' in London or 'ramen shop' in Tokyo, any city "
            "worldwide — and get every matching business Bing Maps knows "
            "about back in one CSV: name, address, phone, website and "
            "coordinates, found through the Bing Maps REST search (query variants "
            "x a geographic grid, so one location can yield up to 99 unique "
            "businesses). With 'extract contacts' on, each discovered website is "
            "also crawled for emails, phone numbers and social links — discovery "
            "plus the Website Contact Finder engine in a single run, no browser."
        ),
        "input": {
            "types": ["text", "csv", "xlsx"],
            "max_lines": 1000000,
            "placeholder": "London\nNew York\nTokyo",
        },
        "config_schema": {
            "input_column": {
                "type": "text",
                "label": "Location column (CSV)",
                "default": "location",
            },
            "business_type": {
                "type": "text",
                "label": "Business type (e.g. Tea stall, IT company)",
                "default": "",
            },
            "max_results": {
                "type": "number",
                "label": "Max businesses per location (5-99)",
                "default": 10,
            },
            "extract_contacts": {
                "type": "boolean",
                "label": "Crawl each website for emails/phones/social links",
                "default": True,
            },
            "max_pages": {"type": "number", "label": "Max pages per website", "default": 3},
            "max_secs": {
                "type": "number",
                "label": "Hard time cap per website (s)",
                "default": 25,
            },
            "timeout": {"type": "number", "label": "Request timeout (s)", "default": 10},
            "delay_ms": {
                "type": "number",
                "label": "Polite delay between Bing calls (ms)",
                "default": 700,
            },
            "batch_size": {
                "type": "number",
                "label": "Batch size (locations per batch)",
                "default": 5,
                "min": 1,
            },
        },
    },
    {
        "id": "job-title-extractor",
        "module": "job-intelligence",
        "name": "LinkedIn Job Title Extractor",
        "phase": 4,
        "available": True,
        "processor": "job_title_extractor",
        "credits_per_record": 1,
        "description": (
            "Paste LinkedIn-format headlines (one per line) or upload a CSV "
            "with a position/title column and get every row enriched with "
            "Primary Title, Skills, Department, Similarity and Status. The "
            "extractor pulls the literal title span out of noisy headlines "
            "('Senior Developer at Acme | Python, React' -> 'Senior "
            "Developer'), expands C-suite abbreviations (COO -> Chief "
            "Operating Officer), collects the skill phrases listed around "
            "the title (built-in + ESCO lexicons), classifies one of 32 "
            "departments and scores the title against ~44.8k O*NET "
            "canon titles (title >= 0.75, review >= 0.60, else noise) — "
            "everything runs locally, no external API."
        ),
        "input": {
            "types": ["text", "csv", "xlsx"],
            "max_lines": 1000000,
            "placeholder": (
                "Senior Software Engineer at Acme Corp | Python, React, AWS\n"
                "COO at Globex | Strategy, P&L, Operations\n"
                "Registered Nurse - ICU, BLS certified"
            ),
        },
        "config_schema": {
            "input_column": {
                "type": "text",
                "label": "Headline column (CSV)",
                "default": "position",
            },
            "extract_skills": {
                "type": "boolean",
                "label": "Extract skills from the headline",
                "default": True,
            },
            "score_similarity": {
                "type": "boolean",
                "label": "Score against O*NET titles (similarity + department fallback)",
                "default": True,
            },
            "batch_size": {
                "type": "number",
                "label": "Batch size (headlines per batch)",
                "default": 1000,
                "min": 1,
            },
        },
    },
    {
        "id": "stock-price-finder",
        "module": "company-intelligence",
        "name": "Global Stock Price Finder",
        "phase": 4,
        "available": True,
        "processor": "stock_price",
        "credits_per_record": 1,
        "description": (
            "Give it ticker symbols from any exchange — AAPL, RELIANCE.NS, "
            "7203.T, 0700.HK, SHEL.L, SAP.DE, 005930.KS, BTC-USD, ^NSEI — "
            "or company names like 'Reliance Industries', and get the latest "
            "quote back in one run: company name, exchange, currency, price, "
            "change and %, previous close, open, day high/low, 52-week "
            "high/low, 50/200-day averages, volume, market cap, shares "
            "outstanding, trailing/forward P/E, EPS, dividend yield, "
            "price-to-book, bid/ask, quote type, market state and quote time. "
            "Symbols may be written as NSE:RELIANCE or RELIANCE.NS; names are "
            "resolved to their best listing. Keyless global quotes from "
            "Yahoo Finance's public endpoint. Some exchanges are delayed and "
            "the public feed is not licensed for commercial redistribution — "
            "use a licensed market-data provider if you need redistribution rights. "
            "Very large lists are network-bound: rows the feed throttles are "
            "reported as RATE LIMITED instead of being guessed."
        ),
        "input": {
            "types": ["text", "csv", "xlsx"],
            "max_lines": 1000000,
            "placeholder": "AAPL\nRELIANCE.NS\n7203.T\n0700.HK\nBTC-USD",
        },
        "config_schema": {
            "input_column": {
                "type": "text",
                "label": "Ticker column (CSV)",
                "default": "symbol",
            },
            "resolve_names": {
                "type": "boolean",
                "label": "Resolve company names (and suffix-less tickers) to a listing",
                "default": True,
            },
            "batch_size": {
                "type": "number",
                "label": "Batch size (symbols per batch)",
                "default": 50,
                "min": 1,
            },
        },
    },
    {
        "id": "linkedin-job-finder",
        "module": "job-intelligence",
        "name": "LinkedIn Job Finder",
        "phase": 4,
        "available": True,
        "processor": "linkedin_jobs",
        "bill_per_input": True,
        "credits_per_record": 1,
        "description": (
            "Find live LinkedIn postings by company, job title and location. "
            "Paste companies (or the text format 'Company | Job Title | "
            "Location'), or upload a CSV with company/title/location columns; "
            "every matched posting becomes a row with job title, company, "
            "location, posted date, job URL and a company-match score. "
            "Optionally fetch each posting's full description, seniority, "
            "employment type, job function, industries, skills, salary, "
            "experience and education. Uses LinkedIn's public guest endpoint "
            "— no login, cookie, key or paid API. LinkedIn throttles "
            "anonymous traffic hard: requests are spaced 1.5 s apart, a "
            "throttled edge host is rotated, and if every host refuses the "
            "run pauses; affected searches are reported as RATE LIMITED or "
            "PARTIAL instead of being guessed, so wait a minute and rerun "
            "those rows. Billing is per submitted search (one input row), not "
            "per job returned. Keep lists small (tens to a few hundred "
            "searches per run). Public guest data is not a licensed feed; "
            "respect LinkedIn's terms when reusing it."
        ),
        "input": {
            "types": ["text", "csv", "tsv", "xlsx"],
            "max_lines": 1000000,
            "placeholder": (
                "Google | Software Engineer | India\n"
                "Microsoft | Data Scientist | United States\n"
                "Amazon | Business Analyst | Bengaluru\n"
                "Infosys"
            ),
        },
        "config_schema": {
            "input_column": {
                "type": "text",
                "label": "Company / search column (CSV) — repo: COMPANY_NAME",
                "default": "COMPANY_NAME",
            },
            "title_column": {
                "type": "text",
                "label": "Job title column (optional)",
                "default": "title",
            },
            "location_column": {
                "type": "text",
                "label": "Location column (optional) — repo: COUNTRY",
                "default": "COUNTRY",
            },
            "default_title": {
                "type": "text",
                "label": "Title / keywords for every search (optional)",
                "default": "",
            },
            "default_location": {
                "type": "text",
                "label": "Location for every search (optional)",
                "default": "",
            },
            "match_company": {
                "type": "boolean",
                "label": (
                    "Only keep jobs at the input company "
                    "(turn off to search by job title instead)"
                ),
                "default": True,
            },
            "company_threshold": {
                "type": "number",
                "label": "Company name match threshold (%)",
                "default": 80,
                "min": 0,
                "max": 100,
            },
            "fetch_details": {
                "type": "boolean",
                "label": (
                    "Fetch full job details (description, seniority, skills — "
                    "one extra request per job)"
                ),
                "default": False,
            },
            "max_jobs": {
                "type": "number",
                "label": "Maximum jobs per search",
                "default": 25,
                "min": 1,
                "max": 100,
            },
            "posted_within": {
                "type": "number",
                "label": "Posted within days (0 = any time)",
                "default": 0,
                "min": 0,
                "max": 365,
            },
            "remote_only": {
                "type": "boolean",
                "label": "Remote jobs only",
                "default": False,
            },
            "batch_size": {
                "type": "number",
                "label": "Searches per batch (requests are serialised — keep small)",
                "default": 1,
                "min": 1,
            },
        },
    },
    # ------------------------------------------------------------------
    # Lead Discovery (Phase 4)
    # ------------------------------------------------------------------
    {
        "id": "prospect-finder",
        "module": "lead-discovery",
        "name": "Prospect Finder",
        "phase": 4,
        "available": True,
        "processor": "prospect_finder",
        "bill_per_input": True,
        "credits_per_record": 1,
        "description": (
            "Find people, not job ads. Give it a name, a job title, a "
            "company and/or a location (or one free-text line like "
            "'data engineer at Acme Corp, Bengaluru' — CSV lines also "
            "accept 'Name | Company | Title | Location') and it searches "
            "the public web for matching profile pages, then reads each "
            "public LinkedIn profile anonymously for name, headline, "
            "current employer and location. No login, cookie or API key "
            "is ever used: when LinkedIn refuses an anonymous request the "
            "row is reported as PARTIAL / BLOCKED / RATE LIMITED with the "
            "public search-result data that is available — never as an "
            "invented person. Billing is per submitted search (one input "
            "row), not per prospect returned. LinkedIn throttles "
            "anonymous traffic hard, so keep lists to tens/hundreds of "
            "searches per run and re-run throttled rows later. Public "
            "profile data is not a licensed feed — respect LinkedIn's "
            "terms and local privacy law when reusing it."
        ),
        "input": {
            "types": ["text", "csv", "tsv", "xlsx"],
            "max_lines": 1000000,
            "placeholder": (
                "Nitin Sharma | Google | Data Engineer | Bengaluru\n"
                "Ritu Verma | Infosys | HR Manager | Pune\n"
                "sales head at Acme Corp, Bengaluru"
            ),
        },
        "config_schema": {
            "input_column": {
                "type": "text",
                "label": "Free-text query column (CSV) — 'Name | Company | Title | Location'",
                "default": "query",
            },
            "name_column": {"type": "text", "label": "Person name column", "default": "name"},
            "company_column": {"type": "text", "label": "Company column", "default": "company"},
            "title_column": {"type": "text", "label": "Job title column", "default": "title"},
            "location_column": {"type": "text", "label": "Location column", "default": "location"},
            "max_prospects": {
                "type": "number",
                "label": "Max prospects per search (1-50)",
                "default": 10,
                "min": 1,
                "max": 50,
            },
            "fetch_profiles": {
                "type": "boolean",
                "label": "Fetch each public profile page (name, headline, employer, location)",
                "default": True,
            },
            "timeout": {"type": "number", "label": "Request timeout (s)", "default": 15},
            "delay_ms": {
                "type": "number",
                "label": "Polite delay between searches (ms)",
                "default": 600,
            },
            "workers": {
                "type": "number",
                "label": "Parallel searches per batch (1-20)",
                "default": 6,
                "min": 1,
                "max": 20,
            },
            "batch_size": {"type": "number", "label": "Rows per batch", "default": 25, "min": 1},
        },
    },
    {
        "id": "decision-maker-extractor",
        "module": "lead-discovery",
        "name": "Decision-Maker Extractor",
        "phase": 4,
        "available": True,
        "processor": "decision_maker",
        "bill_per_input": True,
        "credits_per_record": 1,
        "description": (
            "One company in, one row per decision-making role out. For "
            "each company it searches the public web for the requested "
            "roles (CEO, Founder, HR Manager, IT Manager, Sales Manager "
            "by default — edit the list) on public profile pages, and "
            "also reads the company's own about/team page for people it "
            "publishes itself. Every row says where the person came from "
            "(LinkedIn public page / company website) and a role with no "
            "public match comes back as NOT FOUND instead of a guess; a "
            "throttled search comes back as RATE LIMITED. Nothing is "
            "logged into anywhere. Billing is per submitted company, not "
            "per role row returned."
        ),
        "input": {
            "types": ["text", "csv", "tsv", "xlsx"],
            "max_lines": 1000000,
            "placeholder": "Google\nMicrosoft\nInfosys",
        },
        "config_schema": {
            "input_column": {"type": "text", "label": "Company column (CSV)", "default": "company"},
            "domain_column": {
                "type": "text",
                "label": "Company website column (optional, skips the domain lookup)",
                "default": "domain",
            },
            "roles": {
                "type": "text",
                "label": "Roles to find (comma separated)",
                "default": "CEO, Founder, HR Manager, IT Manager, Sales Manager",
            },
            "max_roles": {
                "type": "number",
                "label": "Max roles per company (1-10)",
                "default": 5,
                "min": 1,
                "max": 10,
            },
            "max_per_role": {
                "type": "number",
                "label": "Max people per role (1-5)",
                "default": 1,
                "min": 1,
                "max": 5,
            },
            "fetch_profiles": {
                "type": "boolean",
                "label": "Fetch each public profile page for the full headline",
                "default": True,
            },
            "use_company_pages": {
                "type": "boolean",
                "label": "Also read the company's own about/team page",
                "default": True,
            },
            "timeout": {"type": "number", "label": "Request timeout (s)", "default": 15},
            "delay_ms": {
                "type": "number",
                "label": "Polite delay between searches (ms)",
                "default": 500,
            },
            "workers": {
                "type": "number",
                "label": "Parallel companies per batch (1-12)",
                "default": 4,
                "min": 1,
                "max": 12,
            },
            "batch_size": {"type": "number", "label": "Companies per batch", "default": 10, "min": 1},
        },
    },
    {
        "id": "company-prospect-list",
        "module": "lead-discovery",
        "name": "Company Prospect List",
        "phase": 4,
        "available": True,
        "processor": "company_prospect",
        "bill_per_input": True,
        "credits_per_record": 1,
        "description": (
            "Turn an audience into a list of company websites. Describe "
            "the target — industry, location and optionally the role "
            "you're hiring for (or just one free-text line like 'HR "
            "software companies in India') — and it searches the public "
            "web for companies serving that audience, drops directories, "
            "job boards and social networks so every row is a real "
            "company site, and fetches each homepage to label it with "
            "the name the company publishes itself. Billing is per "
            "submitted audience row, not per company returned. An "
            "unreachable homepage is marked PARTIAL, and a throttled "
            "search is reported as RATE LIMITED rather than guessed."
        ),
        "input": {
            "types": ["text", "csv", "tsv", "xlsx"],
            "max_lines": 1000000,
            "placeholder": (
                "HR software companies in India\n"
                "Coffee roasters in London hiring barista\n"
                "dentists in Berlin"
            ),
        },
        "config_schema": {
            "input_column": {
                "type": "text",
                "label": "Free-text audience column (CSV)",
                "default": "query",
            },
            "industry_column": {"type": "text", "label": "Industry column", "default": "industry"},
            "location_column": {"type": "text", "label": "Location column", "default": "location"},
            "title_column": {
                "type": "text",
                "label": "Hiring / job-title column (optional)",
                "default": "title",
            },
            "max_companies": {
                "type": "number",
                "label": "Max companies per audience (1-50)",
                "default": 10,
                "min": 1,
                "max": 50,
            },
            "verify_website": {
                "type": "boolean",
                "label": "Fetch each homepage to confirm the site and read its name",
                "default": True,
            },
            "timeout": {"type": "number", "label": "Request timeout (s)", "default": 12},
            "delay_ms": {
                "type": "number",
                "label": "Polite delay between searches (ms)",
                "default": 600,
            },
            "workers": {
                "type": "number",
                "label": "Parallel audiences per batch (1-20)",
                "default": 6,
                "min": 1,
                "max": 20,
            },
            "batch_size": {"type": "number", "label": "Rows per batch", "default": 25, "min": 1},
        },
    },
    {
        "id": "audience-scorer",
        "module": "lead-discovery",
        "name": "Audience Scorer",
        "phase": 4,
        "available": True,
        "processor": "audience_scorer",
        "bill_per_input": True,
        "credits_per_record": 1,
        "description": (
            "Decide which rows are actually your target audience — "
            "entirely offline, no network and no API. Describe the "
            "audience once (target job titles, industries, locations "
            "and free keywords) and every row gets a 0-100 "
            "audience_score, an A/B/C/D segment, the exact terms that "
            "matched and a per-signal score breakdown so you can see "
            "why. Only signals you configured (and that exist in the "
            "row) count, so a file without an industry column is never "
            "penalised for missing one. Deterministic: the same input "
            "always produces the same score."
        ),
        "input": {
            "types": ["text", "csv", "tsv", "xlsx", "json"],
            "max_lines": 1000000,
            "placeholder": (
                "Senior Data Engineer at Acme | Bengaluru | IT services\n"
                "HR Manager at Globex | Pune | Recruitment"
            ),
        },
        "config_schema": {
            "target_titles": {
                "type": "text",
                "label": "Target job titles (comma separated)",
                "default": "",
            },
            "target_industries": {
                "type": "text",
                "label": "Target industries (comma separated)",
                "default": "",
            },
            "target_locations": {
                "type": "text",
                "label": "Target locations (comma separated)",
                "default": "",
            },
            "target_keywords": {
                "type": "text",
                "label": "Target keywords, matched against every column",
                "default": "",
            },
            "title_column": {"type": "text", "label": "Title column", "default": "title"},
            "industry_column": {"type": "text", "label": "Industry column", "default": "industry"},
            "location_column": {"type": "text", "label": "Location column", "default": "location"},
            "min_score": {
                "type": "number",
                "label": "Qualify rows scoring at least this (0-100)",
                "default": 60,
                "min": 0,
                "max": 100,
            },
            "batch_size": {"type": "number", "label": "Rows per batch", "default": 1000, "min": 1},
        },
    },
]


def list_modules() -> list[dict[str, Any]]:
    out = []
    for m in MODULES:
        item = dict(m)
        item["tools"] = [t for t in TOOLS if t["module"] == m["id"]]
        item["available_tool_count"] = sum(1 for t in item["tools"] if t["available"])
        out.append(item)
    return out


def get_tool(tool_id: str) -> dict[str, Any] | None:
    return next((t for t in TOOLS if t["id"] == tool_id), None)


def list_tools(module_id: str | None = None, available_only: bool = False) -> list[dict[str, Any]]:
    tools = TOOLS
    if module_id:
        tools = [t for t in tools if t["module"] == module_id]
    if available_only:
        tools = [t for t in tools if t["available"]]
    return tools
