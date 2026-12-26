"""Tests for alt_text.py — the per-figure entry point that unifies
§7.1 context + §7.2 format bridge + §7.4 queue + §7.6 cost log.

These tests cover every path except the live API call, which is
deliberately stubbed until PROMPT_DESIGN.md is settled.
"""
from __future__ import annotations

from pathlib import Path

import pytest

import alt_text
import describe


pil = pytest.importorskip("PIL.Image", reason="Pillow not installed")


def _png(path: Path, size=(1500, 1500)):
    pil.new("RGB", size, (200, 200, 200)).save(path, format="PNG")
    return path


def _tiff(path: Path, size=(1500, 1500)):
    pil.new("RGB", size, (0, 128, 0)).save(path, format="TIFF")
    return path


def _make_article(tmp_path: Path, figure_src: str = "assets/figure-1.png") -> Path:
    """Build an article directory with an article.md body that
    references one figure. Returns the article dir path."""
    article_dir = tmp_path / "chapter-one"
    (article_dir / "assets").mkdir(parents=True)
    body = (
        "---\n"
        "title: On Framing\n"
        "---\n"
        "\n"
        "As shown in Figure 1, the data moves through three stages: "
        "![caption](assets/figure-1.png)\n"
        "\n"
        "The analysis proceeds from here."
    )
    (article_dir / "article.md").write_text(body, encoding="utf-8")
    _png(article_dir / "assets" / "figure-1.png")
    return article_dir


def _make_figure(article_dir: Path, name: str = "figure-1.png",
                 src: str = "assets/figure-1.png") -> describe.Figure:
    return describe.Figure(
        article_id=1,
        article_title="On Framing",
        article_slug="chapter-one",
        project_path=str(article_dir),
        issue_id=None,
        issue_label="",
        position=1,
        src=src,
        name=name,
        caption="Figure 1. Three-stage data flow.",
        description="",
        state="missing",
        of_text=False,
        essential=False,
        exists=True,
    )


# ---------- Dry-run full pipeline ----------------------------------

def test_dry_run_returns_dry_run_status(tmp_path):
    article_dir = _make_article(tmp_path)
    figure = _make_figure(article_dir)
    result = alt_text.describe_figure(figure, dry_run=True)
    assert result.status == "dry-run"
    assert result.model == "claude-sonnet-4-5"
    assert result.proposal_path is None


def test_dry_run_estimates_tokens_and_cost(tmp_path):
    article_dir = _make_article(tmp_path)
    figure = _make_figure(article_dir)
    result = alt_text.describe_figure(figure, dry_run=True)
    # 1500x1500 image → 1500*1500/750 = 3000 vision tokens.
    assert result.image_tokens == 3000
    # Input should include system prompt + context + overhead + image.
    assert result.input_tokens > result.image_tokens
    # Output tokens come from the AVG_OUTPUT_TOKENS constant.
    assert result.output_tokens == alt_text.AVG_OUTPUT_TOKENS
    # And cost is strictly positive — pricing table hit.
    assert result.estimated_cost_cents > 0


def test_dry_run_error_when_image_missing(tmp_path):
    article_dir = tmp_path / "ch"
    (article_dir / "assets").mkdir(parents=True)
    (article_dir / "article.md").write_text("body", encoding="utf-8")
    figure = _make_figure(article_dir, src="assets/missing.png")
    figure.exists = False
    result = alt_text.describe_figure(figure, dry_run=True)
    assert result.status == "error"
    assert "no source image" in result.error.lower()


def test_dry_run_error_when_image_corrupt(tmp_path):
    article_dir = tmp_path / "ch"
    (article_dir / "assets").mkdir(parents=True)
    (article_dir / "article.md").write_text("body", encoding="utf-8")
    (article_dir / "assets" / "figure-1.png").write_bytes(b"not-really-a-png")
    figure = _make_figure(article_dir)
    # PNG is "vision-ready" format, so format bridge passes it
    # through — the error (if any) would come later. For the current
    # pipeline, a corrupt PNG is still returned as a path; the token
    # estimator falls back to FALLBACK_IMAGE_TOKENS.
    result = alt_text.describe_figure(figure, dry_run=True)
    # Not an error — this is the "token estimate uses fallback" case.
    assert result.status == "dry-run"
    assert result.image_tokens == alt_text.FALLBACK_IMAGE_TOKENS


def test_dry_run_converts_tiff_via_format_bridge(tmp_path):
    """A TIFF source should go through §7.2 and come back as PNG in
    the cache dir; the dry-run should still report a valid token
    estimate for the converted image."""
    article_dir = tmp_path / "ch"
    (article_dir / "assets").mkdir(parents=True)
    _tiff(article_dir / "assets" / "figure-1.tif")
    (article_dir / "article.md").write_text(
        "---\ntitle: T\n---\n\n![c](assets/figure-1.tif)",
        encoding="utf-8",
    )
    figure = describe.Figure(
        article_id=1, article_title="T", article_slug="ch",
        project_path=str(article_dir), issue_id=None, issue_label="",
        position=1, src="assets/figure-1.tif", name="figure-1.tif",
        caption="", description="", state="missing",
        of_text=False, essential=False, exists=True,
    )
    result = alt_text.describe_figure(figure, dry_run=True)
    assert result.status == "dry-run"
    assert result.image_tokens > 0


def test_dry_run_prefers_links_folder_when_present(tmp_path):
    """When a book_dir has a Links/ folder with a matching basename,
    the runner should prefer that over the PDF-crop raster."""
    book_dir = tmp_path
    (book_dir / "Links").mkdir()
    _tiff(book_dir / "Links" / "figure-1.tif")
    article_dir = book_dir / "ch"
    (article_dir / "assets").mkdir(parents=True)
    _png(article_dir / "assets" / "figure-1.png")  # the PDF-crop fallback
    (article_dir / "article.md").write_text(
        "---\ntitle: T\n---\n\n![c](assets/figure-1.png)",
        encoding="utf-8",
    )
    figure = _make_figure(article_dir)
    # With book_dir passed in, Links/figure-1.tif wins.
    result = alt_text.describe_figure(figure, dry_run=True, book_dir=book_dir)
    assert result.status == "dry-run"
    # Image tokens for a 1500x1500 TIFF (converted to PNG) = 3000.
    assert result.image_tokens == 3000


# ---------- Live-mode gate -----------------------------------------

def test_live_mode_raises_not_implemented(tmp_path):
    """Live mode is gated on PROMPT_DESIGN.md; a direct call must
    refuse rather than silently making an API call."""
    article_dir = _make_article(tmp_path)
    figure = _make_figure(article_dir)
    with pytest.raises(NotImplementedError) as exc:
        alt_text.describe_figure(figure, dry_run=False)
    assert "PROMPT_DESIGN.md" in str(exc.value)


# ---------- Cost-estimation math -----------------------------------

def test_cost_estimate_uses_cost_log_pricing(tmp_path):
    """The dry-run estimate should match what cost_log.cost_cents
    says the pricing table charges — not some drifted fork."""
    import cost_log

    article_dir = _make_article(tmp_path)
    figure = _make_figure(article_dir)
    result = alt_text.describe_figure(figure, dry_run=True)
    expected = cost_log.cost_cents(
        "claude-sonnet-4-5",
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
    )
    assert result.estimated_cost_cents == pytest.approx(expected)


def test_cost_scales_with_model(tmp_path):
    """Opus should cost more than Sonnet should cost more than Haiku,
    for identical token counts."""
    article_dir = _make_article(tmp_path)
    figure = _make_figure(article_dir)
    haiku = alt_text.describe_figure(figure, dry_run=True,
                                     model="claude-haiku-4-5")
    sonnet = alt_text.describe_figure(figure, dry_run=True,
                                      model="claude-sonnet-4-5")
    opus = alt_text.describe_figure(figure, dry_run=True,
                                    model="claude-opus-4-5")
    assert haiku.estimated_cost_cents < sonnet.estimated_cost_cents < opus.estimated_cost_cents
