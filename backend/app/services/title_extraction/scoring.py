"""O*NET similarity scoring + embedding department fallback.

Lazy, failure-tolerant layer around the local model
(`BAAI/bge-small-en-v1.5`, HuggingFace cache) and the O*NET canon data
shipped in `backend/data/title_extraction/`:

- `onet_job_titles.xlsx`      — ~44.8k canonical O*NET job titles
- `onet_title_emb_bge.npy`    — precomputed normalized embeddings, row-aligned
                                with the titles read from the xlsx

Everything degrades gracefully: if numpy / sentence-transformers or the
data files are unavailable, `similarity()` returns None and
`department()` falls back to the pure-regex rules — a score is never
fabricated.
"""
from __future__ import annotations

import logging
import re
import threading
from pathlib import Path
from typing import Any

from app.services.title_extraction.departments import apply_context, rule_dept
from app.services.title_extraction.rules import extract
from app.services.title_extraction.skills import extract_skills

logger = logging.getLogger(__name__)

OUTPUT_COLUMNS = ("Primary Title", "Skills", "Department", "Similarity", "Status")

DATA_DIR = Path(__file__).resolve().parents[3] / "data" / "title_extraction"
ONET_XLSX = DATA_DIR / "onet_job_titles.xlsx"
CANON_NPY = DATA_DIR / "onet_title_emb_bge.npy"
MODEL_NAME = "BAAI/bge-small-en-v1.5"
HI, LO = 0.75, 0.60

_lock = threading.Lock()
_model: Any = None
_canon_emb: Any = None  # np.ndarray (N, 384), L2-normalized
_canon_mask: Any = None  # np.ndarray (N,) bool — rule-labelled titles
_canon_depts: list[str] = []  # department per canon row ("" when unlabelled)
_init_error: str | None = None

_scores: dict[str, float] = {}
_depts: dict[str, tuple[str, float]] = {}


def _ensure_loaded() -> None:
    """Lazily load the canon embeddings + title/dept arrays (thread-safe)."""
    global _model, _canon_emb, _canon_mask, _canon_depts, _init_error
    with _lock:
        if _canon_emb is not None or _init_error:
            return
        try:
            import numpy as np
            import openpyxl
            _canon_emb = np.load(CANON_NPY)
            wb = openpyxl.load_workbook(ONET_XLSX, read_only=True)
            ws = wb.active
            it = ws.iter_rows(values_only=True)
            next(it)  # header
            titles = [str(r[2] or "") for r in it][: len(_canon_emb)]
            _canon_depts = [rule_dept(t) or "" for t in titles]
            _canon_mask = np.array([bool(d) for d in _canon_depts], dtype=bool)
        except Exception as exc:  # pragma: no cover - env dependent
            _init_error = str(exc)


def _get_model() -> Any:
    """Lazily load the sentence-transformer model (None on failure)."""
    global _model, _init_error
    with _lock:
        if _model is None and _init_error is None:
            try:
                from sentence_transformers import SentenceTransformer
                _model = SentenceTransformer(MODEL_NAME)
            except Exception as exc:  # pragma: no cover - env dependent
                _init_error = str(exc)
    return _model

# ---------------------------------------------------------------------------
# Keyword‑extraction rules.
# Each rule is (pattern, extract_after, stop_at_pipe).
#   pattern      – regex (case‑insensitive) to search for in the headline.
#   extract_after– number of whitespace‑tokens to return after the match.
#                  None  → return the full matched phrase.
#   stop_at_pipe – when True, stop extracting at the first '|' symbol.
# ---------------------------------------------------------------------------
_KEYWORD_RULES: list[tuple[str, int | None, bool]] = []

# ---------------------------------------------------------------------------
# Initialise the default rule set at import time.
# ---------------------------------------------------------------------------
def _init_default_keyword_rules() -> None:
    """Populate ``_KEYWORD_RULES`` with the most common Phase‑2 patterns."""
    global _KEYWORD_RULES
    new_rules: list[tuple[str, int | None, bool]] = [
        # c++ / c# / .net style phrases – extract the word after the phrase
        (r'\bc\+\+ developer\b', 1, True),
        (r'\bc# developer\b', 1, True),
        (r'\b\.net developer\b', 1, True),
        # "A / An" developer / assistant phrases
        (r'\bA\s+developer\b', 1, True),
        (r'\bAn\s+developer\b', 1, True),
        (r'\bA\s+assistant\b', 1, True),
        (r'\bAn\s+assistant\b', 1, True),
        # java / python developer phrases
        (r'\bjava developer\b', 1, True),
        (r'\bpython developer\b', 1, True),
        # generic capital‑word developer/assistant (require a Capitalized word)
        (r'\b(?-i:[A-Z][a-z]+)\s+(?i:developer)\b', 1, True),
        (r'\b(?-i:[A-Z][a-z]+)\s+(?i:assistant)\b', 1, True),
    ]
    _KEYWORD_RULES = new_rules


# Run the initialisation once at import time.
_init_default_keyword_rules()


# ---------------------------------------------------------------------------
# Two helper functions that the UI / API can call.
# ---------------------------------------------------------------------------

def _extract_keyword(raw: str, config: dict[str, Any] | None = None) -> str | None:
    """Scan the headline for registered keyword rules and return the extracted token.

    Returns the first match found, or None when none of the rules fire.
    The *raw* string is the headline/position text.

    The function respects ``stop_at_pipe`` – if a pipe ``|`` appears before the
    requested token, extraction stops there so that patterns like
    ``"java | java Developer at google"`` do **not** match the pipe‑split part.

    *config* may contain a custom ``keyword_rules`` list; otherwise the
    default ``_KEYWORD_RULES`` is used.
    """
    global _KEYWORD_RULES
    # Allow per‑call override of the rule list.
    rules = (config.get("keyword_rules") if config else None) or _KEYWORD_RULES

    # Split the headline on '|' and examine the second segment (after the first pipe).
    # This way a pattern placed after the first pipe is still found, while earlier
    # noise is ignored. If no pipe exists, examine the whole headline.
    parts = raw.split("|")
    if len(parts) >= 2:
        target = parts[1].strip()  # take the segment after the first pipe
    else:
        target = raw.strip()
    if not target:
        return None

    for pattern, extract_after, stop_at_pipe in rules:
        m = re.search(pattern, target, flags=re.IGNORECASE)
        if not m:
            continue

        # When the user wants the phrase itself, return the full match.
        if extract_after is None:
            return m.group(0).strip()

        # Grab the text after the match within the target segment.
        after = target[m.end():].strip()
        if not after:
            return None

        # stop_at_pipe is already handled by limiting to the last segment,
        # but keep a guard for safety.
        if stop_at_pipe:
            pipe_idx = after.find("|")
            if pipe_idx != -1:
                after = after[:pipe_idx].strip()

        # Take the first *extract_after* whitespace‑separated tokens.
        tokens = after.split()
        if extract_after is not None and len(tokens) > extract_after:
            tokens = tokens[:extract_after]

        # Skip punctuation-only tokens (e.g. "&", "|") — never return junk.
        tokens = [t for t in tokens if re.match(r"[A-Za-z0-9]", t)]
        if not tokens:
            continue

        result = " ".join(tokens)
        # If the caller asked for a single token, return just that word.
        if extract_after == 1:
            return result.split()[0] if result.split() else None
        return result if result else None

    return None


def _keyword_match_summary(raw: str, config: dict[str, Any] | None = None) -> str | None:
    """Return a short human‑readable description of the first keyword match.

    Example
    -------
    _keyword_match_summary("java | java Developer at google | python")
        → "java developer ( Developer )"
    """
    global _KEYWORD_RULES
    rules = (config.get("keyword_rules") if config else None) or _KEYWORD_RULES
    raw_norm = (raw or "").strip()
    if not raw_norm:
        return None

    # Examine the last pipe‑segment only.
    parts = raw_norm.split("|")
    target = parts[-1].strip() if parts else ""

    for pattern, extract_after, stop_at_pipe in _KEYWORD_RULES:
        if re.search(pattern, target, flags=re.IGNORECASE):
            m = re.search(pattern, target, flags=re.IGNORECASE)
            if m:
                after = target[m.end():].strip()
                # Further strip at another pipe if it appears (should not happen
                # after the initial split, but keep the guard).
                if stop_at_pipe:
                    pipe_idx = after.find("|")
                    if pipe_idx != -1:
                        after = after[:pipe_idx].strip()
                tokens = after.split()
                extracted = tokens[0] if tokens else "?"
                return f"{m.group(0).strip()} ( {extracted} )"
    return None


def department(title: str, raw: str = "") -> tuple[str, float]:
    """Department for a title: regex rules first, embedding NN fallback.

    Returns (department, confidence); ("", 0.0) when nothing matches.
    The NN fallback looks up the rule-labelled O*NET canon, so it behaves
    like the reference's batch classifier but with a stable pool.
    """
    t = str(title or "").strip()
    if not t:
        return "", 0.0
    if t in _depts:
        return apply_context(_depts[t][0], raw), _depts[t][1]
    dept = rule_dept(t)
    if dept:
        _depts[t] = (dept, 1.0)
        return apply_context(dept, raw), 1.0
    # embedding NN fallback over the rule-labelled canon
    emb_dept, conf = _dept_from_canon(t)
    if emb_dept:
        _depts[t] = (emb_dept, conf)
        return apply_context(emb_dept, raw), conf
    _depts[t] = ("", 0.0)
    return "", 0.0


def _dept_from_canon(t: str) -> tuple[str, float]:
    """Nearest rule-labelled canon title's department, or ("", 0.0)."""
    _ensure_loaded()
    if _canon_emb is None or _canon_mask is None:
        return "", 0.0
    model = _get_model()
    if model is None:
        return "", 0.0
    try:
        vec = model.encode(t, normalize_embeddings=True)
        sims = _canon_emb @ vec
        idx = int(sims.argmax())
        if _canon_mask[idx]:
            return _canon_depts[idx], float(sims[idx])
        return "", 0.0
    except Exception as exc:  # pragma: no cover - env dependent
        global _init_error
        _init_error = str(exc)
        return "", 0.0


def diagnostics() -> dict[str, Any]:
    """Introspection for tests / debugging."""
    return {
        "model_loaded": _model is not None,
        "canon_rows": 0 if _canon_emb is None else int(len(_canon_emb)),
        "labelled_rows": 0 if _canon_mask is None else int(_canon_mask.sum()),
        "error": _init_error,
    }


def status_of(score: Any) -> str:
    """title >= 0.75, review >= 0.60, else noise (blank when unscored)."""
    if score is None or score == "":
        return ""
    if score >= HI:
        return "title"
    if score >= LO:
        return "review"
    return ""


def similarity(title: str) -> float | None:
    """Cosine similarity to the nearest O*NET title (None when unscored).

    Degrades gracefully when the model / canon data are unavailable — a score
    is never fabricated.
    """
    t = str(title or "").strip()
    if not t:
        return None
    if t in _scores:
        return _scores[t]
    score = _similarity_from_canon(t)
    if score is not None:
        _scores[t] = score
    return score


def _similarity_from_canon(t: str) -> float | None:
    """Nearest-title cosine score from the loaded canon embeddings, or None."""
    _ensure_loaded()
    if _canon_emb is None:
        return None
    model = _get_model()
    if model is None:
        return None
    try:
        vec = model.encode(t, normalize_embeddings=True)
        sims = _canon_emb @ vec
        return float(sims.max()) if len(sims) else None
    except Exception as exc:  # pragma: no cover - env dependent
        global _init_error
        _init_error = str(exc)
        return None


# ---------------------------------------------------------------------------
# The actual processing function used by the pipeline.
# ---------------------------------------------------------------------------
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

    # ----- Title extraction (keyword span + preceding words, per rules.py) -----
    title = (extract(raw) or [""])[0]
    skills = extract_skills(raw, title) if want_skills else ""

    dept: Any = ""
    sim: Any = ""
    status = ""

    if title:
        if want_score:
            dept, _conf = department(title, raw)
            sim_f = similarity(title)
            if sim_f is not None:
                sim = round(float(sim_f), 4)
            status = status_of(sim_f)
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
    return out