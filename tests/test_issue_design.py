"""An issue names the design its volume was printed in, and the render passes it on."""
from pathlib import Path

import pytest

import conversion


@pytest.fixture(autouse=True)
def _no_licensed_faces(monkeypatch):
    # Which faces this machine has is not what these tests are about.
    monkeypatch.setattr(conversion, "_original_faces_available", lambda: False)


def _article(tmp_path: Path, issue_yaml: str) -> Path:
    issue = tmp_path / "issues" / "v1-n1-2010"
    art = issue / "articles" / "a"
    art.mkdir(parents=True)
    (issue / "_issue.yaml").write_text(issue_yaml, encoding="utf-8")
    return art


def test_design_and_margin_tab_become_render_metadata(tmp_path):
    art = _article(tmp_path, "volume: 6\ndesign: ws6\nmargin-tab: Technical Writing Spaces\n")
    assert conversion._issue_design_args(art) == [
        "--metadata=design:ws6", "--metadata=margin-tab:Technical Writing Spaces"]


def test_an_issue_without_a_design_passes_nothing(tmp_path):
    art = _article(tmp_path, "volume: 1\n")
    assert conversion._issue_design_args(art) == []


def test_a_value_that_is_not_a_plain_token_is_not_passed(tmp_path):
    # Either lands inside a Typst string literal; a quote would end it.
    art = _article(tmp_path, 'design: ws1"); #panic("x\nmargin-tab: "a \\" b"\n')
    assert conversion._issue_design_args(art) == []


def test_no_issue_file_is_no_design(tmp_path):
    art = tmp_path / "articles" / "a"
    art.mkdir(parents=True)
    assert conversion._issue_design_args(art) == []


def test_the_printed_faces_are_named_only_where_they_are_installed(tmp_path, monkeypatch):
    art = _article(tmp_path, "design: ws5\n")
    monkeypatch.setattr(conversion, "_original_faces_available", lambda: True)
    monkeypatch.setattr(conversion, "_face_file_available", lambda stem: False)
    assert conversion._issue_design_args(art) == ["--metadata=design:ws5", "--metadata=faces:original"]
    monkeypatch.setattr(conversion, "_face_file_available", lambda stem: stem == "agaramondpro-semibold")
    assert "--metadata=garamond-semibold:true" in conversion._issue_design_args(art)


def test_face_files_are_found_by_name_in_the_typst_font_paths(tmp_path, monkeypatch):
    (tmp_path / "AGaramondPro-Regular.otf").write_bytes(b"")
    (tmp_path / "MinionPro-Regular.otf").write_bytes(b"")
    monkeypatch.setenv("TYPST_FONT_PATHS", str(tmp_path))
    monkeypatch.setattr(conversion, "_font_dirs", lambda: [tmp_path])
    conversion._face_file_available.cache_clear()
    assert conversion._face_file_available("agaramondpro-regular")
    assert not conversion._face_file_available("agaramondpro-semibold")
