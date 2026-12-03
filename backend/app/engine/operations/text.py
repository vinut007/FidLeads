"""Text cleaning and Unicode operations.

These are the building blocks behind the Text Intelligence module. They
are deterministic and independently testable, and can be composed into a
single one-shot pipeline (e.g. fix mojibake + normalize accents + strip
invisible characters in one run).
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from app.engine.registry import register_operation

try:
    from ftfy import fix_text as _ftfy_fix
except ImportError:  # pragma: no cover - ftfy is a hard dependency in prod
    _ftfy_fix = None


# Characters that are invisible or dangerous in data pipelines.
_INVISIBLE_CATEGORIES = {"Cf", "Cc", "Co", "Cs", "Cn"}
_ALLOWED_CONTROL = {"\n", "\t", "\r"}

# Zero-width and BOM characters frequently introduced by copy/paste.
_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"), None)

_MOJIBAKE_MARKERS = ("Ã", "Â", "â€", "Ã¢", "Ã¼", "Ã©", "Ã¨", "Ãª", "Ã­", "Ã³", "Ãº", "Ã±", "Ã¶", "Ã¤")

_EMOJI_PATTERN = re.compile(
    "[\U0001F1E6-\U0001F1FF]|[\U0001F300-\U0001FAFF]|[\U00002600-\U000027BF]|[\U0001F000-\U0001F2FF]|️|‍",
    flags=re.UNICODE,
)

_WS_COLLAPSE = re.compile(r"[ \t\u00a0]+")
_MULTI_NEWLINE = re.compile(r"\n{3,}")

# Full-width CJK brackets / arrows / symbols mapped to ASCII
# (ported from vinut007/Clean-Text-Modify -> vmodel/clean_text.py)
FULLWIDTH_MAP = {
    "\u3010": "[",   # 【
    "\u3011": "]",   # 】
    "\u3014": "[",   # ⟪
    "\u3015": "]",   # ⟫
    "\uff3b": "[",   # ［
    "\uff3d": "]",   # ］
    "\u2192": "->",  # →
    "\u2190": "<-",  # ←
    "\u2194": "<->", # ↔
}

_MATH_MAP: dict[str, str] | None = None
_STYLE_WORDS = {
    "BOLD", "ITALIC", "SCRIPT", "FRAKTUR", "DOUBLE-STRUCK",
    "SANS-SERIF", "MONOSPACE",
}

# Combining marks that are INTEGRAL letters of their own script — Devanagari
# virama (नमस्ते), Kannada virama (ಕನ್ನಡ), Japanese dakuten (が), Arabic
# harakat, Hebrew niqqud, Thai vowel signs — must survive accent stripping:
# removing them changes the word (が -> か, नमस्ते -> नमसते). Only the
# combining diacritics used to write Latin, Greek and Cyrillic are stripped.
_STRIPPABLE_MARK_RANGES = (
    (0x0300, 0x036F),  # Combining Diacritical Marks (Latin/Greek/Cyrillic)
    (0x1AB0, 0x1AFF),  # Combining Diacritical Marks Extended
    (0x1DC0, 0x1DFF),  # Supplemental
    (0xFE20, 0xFE2F),  # Combining Half Marks (Cyrillic ligatures)
)


def _is_strippable_mark(ch: str) -> bool:
    """True only for Latin/Greek/Cyrillic combining diacritics."""
    if not unicodedata.combining(ch):
        return False
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in _STRIPPABLE_MARK_RANGES)


# ------------------------------------------------------------------ helpers
def _repair_with(text: str, encoding: str) -> str:
    """Repair only the segments that are encodable with `encoding`.

    Real-world strings mix mojibake with emoji, zero-width characters or
    already-correct text, so a whole-string encode would fail. Segmenting
    keeps the repair local and safe.
    """
    parts: list[list] = []
    for ch in text:
        try:
            ch.encode(encoding)
            encodable = True
        except UnicodeEncodeError:
            encodable = False
        if parts and parts[-1][0] == encodable:
            parts[-1][1] += ch
        else:
            parts.append([encodable, ch])

    out: list[str] = []
    for encodable, seg in parts:
        if not encodable:
            out.append(seg)
            continue
        try:
            out.append(seg.encode(encoding).decode("utf-8"))
        except (UnicodeEncodeError, UnicodeDecodeError):
            out.append(seg)
    return "".join(out)


def _try_mojibake_fix(text: str) -> str | None:
    """Attempt to repair UTF-8 bytes that were decoded as Latin-1/CP1252.

    Primary path: ftfy (same approach as the reference implementation in
    vinut007/Clean-Text-Modify) — it repairs mixed strings where mojibake
    sits next to emoji, zero-width or non-latin-1 characters (e.g. €, Œ)
    without discarding the repairable parts.

    Fallback: segment-based latin-1/cp1252 round-trip for environments
    without ftfy.
    """
    if _ftfy_fix is not None:
        try:
            candidate = _ftfy_fix(text)
        except Exception:  # noqa: BLE001 - never let a repair crash a job
            candidate = text
        if candidate != text:
            return candidate
        # ftfy changed nothing (already clean) — fall through to the heuristic

    current = text
    for level in range(3):  # repeated mojibake (e.g. double-encoded)
        for encoding in ("latin-1", "cp1252"):
            candidate = _repair_with(current, encoding)
            if candidate == current:
                continue
            # Only accept the repair when it actually looks cleaner.
            if _mojibake_score(candidate) <= _mojibake_score(current):
                current = candidate
                break
        else:
            return current if level else None
    return current


def _mojibake_score(text: str) -> int:
    """Lower is better: counts suspicious characters and marker bigrams."""
    score = sum(text.count(m) for m in _MOJIBAKE_MARKERS)
    score += sum(1 for ch in text if unicodedata.category(ch) == "Co")
    return score


def text_quality_score(text: str) -> float:
    """0-100 heuristic quality score for a text value."""
    if not text:
        return 100.0
    penalties = 0.0
    penalties += 30 * sum(text.count(m) for m in _MOJIBAKE_MARKERS) / max(len(text), 1) * 10
    penalties += 25 * sum(1 for ch in text if ch in _ZERO_WIDTH) / max(len(text), 1) * 10
    penalties += 20 * sum(
        1 for ch in text if unicodedata.category(ch) in _INVISIBLE_CATEGORIES and ch not in _ALLOWED_CONTROL
    ) / max(len(text), 1) * 10
    penalties += 10 * sum(1 for ch in text if ch == "\ufffd") / max(len(text), 1) * 10
    penalties += 8 * len(re.findall(r"[ ]{2,}", text)) / max(len(text), 1) * 10
    return round(max(0.0, min(100.0, 100.0 - penalties)), 1)


# --------------------------------------------------------------- operations
@register_operation(
    "text.detect_encoding",
    name="Encoding detection",
    module="text",
    description="Reports likely encoding problems (mojibake markers, replacement chars).",
)
def detect_encoding(value: Any, config: dict) -> Any:
    if not isinstance(value, str):
        return value
    issues = []
    if "\ufffd" in value:
        issues.append("replacement_characters")
    repaired = _try_mojibake_fix(value)
    # Markers cover Latin mojibake; the repair check also catches every other
    # script (Cyrillic/CJK/Korean/Arabic/Indic/emoji) the markers miss.
    if any(m in value for m in _MOJIBAKE_MARKERS) or repaired not in (None, value):
        issues.append("likely_mojibake")
    if repaired not in (None, value):
        issues.append("repairable_utf8")
    return {"text": value, "issues": issues} if config.get("as_object") else value


@register_operation(
    "text.fix_mojibake",
    name="Fix mojibake",
    module="text",
    description="Repairs UTF-8 text that was decoded with the wrong encoding (repeated up to 3x).",
)
def fix_mojibake(value: Any, config: dict) -> Any:
    if not isinstance(value, str):
        return value
    # ASCII can never be UTF-8 mojibake: multi-byte UTF-8 always decodes to
    # non-ASCII under latin-1/cp1252, so pure-ASCII input is a safe fast path.
    # (The previous gate only accepted Latin-script markers — Ã/Â/â€ — which
    # silently skipped every other script: Cyrillic Ð, CJK æ/ã, Korean ë,
    # Arabic Ù, Indic à, Thai à¸, emoji ð and ï»¿ mojibake were never repaired.)
    if value.isascii() and not config.get("force", False):
        return value
    fixed = _try_mojibake_fix(value)
    return fixed if fixed is not None else value


@register_operation(
    "text.normalize_accents",
    name="Accent normalization",
    module="text",
    description="Optionally strips or composes diacritics (NFD/NFC/NFKD).",
    default_config={"mode": "strip"},
)
def normalize_accents(value: Any, config: dict) -> Any:
    if not isinstance(value, str):
        return value
    mode = config.get("mode", "strip")
    if mode == "strip":
        decomposed = unicodedata.normalize("NFD", value)
        # Only Latin/Greek/Cyrillic diacritics — never script-integral marks
        # (Japanese dakuten, Indic viramas, Arabic harakat, Hebrew niqqud...).
        stripped = "".join(ch for ch in decomposed if not _is_strippable_mark(ch))
        return unicodedata.normalize("NFC", stripped)
    if mode == "compose":
        return unicodedata.normalize("NFC", value)
    return unicodedata.normalize("NFKD", value)


@register_operation(
    "text.remove_invisible",
    name="Invisible character removal",
    module="text",
    description="Removes zero-width, BOM and control characters while keeping newlines/tabs.",
)
def remove_invisible(value: Any, config: dict) -> Any:
    if not isinstance(value, str):
        return value
    value = value.translate(_ZERO_WIDTH)
    return "".join(
        ch
        for ch in value
        if not (unicodedata.category(ch) in _INVISIBLE_CATEGORIES and ch not in _ALLOWED_CONTROL)
    )


@register_operation(
    "text.remove_emoji",
    name="Emoji cleaning",
    module="text",
    description="Removes emoji and pictographs (including variation selectors and ZWJ sequences).",
)
def remove_emoji(value: Any, config: dict) -> Any:
    if not isinstance(value, str):
        return value
    cleaned = _EMOJI_PATTERN.sub("", value)
    cleaned = re.sub(r"[\u200d\ufe0e\ufe0f]", "", cleaned)
    return cleaned


@register_operation(
    "text.collapse_whitespace",
    name="Whitespace cleaning",
    module="text",
    description="Trims edges, collapses runs of spaces/tabs and limits blank lines.",
)
def collapse_whitespace(value: Any, config: dict) -> Any:
    if not isinstance(value, str):
        return value
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = _WS_COLLAPSE.sub(" ", value)
    value = re.sub(r" *\n *", "\n", value)  # trim spaces around line breaks
    value = _MULTI_NEWLINE.sub("\n\n", value)
    return value.strip()


@register_operation(
    "text.remove_non_ascii",
    name="Non-ASCII removal",
    module="text",
    description="Removes every non-ASCII character (use with care).",
    default_config={"keep_newlines": True},
)
def remove_non_ascii(value: Any, config: dict) -> Any:
    if not isinstance(value, str):
        return value
    if config.get("keep_newlines", True):
        return "".join(ch for ch in value if ord(ch) < 128 or ch in "\n\t")
    return "".join(ch for ch in value if ord(ch) < 128)


@register_operation(
    "text.dedupe",
    name="Duplicate text removal",
    module="text",
    description="Removes adjacent duplicate lines within a multi-line text block.",
)
def dedupe_lines(value: Any, config: dict) -> Any:
    if not isinstance(value, str):
        return value
    seen: set[str] = set()
    out: list[str] = []
    for line in value.split("\n"):
        key = line.strip().lower()
        if not key:
            out.append(line)
            continue
        if config.get("case_sensitive"):
            key = line.strip()
        if key in seen:
            continue
        seen.add(key)
        out.append(line)
    return "\n".join(out)


@register_operation(
    "text.validate_json",
    name="JSON validation",
    module="text",
    description="Validates that the value is well-formed JSON.",
)
def validate_json(value: Any, config: dict) -> Any:
    if not isinstance(value, str):
        return value
    try:
        json.loads(value)
        return value
    except (json.JSONDecodeError, TypeError) as exc:
        if config.get("strict"):
            raise ValueError(f"Invalid JSON: {exc}") from exc
        return value


@register_operation(
    "text.truncation_check",
    name="Truncation detection",
    module="text",
    description="Flags values that look truncated (ending mid-word or at length limits).",
    default_config={"max_length": 32000},
)
def truncation_check(value: Any, config: dict) -> Any:
    if not isinstance(value, str):
        return value
    max_len = int(config.get("max_length", 32000))
    flags = []
    if len(value) >= max_len:
        flags.append("at_length_limit")
    if value and value[-1].isalpha() and len(value) > 20 and not value.endswith(
        (".", "!", "?", ":", ";", ",", "-", "…")
    ):
        flags.append("possible_mid_sentence_cut")
    if config.get("report_only") and flags:
        return {"text": value, "flags": flags}
    return value


def _build_math_map() -> dict[str, str]:
    """Map mathematical alphanumeric symbols (U+1D400..U+1D7FF) to ASCII."""
    mapping: dict[str, str] = {}
    for cp in range(0x1D400, 0x1D800):
        try:
            ch = chr(cp)
            name = unicodedata.name(ch)
        except (ValueError, KeyError):
            continue
        if not name.startswith("MATHEMATICAL "):
            continue
        rest = name[len("MATHEMATICAL "):]
        tokens = [t for t in rest.split(" ") if t not in _STYLE_WORDS]
        rest = " ".join(tokens)
        m = re.fullmatch(r"(CAPITAL|SMALL) ([A-Z])", rest)
        if m:
            kind, letter = m.group(1), m.group(2)
            mapping[ch] = letter if kind == "CAPITAL" else letter.lower()
            continue
        m = re.fullmatch(r"DIGIT ([0-9])", rest)
        if m:
            mapping[ch] = m.group(1)
    return mapping


def _math_map() -> dict[str, str]:
    global _MATH_MAP
    if _MATH_MAP is None:
        _MATH_MAP = _build_math_map()
    return _MATH_MAP


@register_operation(
    "text.normalize_fullwidth",
    name="Full-width normalization",
    module="text",
    description="Maps full-width brackets and arrows to ASCII (【 -> [ , → -> ->).",
)
def normalize_fullwidth(value: Any, config: dict) -> Any:
    if not isinstance(value, str):
        return value
    return "".join(FULLWIDTH_MAP.get(ch, ch) for ch in value)


@register_operation(
    "text.normalize_math_style",
    name="Math-style symbol normalization",
    module="text",
    description="Converts mathematical alphanumeric symbols to plain ASCII (𝙏𝙤𝙪𝙧 -> Tour).",
)
def normalize_math_style(value: Any, config: dict) -> Any:
    if not isinstance(value, str):
        return value
    m = _math_map()
    return "".join(m.get(ch, ch) for ch in value)


TEXT_OPERATIONS = [
    "text.fix_mojibake",
    "text.normalize_accents",
    "text.remove_invisible",
    "text.remove_emoji",
    "text.collapse_whitespace",
    "text.normalize_fullwidth",
    "text.normalize_math_style",
    "text.remove_non_ascii",
    "text.dedupe",
    "text.validate_json",
    "text.truncation_check",
    "text.detect_encoding",
]
