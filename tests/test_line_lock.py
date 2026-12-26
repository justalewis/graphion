"""line_lock: holding a re-typeset chapter to its original's line breaks."""
from pathlib import Path

import pytest

import line_lock

MARK = line_lock.LOCK_MARKER


def _record(lines):
    """A layout record from lines of text, as build() would make it."""
    import visual_diff as vd

    tokens, starts, splits = [], [], {}
    pending = None
    for line in lines:
        first = True
        for word in line.split():
            for k in vd._pieces(word):
                if pending is not None and first and word[:1].islower():
                    idx, head = pending
                    tokens[idx] = head + k
                    splits[str(idx)] = len(head)
                    pending = None
                    first = False
                    continue
                pending = None
                if first:
                    starts.append(len(tokens))
                tokens.append(k)
                first = False
        pending = (len(tokens) - 1, tokens[-1]) if line.endswith("-") else None
    return {"tokens": tokens, "line_starts": starts, "splits": splits, "page_starts": [0]}


def test_words_reads_markup_and_skips_code_strings_comments_and_notes():
    src = (MARK + "\n#set par(justify: true)\n// a comment word\n"
           'Plain #emph[italic words] and #link("http://x.org")[link text]'
           '#footnote[note words] end "quoted".\n'
           '#box("url-segment") #let x = [furniture]\n')
    got = [w for _, _, w in line_lock.words(src, len(MARK))]
    assert got == ["Plain", "italic", "words", "and", "link", "text", "end", "quoted"]


def test_breaks_go_where_the_original_broke_and_nowhere_else():
    typ = MARK + "\nOne two three four five six seven eight.\n\nNine ten eleven.\n"
    rec = _record(["One two three", "four five six seven", "eight.", "Nine ten", "eleven."])
    out, n = line_lock.apply(typ, rec)
    assert n == 3
    assert "three #linebreak(justify: true);four" in out
    assert "seven #linebreak(justify: true);eight" in out
    assert "ten #linebreak(justify: true);eleven" in out
    # the paragraph start already breaks: nothing is written there
    assert "#linebreak(justify: true);Nine" not in out
    assert "\n\nNine" in out


def test_a_word_hyphenated_at_a_line_end_is_split_with_its_hyphen():
    typ = MARK + "\nas I argue elsewhere, Wikipedia can help\n"
    rec = _record(["as I argue else-", "where, Wikipedia can help"])
    out, n = line_lock.apply(typ, rec)
    assert "else-#linebreak(justify: true);where" in out
    assert n == 1


def test_an_opening_quote_moves_to_the_new_line_and_a_parenthesis_stays_text():
    typ = MARK + "\nhe said “stop now” (twice) then left\n"
    rec = _record(["he said", "“stop now”", "(twice) then left"])
    out, _ = line_lock.apply(typ, rec)
    assert "said #linebreak(justify: true);“stop" in out
    assert "#linebreak(justify: true);(twice)" in out


def test_the_template_break_is_used_when_the_template_defines_it():
    typ = "#let lockbreak = context linebreak(justify: par.justify)\n" + MARK + "\nalpha beta gamma\n"
    out, _ = line_lock.apply(typ, _record(["alpha beta", "gamma"]))
    assert "beta #lockbreak;gamma" in out


def test_text_that_no_longer_matches_gets_no_break():
    typ = MARK + "\nCompletely different words entirely here.\n"
    out, n = line_lock.apply(typ, _record(["One two", "three four"]))
    assert n == 0 and out == typ


def test_no_marker_means_no_change():
    typ = "one two three\n"
    assert line_lock.apply(typ, _record(["one", "two three"])) == (typ, 0)


def test_the_locked_source_compiles(tmp_path):
    typst = pytest.importorskip("typst")
    typ = ("#let lockbreak = context linebreak(justify: par.justify)\n#set par(justify: true)\n"
           + MARK + "\nWe argue (as before) that “quotes” and #emph[italic text] survive, "
           "and so does a long hyphenated elsewhere word.\n")
    rec = _record(["We argue", "(as before) that", "“quotes” and italic", "text survive, and so does a long hyphenated else-",
                   "where word."])
    out, n = line_lock.apply(typ, rec)
    assert n >= 4
    src = tmp_path / "t.typ"
    src.write_text(out, encoding="utf-8")
    typst.compile(str(src), output=str(tmp_path / "t.pdf"))
    assert (tmp_path / "t.pdf").stat().st_size > 0


# ---------- fitted corrections (layout_fit.py) ----------

def test_analyze_tells_a_held_break_from_a_block_start():
    typ = MARK + "\nOne two three four.\n\n= A head\nFive six.\n"
    rec = _record(["One two", "three four.", "A head", "Five six."])
    where = line_lock.analyze(typ, rec)
    kinds = {rec["tokens"][oi]: kind for oi, (kind, _) in where.items()}
    assert kinds == {"one": "block", "three": "line", "a": "block", "five": "block"}


def test_space_is_written_before_a_head_and_at_the_end_of_the_list_item_before():
    typ = MARK + "\nOne two.\n\n= A head\n\n- First item\n- Second item\n"
    rec = _record(["One two.", "A head", "First item", "Second item"])
    toks = rec["tokens"]
    rec["fit"] = {"v": {str(toks.index("a")): 4.5, str(toks.index("second")): 2.0}}
    out, _ = line_lock.apply(typ, rec)
    assert "#v(4.50pt)\n= A head" in out
    assert "- First item #v(2.00pt)\n- Second item" in out


def test_a_page_break_held_inside_a_paragraph_replaces_the_line_break():
    typ = MARK + "\n#let pagelock = none\nOne two three four.\n"
    rec = _record(["One two", "three four."])
    rec["fit"] = {"page": [rec["tokens"].index("three")]}
    out, _ = line_lock.apply(typ, rec)
    assert "two #pagelock;three" in out


def _long(rec, first, last):
    t = rec["tokens"]
    return {str(t.index(first)): {"x": 58.5, "w": 315.0, "dy": 13.2, "last": t.index(last)}}


def test_a_line_under_the_frame_foot_is_written_after_the_line_above_it():
    typ = MARK + "\n#let longline = none\n#let pagelock = none\nOne two three four five six.\n"
    rec = _record(["One two", "three four", "five six."])
    rec["fit"] = {"long": _long(rec, "three", "four"), "page": [rec["tokens"].index("five")]}
    out, _ = line_lock.apply(typ, rec)
    assert ("two #h(0pt, weak: true)#longline(58.50pt, 315.00pt, dy: 13.20pt, justify: true)"
            "[three four] #pagelock;five six.") in out


def test_a_long_line_that_ends_its_paragraph_leaves_the_line_above_justified():
    typ = MARK + "\n#let longline = none\nOne two three four.\n\nFive six.\n"
    rec = _record(["One two", "three four.", "Five six."])
    rec["fit"] = {"long": _long(rec, "three", "four")}
    out, _ = line_lock.apply(typ, rec)
    assert "justify: false)[three four.]#linebreak(justify: true);\n\nFive six." in out


def test_two_lines_under_the_foot_are_one_box_broken_where_print_breaks_them():
    typ = MARK + "\n#let longline = none\nOne two three four five seven eight.\n"
    rec = _record(["One two", "three four", "five sev-", "en eight."])
    rec["fit"] = {"long": _long(rec, "three", "seven")}
    out, _ = line_lock.apply(typ, rec)
    assert ("justify: true)[three four #linebreak(justify: true);five sev-]"
            "#linebreak(justify: true);en eight.") in out


def test_a_long_line_opening_on_a_broken_word_starts_after_the_hyphen():
    typ = MARK + "\n#let longline = none\nOne two sometimes three four five.\n"
    rec = _record(["One two some-", "times three", "four five."])
    t = rec["tokens"]
    rec["fit"] = {"long": {f"s{t.index('sometimes')}": {"x": 58.5, "w": 315.0, "dy": 13.2,
                                                        "last": t.index("three")}}}
    out, _ = line_lock.apply(typ, rec)
    assert ("two some-#h(0pt, weak: true)#longline(58.50pt, 315.00pt, dy: 13.20pt, "
            "justify: true)[times three] #linebreak(justify: true);four five.") in out


def test_a_long_line_inside_emphasis_opened_above_it_is_left_to_break():
    typ = MARK + "\n#let longline = none\nOne #emph[two three] four.\n"
    rec = _record(["One two", "three four."])
    rec["fit"] = {"long": _long(rec, "three", "four")}
    out, _ = line_lock.apply(typ, rec)
    assert "longline(" not in out
    assert "#emph[two #linebreak(justify: true);three] four." in out


def test_footnote_lines_are_held_inside_the_note():
    typ = MARK + "\nBody text.#footnote[A note that runs on to a second line here.]\n"
    rec = _record(["Body text."])
    rec["notes"] = _record(["1 A note that runs on", "to a second line here."])
    out, _ = line_lock.apply(typ, rec)
    assert "#footnote[A note that runs on #linebreak(justify: true);to a second" in out


def test_a_held_table_is_wrapped_in_the_drawing_of_it():
    typ = (MARK + "\n#let held-table = none\nBefore.\n\n#figure(\n  align(center)[#table(\n"
           "    columns: 2,\n    [a], [b],\n  )]\n  , kind: table\n  )\n\nAfter.\n")
    rec = _record(["Before.", "After."])
    rec["held"] = [{"k": 0, "regions": [{"page": 0, "box": [58.5, 100, 373.5, 200],
                                         "src": "assets/held/chapter-table-1.png"}]}]
    out, _ = line_lock.apply(typ, rec)
    assert '#held-table(((src: "assets/held/chapter-table-1.png", x: 58.50pt, w: 315.00pt, h: 100.00pt, foot: 200.00pt),))[#figure(' in out
    assert out.count("[#figure(") == 1 and "  )]\n\nAfter." in out


def test_punctuation_that_opened_the_printed_line_goes_to_the_new_line():
    typ = MARK + "\nvague, implicit . . . Immanence and more.\n"
    rec = _record(["vague, implicit", "Immanence and more."])
    rec["leads"] = {str(rec["tokens"].index("immanence")): ". . . "}
    out, _ = line_lock.apply(typ, rec)
    assert "implicit #linebreak(justify: true);. . . Immanence" in out


def test_the_drop_cap_moves_to_the_paragraph_the_original_caps():
    typ = (MARK + "\n#let dropcap-split = none\n#dropcap[An opening abstract set plain.]\n\n"
           "#h(14.4pt)Then the first real paragraph.\n\nAnd another.\n")
    rec = _record(["An opening abstract set plain.", "Then the first real paragraph.", "And another."])
    rec["dropcap"] = True
    rec["dropcap_at"] = rec["tokens"].index("then")
    out = line_lock.apply_opener(typ, rec)
    assert "\nAn opening abstract set plain.\n\n#dropcap[Then the first real paragraph.]" in out
    assert "#h(14.4pt)And another." in out


def test_the_drop_cap_goes_where_the_original_sets_it_when_the_filter_set_none():
    # the filter caps only a first paragraph that opens on a letter, so a
    # chapter opening on bold words ("Scenario 1:") reaches line_lock uncapped
    typ = (MARK + "\n#strong[Scenario 1:] An example set plain.\n\n= A Head\n\n"
           "The first paragraph the original caps.\n\nAnd another.\n")
    rec = _record(["Scenario 1: An example set plain.", "A Head",
                   "The first paragraph the original caps.", "And another."])
    rec["dropcap"] = True
    rec["dropcap_at"] = rec["tokens"].index("the")
    out = line_lock.apply_opener(typ, rec)
    assert "\n#dropcap[The first paragraph the original caps.]\n\n#h(14.4pt)And another." in out
    assert out.count("#dropcap[") == 1


def test_a_chapter_the_original_sets_without_a_drop_cap_loses_it():
    typ = MARK + "\n#dropcap[First paragraph.]\n\n#h(14.4pt)Second.\n"
    rec = _record(["First paragraph.", "Second."])
    rec["dropcap"] = False
    out = line_lock.apply_opener(typ, rec)
    assert "#dropcap" not in out and "\nFirst paragraph.\n\nSecond." in out


def test_a_break_never_splits_an_escape_from_its_character():
    typ = MARK + "\nbecause it helped me to understand \\[TOPIC\\] especially in class.\n"
    rec = _record(["because it helped me to understand", "[TOPIC] especially in class."])
    rec["leads"] = {str(rec["tokens"].index("topic")): "["}
    out, _ = line_lock.apply(typ, rec)
    assert "understand #linebreak(justify: true);\\[TOPIC\\]" in out


def test_an_original_that_prints_its_title_alone_has_no_byline():
    typ = MARK + "\n#let opener-fit = (:)\nBody.\n"
    out = line_lock.apply_opener(typ, {"opener": {"title": 71.59, "byline": False}})
    assert '#let opener-fit = ("byline": false, "title": 71.59pt,)' in out


def test_an_indent_goes_before_the_dash_that_opens_an_epigraph_attribution():
    typ = MARK + "\n#quote(block: true)[\n---Merrill Scheils, Newsweek\n]\n"
    rec = _record(["—Merrill Scheils, Newsweek"])
    rec["leads"] = {str(rec["tokens"].index("merrill")): "—"}
    rec["fit"] = {"indent": {str(rec["tokens"].index("merrill")): 36.0}}
    out, _ = line_lock.apply(typ, rec)
    assert "#h(36.00pt)---Merrill" in out


def test_an_indent_never_splits_an_escape_from_its_character():
    # Pandoc writes a paragraph that opens "6. In this case" as "\6. In";
    # "\#h(...)" would print the call as text
    typ = MARK + "\nThe text before.\n\n\\6. In this case, I chose.\n"
    rec = _record(["The text before.", "6. In this case, I chose."])
    rec["fit"] = {"indent": {str(rec["tokens"].index("6")): 21.6}}
    out, _ = line_lock.apply(typ, rec)
    assert "#h(21.60pt)\\6. In" in out
    assert "\\#h(" not in out


TEMPLATE = (Path(__file__).resolve().parent.parent
            / "content" / "journals" / "writing-spaces" / "template" / "article.typ")
# The 2020 design's page and body text, as the template sets them.
WS_PAGE = ('#set document(title: "A held page break")\n#set text(lang: "en")\n'
           "#set page(width: 432pt, height: 648pt,\n"
           "          margin: (top: 58.25pt, bottom: 55.65pt, left: 58.5pt, right: 58.5pt))\n"
           "#set text(size: 11pt, top-edge: 0.75em, bottom-edge: -0.25em, costs: (widow: 0%, orphan: 0%))\n"
           "#set par(justify: true, leading: 2.2pt, spacing: 2.2pt, first-line-indent: 14.4pt)\n")
# the measure's right edge: 58.5pt in, 315pt across
RIGHT = 373.5


def _held_breaks():
    """The template's own held line and page breaks."""
    tpl = TEMPLATE.read_text(encoding="utf-8")
    start = tpl.index("#let lockbreak")
    return tpl[start:tpl.index("\n", tpl.index("#let pagelock-ragged")) + 1]


def _compile_ua(tmp_path, source, name="t"):
    """Compile under PDF/UA as galleys are (config.PDF_UA_STANDARD)."""
    typst = pytest.importorskip("typst")
    import config
    src = tmp_path / f"{name}.typ"
    src.write_text(source, encoding="utf-8")
    out = tmp_path / f"{name}.pdf"
    kw = {"pdf_standards": config.PDF_UA_STANDARD} if config.PDF_UA_STANDARD else {}
    typst.compile(str(src), output=str(out), **kw)
    return out


def _structure(pdf):
    """Each structure element in reading order: (type, pages its content is on)."""
    pikepdf = pytest.importorskip("pikepdf")
    doc = pikepdf.open(str(pdf))
    page_no = {p.objgen: i + 1 for i, p in enumerate(doc.pages)}
    out = []

    def kids(node):
        k = node.get("/K")
        return list(k) if isinstance(k, pikepdf.Array) else ([] if k is None else [k])

    def pages(node):
        found = set()
        for k in kids(node):
            if isinstance(k, pikepdf.Dictionary) and "/S" in k:
                found |= pages(k)
            elif isinstance(k, pikepdf.Dictionary) and "/MCID" in k:
                pg = k.get("/Pg") or node.get("/Pg")
                found.add(page_no[pg.objgen])
            elif isinstance(k, int) and node.get("/Pg") is not None:
                found.add(page_no[node.get("/Pg").objgen])
        return found

    def walk(node):
        for k in kids(node):
            if isinstance(k, pikepdf.Dictionary) and "/S" in k:
                out.append((str(k["/S"])[1:], tuple(sorted(pages(k)))))
                walk(k)

    walk(doc.Root.StructTreeRoot)
    return out


def _page_lines(pdf):
    """Each page's text lines, top to bottom: (foot, x0, x1, words). PyMuPDF
    takes each word of a justified line for a line of its own, so words are
    gathered by the foot of their boxes; a note's raised number sits within
    a few points of its line's."""
    fitz = pytest.importorskip("fitz")
    out = []
    for page in fitz.open(str(pdf)):
        lines = []
        for w in sorted(page.get_text("words"), key=lambda w: w[3]):
            if lines and w[3] - lines[-1][0][3] < 6:
                lines[-1].append(w)
            else:
                lines.append([w])
        out.append([(round(max(w[3] for w in l), 1), min(w[0] for w in l),
                     max(w[2] for w in l), [w[4] for w in sorted(l)]) for l in lines])
    return out


def test_a_page_break_held_inside_a_paragraph_keeps_it_one_paragraph(tmp_path):
    """Print turns the page after a paragraph's third line, with room for many
    more on the rebuild's page. The rebuild turns its page there too, and the
    paragraph is tagged as one P across both pages, so a screen reader does not
    announce a new paragraph at the turn. Spacing a page tall would end the
    paragraph, and it was tagged as two."""
    lines = ["When the printed page turns in the middle of a",
             "paragraph, the rebuild holds that turn as well, and",
             "breaks its own page after the same line of it,",
             "however much room is left below that line on",
             "the page. A reader who listens to the chapter hears",
             "one paragraph, not two, because the paragraph goes",
             "on as one paragraph across the turn of the page."]
    rec = _record(lines)
    rec["fit"] = {"page": [rec["line_starts"][3]]}
    out, _ = line_lock.apply(WS_PAGE + _held_breaks() + MARK + "\n" + " ".join(lines) + "\n", rec)
    assert "it, #pagelock;however" in out
    pdf = _compile_ua(tmp_path, out)

    assert [t for t in _structure(pdf) if t[0] == "P"] == [("P", (1, 2))]
    one, two = _page_lines(pdf)
    # the page breaks at the held line, well above the frame's foot
    assert [l[3] for l in one] == [l.split() for l in lines[:3]]
    assert one[-1][0] < 120
    assert two[0][3] == lines[3].split()
    # the line before the break is justified; the one after it is flush
    assert one[-1][2] == pytest.approx(RIGHT, abs=0.5)
    assert two[0][1] == pytest.approx(58.5, abs=0.3)


@pytest.mark.parametrize("container", ["quotation", "list item"])
def test_a_page_break_held_in_a_quotation_or_list_item_breaks_above_the_notes(tmp_path, container):
    """Inside a quotation or list item, with a note called on the held line,
    the page still turns after that line and the note stays below it on the
    same page, and the tags are those a plain line break gives: the
    quotation or item reads on as one. The held line is justified as the
    line above it is (Typst sets a list item's text to the width of its
    widest line, so that is the measure here); a short line print leaves
    before the turn (`pagelock-ragged`) is not."""
    held = {"quotation": "#pagelock-ragged;", "list item": "#pagelock;"}[container]
    text = ("held where the printed lines are broken, the first #lockbreak;and second lines "
            "of it#footnote[A note at the foot of the first page, long enough to run over two "
            "of its lines there.] " + held + "set on the page above the note, #lockbreak;and "
            "the rest on the next page, after the turn.")
    body = {"quotation": "#quote(block: true)[" + text + "]\n",
            "list item": "- " + text + "\n- A second item.\n"}[container]
    page = (WS_PAGE + _held_breaks()
            + "#show footnote.entry: it => { note-start; it; note-end }\n"
            + "An opening paragraph before the " + container + ".\n\n")
    pdf = _compile_ua(tmp_path, page + body)

    one, two = _page_lines(pdf)
    body_one = [l for l in one if l[0] < 300]
    # the page turns after the held line, with the note under it
    assert body_one[-1][3][:3] == ["and", "second", "lines"]
    assert two[0][3] == "set on the page above the note,".split()
    assert any("foot" in l[3] and "first" in l[3] for l in one)
    assert all("foot" not in l[3] for l in two)
    if container == "quotation":
        assert body_one[-1][2] < body_one[-2][2] - 20
    else:
        assert body_one[-1][2] == pytest.approx(body_one[-2][2], abs=0.3)

    tags = _structure(pdf)
    plain = _structure(_compile_ua(tmp_path, (page + body).replace(held, "#linebreak();"), "plain"))
    assert [t[0] for t in tags] == [t[0] for t in plain]
    # the quotation's or the item's text runs on across the turn in one element
    whole = {"quotation": "BlockQuote", "list item": "LBody"}[container]
    assert (whole, (1, 2)) in tags


def test_a_page_break_goes_before_the_indent_a_paragraph_opens_with():
    typ = MARK + "\n#let pagelock = none\nOne two.\n\n#h(14.4pt)#emph[Looking More Closely] at it.\n"
    rec = _record(["One two.", "Looking More Closely at it."])
    rec["fit"] = {"page": [rec["tokens"].index("looking")]}
    out, _ = line_lock.apply(typ, rec)
    assert "\n#blockbreak\n#h(14.4pt)#emph[Looking" in out


def test_the_verso_running_head_tab_is_measured_from_the_folio(tmp_path):
    typst = pytest.importorskip("typst")
    src = tmp_path / "rh.typ"
    src.write_text(
        "#set page(width: 432pt, height: 648pt, margin: 60pt, header: context {\n"
        "  let p = counter(page).get().first()\n"
        "  let f = text(9pt, str(p))\n"
        "  if calc.even(p) { f + h(27.5pt - measure(f).width) + text(9pt)[Some Names] }\n"
        "})\n" + "Body text. " * 1500 + "\n", encoding="utf-8")
    typst.compile(str(src), output=str(tmp_path / "rh.pdf"))
    import pdfplumber
    with pdfplumber.open(str(tmp_path / "rh.pdf")) as pdf:
        pages = list(range(len(pdf.pages)))
    assert len(pages) >= 2
    assert line_lock._verso_tab(tmp_path / "rh.pdf", pages) == pytest.approx(27.5, abs=0.3)


def test_later_pages_switch_to_the_text_block_the_original_sets_them_on():
    typ = MARK + "\nFirst entry words.\n\nSecond entry words.\n"
    rec = _record(["First entry words.", "Second entry words."])
    rec["page_starts"] = [0, rec["tokens"].index("second")]
    rec["continuation"] = {"left": 67.5, "right": 67.5, "first": 75.5}
    out = line_lock.apply_opener(typ, rec)
    assert ("\n#set page(margin: (top: 67.25pt, bottom: d.bottom, left: 67.50pt, right: 67.50pt), "
            "header-ascent: d.head-ascent + 67.25pt - d.top)\nSecond entry") in out


def test_a_title_breaks_where_its_printed_lines_do_when_words_repeat():
    typ = "#let title-content = [Last to Be Written, First to Be Read: Writing Memos]\n"
    out, n = line_lock.apply_title(typ, {"title_lines": ["Last to Be Written, First", "to Be Read: Writing Memos"]})
    assert n == 1 and "First #linebreak();to Be Read" in out


def test_a_page_break_inside_a_list_is_not_weak():
    typ = (MARK + "\n#let pagelock = none\n#let hardbreak = none\nOne two.\n\n+ First item words\n  run on.\n\n"
           "+ Second item words.\n")
    rec = _record(["One two.", "First item words run on.", "Second item words."])
    rec["fit"] = {"page": [rec["tokens"].index("second")]}
    out, _ = line_lock.apply(typ, rec)
    assert "run on. #hardbreak\n" in out or "#hardbreak" in out
    assert "#blockbreak" not in out.split(MARK)[1]


def test_a_break_after_a_line_print_leaves_short_does_not_justify():
    typ = MARK + "\nFirst item words run on: a. one short item. b. Another item here.\n"
    rec = _record(["First item words run on:", "a. one short item.", "b. Another item here."])
    rec["ragged"] = [rec["tokens"].index("b")]
    out, _ = line_lock.apply(typ, rec)
    assert "on: #linebreak(justify: true);a." in out
    assert "item. #linebreak();b." in out


def test_container_start_finds_quotation_opening_in_emphasis():
    """A quotation whose first words are bold ("Quote 1:") still takes its
    measured inset: the style goes before the quotation."""
    typ = 'Text.\n\n#quote(block: true)[\n#strong[Quote 1]: Animals live in necessity.\n]\n'
    pos = typ.index("Quote 1")
    at = line_lock._container_start(typ, pos)
    assert at == typ.index("#quote(")


def test_container_start_ignores_words_inside_a_quotation():
    typ = '#quote(block: true)[\nAnimals live #strong[in] necessity.\n]\n'
    assert line_lock._container_start(typ, typ.index("in]")) is None


def test_paragraph_after_a_tip_box_opens_a_block():
    """Pandoc sets the paragraph after a raw `#tip-box([...])` on the next
    line, with no blank line: it still opens a block, so no break is held
    at its first word."""
    assert line_lock._BLOCK_START.search(".])\n#h(14.4pt)")
    assert not line_lock._BLOCK_START.search(" (see above)\nnext")


def test_align_finds_a_run_print_reads_in_another_order():
    """A side box print reads after the page's text, while the source holds
    it mid-page: the text after the box is still aligned."""
    import line_lock as ll
    text = "one two three four five six seven eight nine ten eleven twelve".split()
    box = "box words that sit beside the text here".split()
    tail = "alpha beta gamma delta".split()
    otoks = ["start"] + text + box + tail
    rtoks = ["start"] + box + text + tail
    o2r: dict = {}
    import difflib
    for b in difflib.SequenceMatcher(None, otoks, rtoks, autojunk=False).get_matching_blocks():
        for k in range(b.size):
            o2r[b.a + k] = b.b + k
    ll._align_moved(otoks, rtoks, o2r)
    for i, t in enumerate(otoks):
        assert rtoks[o2r[i]] == t


def test_narrow_starts_measure_the_column_beside_a_box():
    """Full lines beside a box are recorded by how far short of the measure
    they end; the paragraph's short last line is not, nor are lines below."""
    import line_lock as ll
    import visual_diff as vd
    F = "AGaramondPro-Regular"

    def line(top, x0, x1, size=11.0, side=False):
        return vd.Line(0, [vd.Word("w", x0, x1, top, top + size, size, F, top + size - 2)], side=side)

    beside = [line(59.4, 76.5, 196.4), line(72.6, 76.5, 196.3), line(85.8, 76.5, 158.5)]
    box = [line(68.7, 214.8, 360.8, 9.0, True), line(79.5, 214.8, 363.8, 9.0, True)]
    full = [line(200 + 13.2 * i, 76.5, 373.5) for i in range(4)]
    page = vd.Page(0, lines=beside + box + full)
    where = [(0, l) for l in beside + full]
    starts = list(range(len(where)))
    narrow, broken = ll._narrow_starts([page], where, starts, {1: 3})
    assert narrow == {1: 177.1, 2: 177.2}
    assert broken == {1: 177.2}


def test_inline_dash_is_not_a_block_boundary():
    import line_lock as ll
    assert not ll._BOUNDARY.search(" -- ")
    assert ll._BOUNDARY.search("\n- ")
    assert ll._BOUNDARY.search("\n\n")


def test_back_over_takes_a_printed_dash_written_as_typst_dashes():
    """A line print opens with an em dash breaks before the source's `---`."""
    import line_lock as ll
    typ = "the end ---next"
    pos = typ.index("next")
    assert ll._back_over(typ, pos, "—", 0) == typ.index("---")


def test_ragged_starts_judge_an_epigraph_by_its_own_edge():
    """Epigraph lines justified to 355.5 are full; its last line, and a body
    paragraph's last line ending near that edge, are short."""
    import line_lock as ll
    import visual_diff as vd
    F = "AGaramondPro-Regular"

    def line(top, x0, x1):
        return vd.Line(0, [vd.Word("w", x0, x1, top, top + 11, 11.0, F, top + 9)])

    epi = [line(60 + 13.2 * k, 103.5, 355.5) for k in range(3)] + [line(99.6, 103.5, 165.7)]
    body = [line(140 + 13.2 * k, 58.5, 373.5) for k in range(3)] + [line(179.6, 58.5, 354.0)]
    nxt = line(200, 72.9, 373.5)
    page = vd.Page(0, lines=epi + body + [nxt])
    seq = epi + body + [nxt]
    where = [(0, l) for l in seq]
    starts = list(range(len(seq)))
    assert ll._ragged_starts([page], where, starts) == [4, 8]


def test_block_slot_skips_escaped_brackets_and_emphasis():
    r"""Code before a block opening with “\[Teens] or #strong[Activity:] goes
    on the block's line, not inside the bracket."""
    import line_lock as ll
    typ = "x\n“\\[Teens\\] use it.\n"
    pos = typ.index("Teens")
    assert ll._block_slot(typ, pos) == (2, "line")
    typ = "x\n#strong[Activity:] Take five.\n"
    pos = typ.index("Activity")
    assert ll._block_slot(typ, pos) == (2, "line")
    typ = "x\n#quote(block: true)[#strong[Quote 1]: text\n"
    pos = typ.index("Quote")
    assert ll._block_slot(typ, pos) == (typ.index("[#strong") + 1, "inline")


def test_continues_joins_lower_case_and_capitals():
    import line_lock as ll
    assert ll.continues("infor-", "mation,")
    assert ll.continues("COMMU-", "NICATE")
    assert not ll.continues("Spider-", "Man")
    assert not ll.continues("A-", "B")


def test_mark_initial_skips_a_starred_footnote():
    import line_lock as ll
    brk = "#lockbreak;"
    typ = ('#let dropcap-split = 1\n#dropcap[One two three four five six seven eight'
           '#footnote(numbering: "*")[Note one note two note three.] nine ten.]\n')
    note = typ.index("note two")
    words = [typ.index(w) for w in ("two", "four", "six", "eight", "nine")]
    inserts = {words[0]: brk, words[1]: brk, note: brk, words[2]: brk, words[4]: brk}
    ll._mark_initial(typ, inserts, 0, brk)
    assert inserts[note] == brk
    assert inserts[words[2]] == ll.DROPCAP_SPLIT


def test_follows_caption_only_straight_after_one():
    import line_lock as ll
    typ = "#caption-para[Table 4.1. A Mechanism (#emph[continued])]\n\n#figure(table())\n"
    assert ll._follows_caption(typ, typ.index("#figure"))
    typ = "#caption-para[Table 4.1.]\n\nSome words.\n\n#figure(table())\n"
    assert not ll._follows_caption(typ, typ.index("#figure"))


def test_block_slot_keeps_a_list_whole_past_an_item_s_markup_line():
    """Space before the next item goes after the item before it, even when
    that item's last line opens with markup; on a line of its own it ended
    the list, and numbering started again."""
    import line_lock as ll
    typ = "+ Kotaku\n  #emph[Video-gaming blog.]\n\n+ Vulture\n  #emph[Culture.]\n"
    pos = typ.index("Vulture")
    at, mode = ll._block_slot(typ, pos)
    assert mode == "end" and typ[:at].endswith("#emph[Video-gaming blog.]")


def test_after_rule_measures_the_text_under_the_overview_rule():
    import line_lock as ll
    import visual_diff as vd

    def line(top, size=11.0):
        return vd.Line(0, [vd.Word("w", 58.5, 300, top, top + size, size, "AGaramondPro-Regular", top + 8.3)])

    page = vd.Page(0, lines=[line(440.0), line(483.5)])
    page.seps = [469.4]
    assert ll._after_rule(page) == 22.4
    page.seps = []
    assert ll._after_rule(page) is None


def test_mark_initial_floats_a_short_cap_paragraph_before_a_list():
    """A one-line cap paragraph with a list after it: the list's first items
    run beside the cap in print, so the cap is marked to take no room. A
    paragraph after it gets no mark."""
    import line_lock as ll
    brk = "#lockbreak;"
    typ = "#let dropcap-split = 1\n#dropcap[In this section, we will consider:]\n\n- Audience\n- Purpose\n"
    inserts = {}
    ll._mark_initial(typ, inserts, 0, brk)
    end = typ.index("]\n\n- ")
    assert inserts == {end: ll.DROPCAP_FLOAT}
    typ = "#let dropcap-split = 1\n#dropcap[Recently I decided.]\n\nDo I know anything?\n"
    inserts = {}
    ll._mark_initial(typ, inserts, 0, brk)
    assert inserts == {}


def test_block_slot_never_appends_to_a_set_rule_in_an_item():
    """An item's indented `#set enum(...)` is code that must end its line:
    space before the next item goes on a line of its own there."""
    import line_lock as ll
    typ = '+ First item.\n  #set enum(numbering: "a.", start: 1)\n\n+ Second item.\n'
    at, mode = ll._block_slot(typ, typ.index("Second"))
    assert mode != "end" or not typ[:at].rstrip().endswith("start: 1)")


def test_a_page_break_at_a_caption_goes_before_it():
    """Inside the caption, page-tall spacing made its block a page tall and
    left a blank page; before it, the caption opens the next page."""
    import line_lock as ll
    typ = ("#let pagelock = 1\n#let hardbreak = 1\nText before.\n\n"
           "#caption-para[Table 2. Transition words.]\n\nAfter.\n")
    pos = typ.index("Table 2")
    where = {7: ("block", pos)}
    inserts = {}
    ll._fit_inserts(typ, {"page": [7]}, where, inserts, 0, "#lockbreak;")
    at = typ.index("#caption-para[")
    assert at in inserts and "break" in inserts[at]
    assert pos not in inserts


def test_a_figure_correction_is_written_only_before_a_figure():
    # Only the template's figure rule reads `figure-fit`. Written before a
    # picture set inline (a `#box`), it did nothing there and waited for the
    # next figure.
    typ = ('#let figure-fit = state("figure-fit", none)\n' + line_lock.LOCK_MARKER + "\n"
           'Text.\n\n#box(image("a.png", width: 100pt))\n\nMore.\n\n'
           '#figure(image("b.png", width: 100pt))\n')
    start = typ.find(line_lock.LOCK_MARKER)
    inserts: dict = {}
    line_lock._fit_inserts(typ, {"figure": {"0": {"dx": 31.5}, "1": {"dx": -38.7}}}, {}, inserts,
                           start, line_lock.BREAK)
    written = "".join(inserts.values())
    assert "#figure-fit.update((dx: -38.70pt,))" in written
    assert "31.50pt" not in written
    assert line_lock.inline_pictures(typ, {}) == {0}


def test_a_quotation_that_opens_on_an_escaped_bracket_takes_its_style():
    # Nora-Wrench's quotation opens "(1) autism", escaped so Pandoc does not
    # read a list. The lock places its first word at the 1; the style the
    # fitter records for it (`quote-fit`) still goes before the quotation.
    typ = 'Text.\n\n#quote(block: true)[\n\\(1) autism, (2) deafness.\n]\n'
    q = typ.index("#quote")
    assert line_lock._container_start(typ, typ.index("1) autism")) == q
    assert line_lock._container_start(typ.replace("\\(1)", "(1)"), typ.index("1) autism") - 1) == q
