"""visual_diff: comparing a rebuilt galley with the PDF it was rebuilt from."""
from pathlib import Path

import pytest

import visual_diff as vd

typst = pytest.importorskip("typst")

PAGE = '#set page(width: 6in, height: 9in, margin: (x: 58.5pt, top: 58pt, bottom: 60pt))\n#set text(size: 11pt)\n'


def _pdf(tmp_path: Path, name: str, body: str) -> Path:
    src = tmp_path / f"{name}.typ"
    src.write_text(PAGE + body, encoding="utf-8")
    out = tmp_path / f"{name}.pdf"
    typst.compile(str(src), output=str(out))
    return out


TEXT = ("= A Head\n\nFirst paragraph of the chapter, long enough to wrap onto a second line "
        "of the page so that line starts can be compared.\n\nSecond paragraph.\n")


def test_comparison_keys_ignore_case_punctuation_and_hyphens():
    assert vd.key("“Else-") == "else"
    assert vd._pieces("first-year") == ["first", "year"]
    assert vd._pieces("writing1") == ["writing", "1"]


def test_identical_files_are_identical(tmp_path):
    a = _pdf(tmp_path, "a", TEXT)
    b = _pdf(tmp_path, "b", TEXT)
    rep = vd.compare(a, b, "same")
    assert rep.identical, [f.detail for f in rep.findings]
    assert rep.ink > 0.99


def test_added_and_missing_text_are_found(tmp_path):
    a = _pdf(tmp_path, "a", TEXT)
    b = _pdf(tmp_path, "b", TEXT.replace("Second paragraph.", "Second extra paragraph."))
    kinds = {f.kind for f in vd.compare(a, b, "x").defects}
    assert "added text" in kinds


def test_an_overprinted_number_is_a_collision(tmp_path):
    a = _pdf(tmp_path, "a", "#text(size: 18pt)[Title words here]\n")
    # the chapter number in a box too narrow for it, as the old template set it
    b = _pdf(tmp_path, "b", "#text(size: 18pt)[#box(width: 4pt)[#text(size: 20pt)[14]]Title words here]\n")
    rep = vd.compare(a, b, "x")
    assert any(f.kind == "collision" for f in rep.defects), [f.detail for f in rep.findings]


def test_a_shifted_text_block_is_one_finding_not_one_per_line(tmp_path):
    a = _pdf(tmp_path, "a", TEXT)
    b = _pdf(tmp_path, "b", "#pad(left: 9pt)[" + TEXT + "]")
    rep = vd.compare(a, b, "x")
    blocks = [f for f in rep.defects if f.kind == "text block"]
    assert len(blocks) == 1
    assert not [f for f in rep.defects if f.kind == "indent"]


def test_front_matter_with_an_em_dash_in_the_abstract_still_names_its_source(tmp_path):
    art = tmp_path / "issue" / "articles" / "a"
    art.mkdir(parents=True)
    (art / "article.md").write_text(
        "---\ntitle: T\nabstract: one---two\nsource-file: Orig.pdf\n---\n\nBody\n", encoding="utf-8")
    originals = tmp_path / "originals"
    originals.mkdir()
    (originals / "orig.pdf").write_bytes(b"%PDF-1.4\n")
    assert vd.find_original(art, originals) == originals / "orig.pdf"


def test_report_is_written(tmp_path):
    a = _pdf(tmp_path, "a", TEXT)
    rep = vd.compare(a, a, "same")
    page = vd.write_report([rep], tmp_path / "out")
    assert page.exists() and (tmp_path / "out" / "report.json").exists()


def test_group_lines_splits_a_callout_set_beside_the_text():
    """A 9pt callout level with an 11pt line, across a wide gap, is a line of
    its own: the text's line ends where print ends it."""
    W = vd.Word
    words = [W("target", 76.5, 105.0, 66.0, 77.0, 11.0, "AGaramondPro-Regular", 75.0),
             W("teachers", 108.0, 150.0, 66.0, 77.0, 11.0, "AGaramondPro-Regular", 75.0),
             W("torical", 214.8, 240.0, 68.0, 76.0, 9.0, "AGaramondPro-Regular", 75.5),
             W("situation", 243.0, 275.0, 68.0, 76.0, 9.0, "AGaramondPro-Regular", 75.5)]
    lines = vd._group_lines(words, 0)
    assert [l.text for l in lines] == ["target teachers", "torical situation"]


def test_group_lines_keeps_a_stretched_line_whole():
    W = vd.Word
    words = [W("a", 58.5, 64.0, 66.0, 77.0, 11.0, "F", 75.0),
             W("b", 90.0, 96.0, 66.0, 77.0, 11.0, "F", 75.0)]
    assert len(vd._group_lines(words, 0)) == 1


def test_group_lines_reads_a_side_column_after_the_text():
    """A callout's lines read together, after the text beside them, so a
    word it breaks at a line end does not join the text's next word."""
    W = vd.Word
    F = "AGaramondPro-Regular"
    words = [W("first", 76.5, 105.0, 59.0, 70.0, 11.0, F, 68.0),
             W("text", 108.0, 150.0, 59.0, 70.0, 11.0, F, 68.0),
             W("rhe-", 214.8, 240.0, 61.0, 69.0, 9.0, F, 68.5),
             W("second", 76.5, 120.0, 72.0, 83.0, 11.0, F, 81.0),
             W("torical", 214.8, 240.0, 72.5, 80.5, 9.0, F, 80.0),
             W("alone", 214.8, 240.0, 84.0, 92.0, 9.0, F, 91.5)]
    lines = vd._group_lines(words, 0)
    assert [l.text for l in lines] == ["first text", "second", "rhe-", "torical", "alone"]


def test_group_lines_reads_a_box_line_level_with_text_as_beside_it():
    """A box line that overlaps a text line too little to join it is still
    read with its box, after the text."""
    W = vd.Word
    F = "AGaramondPro-Regular"
    words = [W("rhe-", 214.8, 240.0, 61.0, 69.0, 9.0, F, 68.5),
             W("From:", 76.5, 105.0, 66.5, 77.5, 11.0, F, 75.0),
             W("Priya", 108.0, 130.0, 66.5, 77.5, 11.0, F, 75.0),
             W("torical", 214.8, 240.0, 72.5, 80.5, 9.0, F, 80.0),
             W("Dear", 76.5, 100.0, 86.0, 97.0, 11.0, F, 94.5)]
    lines = vd._group_lines(words, 0)
    assert [l.text for l in lines] == ["From: Priya", "Dear", "rhe-", "torical"]


def test_side_splits_find_a_box_past_a_standout_gap():
    W = vd.Word
    F = "AGaramondPro-Regular"
    words = [W("target", 76.5, 100.6, 72, 83, 11.0, F), W("students", 104.2, 139.5, 72, 83, 11.0, F),
             W("teachers", 143.1, 196.3, 72, 83, 11.0, F), W("torical", 210.0, 233.3, 74, 82, 9.0, F),
             W("situation", 235.8, 267.3, 74, 82, 9.0, F)]
    assert vd.side_splits(words) == [3]


def test_side_splits_keep_a_stretched_line_whole():
    """Every space of a line justified across a narrow column is wide; a
    small-capital word after one is not a box."""
    W = vd.Word
    F = "AGaramondPro-Regular"
    words = [W("in", 76.5, 85.0, 72, 83, 11.0, F), W("the", 105.0, 120.0, 72, 83, 11.0, F),
             W("US", 140.0, 152.0, 73, 83, 8.8, F)]
    assert vd.side_splits(words) == []


def test_side_splits_find_a_box_beside_a_stretched_line():
    """A line justified across the narrow column beside a box has wide
    spaces; the box beyond it is wider still."""
    W = vd.Word
    F = "AGaramondPro-Regular"
    words = [W("country.", 76.5, 113.0, 382, 393, 11.0, F), W("The", 122.0, 140.0, 382, 393, 11.0, F),
             W("cut", 149.0, 163.0, 382, 393, 11.0, F), W("parts", 172.0, 189.7, 382, 393, 11.0, F),
             W("vised", 208.2, 230.0, 384, 392, 9.0, F), W("parts.", 232.3, 248.3, 384, 392, 9.0, F)]
    assert vd.side_splits(words) == [4]


def _ln(top, size, text="w"):
    return vd.Line(0, [vd.Word(text, 58.5, 300.0, top, top + size, size, "AGaramondPro-Regular", top + size - 2)])


def test_notes_need_a_separator_rule_above_them():
    body = [_ln(60 + 13.2 * k, 11.0) for k in range(5)]
    notes = [_ln(529.0, 9.0), _ln(540.0, 9.0)]
    page = vd.Page(0, lines=body + notes)
    vd._mark_notes(page, [524.7])
    assert [l.note for l in page.lines] == [False] * 5 + [True, True]


def test_works_cited_under_its_head_is_not_notes():
    """A page whose only larger line is the Works Cited head: its 10pt
    entries are body, with no separator rule above them."""
    page = vd.Page(0, lines=[_ln(60, 12.0, "Works Cited")] + [_ln(80 + 12 * k, 10.0) for k in range(20)])
    vd._mark_notes(page, [])
    assert not any(l.note for l in page.lines)


def _iw(text, x0, top, font="AGaramondPro-Regular"):
    return vd.Word(text, x0, x0 + 6 * len(text), top, top + 11, 11.0, font, top + 8.5)


def test_rule_splits_part_an_italic_note_past_a_vertical_rule():
    """A margin note the text's size, italic, past a vertical rule: split
    off, though no smaller than the text."""
    words = [_iw("Everyone", 67.5, 465.3), _iw("buh-BUMP.", 198.8, 465.3),
             _iw("dropping", 265.2, 465.9, "AGaramondPro-Italic"), _iw("quotation", 322.9, 465.9, "AGaramondPro-Italic")]
    rules = [(258.7, 452.0, 503.9)]
    assert vd.rule_splits(words, rules) == [2]
    assert vd.rule_splits(words, []) == []
    roman = words[:2] + [_iw("dropping", 265.2, 465.9)]
    assert vd.rule_splits(roman, rules) == []
    lines = vd._group_lines(words, 0, rules)
    assert [l.text for l in lines] == ["Everyone buh-BUMP.", "dropping quotation"]
    assert lines[1].side
