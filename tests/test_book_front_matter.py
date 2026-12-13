"""A book series' front matter: its own cover art and a contents page.

Writing Spaces publishes volumes, not issues, and its editors found the
journal front matter (a masthead cover, an editorial team, contents under a
ruled ARTICLES head) looked wrong on every bound volume. An issue whose
`_issue.yaml` says `contents: book` gets the volume's cover art as page one
and a contents page set the way the printed books set theirs.
"""
import sys
from pathlib import Path

import pypdf
import pytest
import yaml
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import conversion
from tests.test_pdf_ua import _alt_texts, _markers

ISSUE = {"volume": 3, "issue_number": 1, "year": 2020,
         "title": "Readings on Writing", "journal_name": "Writing Spaces"}
JOURNAL = {"name": "Writing Spaces", "short_name": "Writing Spaces"}
COVER_ALT = "Cover of Writing Spaces, Volume 3. Pink and red blocks on white."


@pytest.fixture(autouse=True)
def _content_root(tmp_path, monkeypatch):
    """Typst compiles from CONTENT_DIR, and the cover has to sit under it."""
    monkeypatch.setattr(conversion, "CONTENT_DIR", tmp_path)


def _article(root: Path, slug: str, fm: dict, start_page: int,
             kind: str = "article") -> dict:
    path = root / "articles" / slug
    path.mkdir(parents=True)
    (path / "article.md").write_text(
        "---\n" + yaml.safe_dump(fm, sort_keys=False) + "---\n\nBody.\n",
        encoding="utf-8")
    return {"title": fm["title"], "project_path": str(path),
            "start_page": start_page, "kind": kind}


def _issue_folder(tmp_path: Path, **meta) -> Path:
    issue = tmp_path / "issue"
    issue.mkdir()
    Image.new("RGB", (60, 90), (200, 40, 60)).save(issue / "cover.jpg")
    base = {"title": "Readings on Writing", "contents": "book",
            "cover": "cover.jpg", "cover-alt": COVER_ALT}
    base.update(meta)
    (issue / "_issue.yaml").write_text(yaml.safe_dump(base), encoding="utf-8")
    return issue


def _articles(issue: Path) -> list:
    return [
        _article(issue, "intro", {"title": "Introduction",
                                  "author": [{"name": "The Editors"}]}, 3,
                 kind="editorial"),
        _article(issue, "first", {
            "title": "Writing as a Process", "chapter-number": 1,
            "author": [{"name": "Ana Ruiz"}, {"name": "Ben Ott"},
                       {"name": "Cy Ng"}]}, 5),
        _article(issue, "second", {
            "title": "On *Revision*", "chapter-number": 2,
            "author": [{"name": "Dee Fox"}]}, 21),
    ]


def _text(pdf: Path) -> list:
    return [page.extract_text() or "" for page in pypdf.PdfReader(str(pdf)).pages]


def test_a_book_gets_its_cover_art_and_a_contents_page(tmp_path):
    issue = _issue_folder(tmp_path)

    out = conversion.render_front_matter(ISSUE, JOURNAL, _articles(issue), None, issue)

    pages = _text(out)
    assert len(pages) == 2, "cover, then contents, and nothing else"
    assert pages[0].strip() == ""
    contents = " ".join(pages[1].split())
    assert "Contents" in contents
    assert "1 Writing as a Process 5" in contents
    assert "Ana Ruiz, Ben Ott, and Cy Ng" in contents
    assert "2 On Revision 21" in contents
    assert "Dee Fox" in contents
    assert "Introduction" not in contents, "editorials stay out of the contents"
    # Nothing of the journal front matter survives.
    assert "Editorial Team" not in contents and "ARTICLES" not in contents


def test_the_cover_is_described_and_the_front_matter_conforms(tmp_path):
    issue = _issue_folder(tmp_path)

    out = conversion.render_front_matter(ISSUE, JOURNAL, _articles(issue), None, issue)

    assert COVER_ALT in _alt_texts(out)
    markers = _markers(out)
    assert markers["ua_part"] == "1"
    assert markers["tagged"] is True
    assert markers["title"] == (
        "Writing Spaces 3.1: Readings on Writing (front matter)")


def test_grouped_chapters_get_their_group_heads(tmp_path):
    """Writing Spaces 7 prints each group's name above its chapters, and
    none above the back matter."""
    issue = _issue_folder(tmp_path)
    arts = [
        _article(issue, "a", {"title": "First", "chapter-number": 1,
                              "toc-section": "Rhetoric and Reading",
                              "author": [{"name": "Ana Ruiz"}]}, 1),
        _article(issue, "b", {"title": "Second", "chapter-number": 2,
                              "toc-section": "Rhetoric and Reading",
                              "author": [{"name": "Ben Ott"}]}, 9),
        _article(issue, "c", {"title": "Third", "chapter-number": 3,
                              "toc-section": "Algorithms and AI",
                              "author": [{"name": "Cy Ng"}]}, 17),
        _article(issue, "d", {"title": "Contributors",
                              "toc-section": "Back Matter"}, 25),
    ]

    out = conversion.render_front_matter(ISSUE, JOURNAL, arts, None, issue)

    contents = " ".join(_text(out)[1].split())
    assert contents.count("Rhetoric and Reading") == 1
    assert contents.index("Rhetoric and Reading") < contents.index("1 First")
    assert contents.index("2 Second") < contents.index("Algorithms and AI") < contents.index("3 Third")
    assert "Back Matter" not in contents
    assert "Contributors 25" in contents
    assert _markers(out)["ua_part"] == "1"


def test_a_dedication_gets_a_page_of_its_own_before_the_contents(tmp_path):
    """Writing Spaces 1 is dedicated "For Wendy Bishop", on a page of its own
    between the title pages and the contents."""
    issue = _issue_folder(tmp_path, dedication="For Wendy Bishop")

    out = conversion.render_front_matter(ISSUE, JOURNAL, _articles(issue), None, issue)

    pages = _text(out)
    assert len(pages) == 3, "cover, dedication, contents"
    # pypdf reads the italic W's kerning as a space ("W endy")
    assert "".join(pages[1].split()) == "ForWendyBishopii"
    assert "Contents" in pages[2]
    assert _markers(out)["ua_part"] == "1"


def test_contents_numbered_false_leaves_the_numbers_off(tmp_path):
    issue = _issue_folder(tmp_path, **{"contents-numbered": False})

    out = conversion.render_front_matter(ISSUE, JOURNAL, _articles(issue), None, issue)

    contents = " ".join(_text(out)[1].split())
    assert "Writing as a Process 5" in contents
    assert "1 Writing as a Process" not in contents


def test_a_missing_cover_file_drops_the_cover_page_only(tmp_path):
    issue = _issue_folder(tmp_path)
    (issue / "cover.jpg").unlink()

    out = conversion.render_front_matter(ISSUE, JOURNAL, _articles(issue), None, issue)

    pages = _text(out)
    assert len(pages) == 1
    assert "Contents" in pages[0]


def test_without_contents_book_the_journal_front_matter_is_kept(tmp_path):
    issue = _issue_folder(tmp_path)
    meta = yaml.safe_load((issue / "_issue.yaml").read_text(encoding="utf-8"))
    del meta["contents"]
    (issue / "_issue.yaml").write_text(yaml.safe_dump(meta), encoding="utf-8")

    assert conversion._book_front_matter(issue) == {}
    conversion.render_front_matter(ISSUE, JOURNAL, [], None, issue)
    source = (issue / "_front_matter.typ").read_text(encoding="utf-8")
    assert "cover.jpg" not in source


@pytest.mark.parametrize("authors, expected", [
    ([], ""),
    ([{"name": "A"}], "A"),
    ([{"name": "A"}, {"name": "B"}], "A and B"),
    ([{"name": "A"}, "B", {"name": " C "}], "A, B, and C"),
    ([{"name": ""}, {"name": "B"}], "B"),
])
def test_names_inline(authors, expected):
    assert conversion._names_inline(authors) == expected


def test_saving_issue_settings_keeps_the_book_keys(tmp_path):
    """The issue form writes only the fields it manages; a save used to
    replace the file and so dropped `contents`, `cover` and `cover-alt`."""
    folder = conversion.issue_dir("writing-spaces", "v3-n1-2020")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "_issue.yaml").write_text(yaml.safe_dump({
        "title": "Old", "contents": "book", "cover": "cover.jpg",
        "cover-alt": COVER_ALT}), encoding="utf-8")

    conversion.write_issue_yaml("writing-spaces", "v3-n1-2020",
                                {"title": "Readings on Writing", "year": 2020})

    saved = yaml.safe_load((folder / "_issue.yaml").read_text(encoding="utf-8"))
    assert saved["title"] == "Readings on Writing"
    assert saved["year"] == 2020
    assert saved["contents"] == "book"
    assert saved["cover"] == "cover.jpg"
    assert saved["cover-alt"] == COVER_ALT


def test_write_issue_yaml_recovers_from_a_broken_file(tmp_path):
    folder = conversion.issue_dir("writing-spaces", "v9")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "_issue.yaml").write_text("title: [unclosed\n", encoding="utf-8")

    conversion.write_issue_yaml("writing-spaces", "v9", {"title": "Fresh"})

    saved = yaml.safe_load((folder / "_issue.yaml").read_text(encoding="utf-8"))
    assert saved == {"title": "Fresh"}
