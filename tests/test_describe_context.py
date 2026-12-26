"""Tests for describe_context.gather() — the figure-context assembly
that prepares the input an alt-text model sees before it speaks."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import pytest

import describe_context as dc


@dataclass
class _FakeFigure:
    """Stand-in for describe.Figure with the fields gather() reads."""
    project_path: str
    name: str = "figure-1.png"
    caption: str = ""
    article_title: str = ""


def _write_article(tmp_path: Path, body: str, fm: Optional[dict] = None) -> Path:
    """Write an article.md with optional YAML front-matter. Returns
    the article's project directory (what Figure.project_path points
    at)."""
    fm = fm or {"title": "A Chapter"}
    import yaml
    fm_yaml = yaml.safe_dump(fm, sort_keys=False)
    article_dir = tmp_path / "chapter-one"
    article_dir.mkdir()
    (article_dir / "article.md").write_text(
        f"---\n{fm_yaml}---\n\n{body}",
        encoding="utf-8",
    )
    return article_dir


# ---------- Figure-number extraction --------------------------------

def test_figure_number_parses_decimal():
    assert dc.figure_number("Figure 3.2. The relative frequency ...") == "3.2"


def test_figure_number_parses_bare_integer():
    assert dc.figure_number("Fig. 2 Data flow overview") == "2"


def test_figure_number_parses_colon_separator():
    assert dc.figure_number("Figure 1: Overview of the study design") == "1"


def test_figure_number_returns_none_without_label():
    assert dc.figure_number("A photograph of the campus library") is None


def test_figure_number_handles_table_captions():
    assert dc.figure_number("Table 2. Means and standard deviations") == "2"


def test_figure_number_ignores_empty_caption():
    assert dc.figure_number("") is None
    assert dc.figure_number(None) is None


# ---------- Full gather() -------------------------------------------

def test_gather_reads_chapter_title_from_front_matter(tmp_path):
    body = "A paragraph that doesn't mention any figure.\n\nAnother paragraph."
    article_dir = _write_article(
        tmp_path, body, fm={"title": "On Framing", "book": "Perspectives on Writing"}
    )
    fig = _FakeFigure(project_path=str(article_dir))
    ctx = dc.gather(fig)
    assert ctx["chapter_title"] == "On Framing"
    assert ctx["book_title"] == "Perspectives on Writing"


def test_gather_finds_intro_paragraph_by_image_filename(tmp_path):
    body = (
        "The chapter's opening paragraph sets up the argument and runs "
        "to a reasonable length.\n"
        "\n"
        "As shown in Figure 1, retention rates climbed through the "
        "decade: ![Chart of retention rates](assets/figure-1.png)\n"
        "\n"
        "The analysis section proper begins here, drawing on the "
        "patterns the figure shows."
    )
    article_dir = _write_article(tmp_path, body)
    fig = _FakeFigure(project_path=str(article_dir), name="figure-1.png")
    ctx = dc.gather(fig)
    assert "retention rates climbed" in ctx["intro_paragraph"]


def test_gather_pulls_surrounding_paragraphs(tmp_path):
    body = (
        "Opening paragraph one.\n"
        "\n"
        "Opening paragraph two sets the frame.\n"
        "\n"
        "Here is the figure: ![caption](assets/figure-1.png)\n"
        "\n"
        "Trailing paragraph one.\n"
        "\n"
        "Trailing paragraph two wraps the section."
    )
    article_dir = _write_article(tmp_path, body)
    fig = _FakeFigure(project_path=str(article_dir), name="figure-1.png")
    ctx = dc.gather(fig, surrounding=1)
    # One before and one after the intro.
    assert ctx["surrounding_paragraphs"] == [
        "Opening paragraph two sets the frame.",
        "Trailing paragraph one.",
    ]


def test_gather_surrounding_depth_configurable(tmp_path):
    body = "\n\n".join(f"Paragraph {i}." for i in range(6)) + \
           "\n\n![c](assets/figure-1.png)" + \
           "\n\n" + "\n\n".join(f"After {i}." for i in range(6))
    article_dir = _write_article(tmp_path, body)
    fig = _FakeFigure(project_path=str(article_dir), name="figure-1.png")
    ctx = dc.gather(fig, surrounding=3)
    assert len(ctx["surrounding_paragraphs"]) == 6  # 3 before + 3 after


def test_gather_handles_no_image_match(tmp_path):
    """A figure whose filename isn't referenced in the body shouldn't
    crash — it just means the intro paragraph is empty."""
    body = "Prose that never references any image."
    article_dir = _write_article(tmp_path, body)
    fig = _FakeFigure(project_path=str(article_dir), name="nowhere.png")
    ctx = dc.gather(fig)
    assert ctx["intro_paragraph"] == ""
    assert ctx["surrounding_paragraphs"] == []
    assert ctx["is_in_table"] is False


def test_gather_sets_caption_and_figure_number(tmp_path):
    body = "A paragraph.\n\n![c](assets/figure-1.png)"
    article_dir = _write_article(tmp_path, body)
    fig = _FakeFigure(
        project_path=str(article_dir),
        name="figure-1.png",
        caption="Figure 3.2. The distribution of first-year outcomes.",
    )
    ctx = dc.gather(fig)
    assert ctx["caption"] == "Figure 3.2. The distribution of first-year outcomes."
    assert ctx["figure_number"] == "3.2"


def test_gather_detects_image_inside_pipe_table(tmp_path):
    body = (
        "Prose before the table.\n"
        "\n"
        "| Col A | Col B |\n"
        "|---|---|\n"
        "| cell | ![c](assets/figure-1.png) |\n"
        "\n"
        "Prose after the table."
    )
    article_dir = _write_article(tmp_path, body)
    fig = _FakeFigure(project_path=str(article_dir), name="figure-1.png")
    ctx = dc.gather(fig)
    assert ctx["is_in_table"] is True


def test_gather_default_book_title_empty_without_source(tmp_path):
    body = "Plain prose."
    article_dir = _write_article(tmp_path, body, fm={"title": "A"})
    fig = _FakeFigure(project_path=str(article_dir), name="figure-1.png")
    ctx = dc.gather(fig)
    assert ctx["book_title"] == ""


def test_gather_reads_book_title_from_book_yaml(tmp_path):
    """When book_dir has a book.yaml, use its title field."""
    body = "Plain prose."
    article_dir = _write_article(tmp_path, body, fm={"title": "Chapter 2"})
    book_dir = tmp_path
    (book_dir / "book.yaml").write_text(
        "title: Radical Frameworks\nauthors: [Jane Doe]\n",
        encoding="utf-8",
    )
    fig = _FakeFigure(project_path=str(article_dir), name="figure-1.png")
    ctx = dc.gather(fig, book_dir=book_dir)
    assert ctx["book_title"] == "Radical Frameworks"


def test_gather_falls_back_to_figure_article_title(tmp_path):
    """If the article has no `title` front-matter but the Figure
    carries an article_title, use that."""
    article_dir = tmp_path / "ch"
    article_dir.mkdir()
    (article_dir / "article.md").write_text(
        "A paragraph.\n\n![c](assets/figure-1.png)",
        encoding="utf-8",
    )
    fig = _FakeFigure(
        project_path=str(article_dir),
        name="figure-1.png",
        article_title="Chapter Three",
    )
    ctx = dc.gather(fig)
    assert ctx["chapter_title"] == "Chapter Three"


def test_gather_returns_all_expected_keys(tmp_path):
    body = "A paragraph."
    article_dir = _write_article(tmp_path, body)
    fig = _FakeFigure(project_path=str(article_dir), name="figure-1.png")
    ctx = dc.gather(fig)
    for key in ("book_title", "chapter_title", "caption", "figure_number",
                "intro_paragraph", "surrounding_paragraphs", "is_in_table"):
        assert key in ctx, f"gather() missing key: {key}"
