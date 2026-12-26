"""Tests for lang_parts.py. The detector is pluggable so these tests
don't depend on the `lingua` package being installed; a deterministic
stub returns a scripted language per input substring."""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import pytest

import lang_parts as lp


class _StubDetector:
    """A deterministic detector keyed by substring match. The first
    rule whose `contains` is in the input wins; a text that matches
    no rule returns None (as the real detector would for too-short
    input)."""

    def __init__(self, rules: List[Dict]):
        self.rules = rules

    def detect(self, text: str) -> Optional[Tuple[str, float]]:
        # Case-insensitive so the stub mirrors a real detector; a
        # paragraph that starts with a capital letter should match a
        # lowercase rule just the same.
        lowered = text.lower()
        for rule in self.rules:
            if rule["contains"].lower() in lowered:
                return rule["lang"], rule.get("confidence", 0.95)
        return None


def _en_fr_detector() -> _StubDetector:
    return _StubDetector([
        {"contains": "fleurs du mal", "lang": "fr", "confidence": 0.98},
        {"contains": "la revanche", "lang": "fr", "confidence": 0.95},
        {"contains": "carpe diem", "lang": "la", "confidence": 0.88},
        {"contains": "bellum omnium", "lang": "la", "confidence": 0.92},
        # Default: anything else we test with is English.
        {"contains": "the ", "lang": "en", "confidence": 0.97},
        {"contains": "a ", "lang": "en", "confidence": 0.90},
    ])


# ---------- Scan: paragraph-level detection --------------------------

def test_scan_detects_foreign_paragraph():
    md = (
        "The present essay surveys nineteenth-century French poetry and "
        "its reception in English translation.\n"
        "\n"
        "Les fleurs du mal de Charles Baudelaire est un recueil de poemes "
        "publie pour la premiere fois en 1857, dont l'importance pour la "
        "poesie moderne est considerable.\n"
        "\n"
        "This paragraph returns the discussion to English."
    )
    result = lp.scan_markdown(md, primary="en", detector=_en_fr_detector())
    assert result.detector_available
    assert len(result.spans) == 1
    span = result.spans[0]
    assert span.lang == "fr"
    assert span.confidence == pytest.approx(0.98)
    assert "fleurs du mal" in span.text
    # The offset should land us inside the French paragraph.
    assert md[span.start:span.start + 3] == "Les"


def test_scan_skips_short_passages():
    """A one-sentence French aside shouldn't trip the detector — too
    short to classify reliably."""
    md = (
        "This paragraph is English and runs to a reasonable length so "
        "that the detector would classify it as English without "
        "ambiguity.\n"
        "\n"
        "Bonjour.\n"
        "\n"
        "Another English paragraph with enough text for the detector "
        "to consider confidently."
    )
    result = lp.scan_markdown(md, primary="en", detector=_en_fr_detector())
    assert result.spans == []


def test_scan_ignores_headings():
    """A heading-only line should never be classified. The real risk
    is 'Methodes' getting tagged French and the heading inheriting an
    unwanted lang attribute."""
    md = (
        "## Methodes\n"
        "\n"
        "The methods described below follow the standard research "
        "protocol used throughout this volume for every chapter."
    )
    result = lp.scan_markdown(md, primary="en", detector=_en_fr_detector())
    assert result.spans == []


def test_scan_ignores_code_fences():
    md = (
        "```python\n"
        "les fleurs du mal est un recueil de poemes publie\n"
        "```\n"
        "\n"
        "The paragraph after the code block is clearly English."
    )
    result = lp.scan_markdown(md, primary="en", detector=_en_fr_detector())
    assert result.spans == []


def test_scan_ignores_pipe_tables():
    md = (
        "| Les fleurs du mal est un recueil de poemes | B |\n"
        "|---|---|\n"
        "| row1 | row2 |"
    )
    result = lp.scan_markdown(md, primary="en", detector=_en_fr_detector())
    assert result.spans == []


def test_scan_skips_passages_already_annotated_with_same_lang():
    """A paragraph wrapped in `::: {lang=fr}` is already correct — no
    need to report it again."""
    md = (
        "The English prose lead carries enough length for detection "
        "so the detector would see it clearly.\n"
        "\n"
        "::: {lang=fr}\n"
        "Les fleurs du mal de Charles Baudelaire est un recueil de poemes "
        "publie pour la premiere fois en 1857.\n"
        ":::\n"
    )
    result = lp.scan_markdown(md, primary="en", detector=_en_fr_detector())
    assert result.spans == []


def test_scan_reports_passage_annotated_with_wrong_lang():
    """If the author wrote `::: {lang=es}` but the content is really
    French, we still report so they can fix it."""
    md = (
        "::: {lang=es}\n"
        "Les fleurs du mal de Charles Baudelaire est un recueil de poemes "
        "publie pour la premiere fois en 1857.\n"
        ":::\n"
    )
    result = lp.scan_markdown(md, primary="en", detector=_en_fr_detector())
    assert len(result.spans) == 1
    assert result.spans[0].lang == "fr"


def test_scan_detector_unavailable_returns_empty_but_flagged():
    """When neither lingua nor a stub is supplied, the scan should
    return no spans AND flag `detector_available=False` so callers
    don't confuse 'nothing to report' with 'couldn't check.'"""
    md = "Some English prose that runs long enough for detection."
    # Force path through the production detector; it should fail
    # gracefully if lingua isn't installed.
    if not lp.available():
        result = lp.scan_markdown(md, primary="en")
        assert result.spans == []
        assert result.detector_available is False


def test_scan_accepts_primary_language_override():
    """A WACC book in French (hypothetically) should flag English
    passages, not French ones."""
    md = (
        "Les fleurs du mal de Charles Baudelaire est un recueil de poemes "
        "publie pour la premiere fois en 1857.\n"
        "\n"
        "This paragraph is English and would normally pass muster for "
        "an English article but reads as foreign in a French book."
    )
    result = lp.scan_markdown(md, primary="fr", detector=_en_fr_detector())
    assert len(result.spans) == 1
    assert result.spans[0].lang == "en"


# ---------- Counts tally -------------------------------------------

def test_scan_result_counts_by_lang():
    md = (
        "Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do "
        "carpe diem tempor incididunt ut labore et dolore magna aliqua.\n"
        "\n"
        "Les fleurs du mal et leur reception continuent de faconner la "
        "lecture critique contemporaine, de Baudelaire a nos jours.\n"
        "\n"
        "Bellum omnium contra omnes est la formule qui resume la pensee "
        "politique de Hobbes dans son Leviathan de 1651.\n"
    )
    result = lp.scan_markdown(md, primary="en", detector=_en_fr_detector())
    counts = result.counts()
    # 2 Latin, 1 French — Latin wins because both "carpe diem" and
    # "bellum omnium" paragraphs match the "la" stub rules.
    assert counts == {"la": 2, "fr": 1}


# ---------- Annotation ---------------------------------------------

def test_annotate_wraps_detected_passages():
    md = (
        "English prose with enough length for the detector to classify "
        "it confidently.\n"
        "\n"
        "Les fleurs du mal de Charles Baudelaire est un recueil de poemes "
        "publie pour la premiere fois en 1857."
    )
    result = lp.scan_markdown(md, primary="en", detector=_en_fr_detector())
    annotated = lp.annotate_markdown(md, result.spans)
    assert "::: {lang=fr}" in annotated
    assert ":::\n" in annotated or annotated.rstrip().endswith(":::")
    assert "Les fleurs du mal" in annotated


def test_annotate_is_idempotent_on_matching_lang():
    md = (
        "::: {lang=fr}\n"
        "Les fleurs du mal de Charles Baudelaire est un recueil de poemes "
        "publie pour la premiere fois en 1857.\n"
        ":::\n"
    )
    # Hand-craft a span that falls on the already-wrapped block.
    span = lp.LangSpan(
        text="Les fleurs du mal...",
        start=0, end=len(md),
        lang="fr", confidence=0.98, source="paragraph",
    )
    out = lp.annotate_markdown(md, [span])
    # Should NOT double-wrap.
    assert out.count("::: {lang=fr}") == 1


def test_annotate_preserves_order_with_multiple_spans():
    """Spans in different paragraphs should both land correctly, with
    earlier offsets not invalidated by later insertions."""
    md = (
        "English paragraph one with enough length for the detector to "
        "handle confidently.\n"
        "\n"
        "Les fleurs du mal de Charles Baudelaire est un recueil de "
        "poemes publie pour la premiere fois en 1857.\n"
        "\n"
        "English paragraph three, likewise with enough length.\n"
        "\n"
        "Bellum omnium contra omnes est la formule qui resume la "
        "pensee politique de Hobbes dans son Leviathan de 1651."
    )
    result = lp.scan_markdown(md, primary="en", detector=_en_fr_detector())
    annotated = lp.annotate_markdown(md, result.spans)
    assert "::: {lang=fr}" in annotated
    assert "::: {lang=la}" in annotated
    # The two divs don't overlap each other.
    first = annotated.find("::: {lang=fr}")
    second = annotated.find("::: {lang=la}")
    close_first = annotated.find(":::", first + len("::: {lang=fr}"))
    assert first < close_first < second


# ---------- check_article: lint-style finding ----------------------

def test_check_article_reports_pass_when_nothing_detected():
    md = "A short piece of English prose that nonetheless runs long enough."
    finding = lp.check_article(md, primary="en", detector=_en_fr_detector())
    assert finding.level == "pass"
    assert finding.spans == []


def test_check_article_reports_fail_when_unannotated_found():
    md = (
        "English lead paragraph with enough length for the detector to "
        "classify it as English confidently.\n"
        "\n"
        "Les fleurs du mal de Charles Baudelaire est un recueil de poemes "
        "publie pour la premiere fois en 1857.\n"
    )
    finding = lp.check_article(md, primary="en", detector=_en_fr_detector())
    assert finding.level == "fail"
    assert len(finding.spans) == 1
    assert "1 fr" in finding.summary


def test_check_article_reports_unrun_when_detector_unavailable():
    """Without lingua installed and no stub, check_article should say
    'not checked' rather than silently passing."""
    if lp.available():
        pytest.skip("lingua is installed; can't test the unavailable path")
    md = "Some prose."
    finding = lp.check_article(md, primary="en")
    assert finding.level == "unrun"
    assert "not installed" in finding.summary


# ---------- Snippet helper -----------------------------------------

def test_lang_span_snippet_truncates_long_text():
    long_text = "x" * 500
    span = lp.LangSpan(text=long_text, start=0, end=500,
                       lang="fr", confidence=0.9)
    assert len(span.snippet) == 120
    assert span.snippet.endswith("...")


def test_lang_span_snippet_short_text_unchanged():
    span = lp.LangSpan(text="short", start=0, end=5,
                       lang="fr", confidence=0.9)
    assert span.snippet == "short"
