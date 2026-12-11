"""Tests for template_generator.py (Phase 0 of the new-layout dialogue).

Confirms the Generator:
  * Produces the expected files for the classic-scholarly starter.
  * Threads spec values through the Jinja template correctly.
  * Refuses to overwrite a non-empty dest unless asked.
  * Fails loudly on missing / malformed specs rather than silently emitting
    empty strings into the Typst file (that was the StrictUndefined call).
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

import template_generator as tg

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_SPEC = REPO_ROOT / "starter-templates" / "_examples" / "lics-matching.yaml"


def test_lics_matching_spec_generates_cleanly(tmp_path):
    """The reference LiCS spec should generate a full bundle without errors
    and should produce an article.typ that contains the parameter values
    (colors, body size, title size) literally."""
    result = tg.generate(EXAMPLE_SPEC, tmp_path / "out")

    assert result.dest_dir.exists()
    assert (tmp_path / "out" / "article.typ").is_file()
    assert (tmp_path / "out" / "article.css").is_file()
    assert (tmp_path / "out" / "mla-9.csl").is_file()
    assert (tmp_path / "out" / "template-spec.yaml").is_file()

    rendered_names = {p.name for p in result.rendered}
    assert rendered_names == {"article.typ"}, \
        f"only article.typ should Jinja-render for now; got {rendered_names}"

    typ = (tmp_path / "out" / "article.typ").read_text(encoding="utf-8")
    # Palette flowed through.
    assert '"#1a1612"' in typ, "ink colour not substituted"
    assert '"#4a4137"' in typ, "ink_soft colour not substituted"
    assert '"#5a3a1f"' in typ, "link colour not substituted"
    # Body typography flowed through.
    assert "size: 10pt" in typ, "body size not substituted"
    assert "first-line-indent: 18pt" in typ, "first-line-indent not substituted"
    # Front-matter labels flowed through.
    assert 'upper("Keywords")' in typ
    assert 'upper("Abstract")' in typ


def test_refuses_to_overwrite_populated_dest(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "existing.txt").write_text("x")

    with pytest.raises(tg.GeneratorError, match="already has files"):
        tg.generate(EXAMPLE_SPEC, out)


def test_overwrite_true_replaces(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "existing.txt").write_text("x")

    result = tg.generate(EXAMPLE_SPEC, out, overwrite=True)
    assert (out / "article.typ").is_file()
    # The pre-existing unrelated file is left alone — generator writes its
    # own files but doesn't delete arbitrary content it didn't put there.
    assert (out / "existing.txt").is_file()
    assert out == result.dest_dir


def test_missing_spec_file_errors(tmp_path):
    with pytest.raises(tg.GeneratorError, match="not found"):
        tg.generate(tmp_path / "nonexistent.yaml", tmp_path / "out")


def test_spec_without_required_field_errors(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("name: just a name\n", encoding="utf-8")

    with pytest.raises(tg.GeneratorError, match="spec_version"):
        tg.generate(bad, tmp_path / "out")


def test_strict_undefined_catches_typos(tmp_path):
    """A spec missing a key the template references should blow up loudly
    at render time, not silently emit an empty string into article.typ."""
    spec = yaml.safe_load(EXAMPLE_SPEC.read_text(encoding="utf-8"))
    # Delete a key the Jinja template dereferences.
    del spec["colors"]["ink"]
    bad = tmp_path / "typo.yaml"
    bad.write_text(yaml.safe_dump(spec), encoding="utf-8")

    with pytest.raises(Exception):
        tg.generate(bad, tmp_path / "out")


def test_keeps_pandoc_j2_untouched(tmp_path):
    """article.html.j2 is a Pandoc template (uses `$...$` tokens, not Jinja).
    The Generator must COPY it, not try to Jinja-render it — the latter
    would either raise StrictUndefined or mangle the Pandoc tokens."""
    result = tg.generate(EXAMPLE_SPEC, tmp_path / "out")

    html_j2 = tmp_path / "out" / "article.html.j2"
    assert html_j2.is_file(), ".j2 suffix should be preserved as a copy, not a render target"
    assert html_j2 in [tmp_path / "out" / p for p in result.copied], \
        "article.html.j2 should be in `copied`, not `rendered`"

    original = (REPO_ROOT / "starter-templates" / "classic-scholarly"
                / "article.html.j2").read_text(encoding="utf-8")
    assert html_j2.read_text(encoding="utf-8") == original
