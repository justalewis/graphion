"""Tests for the proposed-alt-text review queue in describe.py.

The queue is the landing spot for AI-generated proposals before a
human either accepts, revises, or rejects them. Nothing here touches
article.md until accept_proposed() is called — that separation is the
whole point of the module.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import describe


def _write_article(tmp_path: Path, body: str, name: str = "a") -> Path:
    """A minimal valid article.md for the write_description path.
    Returns the article's project directory."""
    article_dir = tmp_path / name
    article_dir.mkdir()
    (article_dir / "article.md").write_text(
        "---\ntitle: A Chapter\n---\n\n" + body,
        encoding="utf-8",
    )
    return article_dir


# ---------- write + read round-trip --------------------------------

def test_write_proposed_creates_queue_dir_and_json(tmp_path):
    article_dir = _write_article(tmp_path, "body")
    path = describe.write_proposed(
        article_dir, "figure-1.png", "A bar chart showing enrollment."
    )
    assert path.exists()
    assert path.parent.name == describe.PROPOSED_DIR
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["description"] == "A bar chart showing enrollment."
    assert data["name"] == "figure-1.png"
    assert data["created_at"].endswith("Z")


def test_write_proposed_strips_directory_components_from_name(tmp_path):
    """A passed-in `name` like 'assets/figure-1.png' should land at
    _proposed_alt_text/figure-1.json, not nested under 'assets/'."""
    article_dir = _write_article(tmp_path, "body")
    describe.write_proposed(article_dir, "assets/figure-1.png", "desc")
    expected = article_dir / describe.PROPOSED_DIR / "figure-1.png.json"
    assert expected.exists()


def test_read_proposed_returns_dict(tmp_path):
    article_dir = _write_article(tmp_path, "body")
    describe.write_proposed(article_dir, "figure-1.png", "A chart.",
                            model="claude-sonnet-4-5", cost_log_id=42)
    data = describe.read_proposed(article_dir, "figure-1.png")
    assert data["model"] == "claude-sonnet-4-5"
    assert data["cost_log_id"] == 42


def test_read_proposed_none_when_missing(tmp_path):
    article_dir = _write_article(tmp_path, "body")
    assert describe.read_proposed(article_dir, "nope.png") is None


def test_read_proposed_none_on_corrupt_json(tmp_path):
    """Corrupt JSON should read as "no proposal" — the resume logic
    then regenerates the figure instead of crashing the batch."""
    article_dir = _write_article(tmp_path, "body")
    (article_dir / describe.PROPOSED_DIR).mkdir()
    (article_dir / describe.PROPOSED_DIR / "fig.png.json").write_text(
        "{{not-really-json", encoding="utf-8"
    )
    assert describe.read_proposed(article_dir, "fig.png") is None


def test_has_proposed_reflects_filesystem(tmp_path):
    article_dir = _write_article(tmp_path, "body")
    assert describe.has_proposed(article_dir, "figure-1.png") is False
    describe.write_proposed(article_dir, "figure-1.png", "A chart.")
    assert describe.has_proposed(article_dir, "figure-1.png") is True


def test_write_proposed_preserves_context_and_long_desc(tmp_path):
    article_dir = _write_article(tmp_path, "body")
    ctx = {"chapter_title": "On Framing", "book_title": "Perspectives"}
    describe.write_proposed(
        article_dir, "f.png", "short", long_desc="longer",
        context=ctx, model="claude-haiku-4-5",
    )
    data = describe.read_proposed(article_dir, "f.png")
    assert data["long_description"] == "longer"
    assert data["context"]["chapter_title"] == "On Framing"


def test_list_proposed_returns_empty_when_dir_missing(tmp_path):
    article_dir = _write_article(tmp_path, "body")
    assert describe.list_proposed(article_dir) == []


def test_list_proposed_returns_all_in_filename_order(tmp_path):
    article_dir = _write_article(tmp_path, "body")
    for name in ("c.png", "a.png", "b.png"):
        describe.write_proposed(article_dir, name, f"desc for {name}")
    out = describe.list_proposed(article_dir)
    assert [p["name"] for p in out] == ["a.png", "b.png", "c.png"]


# ---------- accept / revise / reject -------------------------------

def test_accept_proposed_writes_to_article_and_deletes_file(tmp_path):
    body = "A paragraph.\n\n![caption text](assets/figure-1.png)\n"
    article_dir = _write_article(tmp_path, body)
    describe.write_proposed(article_dir, "figure-1.png",
                            "A bar chart of enrollment over time.")
    changed = describe.accept_proposed(article_dir, "figure-1.png")
    assert changed == 1
    # The proposal file is gone.
    assert not describe.has_proposed(article_dir, "figure-1.png")
    # The article now carries the description. write_description sets
    # a `{description="..."}` attribute block on the image.
    article_text = (article_dir / "article.md").read_text(encoding="utf-8")
    assert "A bar chart of enrollment over time." in article_text


def test_accept_proposed_returns_zero_when_no_proposal(tmp_path):
    article_dir = _write_article(tmp_path, "body")
    assert describe.accept_proposed(article_dir, "figure-1.png") == 0


def test_accept_proposed_with_empty_description_cleans_up_without_writing(tmp_path):
    """A proposal that landed with an empty description is a bug on
    the write side; accepting it must not clear the figure, but must
    remove the broken proposal so the queue advances."""
    body = "A paragraph.\n\n![caption](assets/figure-1.png)\n"
    article_dir = _write_article(tmp_path, body)
    describe.write_proposed(article_dir, "figure-1.png", "")
    before = (article_dir / "article.md").read_text(encoding="utf-8")
    changed = describe.accept_proposed(article_dir, "figure-1.png")
    assert changed == 0
    assert not describe.has_proposed(article_dir, "figure-1.png")
    # Article untouched.
    after = (article_dir / "article.md").read_text(encoding="utf-8")
    assert before == after


def test_revise_proposed_replaces_description_keeps_receipt(tmp_path):
    article_dir = _write_article(tmp_path, "body")
    describe.write_proposed(article_dir, "f.png", "machine first draft",
                            model="claude-sonnet-4-5", cost_log_id=99)
    path = describe.revise_proposed(article_dir, "f.png", "human edit")
    assert path is not None
    data = describe.read_proposed(article_dir, "f.png")
    assert data["description"] == "human edit"
    # Model and cost_log_id are preserved — the receipt still points
    # at the original API call.
    assert data["model"] == "claude-sonnet-4-5"
    assert data["cost_log_id"] == 99
    assert data["revised_at"].endswith("Z")


def test_revise_proposed_none_when_no_proposal(tmp_path):
    article_dir = _write_article(tmp_path, "body")
    assert describe.revise_proposed(article_dir, "nope.png", "x") is None


def test_reject_proposed_deletes_file(tmp_path):
    article_dir = _write_article(tmp_path, "body")
    describe.write_proposed(article_dir, "f.png", "desc")
    assert describe.reject_proposed(article_dir, "f.png") is True
    assert not describe.has_proposed(article_dir, "f.png")


def test_reject_proposed_false_when_no_proposal(tmp_path):
    article_dir = _write_article(tmp_path, "body")
    assert describe.reject_proposed(article_dir, "f.png") is False


# ---------- Figure.has_proposal wiring -----------------------------

def test_figures_in_sets_has_proposal(tmp_path):
    """build()/figures_in() should flag figures with a waiting
    proposal — the review UI reads this attribute."""
    body = "Prose.\n\n![c](assets/figure-1.png)\n\n![c](assets/figure-2.png)"
    article_dir = _write_article(tmp_path, body)
    # Write a proposal for figure-1 only.
    describe.write_proposed(article_dir, "figure-1.png", "A chart.")

    article = {
        "id": 1,
        "project_path": str(article_dir),
        "slug": "ch",
        "title": "Chapter",
    }
    fm, md_body = (article_dir / "article.md").read_text(
        encoding="utf-8").split("---\n\n", 1)[0:1], ""
    # Simpler: just use what describe.read gives us.
    pair = describe.read(article)
    assert pair is not None
    fm, md_body = pair
    figures = describe.figures_in(article, fm, md_body)
    by_name = {f.name: f for f in figures}
    assert by_name["figure-1.png"].has_proposal is True
    assert by_name["figure-1.png"].proposed is True
    assert by_name["figure-2.png"].has_proposal is False


def test_figure_proposed_property_matches_has_proposal(tmp_path):
    """`proposed` is a thin alias for `has_proposal` — templates use
    the shorter name."""
    article_dir = _write_article(tmp_path, "body")
    f = describe.Figure(
        article_id=1, article_title="", article_slug="",
        project_path=str(article_dir),
        issue_id=None, issue_label="",
        position=1, src="assets/x.png", name="x.png",
        caption="", description="",
        state="missing", of_text=False, essential=False, exists=False,
        has_proposal=True,
    )
    assert f.proposed is True


def test_accept_then_regenerate_round_trip(tmp_path):
    """Accepting a proposal removes it from the queue; a later
    generation would land a fresh one — the batch runner's resume
    logic should re-propose cleanly."""
    body = "Prose.\n\n![c](assets/figure-1.png)"
    article_dir = _write_article(tmp_path, body)
    describe.write_proposed(article_dir, "figure-1.png", "first draft")
    describe.accept_proposed(article_dir, "figure-1.png")
    assert not describe.has_proposed(article_dir, "figure-1.png")
    describe.write_proposed(article_dir, "figure-1.png", "second pass")
    assert describe.has_proposed(article_dir, "figure-1.png")
    data = describe.read_proposed(article_dir, "figure-1.png")
    assert data["description"] == "second pass"


def test_write_proposed_overwrites_existing(tmp_path):
    """Two calls for the same figure replace rather than append — a
    rerun of the batch should land the latest output, not the second
    of two copies."""
    article_dir = _write_article(tmp_path, "body")
    describe.write_proposed(article_dir, "f.png", "attempt 1")
    describe.write_proposed(article_dir, "f.png", "attempt 2")
    data = describe.read_proposed(article_dir, "f.png")
    assert data["description"] == "attempt 2"
    # Only one file for this name.
    files = list((article_dir / describe.PROPOSED_DIR).glob("*.json"))
    assert len(files) == 1
