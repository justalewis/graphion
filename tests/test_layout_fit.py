"""layout_fit: measuring a rebuild against its original and recording what moved."""
from pathlib import Path

import pytest

typst = pytest.importorskip("typst")

import layout_fit
import line_lock
import visual_diff as vd

MARK = line_lock.LOCK_MARKER
PAGE = "#set page(width: 432pt, height: 648pt, margin: 60pt)\n#set par(justify: true)\n"
TEXT_A = "One two three four five six seven eight nine ten eleven twelve."
TEXT_B = "Thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty."


def _pdf(tmp_path: Path, name: str, body: str) -> Path:
    src = tmp_path / f"{name}.typ"
    src.write_text(PAGE + body, encoding="utf-8")
    out = tmp_path / f"{name}.pdf"
    typst.compile(str(src), output=str(out))
    return out


def test_space_the_original_has_before_a_head_is_recorded_for_it(tmp_path):
    orig = _pdf(tmp_path, "orig", f"{TEXT_A}\n\n#v(10pt)\n= A Head\n\n{TEXT_B}\n")
    body = f"// {MARK[3:]}\n{TEXT_A}\n\n= A Head\n\n{TEXT_B}\n"
    typ = PAGE + MARK + "\n" + body
    rebuild = _pdf(tmp_path, "rebuild", body)
    o_pages = vd.read_pdf(orig)
    layout = line_lock._record(o_pages)
    fit, report = layout_fit.measure(layout, typ, o_pages, orig, vd.read_pdf(rebuild), rebuild,
                                     "ws5", {})
    head = layout["tokens"].index("a")
    assert fit["v"].get(str(head), 0) == pytest.approx(10, abs=0.6)
    # nothing else moved: the text after the head moves with it
    assert set(fit["v"]) == {str(head)}



def test_no_space_is_put_before_a_block_that_opens_its_page(tmp_path):
    # Print sets each page's first line 15pt lower than the rebuild does.
    # Space before a block that opens a page cannot move it (Typst ends the
    # page before with it), so none is recorded. Each round used to add the
    # 15pt again, and a refit grew it without end.
    body = f"{TEXT_A}\n\n#pagebreak()\n\n{TEXT_B}\n"
    orig = _pdf(tmp_path, "orig", body.replace(TEXT_A, "#v(15pt)\n" + TEXT_A, 1)
                .replace("#pagebreak()\n\n", "#pagebreak()\n\n#v(15pt)\n", 1))
    typ = PAGE + MARK + "\n" + body
    rebuild = _pdf(tmp_path, "rebuild", body)
    o_pages = vd.read_pdf(orig)
    layout = line_lock._record(o_pages)
    assert len(o_pages) == 2
    fit, report = layout_fit.measure(layout, typ, o_pages, orig, vd.read_pdf(rebuild), rebuild,
                                     "ws5", {})
    assert fit["v"] == {}
    assert report["page_starts"] == 2

def test_an_original_page_the_rebuild_runs_past_gets_a_held_break(tmp_path):
    lines = " ".join(f"word{i}" for i in range(900))
    orig = _pdf(tmp_path, "orig", f"{lines}\n")
    o_pages = vd.read_pdf(orig)
    assert len(o_pages) >= 2
    # the rebuild sets the same text on taller pages
    tall = PAGE.replace("height: 648pt", "height: 800pt")
    src = tmp_path / "rebuild.typ"
    src.write_text(tall + MARK + "\n" + lines + "\n", encoding="utf-8")
    rebuild = tmp_path / "rebuild.pdf"
    typst.compile(str(src), output=str(rebuild))
    layout = line_lock._record(o_pages)
    fit, report = layout_fit.measure(layout, src.read_text(encoding="utf-8"), o_pages, orig,
                                     vd.read_pdf(rebuild), rebuild, "ws5", {})
    first_on_two = layout["page_starts"][1]
    assert first_on_two in fit["page"]


# The 2020 design's page, on a frame `b` points from the foot.
WS = ("#set page(width: 432pt, height: 648pt, margin: (x: 58.5pt, top: 58.25pt, bottom: {b}pt))\n"
      "#set text(size: 11pt, top-edge: 0.75em, bottom-edge: -0.25em)\n"
      "#set par(justify: true, leading: 2.2pt)\n")
TEMPLATE = (Path(__file__).resolve().parent.parent
            / "content" / "journals" / "writing-spaces" / "template" / "article.typ")


def test_a_line_print_sets_under_the_frame_foot_is_recorded_as_long(tmp_path):
    words = " ".join(f"word{i}" for i in range(700))
    # print's frame a line deeper than the template's (55.65pt from the foot)
    src = tmp_path / "orig.typ"
    src.write_text(WS.format(b=42.45) + words + "\n", encoding="utf-8")
    orig = tmp_path / "orig.pdf"
    typst.compile(str(src), output=str(orig))
    o_pages = vd.read_pdf(orig)
    layout = line_lock._record(o_pages)
    typ = WS.format(b=55.65) + MARK + "\n" + words + "\n"
    fit, _report = layout_fit.measure(layout, typ, o_pages, orig, o_pages, orig, "ws5", {})
    nxt = layout["page_starts"][1]
    last_line = max(s for s in layout["line_starts"] if s < nxt)
    spec = fit["long"][str(last_line)]
    assert spec["dy"] == pytest.approx(13.2, abs=0.1)
    assert spec["x"] == pytest.approx(58.5, abs=0.5)
    assert spec["last"] == nxt - 1
    # on the template's own frame nothing is long
    src.write_text(WS.format(b=55.65) + words + "\n", encoding="utf-8")
    typst.compile(str(src), output=str(orig))
    o_pages = vd.read_pdf(orig)
    layout = line_lock._record(o_pages)
    fit, _report = layout_fit.measure(layout, typ, o_pages, orig, o_pages, orig, "ws5", {})
    assert "long" not in fit


def test_the_template_draws_a_long_line_a_baseline_under_the_line_above(tmp_path):
    import re
    tpl = TEMPLATE.read_text(encoding="utf-8")
    longline = re.search(r"#let longline\(.*?\n\}\)\n", tpl, re.S).group(0)
    body = ("The first line of the paragraph, held where print breaks it, and"
            "#linebreak(justify: true) the second, the last the frame holds on this"
            "#h(0pt, weak: true)#longline(58.5pt, 315pt, justify: false)[page, and the third.]"
            "#linebreak(justify: true)\n\nThe next paragraph.\n")
    src = tmp_path / "t.typ"
    src.write_text(WS.format(b=55.65) + longline + body, encoding="utf-8")
    out = tmp_path / "t.pdf"
    typst.compile(str(src), output=str(out))
    lines = sorted(vd.read_pdf(out)[0].lines, key=layout_fit._ybase)
    second = next(l for l in lines if l.words[0].text == "the")
    third = next(l for l in lines if l.words[0].text == "page,")
    assert layout_fit._ybase(third) - layout_fit._ybase(second) == pytest.approx(13.2, abs=0.05)
    assert third.x0 == pytest.approx(58.5, abs=0.3)
    # the line above still ends at the measure: the word space went with the weak space
    assert second.x1 == pytest.approx(373.5, abs=0.5)
    # in reading order, the long line's words come before the next paragraph's
    text = " ".join(l.text for l in vd.read_pdf(out)[0].lines)
    assert text.index("third") < text.index("next")


def test_a_head_is_tracked_to_the_original_width_once_its_style_is_set(tmp_path):
    head = "= Rhetorical Moves Before the Letter"
    orig = _pdf(tmp_path, "orig", f"#show heading: set text(tracking: -0.3pt)\n{TEXT_A}\n\n{head}\n\n{TEXT_B}\n")
    body = f"{TEXT_A}\n\n{head}\n\n{TEXT_B}\n"
    typ = PAGE + MARK + "\n" + body
    rebuild = _pdf(tmp_path, "rebuild", body)
    o_pages, r_pages = vd.read_pdf(orig), vd.read_pdf(rebuild)
    layout = line_lock._record(o_pages)
    key = str(layout["tokens"].index("rhetorical"))
    # the first measure sets the head's style; it has not been set in it yet
    fit, _ = layout_fit.measure(layout, typ, o_pages, orig, r_pages, rebuild, "ws5", {})
    assert "track" not in layout_fit._parse_pre(fit["pre"][key])
    fit, _ = layout_fit.measure(layout, typ, o_pages, orig, r_pages, rebuild, "ws5", fit)
    assert layout_fit._parse_pre(fit["pre"][key])["track"] == pytest.approx(-0.3, abs=0.03)


def _head_style(tmp_path, rebuild_rule: str) -> dict:
    """The style the first measure gives a head print sets in plain 12pt
    lower case, where the rebuild sets it by `rebuild_rule`; volume 1's
    level-1 head is 12pt regular in small caps."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    head = "= Activity Finding Middle Ground"
    plain = "#show heading: it => block(text(size: 12pt, weight: 400, it.body))\n"
    orig = _pdf(tmp_path, "orig", f"{plain}{TEXT_A}\n\n{head}\n\n{TEXT_B}\n")
    body = f"{rebuild_rule}{TEXT_A}\n\n{head}\n\n{TEXT_B}\n"
    typ = PAGE + MARK + "\n" + body
    rebuild = _pdf(tmp_path, "rebuild", body)
    o_pages, r_pages = vd.read_pdf(orig), vd.read_pdf(rebuild)
    layout = line_lock._record(o_pages)
    key = str(layout["tokens"].index("activity"))
    fit, _ = layout_fit.measure(layout, typ, o_pages, orig, r_pages, rebuild, "ws1", {})
    return layout_fit._parse_pre(fit["pre"][key])


def test_small_caps_print_does_not_use_are_switched_off_in_the_first_round(tmp_path):
    # the template already sets the head in print's face, size and weight,
    # so its width is judged at once: a fit that keeps an early round
    # (Jones, "Finding the Good Argument", whose fit swings round to round)
    # would otherwise never take the switch
    style = _head_style(tmp_path, "#show heading: it => block(text(size: 12pt, weight: 400, upper(it.body)))\n")
    assert style["sc"] is False and style["flipped"] is True


def test_a_head_eight_percent_wide_switches_its_small_caps_and_three_does_not(tmp_path):
    # wrongly in small caps a head sets 9 to 15% wide; the stand-in faces
    # come within 2% of print's, and the audit reports 8%
    wide = _head_style(tmp_path / "wide", "#show heading: it => block(text(size: 12pt, weight: 400, "
                                          "tracking: 0.55pt, it.body))\n")
    near = _head_style(tmp_path / "near", "#show heading: it => block(text(size: 12pt, weight: 400, "
                                          "tracking: 0.15pt, it.body))\n")
    assert wide["sc"] is False
    assert near["sc"] is True and near["flipped"] is False


def test_a_head_print_sets_flush_right_is_justified(tmp_path):
    # a two-line head whose first line print justified out to the right edge
    words = "Rhetoric of the Unstated Values and Beliefs the Audience Would Need to Hold to Be Persuaded"
    head = "= " + words
    # the volume's text block, whose right edge the fitter measures against
    block = "#set page(margin: (x: 58.5pt, y: 60pt))\n"
    # print's head: the same type set as a justified paragraph
    printed = f'#text(size: 15.4pt, weight: "bold", hyphenate: false)[{words}]'
    orig = _pdf(tmp_path, "orig", f"{block}{TEXT_A}\n\n{printed}\n\n{TEXT_B}\n")
    body = f"{block}{TEXT_A}\n\n{head}\n\n{TEXT_B}\n"
    typ = PAGE + MARK + "\n" + body
    rebuild = _pdf(tmp_path, "rebuild", body)
    o_pages, r_pages = vd.read_pdf(orig), vd.read_pdf(rebuild)
    layout = line_lock._record(o_pages)
    key = str(layout["tokens"].index("rhetoric"))
    fit, _ = layout_fit.measure(layout, typ, o_pages, orig, r_pages, rebuild, "ws5", {})
    assert layout_fit._parse_pre(fit["pre"][key]).get("justify") is True


def test_a_one_line_head_is_not_justified(tmp_path):
    head = "= Rhetorical Moves"
    body = f"{TEXT_A}\n\n{head}\n\n{TEXT_B}\n"
    orig = _pdf(tmp_path, "orig", body)
    typ = PAGE + MARK + "\n" + body
    rebuild = _pdf(tmp_path, "rebuild", body)
    o_pages, r_pages = vd.read_pdf(orig), vd.read_pdf(rebuild)
    layout = line_lock._record(o_pages)
    key = str(layout["tokens"].index("rhetorical"))
    fit, _ = layout_fit.measure(layout, typ, o_pages, orig, r_pages, rebuild, "ws5", {})
    assert "justify" not in layout_fit._parse_pre(fit["pre"][key])


def test_a_block_pulled_onto_the_line_before_it_is_never_pulled_up_again(tmp_path):
    orig = _pdf(tmp_path, "orig", f"{TEXT_A}\n\n{TEXT_B}\n")
    # pulled up so far the two lines read back as one
    body = f"{TEXT_A}\n\n#v(-19pt)\n{TEXT_B}\n"
    typ = PAGE + MARK + "\n" + body
    rebuild = _pdf(tmp_path, "rebuild", body)
    o_pages = vd.read_pdf(orig)
    layout = line_lock._record(o_pages)
    second = str(layout["tokens"].index("thirteen"))
    fit, _ = layout_fit.measure(layout, typ, o_pages, orig, vd.read_pdf(rebuild), rebuild, "ws5",
                                {"v": {second: -19.0}})
    assert second in fit["blocked"]
    assert fit["v"].get(second, 0) >= 0


def test_a_caption_is_moved_to_the_original_distance_under_its_picture(tmp_path):
    from PIL import Image
    Image.new("RGB", (400, 200), (90, 90, 90)).save(tmp_path / "pic.png")
    fig = ('#show figure.caption: set text(size: 10pt)\n{TEXT_A}\n\n'
           '#figure(image("pic.png", width: 200pt), caption: [Figure 1. A caption.])\n\n{TEXT_B}\n')
    orig = _pdf(tmp_path, "orig", "#set figure(gap: 12pt)\n" + fig.format(TEXT_A=TEXT_A, TEXT_B=TEXT_B))
    body = "#set figure(gap: 6pt)\n" + fig.format(TEXT_A=TEXT_A, TEXT_B=TEXT_B)
    rebuild = _pdf(tmp_path, "rebuild", body)
    o_pages = vd.read_pdf(orig)
    layout = line_lock._record(o_pages)
    fit, _ = layout_fit.measure(layout, PAGE + MARK + "\n" + body, o_pages, orig,
                                vd.read_pdf(rebuild, drop_over_images=True), rebuild, "ws5", {})
    assert fit["figure"]["0"]["cap"] == pytest.approx(6.0, abs=0.5)



def test_a_picture_set_inline_gets_no_figure_correction(tmp_path):
    # Print centres the picture; the rebuild sets it inline, in a box of its
    # own paragraph, where the figure rule (and its `dx`) never reaches. The
    # 56pt measured came back every round and grew by itself; an old record
    # of it is dropped.
    from PIL import Image
    Image.new("RGB", (400, 200), (90, 90, 90)).save(tmp_path / "pic.png")
    pic = '#box(image("pic.png", width: 200pt))'
    orig = _pdf(tmp_path, "orig", f"{TEXT_A}\n\n#align(center, {pic[1:]})\n\n{TEXT_B}\n")
    body = f"{TEXT_A}\n\n{pic}\n\n{TEXT_B}\n"
    rebuild = _pdf(tmp_path, "rebuild", body)
    o_pages = vd.read_pdf(orig)
    layout = line_lock._record(o_pages)
    typ = PAGE + MARK + "\n" + body
    assert line_lock.inline_pictures(typ, layout) == {0}
    fit, _ = layout_fit.measure(layout, typ, o_pages, orig, vd.read_pdf(rebuild, drop_over_images=True),
                                rebuild, "ws5", {"figure": {"0": {"dx": 56.0}}})
    assert fit["figure"] == {}
    # the same picture as a figure is moved to where print has it
    fig_body = body.replace(pic, '#figure(image("pic.png", width: 200pt))')
    fig_rebuild = _pdf(tmp_path, "fig", "#show figure: it => align(left, it.body)\n" + fig_body)
    fit, _ = layout_fit.measure(layout, PAGE + MARK + "\n" + fig_body, o_pages, orig,
                                vd.read_pdf(fig_rebuild, drop_over_images=True), fig_rebuild, "ws5", {})
    assert fit["figure"]["0"]["dx"] == pytest.approx(56, abs=1)


def test_a_quotation_once_a_list_item_gets_its_insets(tmp_path):
    # Nora-Wrench's quotation opens "(1) autism", which Pandoc read as a list
    # until the source escaped it. The list position recorded then is still
    # written before the block, between the quotation's opener and its text,
    # and it kept the measure from recording the quotation's insets.
    quote = " ".join(f"quoted{i}" for i in range(40))
    orig = _pdf(tmp_path, "orig", f"{TEXT_A}\n\n#pad(left: 36pt, right: 36pt)[{quote}]\n\n{TEXT_B}\n")
    stale = "#set enum(indent: 3.6pt)"
    body = f"{TEXT_A}\n\n#quote(block: true)[\n{stale}\n{quote}\n]\n\n{TEXT_B}\n"
    rebuild = _pdf(tmp_path, "rebuild", body)
    o_pages = vd.read_pdf(orig)
    layout = line_lock._record(o_pages)
    key = str(layout["tokens"].index("quoted"))
    fit, _ = layout_fit.measure(layout, PAGE + MARK + "\n" + body, o_pages, orig, vd.read_pdf(rebuild),
                                rebuild, "ws5", {"pre": {key: stale}})
    assert fit["pre"][key].startswith("#quote-fit.update((left: ")

def test_a_nested_list_is_set_where_the_original_sets_it(tmp_path):
    style = "#set list(indent: 23.4pt, body-indent: 0pt, marker: box(width: 9pt, [•]))\n"
    items = (f"{TEXT_A}\n\n- Parent item words\n  #set list(indent: {{nest}}, marker: box(width: 18pt, [•]))\n"
             f"  - Nested item words\n\n{TEXT_B}\n")
    orig = _pdf(tmp_path, "orig", style + items.format(nest="3.6pt"))
    body = items.replace("  #set list(indent: {nest}, marker: box(width: 18pt, [•]))\n", "")
    body = style + body
    rebuild = _pdf(tmp_path, "rebuild", body)
    o_pages = vd.read_pdf(orig)
    layout = line_lock._record(o_pages)
    nested = str(layout["tokens"].index("nested"))
    fit, _ = layout_fit.measure(layout, PAGE + MARK + "\n" + body, o_pages, orig, vd.read_pdf(rebuild),
                                rebuild, "ws5", {})
    assert "#set list(indent: 3.6pt, marker: box(width: 18.0pt" in fit["pre"][nested]


def test_room_above_keeps_a_block_off_the_line_over_it():
    import layout_fit as lf
    import visual_diff as vd
    line = vd.Line(0, [vd.Word("Collinge", 58.5, 100.0, 300, 310, 10.0, "F", 308.0)])
    assert lf._room_above([284.0, 296.0], 308.0, line) == 1.0
    assert lf._room_above([], 308.0, line) is None


def _stub_fit(monkeypatch, layout: dict, render):
    import conversion

    monkeypatch.setattr(line_lock, "load", lambda d: layout)
    monkeypatch.setattr(layout_fit, "_save", lambda d, l: None)
    monkeypatch.setattr(vd, "read_pdf", lambda *a, **k: [])
    monkeypatch.setattr(vd, "drop_covers", lambda p: p)
    monkeypatch.setattr(vd, "split_teacher_resources", lambda p: (p, []))
    monkeypatch.setattr(conversion, "render_pdf", render)
    rounds = iter(range(1, 100))

    def measure(rec, typ, *a, **k):
        n = next(rounds)
        return {"v": {"1": float(n)}}, {"lines": 10, "lines_placed": 5, "blocks_moved": 0,
                                         "pages_locked": 0, "page_starts": 1, "pages": 3}
    monkeypatch.setattr(layout_fit, "measure", measure)


def test_a_round_that_does_not_compile_leaves_its_error_in_the_record(tmp_path, monkeypatch):
    # the fitter keeps the last render that compiled; the audit reads the
    # error from the record and reports it, where before it passed unseen
    layout = {"fit": {}}
    calls = []

    def render(*a, **k):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("error: unexpected argument\n  ┌─ article.typ:12")
    _stub_fit(monkeypatch, layout, render)
    (tmp_path / "article.typ").write_text("x", encoding="utf-8")
    layout_fit.fit_article(tmp_path, tmp_path / "o.pdf", rounds=5, log=lambda s: None)
    rep = layout["fit_report"]
    assert rep["error"] == "error: unexpected argument" and rep["error_round"] == 2
    assert rep["page_starts"] == 1


HEAD_STYLE = ('#head-fit.update((level: 1, face: "garamond", size: 12.0pt, weight: 400, italic: false, '
              'sc: false, flipped: true, align: "left", dx: 13.5pt))')


def _swinging_fit(tmp_path, monkeypatch, costly: bool) -> dict:
    """A fit that swings between a good and a bad render round to round, and
    finds a head style only in its last measure; `costly`, that style costs
    a page start."""
    layout = {"fit": {}}
    _stub_fit(monkeypatch, layout, lambda *a, **k: None)

    def measure(rec, typ, o_pages, original, r_pages, pdf, design, fit_prev, round_no=1):
        v = fit_prev.get("v", {}).get("1", 0.0)
        starts = 3 if v != 2.0 else 1
        if costly and "7" in fit_prev.get("pre", {}):
            starts -= 1
        new = {"v": {"1": 2.0 if v != 2.0 else 1.0}}
        if round_no == 3:
            new["pre"] = {"7": HEAD_STYLE}
        return new, {"lines": 10, "lines_placed": 8 if starts == 3 else 2, "blocks_moved": 0,
                     "pages_locked": 0, "page_starts": starts, "pages": 3}
    monkeypatch.setattr(layout_fit, "measure", measure)
    (tmp_path / "article.typ").write_text("x", encoding="utf-8")
    layout_fit.fit_article(tmp_path, tmp_path / "o.pdf", rounds=3, log=lambda s: None)
    return layout


def test_a_kept_round_takes_the_head_styles_a_later_round_found(tmp_path, monkeypatch):
    # Jones's fit swings and keeps an early round: the switch out of small
    # caps its last measure found reached the page only this way
    layout = _swinging_fit(tmp_path, monkeypatch, costly=False)
    assert layout["fit"]["pre"]["7"] == HEAD_STYLE
    assert layout["fit"]["v"] == {"1": 1.0} and layout["fit_report"]["page_starts"] == 3


def test_head_styles_that_cost_a_page_start_are_not_kept(tmp_path, monkeypatch):
    layout = _swinging_fit(tmp_path, monkeypatch, costly=True)
    assert "7" not in layout["fit"].get("pre", {})
    assert layout["fit_report"]["page_starts"] == 3



def test_a_refit_that_does_no_better_leaves_the_record_as_it_was(tmp_path, monkeypatch):
    # Every round scores the same while a correction that moves nothing grows
    # (the stub's measure adds to it each round). The earlier round stands on
    # a tie, so refitting a fitted chapter changes nothing.
    layout = {"fit": {"v": {"1": 0.5}}}
    _stub_fit(monkeypatch, layout, lambda *a, **k: None)
    (tmp_path / "article.typ").write_text("x", encoding="utf-8")
    layout_fit.fit_article(tmp_path, tmp_path / "o.pdf", rounds=5, log=lambda s: None)
    assert layout["fit"] == {"v": {"1": 0.5}}


def test_a_refit_drops_a_figure_correction_no_render_reads(tmp_path, monkeypatch):
    # Recorded before line_lock stopped writing one for a picture set inline.
    # A tie keeps the first round, so the fit drops it before measuring.
    layout = {"fit": {"v": {"1": 0.5}, "figure": {"0": {"dx": -266.04}, "1": {"dx": 3.0}}}}
    _stub_fit(monkeypatch, layout, lambda *a, **k: None)
    (tmp_path / "article.typ").write_text(
        f'{MARK}\nText.\n\n#box(image("a.png"))\n\n#figure(image("b.png"))\n', encoding="utf-8")
    layout_fit.fit_article(tmp_path, tmp_path / "o.pdf", rounds=3, log=lambda s: None)
    assert layout["fit"] == {"v": {"1": 0.5}, "figure": {"1": {"dx": 3.0}}}

def test_a_fit_that_finishes_records_its_result(tmp_path, monkeypatch):
    layout = {"fit": {}}
    _stub_fit(monkeypatch, layout, lambda *a, **k: None)
    (tmp_path / "article.typ").write_text("x", encoding="utf-8")
    layout_fit.fit_article(tmp_path, tmp_path / "o.pdf", rounds=3, log=lambda s: None)
    assert "error" not in layout["fit_report"] and layout["fit_report"]["lines_placed"] == 5



# A paragraph held at print's breaks as line_lock holds one: a justified break
# after a word, or after a split word's hyphen. Each line ends on another glyph.
HELD_LINES = [
    "Rhetoric, as most first-year writing courses introduce it, is the study",
    "of how writers and speakers choose their words for an audience, a pur-",
    "pose, and an occasion. Students meet it through the appeals, through ethos,",
    "pathos, and logos, and through the rhetorical situation of every text.",
    "It asks who is writing, to whom, and why. Instructors often begin here:",
    "with advertisements, speeches, and editorials, since these texts make",
    "their persuasive intentions plain. Yet rhetoric is also at work in labo-",
    "ratory reports, grant applications, and institutional policies, where its",
    "operations are harder to notice.",
]


def test_the_template_hangs_no_hyphen_or_stop_past_the_measure(tmp_path, monkeypatch):
    """Print ends a line on a hyphen, stop, comma or colon where it ends one on
    a letter, in every volume; Typst by default hangs those glyphs 0.8-2.2pt
    past the measure in justified text. Rendered through the template, every
    justified line ends at the same x, whatever its last glyph."""
    import shutil

    import conversion
    fitz = pytest.importorskip("fitz")
    pytest.importorskip("pypandoc")
    if shutil.which("pandoc") is None:
        pytest.skip("Pandoc is not on PATH")
    monkeypatch.setattr(conversion, "CONTENT_DIR", tmp_path)
    shutil.copytree(TEMPLATE.parent, tmp_path / "journals" / "writing-spaces" / "template")
    issue = tmp_path / "journals" / "writing-spaces" / "issues" / "v5"
    art = issue / "articles" / "a"
    art.mkdir(parents=True)
    (issue / "_issue.yaml").write_text("design: ws5\n", encoding="utf-8")
    brk = "`#linebreak(justify: true)`{=typst}"
    held = "".join(l + (brk if l.endswith("-") else " " + brk) for l in HELD_LINES[:-1]) + HELD_LINES[-1]
    (art / "article.md").write_text(
        "---\ntitle: Line Ends\nauthor:\n- name: A. Writer\n---\n\n"
        "An opening paragraph, which takes the chapter's initial.\n\n" + held + "\n",
        encoding="utf-8")
    pdf = conversion.render_pdf(art, "writing-spaces")

    lines = {}
    for w in fitz.open(str(pdf))[0].get_text("words"):
        lines.setdefault(round(w[3]), []).append(w)
    held_lines = []
    for y in sorted(lines):
        ws = sorted(lines[y])
        text = " ".join(w[4] for w in ws)
        if any(text == l for l in HELD_LINES[:-1]):
            held_lines.append((text, max(w[2] for w in ws)))
    assert [t for t, _ in held_lines] == HELD_LINES[:-1]
    right = held_lines[0][1]
    assert {t[-1] for t, _ in held_lines} >= {"-", ",", ".", ":", "y"}
    for text, x1 in held_lines:
        assert x1 == pytest.approx(right, abs=0.3), text
