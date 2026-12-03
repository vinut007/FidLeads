# FIDLEADS

**Business Intelligence · Lead Generation · Data Intelligence · Automation**

A production-oriented subscription SaaS platform with 15 modules, shipped incrementally.
**Phase 1 (first deliverable)** is complete and runs locally.

---

## What's in Phase 1

| Area | Status |
| --- | --- |
| Project structure (backend + frontend) | ✅ |
| Premium landing page (English only) | ✅ |
| Auth: register / login / refresh-rotation / logout / me | ✅ |
| Main dashboard — every number from real DB queries | ✅ |
| Sidebar navigation for all 15 modules (+ billing) | ✅ |
| Reusable tool-page template (input → config → run → progress → results → download) | ✅ |
| One-shot text cleaning pipeline (real processing, real job engine) | ✅ |
| Subscription / credits / usage architecture | ✅ |
| Razorpay **test-mode** checkout with server-side HMAC verification | ✅ |
| DB schema + Alembic migrations (23 tables) | ✅ |
| 31 pytest tests, all passing | ✅ |

Modules without live tools render their module page with a "ships in Phase N" state —
navigation and API contracts already exist, no dead buttons.

---

## Architecture

```
fidleads/
├── backend/          FastAPI + SQLAlchemy + Alembic + PostgreSQL
│   ├── app/
│   │   ├── api/v1/       auth, billing, dashboard, projects, notifications, tools, jobs
│   │   ├── core/         config, security (JWT), database, rate limiting, audit
│   │   ├── engine/       ← the heart
│   │   │   ├── registry.py       operation registry (id, config schema, cost)
│   │   │   ├── pipeline.py       composes operations into one pass
│   │   │   ├── job_manager.py    batching, leases, retries (3 passes), credits, cancellation
│   │   │   └── operations/       text.py (mojibake, accents, invisible, emoji, …)
│   │   ├── models/       21 ORM models (tenant-scoped)
│   │   └── services/     tools_catalog (15 modules), billing, dashboard
│   └── tests/            31 tests (auth, billing, tools, projects, text ops)
└── frontend/         React + TS + Vite + Tailwind
    └── src/
        ├── lib/          api client (auto token refresh), auth, theme, types
        ├── components/   Sidebar (16 nav items), Topbar, UI primitives
        ├── layouts/      AppLayout (protected)
        └── features/     landing, auth, dashboard, modules, tools (template), billing
```

**Key design decision:** tools are *predefined pipelines* over a shared operation registry.
The same engine will power workflows and distributed ARQ workers in Phase 6 **without schema
changes** — Phase 1 runs jobs via FastAPI `BackgroundTasks`, but `processing_jobs` /
`processing_tasks` tables already model leases, sequences and retries for distributed workers.

---

## Prerequisites (native installs, no Docker)

- Python 3.12
- PostgreSQL 14+ (18 tested)
- Node.js 18+
- Redis (optional in Phase 1 — in-memory rate-limit fallback is used if absent)

## Setup

### 1. Database

```powershell
# psql as postgres
CREATE ROLE fidleads LOGIN PASSWORD 'fidleads';
CREATE DATABASE fidleads OWNER fidleads;
```

### 2. Backend

```powershell
cd fidleads/backend
python -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]"

# .env is already provisioned for local dev (see .env.example for all vars)
.\.venv\Scripts\alembic upgrade head        # apply migrations
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

API docs: <http://127.0.0.1:8000/docs> · health: <http://127.0.0.1:8000/health>

### 3. Frontend

```powershell
cd fidleads/frontend
npm install
npm run dev          # http://localhost:5173  (proxies /api → :8000)
```

### 4. Tests

```powershell
cd fidleads/backend
.\.venv\Scripts\python.exe -m pytest -q     # 31 passed
```

---

## Payments (Razorpay test mode)

Payments are **never trusted client-side**:

1. `POST /api/v1/billing/checkout` creates a Razorpay *order* server-side.
2. Browser completes checkout (Razorpay modal).
3. `POST /api/v1/billing/verify` validates `order_id + payment_id` with
   **HMAC-SHA256 signature verification** before the subscription is activated.
4. Webhook (`/billing/webhook`) is also signature-verified for redundancy.

Add to `backend/.env` to enable checkout:

```
RAZORPAY_KEY_ID=rzp_test_xxxxx
RAZORPAY_KEY_SECRET=xxxxx
RAZORPAY_WEBHOOK_SECRET=xxxxx
```

Without these, the UI shows a clear "payments not configured" notice — everything else works.

**Plans:** Free ₹0 (100 credits/mo) · Starter ₹999 · **Pro ₹4,599** · Business ₹9,999 ·
Enterprise custom. Listed prices are GST-inclusive; `GST_PERCENT` (default 18) is configurable
and invoices store the tax breakdown.

---

## One-shot cleaning (flagship Phase 1 tool)

Every tool = a predefined pipeline. The Text Cleaner chains, **in a single run**:

1. `fix_mojibake` — ftfy-first repair (handles mixed strings where mojibake sits next to
   emoji / zero-width / non-latin-1 chars like `€` `Œ`), with a segment-based
   latin-1/cp1252 fallback (up to 3 encoding levels)
2. `normalize_accents` — strip / compose / NFKD
3. `remove_invisible` — zero-width, BOM, control chars (keeps `\n` `\t`)
4. `remove_emoji` — pictographs, variation selectors, ZWJ sequences
5. `collapse_whitespace` — trim, collapse runs, limit blank lines
6. + `normalize_fullwidth` (【→[, →→->), `normalize_math_style` (𝙏𝙤𝙪𝙧→Tour),
   `remove_non_ascii`, `dedupe`, `validate_json`, `truncation_check`, `detect_encoding`

Quality score (0–100) is reported **before and after**, with recommendations.

```
IN : "  CrÃ©me brÃ»lÃ©e  éâ€Œ  "     (quality 18.4)
OUT: "Creme brulee e"                 (quality 100.0)
```

Jobs run as tracked background work: batching → leases → up to 3 retry passes → merged
output (CSV / JSON / XLSX) → credit consumption only on success → full processing history.

---

## Phase 2 · Business Intelligence (live)

Three tools in the **Business Intelligence** module, all plain-HTTP (no headless browser)
and all run through the shared job engine (batching, retries, credits, history, CSV/JSON/XLSX
export):

### Website Contact Finder
Input: website URLs → output `emails | phones | socials | pages_scraped | status`.
Port of [Companies-email-phone-number-social-link-finder](https://github.com/vinut007/Companies-email-phone-number-social-link-finder-based-on-web-url)
(`scrape_contacts.py`, `--no-browser` mode): crawls homepage + contact/about links +
`/contact` path guessing; linear-time email scan with `[at]`/`[dot]` deobfuscation;
confidence-scored phone extraction (`tel:` / `wa.me` / labelled / bare); 30+ social
networks (split into per-network columns on request). SSRF guard validates **every
redirect hop**; optional `robots.txt` respect.

### Company URL Finder
Input: company names → output `url | score | match | source | status`.
Port of [Bing-Company-url-finder](https://github.com/vinut007/Bing-Company-url-finder)
(`newenrich.py`, no-browser mode): Bing Maps overlay API → Wikidata official-website
record (a near-exact entity-label match outranks search hits, so subsidiaries never
displace the corporate site) → Bing web-search top-3 with the reference's
domain-scoring heuristic (legal-suffix stripping, geo-token damping, initials
matching, directory/social blocklist) + query escalation. Every hit ships a 0–1
score and a high/low verdict.

### Bing Map Business Finder (combined tool)
Input: locations (one per line) + a business type → output
`location | business_type | business_name | address | city | region | country | phone |
website | latitude | longitude | emails | phones | social_links | pages_scraped |
contacts_status | status`. One run does **discovery + contact extraction**: Bing Maps
REST `LocalSearch` (sessionKey from the Maps page — the legacy `/overlaybfpr` HTML
endpoint is dead) fans out over query variants ("tea stall in Chennai", "tea stall
Chennai", bare term under the map view) × a geographic grid (geocoded bbox → full view →
4 quadrants → 16 sub-cells), de-duplicating by name+coordinates until the requested
5–99 unique businesses are collected; `ck/a`-wrapped website URLs are decoded to their
real origins; then every website is crawled by the Website Contact Finder engine for
emails/phones/social links (toggleable). Credits bill per submitted location — the
same unit the pre-flight credit check uses.

---

## Phase 2 · Lead Generation (live)

### Careers Page Finder
Input: company domains → output `domain | company_url | careers_url | status`.
Port of [COMPANY-CAREERS-PAGE--FINDING](https://github.com/vinut007/COMPANY-CAREERS-PAGE--FINDING)
(`find_careers.py`, already plain HTTP): probes common careers paths
(`/careers`, `/jobs`, `/open-positions`, `/vacancies`, `/join-us`, EU-language
variants…) and `careers.`/`jobs.` subdomains in parallel → scans the homepage
for same-domain careers links → drills through "View Jobs" / "Current Openings"
CTA buttons (140+ real-world labels, `data-href`/`onclick` patterns) up to 2 hops
to the page that actually lists openings (JobPosting JSON-LD or listing signals).
**Same-domain rule only** — external ATS boards (Greenhouse, Lever, Workday,
Indeed, LinkedIn…) are rejected. Every fetch is SSRF-guarded per redirect hop.

---

## Security

- JWT access tokens (30 min) + refresh-token **rotation** with reuse detection
- bcrypt password hashing; tenant isolation on every query (org-scoped)
- Rate limiting (Redis if available, in-memory fallback otherwise)
- Audit logs for sensitive actions; hashed API keys (Phase 6 module ready)
- `robots.txt` / SSRF-safe fetch guards designed for later crawling modules

---

## Roadmap

- **Phase 2 (in progress)** — ✅ Business Intelligence live (Website Contact Finder,
  Company URL Finder, Bing Map Business Finder); ✅ Lead Generation live (Careers
  Page Finder); next: Website Contact Extractor
  (reference: [vinut007/COMPANY-CAREERS-PAGE--FINDING](https://github.com/vinut007/COMPANY-CAREERS-PAGE--FINDING),
  [vinut007/Bing-Company-url-finder](https://github.com/vinut007/Bing-Company-url-finder))
- **Phase 3** — Email/Phone/Text intelligence modules
- **Phase 4** — Job title extraction, company enrichment, data extraction, file conversion
- **Phase 5** — AI + analytics modules
- **Phase 6** — Distributed workers (ARQ), workflows, developer API keys
- **Phase 7** — Teams, RBAC UI, audit log viewer

Text-cleaning engine informed by
[vinut007/Clean-Text-Modify](https://github.com/vinut007/Clean-Text-Modify) (`vmodel/clean_text.py`).
