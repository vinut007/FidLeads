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
