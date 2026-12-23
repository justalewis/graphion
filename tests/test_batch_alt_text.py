"""Tests for batch_alt_text.py — the CLI that walks a book's figures
and runs each through the §7 pipeline. Focused on the walk, the
resume behavior, and the report format; the per-figure path is
covered in test_alt_text.py."""
from __future__ import annotations

from pathlib import Path

import pytest

import batch_alt_text
import describe


pil = pytest.importorskip("PIL.Image", reason="Pillow not installed")


def _png(path: Path, size=(1500, 1500)):
    pil.new("RGB", size, (100, 100, 100)).save(path, format="PNG")


def _make_book(tmp_path: Path, chapters: int = 2,
               figures_per_chapter: int = 2) -> Path:
    """Build a book-directory tree with N chapters each carrying M
    figures. Returns the book directory path."""
    book = tmp_path / "radical-frameworks"
    book.mkdir()
    for c in range(1, chapters + 1):
        chap = book / f"ch{c}"
        (chap / "assets").mkdir(parents=True)
        image_lines = []
        for f in range(1, figures_per_chapter + 1):
            fname = f"figure-{c}-{f}.png"
            _png(chap / "assets" / fname)
            # Empty alt text so lint.figure_state() reads MISSING
            # and the queue considers each figure owed. That's the
            # state the batch runner is designed to pick up.
            image_lines.append(
                f"As shown in Figure {c}.{f}, the data ... "
                f"![](assets/{fname})\n"
            )
        md = (
            "---\n"
            f"title: Chapter {c}\n"
            "---\n"
            "\n"
            + "\n\n".join(image_lines)
        )
        (chap / "article.md").write_text(md, encoding="utf-8")
    return book


# ---------- discover_articles --------------------------------------

def test_discover_articles_walks_book_tree(tmp_path):
    book = _make_book(tmp_path, chapters=3, figures_per_chapter=1)
    articles = batch_alt_text.discover_articles(book)
    assert len(articles) == 3
    slugs = {a["slug"] for a in articles}
    assert slugs == {"ch1", "ch2", "ch3"}


def test_discover_articles_reads_title_from_front_matter(tmp_path):
    book = _make_book(tmp_path, chapters=1, figures_per_chapter=1)
    [article] = batch_alt_text.discover_articles(book)
    assert article["title"] == "Chapter 1"


def test_discover_articles_empty_for_nonexistent_dir(tmp_path):
    assert batch_alt_text.discover_articles(tmp_path / "nope") == []


# ---------- run_book -----------------------------------------------

def test_run_book_dry_run_covers_every_figure(tmp_path):
    book = _make_book(tmp_path, chapters=2, figures_per_chapter=2)
    summary = batch_alt_text.run_book(book, dry_run=True)
    assert summary["mode"] == "dry-run"
    assert summary["figures_examined"] == 4
    assert summary["figures_run"] == 4
    assert summary["figures_errored"] == 0
    assert summary["estimated_cost_cents"] > 0
    assert all(r.status == "dry-run" for r in summary["results"])


def test_run_book_respects_limit(tmp_path):
    book = _make_book(tmp_path, chapters=3, figures_per_chapter=2)
    summary = batch_alt_text.run_book(book, dry_run=True, limit=2)
    assert summary["figures_run"] == 2


def test_run_book_skips_already_proposed_figures(tmp_path):
    """Resume behavior: a figure that already has a proposal in
    _proposed_alt_text/ must not be regenerated."""
    book = _make_book(tmp_path, chapters=1, figures_per_chapter=3)
    # Pre-write a proposal for one of the three.
    chap = book / "ch1"
    describe.write_proposed(chap, "figure-1-1.png", "earlier draft")

    summary = batch_alt_text.run_book(book, dry_run=True)
    assert summary["figures_examined"] == 3
    assert summary["figures_skipped_already_proposed"] == 1
    assert summary["figures_run"] == 2


def test_run_book_reports_errors(tmp_path):
    """A figure whose image file is missing should land in the
    results as status='error', not crash the batch."""
    book = tmp_path / "book"
    chap = book / "ch1"
    (chap / "assets").mkdir(parents=True)
    # Reference a file that doesn't exist.
    (chap / "article.md").write_text(
        "---\ntitle: C1\n---\n\n![](assets/nowhere.png)",
        encoding="utf-8",
    )
    summary = batch_alt_text.run_book(book, dry_run=True)
    assert summary["figures_errored"] == 1
    assert summary["results"][0].status == "error"


# ---------- format_report ------------------------------------------

def test_format_report_is_markdown_with_table(tmp_path):
    book = _make_book(tmp_path, chapters=1, figures_per_chapter=2)
    summary = batch_alt_text.run_book(book, dry_run=True)
    report = batch_alt_text.format_report(summary)
    assert report.startswith("# Alt-text batch run")
    assert "| Article | Figure | Status |" in report
    # Every figure should have a row.
    assert report.count("| ch1 |") == 2


def test_format_report_shows_cost_in_dollars(tmp_path):
    book = _make_book(tmp_path, chapters=1, figures_per_chapter=1)
    summary = batch_alt_text.run_book(book, dry_run=True)
    report = batch_alt_text.format_report(summary)
    # Dollar formatting with cents.
    assert "**Estimated cost:** $" in report
