# Deploy FIDLEADS — 100% free, no credit card anywhere

Four free tiers, zero cost, verified against official docs in December 2026:

```
Browser ──► Cloudflare Worker            free: static React build + /api proxy
                    │                    never sleeps, unlimited static bandwidth
                    ▼
           Render Web Service           free: FastAPI + job engine (Docker)
                    │                    512 MB RAM · 750 instance-hours/month
                    │                    spins down after 15 min idle, wakes in ~1 min
        ┌───────────┴───────────┐
        ▼                       ▼
   Neon Postgres            Backblaze B2
   free: 1 GB storage,      free: 10 GB storage,
   100 compute-hrs/mo,      never expires,
   never expires            survives Render's wiped filesystem
```

| Piece | Provider | Free limit | Card? |
|---|---|---|---|
| Frontend + API proxy | Cloudflare Workers | 100k requests/day, static assets free, 3,000 build-min/mo | No |
| Backend | Render Web Service | 512 MB RAM, 750 instance-hours/mo, 15-min spin-down | No |
| Database | Neon Postgres | 1 GB storage, 100 compute-hrs/mo, scales to zero | No |
| File storage | Backblaze B2 | 10 GB, never expires | No |

> **Why not Render's free Postgres?** It is deleted **30 days** after creation.
> Neon has no expiry — that's the only reason it's in this list.
>
> **Why B2?** Render's free filesystem is **ephemeral**: local files are lost
> on every redeploy and every 15-minute spin-down. Job outputs are mirrored
> to B2 and restored on demand, so `/results` and `/download` keep working.

**Total: $0/month.**

---

## What you need (all free, ~15 min total)

Accounts: **GitHub** (you have it) · **Render** · **Neon** · **Backblaze** · **Cloudflare**.

---

## Step 1 — Database on Neon (~3 min)

1. Sign up at <https://neon.tech> → **Create project** (Free plan, AWS region
   closest to you).
2. In the project dashboard, copy the connection string. It looks like:
   ```
   postgresql+psycopg2://neondb_owner:npg_XXXX@ep-abc123.aws.neon.tech/neondb?sslmode=require
   ```
   Use the **Pooled** endpoint if Neon offers both — either works.
3. Keep it for Step 2. Nothing else to do: the backend creates all tables and
   seeds the pricing plans automatically on first start.

## Step 2 — Backend on Render (~10 min)

1. <https://render.com> → **Sign up with GitHub** (no card).
2. **New → Web Service** → connect `vinut007/FidLeads`.
3. Settings:
   | Field | Value |
   |---|---|
   | Name | `fidleads` |
   | Region | closest to you |
   | Runtime | **Docker** (Dockerfile is at the repo root) |
   | Instance Type | **Free** |
4. Under **Environment**, add (or let `render.yaml` seed them — if Render
   offers to use the blueprint, accept it and fill the `sync: false` values):

   | Key | Value |
   |---|---|
   | `DATABASE_URL` | your Neon string from Step 1 |
   | `SECRET_KEY` | long random string (Render can generate one) |
   | `ENV` | `production` |
   | `CORS_ORIGINS` | your Worker URL from Step 4 (fill it in later) |
   | `FRONTEND_DIST` | `/app/frontend/dist` |
   | `STORAGE_DIR` | `/app/backend/storage` |
   | `STORAGE_BACKEND` | `local` now → `b2` after Step 3 |
   | `UNLIMITED_CREDITS` | `false` (see "Credits" below) |

5. **Create Web Service** → first build ≈ 3–4 min (npm build + pip install).
6. Open `https://fidleads-xxxx.onrender.com/health` →
   `{"status":"ok", ...}` means the API is live. Visiting `/` already shows
   the React app (Render serves it too), so the app works even before Step 4.

## Step 3 — Durable files on Backblaze B2 (~5 min) — required for downloads

Without this, result downloads break after Render's next spin-down.

1. <https://www.backblaze.com> → **Sign Up** → open **B2 Cloud Storage** →
   **Create a Bucket**: name `fidleads-outputs`, **Private**, region = your
   Render region (e.g. `us-west`).
2. **Application Keys → Add a New Application Key**: name it `fidleads-render`,
   scope it to that bucket, copy both values **now** (the secret shows once).
3. Back on Render → your service → **Environment**:
   | Key | Value |
   |---|---|
   | `B2_KEY_ID` | the key ID (application key ID) |
   | `B2_APPLICATION_KEY` | the application key |
   | `B2_BUCKET_NAME` | `fidleads-outputs` |
   | `STORAGE_BACKEND` | `b2` |
4. **Save** → Render redeploys automatically.

Every finished job now uploads its CSV+JSON to B2; if the local copy is gone,
the API restores it from B2 on the next download.

## Step 4 — Frontend on Cloudflare Workers (~10 min)

1. Edit `worker/wrangler.toml` and set `BACKEND_URL` to your Render URL
   (no trailing slash):
   ```toml
   [vars]
   BACKEND_URL = "https://fidleads-xxxx.onrender.com"
   ```
   Commit + push.
2. <https://dash.cloudflare.com> → **Workers & Pages → Create → Import a
   repository** (Git) → authorize → select `vinut007/FidLeads`:
   | Field | Value |
   |---|---|
   | Project name | `fidleads` |
   | Root directory | `worker` |
   | Build command | `npm install` |
   | Deploy command | `npx wrangler deploy` |
3. Deploy. Cloudflare builds the React app (via `wrangler`'s build step in
   `wrangler.toml`), uploads the assets and the proxy, and gives you
   `https://fidleads.<account>.workers.dev`.
4. Go back to Render and set `CORS_ORIGINS` to that URL (kept for direct
   Render-URL access; same-origin Worker traffic needs no CORS).

That's it — the Worker serves the UI, proxies `/api/*` to Render (streaming
uploads, so 50 MB files pass through Cloudflare's 100 MB free-plan limit
fine), and falls back to `index.html` for SPA routes.

## Step 5 — Verify (2 min)

1. Open the **Worker URL** → app loads (first visit after idle can take
   ~1 min: Render is waking up).
2. Register → dashboard appears (tables were created automatically).
3. Run a small job (e.g. Text Intelligence → English Translation, 5 lines).
4. Download the CSV **and** confirm it's in your B2 bucket (bucket → Files).
5. Wait 16 minutes with no traffic, come back: first request wakes Render
   (~1 min), then run the job again — download must still work (comes from
   B2 now, not the wiped local disk).

---

## Run the same image locally

```powershell
docker build -t fidleads .
docker run --rm -p 8000:8000 `
  -e DATABASE_URL="postgresql+psycopg2://user:pass@host/db?sslmode=require" `
  -e SECRET_KEY="change-me" -e ENV=production fidleads
# → http://localhost:8000  (SPA + API on one origin)
```

Optional ML extras (the numeric **Similarity** column):

```powershell
docker build --build-arg WITH_ML=1 -t fidleads-ml .
```

Without it the extractor still works — regex stages always run, and
`Similarity`/`Status` stay **empty** rather than showing a made-up score.

> **Measured RAM (this project, Dec 2026):** the full app idles at
> **~110 MB**, but loading `sentence-transformers` + `torch` + the O*NET
> embeddings peaks at **~693 MB** — *more than Render free's 512 MB*, which
> would get the service OOM-killed. So on Render keep the default
> `WITH_ML=0`. Enable `WITH_ML=1` only on instances with **≥ 1 GB RAM**
> (or run it locally). Render's $25/mo 2 GB instance would fit it; nothing
> on the free tier does.

---

## Limits you should know (all verified Dec 2026)

| Limit | Value | What it means for you |
|---|---|---|
| Render free hours | 750/month/workspace | Spun-down time is free; one always-idle service would consume ~720 h. Heavy daily use can exhaust them → services suspend until the next month. |
| Render spin-down | 15 min idle → sleep, ~1 min wake | Visitors see a brief loading page; active job polling keeps it awake. |
| Render free RAM | 512 MB | App idles at ~110 MB (measured) — fits easily. ML extras peak at ~693 MB, so `WITH_ML` must stay `0` here. |
| Render filesystem | Ephemeral | Local files lost on redeploy/spin-down → that's why B2 exists. |
| Render bandwidth | 5 GB/month included | Exceeding it suspends free services until next month (no card on file). |
| Neon free | 1 GB, 100 CU-hrs/mo, scales to zero | Job payloads (input rows) live in Postgres — a 1M-row job's payload is ~100 MB. |
| B2 free | 10 GB, egress free up to 3× storage | Years of outputs at hobby scale. |
| Workers free | 100k req/day, 10 ms CPU, 128 MB RAM | The Worker only relays bytes; your frontend polls ~1 req/1.2 s while a job runs. |
| Cloudflare request body | 100 MB (free zone) | Covers `MAX_UPLOAD_MB=50`. |
| Upload size | 50 MB (`MAX_UPLOAD_MB`) | Parsed in memory, rows stored in Postgres. |

### Credits (billing)

`UNLIMITED_CREDITS=false` (the default here) means real limits:
**FREE plan = 100 credits/month**, 1 credit per record. For a public demo
where visitors should try bigger jobs, set `UNLIMITED_CREDITS=true` on
Render — that disables credit checks entirely (fine for demos, never for
production). Otherwise visitors see an honest `402 insufficient_credits`
when they exceed their plan.

### What is intentionally *not* free-tier

- **1M-row jobs**: payload + output approach Neon's 1 GB and Render's RAM.
  Fine for ≤ ~100k rows on free tier.
- **Long-running translation of 1M rows (~83 min)**: Render may suspend free
  services that generate unusually high outbound API traffic.

---

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `404 Output file missing` on download | `STORAGE_BACKEND` is still `local` and the service restarted — finish Step 3. |
| `B2 authorization failed` in job error | Wrong `B2_KEY_ID`/`B2_APPLICATION_KEY` (use the secret key, not the ID). |
| `402 insufficient_credits` | FREE plan is 100 credits/mo — raise the plan or set `UNLIMITED_CREDITS=true` for demos. |
| First request takes ~1 min | Render cold start after 15 min idle — normal on free tier. |
| `Similarity` column empty | ML extras not installed (default) — and they can't be: measured peak with `torch` + model is ~693 MB vs Render free's 512 MB. Run `WITH_ML=1` locally or on a ≥1 GB instance. |
| Service suspended for traffic | Render's free "service-initiated traffic" threshold (heavy outbound calls) — upgrade or reduce batch sizes. |
| Render Postgres "expires in 30 days" email | You created Render's free DB by mistake — this guide uses Neon, which never expires. |
| Worker deploy fails on `wrangler` | Root directory must be `worker`, and `wrangler.toml`'s `BACKEND_URL` must be set. |
