# syntax=docker/dockerfile:1
# FIDLEADS — single image: FastAPI backend + built React frontend.
# Deployed as a Render Web Service (free tier) — see DEPLOY.md.

# ---- Stage 1: React frontend build -------------------------------------
FROM node:20-slim AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---- Stage 2: FastAPI backend ------------------------------------------
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app/backend

# Editable install keeps scoring.py's data paths (backend/data/...) valid.
COPY backend/pyproject.toml ./
COPY backend/app ./app
RUN pip install -e .

# O*NET canon data used by title-extraction similarity scoring.
COPY backend/data ./data

# Build-time smoke test: the package must import completely and the
# scoring data must sit where scoring.py resolves it (backend/data/...).
RUN python -c "import app.main" \
    && python -c "from app.services.title_extraction.scoring import DATA_DIR; assert DATA_DIR.is_dir(), DATA_DIR"

# Optional ML extras (the numeric "Similarity" column). Off by default:
# measured footprint of the full app is ~110 MB, but with sentence-
# transformers + torch + the model loaded it peaks at ~690 MB — over the
# 512 MB of Render's free tier, which would OOM-kill the service. Enable
# ONLY on instances with >= 1 GB RAM: --build-arg WITH_ML=1
ARG WITH_ML=0
RUN if [ "$WITH_ML" = "1" ]; then pip install "sentence-transformers>=3.0"; fi

COPY --from=frontend /src/dist /app/frontend/dist

ENV FRONTEND_DIST=/app/frontend/dist \
    STORAGE_DIR=/app/backend/storage

EXPOSE 8000
# Render assigns $PORT (10000); local docker runs fall back to 8000.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
