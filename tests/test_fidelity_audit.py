"""fidelity_audit: each check finds the fault it is for, and is quiet where
the rebuild matches its original."""
from pathlib import Path

import pytest

typst = pytest.importorskip("typst")

import fidelity_audit as fa

PAGE = ("#set document(title: \"Test\")\n#set text(lang: \"en\")\n"
        "#set page(width: 432pt, height: 648pt, margin: (top: 58.25pt, bottom: 56.25pt, "
        "left: 58.5pt, right: 58.5pt))\n#set text(size: 11pt, top-edge: 0.75em, bottom-edge: -0.25em)\n"
        "#set par(justify: true, leading: 2.2pt, spacing: 2.2pt)\n")
TEXT = ("The quick brown fox jumps over the lazy dog while the band plays on and the "
        "crowd keeps time with the beat of the drums along the river bank tonight. ") * 3
NL = "\n"


def _pdf(tmp_path: Path, name: str, body: str) -> Path:
    src = tmp_path / f"{name}.typ"
    src.write_text(PAGE + body, encoding="utf-8")
    out = tmp_path / f"{name}.pdf"
    typst.compile(str(src), output=str(out))
    return out


def _audit(tmp_path, original: str, rebuild: str, opening: bool = False) -> list:
    o, r = _pdf(tmp_path, "o", original), _pdf(tmp_path, "r", rebuild)
    return fa.audit_pair(o, r, "t", opening=opening)["findings"]


def test_a_matching_rebuild_is_clean(tmp_path):
    body = f"= A Head{NL}{TEXT}{NL}{NL}{TEXT}{NL}"
    found = _audit(tmp_path, body, body)
    assert not [f for f in found if f["severity"] in ("critical", "major")]


def test_a_drop_cap_on_another_letter_is_critical(tmp_path):
    cap = "#text(size: 50.8pt)[{}] "
    found = _audit(tmp_path, cap.format("I") + "n the beginning. " + TEXT, cap.format("Y") + "ou were there. " + TEXT)
    assert any(f["check"] == "drop cap" and f["severity"] == "critical" for f in found)


def test_a_rule_drawn_across_tight_text_is_critical(tmp_path):
    rule = f"#place(top + left, dy: 30pt, line(length: 200pt, stroke: 0.5pt)){NL}"
    found = _audit(tmp_path, TEXT, rule + TEXT)
    assert any(f["check"] == "strike" and f["severity"] == "critical" for f in found)


def test_two_heads_run_together_are_critical(tmp_path):
    head = "#text(size: 12pt, weight: \"bold\")[{}]" + NL + NL
    original = head.format("Appendix Two") + TEXT + NL + NL + head.format("Works Cited") + "Bruffee, Kenneth. A book." + NL
    rebuild = head.format("Appendix Two Works Cited") + TEXT + NL + NL + "Bruffee, Kenneth. A book." + NL
    found = _audit(tmp_path, original, rebuild)
    assert any(f["check"] == "heads" and "run together" in f["detail"] for f in found)


def test_references_set_without_hanging_indents_are_major(tmp_path):
    head = "#text(size: 12pt, weight: \"bold\")[Works Cited]" + NL + NL
    entry = ("Author, Name. A Title That Runs Long Enough to Turn onto a Second Line of the Page Easily. "
             "Publisher, 2020, pp. 1-20." + NL + NL)
    original = head + "#set par(hanging-indent: 18pt)" + NL + entry * 4
    rebuild = head + "#set par(first-line-indent: (amount: 14.4pt, all: true))" + NL + entry * 4
    found = _audit(tmp_path, original, rebuild)
    assert any(f["check"] == "references" for f in found)


def test_a_line_stretched_far_past_the_originals_spacing_is_major(tmp_path):
    rebuild = "table academic sources of knowledge #linebreak(justify: true)" + TEXT
    found = _audit(tmp_path, "table academic sources of knowledge " + TEXT, rebuild)
    assert any(f["check"] == "spacing" and "stretched" in f["detail"] for f in found)


def test_ligatures_read_in_order(tmp_path):
    pdf = _pdf(tmp_path, "lig", "The specific first office files fit." + NL)
    import fitz
    pm = fa.read_page(fitz.open(str(pdf)), 0)
    assert "specific" in pm.lines[0].text and "first" in pm.lines[0].text


def test_words_a_dash_joins_are_not_run_together(tmp_path):
    # print's text layer has a space after the dash; the rebuild's has none
    pairs = ["use it for— studying,", "the topic— your claim", "sources— books and more"]
    original = TEXT + " " + " ".join(pairs) + " " + TEXT
    rebuild = original.replace("— ", "—")
    found = _audit(tmp_path, original, rebuild)
    assert not [f for f in found if f["check"] == "text layer"]


def test_words_run_together_are_critical(tmp_path):
    original = TEXT + " use it for studying, the topic your claim, sources books and more " + TEXT
    rebuild = original.replace("for studying", "forstudying").replace("topic your", "topicyour").replace(
        "sources books", "sourcesbooks")
    found = _audit(tmp_path, original, rebuild)
    assert any(f["check"] == "text layer" and "run together" in f["detail"] for f in found)


def test_a_page_left_mostly_empty_is_critical(tmp_path):
    long = (TEXT + NL + NL) * 6
    rebuild = TEXT[:120] + NL + NL + "#pagebreak()" + NL + long
    found = _audit(tmp_path, long, rebuild)
    assert any(f["check"] == "page fill" and f["severity"] == "critical" for f in found)


def test_extra_space_before_a_quotation_is_found(tmp_path):
    quote = ("#pad(left: 32pt, right: 32pt)[#emph[A quotation set apart from the text around it, "
             "long enough to run on to a second line of its own.]]" + NL + NL)
    original = TEXT + NL + NL + "#v(4pt)" + NL + quote + TEXT
    rebuild = TEXT + NL + NL + "#v(16pt)" + NL + quote + TEXT
    found = _audit(tmp_path, original, rebuild)
    assert any(f["check"] == "vertical spacing" for f in found)


def test_a_centred_line_set_flush_is_found(tmp_path):
    original = TEXT + NL + NL + "#align(center)[--- An Attribution, Its Source]" + NL + NL + TEXT
    rebuild = TEXT + NL + NL + "#align(left)[--- An Attribution, Its Source]" + NL + NL + TEXT
    found = _audit(tmp_path, original, rebuild)
    assert any(f["check"] in ("alignment", "indent") for f in found)


def test_letters_squeezed_tighter_than_print_are_found(tmp_path):
    line = "An attribution line set at its natural width here"
    original = TEXT + NL + NL + f"#align(center)[{line}]" + NL + NL + TEXT
    rebuild = TEXT + NL + NL + f"#align(center)[#text(tracking: -0.4pt)[{line}]]" + NL + NL + TEXT
    found = _audit(tmp_path, original, rebuild)
    assert any(f["check"] == "letter fit" for f in found)


def test_text_printed_over_text_is_critical(tmp_path):
    rebuild = "#place(top + left, dy: 2pt, dx: 40pt)[Overprinted words here]" + NL + TEXT
    found = _audit(tmp_path, TEXT, rebuild)
    assert any(f["check"] == "collision" and f["severity"] == "critical" for f in found)


def test_italic_lost_is_found(tmp_path):
    original = "A sentence naming #emph[Writing Spaces Volume One] in italic. " + TEXT
    rebuild = "A sentence naming Writing Spaces Volume One in italic. " + TEXT
    found = _audit(tmp_path, original, rebuild)
    assert any(f["check"] == "emphasis" and "lose their italic" in f["detail"] for f in found)


def test_an_untitled_pdf_is_reported(tmp_path):
    o = _pdf(tmp_path, "o", TEXT)
    src = tmp_path / "bare.typ"
    src.write_text(PAGE.replace("#set document(title: \"Test\")" + NL, "") + TEXT, encoding="utf-8")
    typst.compile(str(src), output=str(tmp_path / "bare.pdf"))
    found = fa.audit_pair(o, tmp_path / "bare.pdf", "t", opening=False)["findings"]
    assert any(f["check"] == "metadata" and "title" in f["detail"] for f in found)


# ---------- the spot checks of December 2026 ----------

FIXTURES = Path(r"C:\Users\Justin\Desktop\writing spaces\audit-fixtures")


@pytest.mark.skipif(not FIXTURES.exists(), reason="the spot-check PDFs live outside the repository")
@pytest.mark.parametrize("name, expected", [
    ("17Vetter-Moroz", {("role", "critical"), ("drop cap", "critical"), ("strike", "critical"), ("spacing", "major")}),
    ("21Cecil-Lemkin-Gluck", {("heads", "critical"), ("rules", "major"), ("spacing", "major"), ("references", "major")}),
    ("12Laflen", {("caption", "critical"), ("picture", "major")}),
    ("14Blakesley", {("page fill", "critical"), ("page start", "major")}),
    ("5DeMint-Bailey-Ha-Outlar", {("vertical spacing", "major"), ("letter fit", "major"), ("page start", "major")}),
])
def test_the_spot_checked_faults_are_found(name, expected):
    o = FIXTURES / f"{name}.original.pdf"
    r = FIXTURES / f"{name}.rebuild-2026-12-02.pdf"
    ch, _ = fa.galley_pages(o)
    found = {(f["check"], f["severity"]) for f in fa.audit_pair(o, r, name, ch, None)["findings"]}
    assert expected <= found


def test_reading_runs_read_a_side_box_after_the_text():
    """A callout beside the text reads as one column after the page's text,
    whether its lines share the text's baselines or fall between them."""
    W = fa.Word
    F = "AGaramondPro-Regular"
    from_ = fa.Line([W("From:", 76.5, 105.0, 253.6, 264.6, 262.2, 11.0, F),
                     W("Priya", 108.0, 130.0, 253.6, 264.6, 262.2, 11.0, F),
                     W("The", 207.2, 222.0, 253.0, 262.0, 262.2, 9.0, F),
                     W("desig-", 222.5, 250.0, 253.0, 262.0, 262.2, 9.0, F)])
    box2 = fa.Line([W("nation", 205.2, 230.0, 264.0, 273.0, 271.0, 9.0, F)])
    dear = fa.Line([W("Dear", 76.5, 100.0, 293.0, 304.0, 301.6, 11.0, F)])
    runs = fa.reading_runs([from_, box2, dear])
    assert [" ".join(w.text for w in r) for _, r in runs] == ["From: Priya", "Dear", "The desig-", "nation"]


def _fw(text, x0, base, size=10.0):
    import fidelity_audit as fa
    return fa.Word(text, x0, x0 + 5.5 * len(text), base - size, base + 2, base, size, "AGaramondPro-Regular")


def test_cell_hyphens_join_a_word_broken_mid_row():
    """Print reads a table row across its cells: “Com-” ends the first
    cell's line, and “position” starts that cell's next line."""
    import fidelity_audit as fa
    row1 = fa.Line([_fw("Organization", 63.2, 157.6), _fw("Com-", 131.2, 157.6),
                    _fw("Teaching", 228.1, 157.6), _fw("Communica-", 274.1, 157.6)], role="table")
    row2 = fa.Line([_fw("position", 72.2, 168.6), _fw("Course", 118.4, 168.6),
                    _fw("tion", 228.1, 168.6), _fw("by", 276.0, 168.6)], role="table")
    joins = fa.cell_hyphens([row1, row2])
    got = {w.text: joins[id(w)].text for w in row1.words if id(w) in joins}
    assert got == {"Com-": "position", "Communica-": "tion"}


def test_stacked_frames_are_one_table():
    import fidelity_audit as fa
    assert fa._stacked([(58, 105, 374, 123), (59, 123, 373, 481)]) == [(58, 105, 374, 481)]
    assert len(fa._stacked([(58, 105, 374, 123), (59, 160, 373, 481)])) == 2


# ---------- the testing additions of December 2026 ----------

def test_colour_print_has_and_the_rebuild_loses_is_found(tmp_path):
    original = "Words before. #text(fill: rgb(\"#e36c0a\"))[these words were deleted in draft] after. " + TEXT
    rebuild = "Words before. these words were deleted in draft after. " + TEXT
    found = _audit(tmp_path, original, rebuild)
    assert any(f["check"] == "color" and "black where print sets them in colour" in f["detail"] for f in found)


def test_faint_coloured_text_is_a_contrast_finding(tmp_path):
    body = "Words before. #text(fill: rgb(\"#aaaaaa\"))[these words are set too faint to read] after. " + TEXT
    found = _audit(tmp_path, body, body)
    assert any(f["check"] == "contrast" for f in found)
    assert not any(f["check"] == "color" for f in found)


def test_a_strike_print_draws_and_the_rebuild_loses_is_found(tmp_path):
    original = "Words before #strike[these words struck through] after. " + TEXT
    rebuild = "Words before these words struck through after. " + TEXT
    found = _audit(tmp_path, original, rebuild)
    assert any(f["check"] == "decoration" and "struck through" in f["detail"] for f in found)


def test_an_underline_print_draws_and_the_rebuild_loses_is_found(tmp_path):
    original = "Words before #underline[these words underlined in print] after. " + TEXT
    rebuild = "Words before these words underlined in print after. " + TEXT
    found = _audit(tmp_path, original, rebuild)
    assert any(f["check"] == "decoration" and "underlined" in f["detail"] for f in found)


def test_markup_that_reaches_the_page_is_critical(tmp_path):
    original = TEXT + NL + NL + "6. In this case, I chose the source I used." + NL
    rebuild = TEXT + NL + NL + "\\#h(21.60pt)6. In this case, I chose the source I used." + NL
    found = _audit(tmp_path, original.replace("6.", "\\6."), rebuild)
    assert any(f["check"] == "text layer" and "markup leaks" in f["detail"] and f["severity"] == "critical"
               for f in found)


def test_the_tagged_structure_is_counted(tmp_path):
    body = f"= A Head{NL}{TEXT}{NL}{NL}- one{NL}- two{NL}"
    o, r = _pdf(tmp_path, "o", body), _pdf(tmp_path, "r", body)
    g = fa.audit_pair(o, r, "t", opening=False)
    assert g["structure"]["H"] == 1 and g["structure"]["LI"] == 2


LONG = " ".join([TEXT] * 14)


def test_page_starts_count_only_pages_with_nothing_printed_over(tmp_path):
    o, r = _pdf(tmp_path, "o", LONG), _pdf(tmp_path, "r", LONG)
    clean = fa.audit_pair(o, r, "t", opening=False)
    assert clean["page_starts"][0] == clean["page_starts"][1] >= 3
    over = _pdf(tmp_path, "r2", LONG + NL + "#place(top + left, dy: 2pt, dx: 40pt)[Overprinted words here]")
    hit = fa.audit_pair(o, over, "t", opening=False)
    assert hit["page_starts"][0] == clean["page_starts"][0] - 1
    assert hit["page_starts_overprinted"] == 1


def test_a_page_print_sets_long_is_its_own_finding_and_the_drift_names_it(tmp_path):
    # print lets one page run a line deeper; the rebuild cannot, so that
    # line goes over and the pages after it start a line late
    deep = "#set page(margin: (top: 58.25pt, bottom: 42pt, left: 58.5pt, right: 58.5pt))" + NL
    found = fa.audit_pair(_pdf(tmp_path, "o", LONG + NL + "#pagebreak()" + NL + deep + LONG),
                          _pdf(tmp_path, "r", LONG + NL + "#pagebreak()" + NL + LONG), "t", opening=False)
    assert any(f["check"] == "long page" for f in found["findings"])
    assert any(d["cause"] == "a long page" for d in found["drift"])


def test_a_fit_that_stopped_on_an_error_is_critical():
    g = {"name": "t", "critical": 0, "major": 0, "findings": []}
    fa.note_fit(g, {"lines": 10, "lines_placed": 4, "page_starts": 1, "pages": 3,
                    "error": "unexpected argument", "error_round": 2})
    assert g["critical"] == 1 and g["findings"][0]["check"] == "fit"
    assert "round 2" in g["findings"][0]["detail"] and g["fit"]["error"] == "unexpected argument"


def test_a_fit_record_is_read_for_each_galley(tmp_path):
    import json
    (tmp_path / "layout.json").write_text(json.dumps(
        {"fit_report": {"page_starts": 5}, "teacher": {"fit_report": {"error": "x"}}}), encoding="utf-8")
    assert fa.fit_record(tmp_path) == {"page_starts": 5}
    assert fa.fit_record(tmp_path, "teacher") == {"error": "x"}


def _g(name, critical=0, starts=10, structure=None, fit=None, volume=1):
    return {"name": name, "volume": volume, "critical": critical, "major": 0,
            "page_starts": [starts, 12], "structure": structure or {"H": 3}, "fit": fit or {}}


def test_the_compare_flags_what_went_wrong_and_nothing_else():
    prev = [_g("a"), _g("b"), _g("c"), _g("d"), _g("e", critical=2)]
    now = [_g("a"), _g("b", critical=1), _g("c", starts=8), _g("d", structure={"H": 2}),
           _g("e", critical=0, starts=11)]
    cmp = fa.compare_reports(prev, now)
    flagged = {r["name"]: r["flags"] for r in cmp["flagged"]}
    assert set(flagged) == {"b", "c", "d"}
    assert "critical 0 → 1" in flagged["b"][0]
    assert "page starts 10 → 8" in flagged["c"][0]
    assert "H 3 → 2" in flagged["d"][0]
    assert cmp["totals"]["critical"] == [2, 1]


def test_the_compare_flags_a_fit_that_newly_stops():
    cmp = fa.compare_reports([_g("a", fit={"page_starts": 9})], [_g("a", fit={"error": "boom"})])
    assert cmp["flagged"][0]["flags"] == ["the fit now stops on an error"]


def test_the_compare_matches_by_name_when_a_run_has_no_volumes():
    prev = [_g("a", volume=None)]
    now = [_g("a", volume=3, critical=1)]
    assert [r["name"] for r in fa.compare_reports(prev, now)["flagged"]] == ["a"]


def test_a_face_that_sets_narrow_throughout_is_calibrated_not_squeezed(tmp_path):
    # the rebuild's face 2% narrower everywhere: one finding about the face,
    # none about squeezed lines
    found = _audit(tmp_path, TEXT * 3, "#set text(tracking: -0.1pt)" + NL + TEXT * 3)
    assert any(f["check"] == "fonts" and "narrower than print's" in f["detail"] for f in found)
    assert not any(f["check"] == "letter fit" for f in found)


ITEM = ("The Reviewer: Once the book has been readied to be published, it is revised for style so "
        "that it fits the publisher's style guide.")
PARA = ("Each step in the process also contributes to confirming the accuracy of different kinds of "
        "information, from content presented to grammar and style used, in the book as printed.")


def _ingest(tmp_path, original: str, md: str) -> list:
    o = _pdf(tmp_path, "o", original)
    return [f for f in fa.audit_pair(o, o, "t", opening=False, md=md)["findings"] if f["check"] == "ingest"]


def test_a_list_item_that_swallowed_a_paragraph_print_sets_apart_is_found(tmp_path):
    original = (TEXT + NL + NL + "#set enum(indent: 14.4pt, body-indent: 8pt)" + NL + "+ " + ITEM + NL + NL
                + "#h(14.4pt)" + PARA + NL)
    swallowed = f"{TEXT}{NL}{NL}1. {ITEM} {PARA}{NL}"
    found = _ingest(tmp_path, original, swallowed)
    assert len(found) == 1 and "print ends the list item" in found[0]["detail"]
    assert not _ingest(tmp_path, original, f"{TEXT}{NL}{NL}1. {ITEM}{NL}{NL}{PARA}{NL}")


def test_a_list_item_print_runs_on_at_its_text_indent_is_not_found(tmp_path):
    original = (TEXT + NL + NL + "#set enum(indent: 14.4pt, body-indent: 8pt)" + NL + "+ " + ITEM + " " + PARA + NL)
    assert not _ingest(tmp_path, original, f"{TEXT}{NL}{NL}1. {ITEM} {PARA}{NL}")


def test_a_lettered_item_print_wraps_under_its_letter_is_not_found(tmp_path):
    # print runs "b."'s second line back under the letter, and the next line
    # out is the list's next item, not a paragraph's body
    original = (TEXT + NL + NL
                + "#pad(left: 14.4pt)[1. a. Affirmative Action should continue to be legal in this country.]" + NL + NL
                + "#pad(left: 32pt)[b. Affirmative Action is no longer useful in the United #linebreak() States.]"
                + NL + NL + "#pad(left: 14.4pt)[2. The arts should remain an essential part of public education.]" + NL)
    md = (f"{TEXT}{NL}{NL}1. a. Affirmative Action should continue to be legal in this country.{NL}"
          f"   b. Affirmative Action is no longer useful in the United States.{NL}"
          f"2. The arts should remain an essential part of public education.{NL}")
    assert not _ingest(tmp_path, original, md)


def test_a_paragraph_that_goes_on_in_a_quotation_is_found(tmp_path):
    # print hangs the turn: its first line, then the rest indented at the
    # text's own leading; the Markdown made it a paragraph and a quotation
    turn = ("Brandon: I think that we should #linebreak() go to the store and buy the things we need for "
            "the party, and then we can walk home along the river before it gets dark tonight.")
    original = TEXT + NL + NL + "#par(hanging-indent: 18pt)[" + turn + "]" + NL
    md = (f"{TEXT}{NL}{NL}Brandon: I think that we should{NL}{NL}> go to the store and buy the things we need "
          f"for the party, and then we can walk home along the river before it gets dark tonight.{NL}")
    found = _ingest(tmp_path, original, md)
    assert len(found) == 1 and "hung paragraph" in found[0]["detail"]


def test_a_quotation_set_into_a_sentence_is_not_a_hung_paragraph(tmp_path):
    quote = ("rhetoric's association with the written word has a long history in the field, and "
             "its study of images is a newer turn that the field has taken up.")
    original = (TEXT + NL + NL + "As the scholar Carolyn Handa puts it," + NL + NL
                + "#block(above: 14pt, below: 14pt, inset: (left: 36pt))[" + quote + "]" + NL + NL + TEXT)
    md = f"{TEXT}{NL}{NL}As the scholar Carolyn Handa puts it,{NL}{NL}> {quote}{NL}{NL}{TEXT}{NL}"
    assert not _ingest(tmp_path, original, md)


def test_one_caption_print_sets_as_two_is_found(tmp_path):
    original = ("Fig. 1. A screen capture of my current blog." + NL + NL + TEXT + NL + NL
                + "Figs. 2–6. Examples of different banners I have used." + NL)
    md = "Fig. 1. A screen capture of my current blog. Figs. 2--6. Examples of different banners I have used." + NL
    found = _ingest(tmp_path, original, md + NL + TEXT)
    assert len(found) == 1 and "holds two" in found[0]["detail"]
