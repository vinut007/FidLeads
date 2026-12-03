"""Unit tests for the text cleaning operations and pipeline composition."""
from __future__ import annotations

from app.engine import build_pipeline, get_operation
from app.engine.operations.text import text_quality_score


def test_fix_mojibake_single():
    op = get_operation("text.fix_mojibake")
    # UTF-8 "café" decoded as latin-1
    assert op.run("cafÃ©") == "café"


def test_fix_mojibake_mixed_with_non_latin1_tail():
    """Regression: mojibake next to €/Œ (not latin-1 encodable) must still repair.

    The old segment-based fallback discarded the whole segment when the tail
    bytes failed UTF-8 decoding, leaving 'CrÃ©me' to be corrupted by the
    accent stripper into 'CrA©me'. ftfy repairs the mixed string instead.
    """
    op = get_operation("text.fix_mojibake")
    dirty = "  CrÃ©me brÃ»lÃ©e  éâ€Œ  "
    fixed = op.run(dirty)
    assert "Créme brûlée" in fixed
    assert "Ã©" not in fixed


def test_one_shot_pipeline_on_mojibake_with_junk_tail():
    """End-to-end: default one-shot pipeline on the E2E failure input."""
    pipeline = build_pipeline(
        [
            "text.fix_mojibake",
            "text.normalize_accents",
            "text.remove_invisible",
            "text.remove_emoji",
            "text.collapse_whitespace",
        ]
    )
    result = pipeline.run("  CrÃ©me brÃ»lÃ©e  éâ€Œ  ")
    assert result.value == "Creme brulee e"
    assert result.quality_after >= result.quality_before


def test_normalize_fullwidth():
    op = get_operation("text.normalize_fullwidth")
    assert op.run("【text】 a → b") == "[text] a -> b"


def test_normalize_math_style():
    op = get_operation("text.normalize_math_style")
    assert op.run("𝙏𝙤𝙪𝙧 Tour") == "Tour Tour"


def test_fix_mojibake_repeated():
    op = get_operation("text.fix_mojibake")
    original = "München"
    once = original.encode("utf-8").decode("latin-1")        # MÃ¼nchen
    twice = once.encode("utf-8").decode("latin-1")           # double-encoded
    repaired = op.run(twice)
    assert original in repaired


def test_normalize_accents_strip_and_compose():
    op = get_operation("text.normalize_accents")
    assert op.run("Café", {"mode": "strip"}) == "Cafe"
    assert op.run("Cafe", {"mode": "compose"}) == "Cafe"


def test_normalize_accents_keeps_script_integral_marks():
    """Accent strip must never destroy letters of other scripts.

    Regression: the old stripper removed EVERY combining mark after NFD,
    which turned が -> か, नमस्ते -> नमसते, ಕನ್ನಡ -> ಕನನಡ and
    stripped Arabic harakat / Hebrew niqqud — meaning-changing damage
    hidden behind the mojibake bug (decoded text was mangled next).
    """
    op = get_operation("text.normalize_accents")
    # Latin/Cyrillic diacritics ARE stripped — the documented purpose
    assert op.run("Café", {"mode": "strip"}) == "Cafe"
    assert op.run("Ñoño", {"mode": "strip"}) == "Nono"
    assert op.run("Åland", {"mode": "strip"}) == "Aland"
    # script-integral combining marks must survive
    assert op.run("が", {"mode": "strip"}) == "が"
    assert op.run("だ", {"mode": "strip"}) == "だ"
    assert op.run("नमस्ते", {"mode": "strip"}) == "नमस्ते"
    assert op.run("धन्यवाद", {"mode": "strip"}) == "धन्यवाद"
    assert op.run("ಕನ್ನಡ", {"mode": "strip"}) == "ಕನ್ನಡ"
    assert op.run("مَرْحَبًا", {"mode": "strip"}) == "مَرْحَبًا"
    assert op.run("שָׁלוֹם", {"mode": "strip"}) == "שָׁלוֹם"
    assert op.run("สวัสดี", {"mode": "strip"}) == "สวัสดี"


def test_default_pipeline_roundtrip_non_latin():
    """Default one-shot pipeline: mojibake in -> the SAME clean text out.

    Exception: Greek tonos (Γειά -> Γεια) is a Latin/Greek/Cyrillic
    diacritic, so the default accent-strip removes it by design — exactly
    like Café -> Cafe. Script-integral marks (が, नमस्ते, Thai) survive.
    """
    from app.services.tools_catalog import TEXT_CLEAN_DEFAULT_OPS

    pipe = build_pipeline(TEXT_CLEAN_DEFAULT_OPS)
    samples = [
        "がっこう",
        "नमस्ते धन्यवाद",
        "สวัสดี",
        "안녕하세요",
        "Привет Москва",
        "日本語 中国 漢字",
        "مرحبا العربية",
    ]
    for clean in samples:
        mojibake = clean.encode("utf-8").decode("latin-1")
        assert pipe.run(mojibake).value == clean, clean
    # Greek: decoded exactly, then tonos stripped by the default accent op
    greek = "Γειά σου"
    assert pipe.run(greek.encode("utf-8").decode("latin-1")).value == "Γεια σου"


def test_remove_invisible_characters():
    op = get_operation("text.remove_invisible")
    dirty = "Hello\u200bWorld\u200d\u2060!"
    assert op.run(dirty) == "HelloWorld!"
    # Newlines and tabs survive
    assert op.run("a\nb\tc") == "a\nb\tc"


def test_remove_emoji():
    op = get_operation("text.remove_emoji")
    assert op.run("Great 🚀 job 👍") == "Great  job "


def test_collapse_whitespace():
    op = get_operation("text.collapse_whitespace")
    assert op.run("  too   many\t\tspaces \n\n\n\nhere  ") == "too many spaces\n\nhere"


def test_dedupe_lines():
    op = get_operation("text.dedupe")
    assert op.run("Alpha\nbeta\nALPHA\nbeta") == "Alpha\nbeta"


def test_quality_score_reflects_damage():
    clean = text_quality_score("Perfectly normal sentence.")
    dirty = text_quality_score("cafÃ©\u200bâ€“broken")
    assert clean >= 95
    assert dirty < clean


def test_one_shot_pipeline_combines_operations():
    """The flagship behaviour: many fixes in a single pass."""
    pipeline = build_pipeline(
        [
            "text.fix_mojibake",
            "text.normalize_accents",
            "text.remove_invisible",
            "text.remove_emoji",
            "text.collapse_whitespace",
        ],
        {"text.normalize_accents": {"mode": "strip"}},
    )
    input_text = "  CrÃ©me brÃ»lÃ©e \u200b delicious \U0001F35E  "
    result = pipeline.run(input_text)

    assert "Creme brulee" in result.value
    assert "\u200b" not in result.value
    assert "🍰" not in result.value
    assert result.quality_after >= result.quality_before
    assert result.changed is True
    assert len(result.steps) == 5


def test_unknown_operation_raises():
    import pytest

    from app.core.errors import AppError  # noqa: F401

    with pytest.raises(KeyError):
        build_pipeline(["text.does_not_exist"]).run("x")


# ---------------------------------------------------------------------------
# Regression: the fix_mojibake gate used to accept only Latin-script markers
# (Ã/Â/â€), so every other script's mojibake was silently never repaired.
# Reported on production /app/tools/text-clean with a pasted multi-language
# test string (Cyrillic, CJK, Korean, Arabic, Indic, Thai, emoji, ï»¿ ...).
# ---------------------------------------------------------------------------
def test_fix_mojibake_recovers_non_latin_scripts():
    """utf-8 -> latin-1 decoded text must be recovered exactly, all scripts."""
    op = get_operation("text.fix_mojibake")
    samples = [
        "Привет Москва Кириллица Данные",   # Cyrillic
        "Дякую Благодаря",                  # Cyrillic (Ukrainian/Bulgarian)
        "Γειά",                             # Greek
        "こんにちは ありがとう",            # Japanese
        "日本語 中国 漢字",                 # Chinese
        "안녕하세요 감사합니다",             # Korean
        "مرحبا العربية",                    # Arabic
        "שלום",                             # Hebrew
        "नमस्ते धन्यवाद",                  # Hindi
        "ನಮಸ್ಕಾರ",                         # Kannada
        "வணக்கம்",                         # Tamil
        "สวัสดี",                           # Thai
        "Xin chào cảm ơn",                  # Vietnamese (Latin, non-marker)
        "hello \U0001F600 \U0001F4BB world",  # emoji
        "Café 北京 Привет \U0001F600",      # mixed
    ]
    for clean in samples:
        mojibake = clean.encode("utf-8").decode("latin-1")
        assert op.run(mojibake) == clean, clean


def test_fix_mojibake_leaves_clean_unicode_alone():
    """The widened gate must never damage correct non-ASCII text."""
    op = get_operation("text.fix_mojibake")
    clean_texts = [
        "Åland",            # legit Å (looks like mojibake, is not)
        "Æble",             # legit Æ (Danish)
        "Ðing",             # legit Ð (Icelandic)
        "mãe",              # legit ã (Portuguese)
        "à bientôt",        # legit à (French)
        " naïve café",      # legit accents
        "Ünïcödé tëst", "Łódź Kraków", "Đà Nẵng",
        "こんにちは", "안녕하세요", "Привет", "مرحبا", "नमस्ते", "שלום",
        "hello world 123", "tab\tseparated",
    ]
    for clean in clean_texts:
        assert op.run(clean) == clean, clean


def test_fix_mojibake_user_reported_lines():
    """Exact lines from the production bug report."""
    op = get_operation("text.fix_mojibake")
    # Latin-marker mojibake (worked before, must keep working)
    assert op.run("CafÃ©") == "Café"
    assert op.run("StraÃŸe") == "Straße"
    # Double-encoded (ÃƒÂ© form)
    assert op.run("CafÃƒÂ©") == "Café"
    # Previously gate-blocked non-Latin lines
    assert op.run("ÐŸÑ€Ð¸Ð²ÐµÑ‚") == "Привет"
    assert op.run("ÐšÐ¸Ñ€Ð¸Ð»Ð»Ð¸Ñ†Ð°") == "Кириллица"
    assert op.run("æ—¥æœ¬èªž") == "日本語"
    assert op.run("ä¸­å›½") == "中国"
    assert op.run("ì•ˆë…•í•˜ì„¸ìš”") == "안녕하세요"
    # cp1252 form (smart-quote/undefined-byte decode)
    moji_ar = "مرحبا".encode("utf-8").decode("latin-1")
    assert op.run(moji_ar) == "مرحبا"
    # emoji mojibake
    assert op.run("ðŸ˜€") == "\U0001F600"
    # BOM mojibake: ftfy removes the BOM outright (nothing left to strip)
    assert op.run("ï»¿") == ""
    # already-destroyed input honestly decodes to U+FFFD (not invented text)
    assert op.run("ï¿½") == "�"
    # clean Swedish text in the same paste must be kept as-is
    assert op.run("Åland") == "Åland"


def test_detect_encoding_flags_non_latin_mojibake():
    from app.engine.operations.text import detect_encoding

    def issues(s: str) -> list[str]:
        return detect_encoding(s, {"as_object": True})["issues"]

    assert "likely_mojibake" in issues("CafÃ©")
    assert "likely_mojibake" in issues("ÐŸÑ€Ð¸Ð²ÐµÑ‚")
    assert "likely_mojibake" in issues("æ—¥æœ¬èªž")
    assert issues("hello world") == []
    assert issues("こんにちは") == []
    assert issues("Привет") == []
