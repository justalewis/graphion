"""The in-place PDF/UA pass for exported PDFs (`pdf_remediate.py`).

Each test builds a small tagged PDF with the defect InDesign leaves, the way
the Perspectives on Writing exports carry it, and checks the fix and only
the fix. verapdf is not run here; the pilot run is where the files meet it.
"""
import hashlib
import sys
from pathlib import Path

import pytest

pikepdf = pytest.importorskip("pikepdf")
from pikepdf import Array, Dictionary, Name  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pdf_remediate  # noqa: E402

IMAGE_BYTES = bytes([0, 255, 255, 0])


def image_digest() -> str:
    return hashlib.sha1(IMAGE_BYTES).hexdigest()[:12]


def _font(pdf):
    return pdf.make_indirect(Dictionary(
        Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Helvetica,
        Encoding=Name.WinAnsiEncoding))


def build(path: Path, *, untagged: bool = False, folios=None,
          cidset: bool = False, ai_alt: bool = True) -> Path:
    """One tagged page in InDesign's shape, plus optional extra pages.

    Page 1 holds a chapter title (mapped to H2), a Heading B (mapped to H4)
    straight after it, a reference set in French, a figure carrying
    InDesign's AI alt, a figure that draws nothing, a footnote, a link with
    no /Contents, and a footnote rule drawn outside any marked content.
    """
    pdf = pikepdf.new()
    font = _font(pdf)
    image = pdf.make_stream(IMAGE_BYTES)
    image.Type = Name.XObject
    image.Subtype = Name.Image
    image.Width = 2
    image.Height = 2
    image.ColorSpace = Name.DeviceGray
    image.BitsPerComponent = 8

    content = b"""
/P <</Lang (en-US)/MCID 0>> BDC BT /F1 18 Tf 72 720 Td (CHAPTER 1. A TITLE) Tj ET EMC
/P <</Lang (en-US)/MCID 1>> BDC BT /F1 12 Tf 72 690 Td (A Subhead) Tj ET EMC
/P <</Lang (fr-FR)/MCID 2>> BDC BT /F1 10 Tf 72 660 Td (Smith, J. \\(2020\\). Composition Forum.) Tj ET EMC
/Figure <</MCID 3>> BDC q 100 0 0 100 72 520 cm /Im0 Do Q EMC
/P <</Lang (en-US)/MCID 4>> BDC BT /F1 10 Tf 72 480 Td (https://example.org/paper) Tj ET EMC
/P <</Lang (en-US)/MCID 5>> BDC BT /F1 8 Tf 72 60 Td (1. A footnote.) Tj ET EMC
q 0.75 w 1 0 0 1 48 70.8 cm 0 0 m 72 0 l S Q
"""
    page = pikepdf.Page(Dictionary(
        Type=Name.Page, MediaBox=Array([0, 0, 612, 792]),
        Resources=Dictionary(Font=Dictionary(F1=font),
                             XObject=Dictionary(Im0=image)),
        Contents=pdf.make_stream(content)))
    pdf.pages.append(page)
    page_obj = pdf.pages[0].obj

    link = pdf.make_indirect(Dictionary(
        Type=Name.Annot, Subtype=Name.Link,
        Rect=Array([70, 475, 260, 492]), Border=Array([0, 0, 0]),
        A=Dictionary(S=Name.URI, URI=pikepdf.String("https://example.org/paper")),
        StructParent=1))
    page_obj.Annots = Array([link])

    for extra, folio in enumerate(folios or []):
        body = (f"/P <</MCID 0>> BDC BT /F1 10 Tf 72 400 Td (Body) Tj ET EMC\n"
                f"/Artifact BMC BT /F1 9 Tf 300 30 Td ({folio}) Tj ET EMC\n")
        pdf.pages.append(pikepdf.Page(Dictionary(
            Type=Name.Page, MediaBox=Array([0, 0, 612, 792]),
            Resources=Dictionary(Font=Dictionary(F1=font)),
            Contents=pdf.make_stream(body.encode()))))

    if cidset:
        font.FontDescriptor = pdf.make_indirect(Dictionary(
            Type=Name.FontDescriptor, FontName=Name.Helvetica,
            CIDSet=pdf.make_stream(b"\xff")))

    tree = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot))
    pdf.Root.StructTreeRoot = tree
    pdf.Root.MarkInfo = Dictionary(Marked=True)
    doc = pdf.make_indirect(Dictionary(Type=Name.StructElem, S=Name.Document,
                                       P=tree, K=Array([])))
    tree.K = doc
    tree.RoleMap = Dictionary(Chapter_Title=Name.H2, Heading_B=Name.H4,
                              Body_Text=Name.P)
    if untagged:
        pdf.save(path)
        return path

    def elem(role, kids, **extra):
        return pdf.make_indirect(Dictionary(
            Type=Name.StructElem, S=Name(role), P=doc, Pg=page_obj,
            K=kids, **extra))

    title = elem("/Chapter_Title", 0)
    subhead = elem("/Heading_B", 1)
    ref = elem("/Body_Text", 2)
    alt = ("A wall made of bricks.\n\nAI generated content" if ai_alt
           else "A photograph.")
    figure = elem("/Figure", 3, Alt=pikepdf.String(alt))
    empty = elem("/Figure", 9)
    link_elem = elem("/Link", Array([4, Dictionary(Type=Name.OBJR, Obj=link)]))
    para = elem("/P", Array([link_elem]))
    link_elem.P = para
    note_body = elem("/P", 5)
    note = elem("/Note", Array([note_body]))
    note_body.P = note
    doc.K = Array([title, subhead, ref, figure, empty, para, note])

    page_obj.StructParents = 0
    tree.ParentTree = pdf.make_indirect(Dictionary(Nums=Array([
        0, pdf.make_indirect(Array([title, subhead, ref, figure, link_elem,
                                    note_body])),
        1, link_elem])))
    tree.ParentTreeNextKey = 2
    pdf.save(path)
    return path


CONFIG = {
    "language": "en-US",
    "book": {"title": "A Book", "creators": ["Ed One", "Ed Two"]},
    "files": {"chapter.pdf": {"title": "Chapter 1. A Title",
                              "creators": ["An Author"],
                              "doi": "10.37514/PER-B.2026.0000.2.01"}},
}


def run(tmp_path, config=None, claim=False, **build_args):
    src = build(tmp_path / "chapter.pdf", **build_args)
    dst = tmp_path / "out" / "chapter.pdf"
    report = pdf_remediate.remediate(src, dst, config if config is not None
                                     else CONFIG, claim=claim)
    return src, dst, report


def elements(path):
    with pikepdf.open(path) as pdf:
        tree = pdf.Root.StructTreeRoot
        return [(str(e.S), {k: str(v) for k, v in e.items()
                            if k in ("/Alt", "/ID", "/Lang")})
                for e, _p in pdf_remediate._walk(tree)]


def page_content(path, index=0) -> bytes:
    with pikepdf.open(path) as pdf:
        return pikepdf.unparse_content_stream(
            pikepdf.parse_content_stream(pdf.pages[index]))


# --- catalog and metadata -------------------------------------------------

def test_language_title_and_display_are_set(tmp_path):
    _src, dst, _report = run(tmp_path)
    with pikepdf.open(dst) as pdf:
        assert str(pdf.Root.Lang) == "en-US"
        assert bool(pdf.Root.ViewerPreferences.DisplayDocTitle) is True
        assert str(pdf.docinfo.Title) == "Chapter 1. A Title"
        with pdf.open_metadata() as xmp:
            assert xmp["dc:title"] == "Chapter 1. A Title"
            assert list(xmp["dc:creator"]) == ["An Author"]
            assert "PER-B.2026.0000.2.01" in xmp["dc:identifier"]


def test_a_file_not_in_the_config_takes_the_books_title(tmp_path):
    config = {"language": "en-US",
              "book": {"title": "A Book", "creators": ["Ed One"]}}
    _src, dst, _report = run(tmp_path, config=config)
    with pikepdf.open(dst) as pdf:
        assert str(pdf.docinfo.Title) == "A Book"


def test_pdf_ua_is_claimed_only_when_asked_and_can_be_withdrawn(tmp_path):
    _src, dst, report = run(tmp_path, claim=False)
    with pikepdf.open(dst) as pdf, pdf.open_metadata() as xmp:
        assert "pdfuaid:part" not in xmp
    _src, dst, report = run(tmp_path, claim=True)
    with pikepdf.open(dst) as pdf, pdf.open_metadata() as xmp:
        assert xmp["pdfuaid:part"] == "1"
    pdf_remediate.unclaim(dst)
    with pikepdf.open(dst) as pdf, pdf.open_metadata() as xmp:
        assert "pdfuaid:part" not in xmp


# --- languages --------------------------------------------------------------

def test_a_wrong_language_is_reported_and_left_unless_the_config_names_it(tmp_path):
    _src, dst, report = run(tmp_path)
    assert b"fr-FR" in page_content(dst)
    [key] = [k for k in report.languages if k.startswith("fr-FR")]
    assert "left as tagged" in key
    assert "Composition Forum" in report.languages[key][0]


def test_a_named_wrong_language_is_rewritten_to_the_documents(tmp_path):
    config = dict(CONFIG, language_fixes=["fr-FR"])
    _src, dst, report = run(tmp_path, config=config)
    content = page_content(dst)
    assert b"fr-FR" not in content
    assert content.count(b"en-US") == 5
    assert report.changes["language runs corrected"] == 1


# --- headings ---------------------------------------------------------------

def test_headings_start_at_one_and_never_skip(tmp_path):
    _src, dst, report = run(tmp_path)
    roles = [role for role, _ in elements(dst)]
    assert roles[1:3] == ["/H1", "/H2"]
    assert report.changes["heading levels corrected"] == 2


# --- untagged content -------------------------------------------------------

def test_an_untagged_rule_is_wrapped_as_an_artifact(tmp_path):
    _src, dst, report = run(tmp_path)
    content = page_content(dst)
    rule = content.index(b"72 0 l")
    assert content.rfind(b"/Artifact BMC", 0, rule) > content.rfind(b"EMC", 0, rule)
    assert content.index(b"EMC", rule) < content.index(b"Q", rule)
    assert report.changes["untagged rules marked as artifacts"] == 1


def test_untagged_text_is_reported_not_hidden(tmp_path):
    src = build(tmp_path / "chapter.pdf")
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:
        page = pdf.pages[0]
        data = page.obj.Contents.read_bytes() + b"\nBT /F1 9 Tf 72 40 Td (stray) Tj ET\n"
        page.obj.Contents = pdf.make_stream(data)
        pdf.save(src)
    report = pdf_remediate.remediate(src, tmp_path / "o.pdf", CONFIG,
                                     claim=False)
    assert b"(stray) Tj" in page_content(tmp_path / "o.pdf")
    assert any("outside any tag" in item for item in report.needs_person)


# --- links, notes, fonts ----------------------------------------------------

def test_a_link_is_described_by_its_visible_text_and_pages_tab_by_structure(tmp_path):
    _src, dst, _report = run(tmp_path)
    with pikepdf.open(dst) as pdf:
        page = pdf.pages[0].obj
        assert page.Tabs == Name.S
        assert str(page.Annots[0].Contents) == "https://example.org/paper"


def test_a_link_whose_text_is_not_its_address_keeps_both(tmp_path):
    assert pdf_remediate._looks_like("example.org/paper",
                                     "https://example.org/paper")
    assert not pdf_remediate._looks_like("Read the paper",
                                         "https://example.org/paper")


def test_an_address_broken_across_lines_is_described_whole(tmp_path):
    src = build(tmp_path / "chapter.pdf")
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:
        link = pdf.pages[0].obj.Annots[0]
        link.A.URI = pikepdf.String("mailto:a.writer%40example.org?subject=")
        pdf.save(src)
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:
        page = pdf.pages[0]
        data = page.obj.Contents.read_bytes().replace(
            b"(https://example.org/paper)", b"(a.writer@exam-)")
        page.obj.Contents = pdf.make_stream(data)
        pdf.save(src)
    pdf_remediate.remediate(src, tmp_path / "o.pdf", CONFIG, claim=False)
    with pikepdf.open(tmp_path / "o.pdf") as pdf:
        assert str(pdf.pages[0].obj.Annots[0].Contents) == "a.writer@example.org"
    assert pdf_remediate._is_fragment("boldt.edu")
    assert pdf_remediate._is_fragment("0000-0002-8455-3643")
    assert not pdf_remediate._is_fragment("Kairos")
    assert not pdf_remediate._is_fragment("Read the paper")


def test_every_note_gets_an_id_that_resolves(tmp_path):
    _src, dst, _report = run(tmp_path)
    with pikepdf.open(dst) as pdf:
        tree = pdf.Root.StructTreeRoot
        notes = [e for e, _p in pdf_remediate._walk(tree) if e.S == Name.Note]
        assert [str(n.ID) for n in notes] == ["note-1"]
        ids = pikepdf.NameTree(tree.IDTree)
        assert ids["note-1"].objgen == notes[0].objgen


def test_a_cidset_is_removed(tmp_path):
    _src, dst, report = run(tmp_path, cidset=True)
    with pikepdf.open(dst) as pdf:
        assert not any(isinstance(o, Dictionary) and "/CIDSet" in o
                       for o in pdf.objects)
    assert report.changes["CIDSet entries removed"] == 1


# --- figures ----------------------------------------------------------------

def test_a_figure_that_draws_nothing_is_removed(tmp_path):
    _src, dst, report = run(tmp_path)
    figures = [r for r, _ in elements(dst) if r == "/Figure"]
    assert len(figures) == 1
    assert report.changes["empty figures removed"] == 1


def test_an_ai_generated_alt_is_reported_until_a_person_replaces_it(tmp_path):
    _src, _dst, report = run(tmp_path)
    assert any("AI-generated" in item for item in report.needs_person)
    config = dict(CONFIG, figures={image_digest(): {"alt": "A diagram."}})
    _src, dst, report = run(tmp_path, config=config)
    alts = [a.get("/Alt") for r, a in elements(dst) if r == "/Figure"]
    assert alts == ["A diagram."]
    assert not any("AI-generated" in item for item in report.needs_person)


def test_a_figure_the_config_calls_decorative_becomes_an_artifact(tmp_path):
    config = dict(CONFIG, figures={image_digest(): {"artifact": True}})
    _src, dst, _report = run(tmp_path, config=config)
    assert [r for r, _ in elements(dst) if r == "/Figure"] == []
    content = page_content(dst)
    assert b"/Figure" not in content
    image = content.index(b"/Im0 Do")
    assert content.rfind(b"/Artifact BMC", 0, image) > content.rfind(b"EMC", 0, image)
    with pikepdf.open(dst) as pdf:
        tree = pdf.Root.StructTreeRoot
        row = pikepdf.NumberTree(tree.ParentTree)[0]
        assert row[3] is None


def test_the_inventory_names_each_figure_by_its_image(tmp_path):
    src = build(tmp_path / "chapter.pdf")
    rows = pdf_remediate.inventory(src)
    drawn = [r for r in rows if r["draws"]]
    assert drawn[0]["images"] == [image_digest()]
    assert [r["draws"] for r in rows] == [True, False]


# --- navigation -------------------------------------------------------------

def test_bookmarks_are_built_from_the_corrected_headings(tmp_path):
    _src, dst, _report = run(tmp_path)
    with pikepdf.open(dst) as pdf, pdf.open_outline() as outline:
        [top] = outline.root
        assert top.title == "Chapter 1. A Title"
        assert [c.title for c in top.children] == ["A Subhead"]


def test_page_labels_follow_the_printed_folios(tmp_path):
    _src, dst, report = run(tmp_path, folios=["20", "21", "22", "23"])
    with pikepdf.open(dst) as pdf:
        assert int(pdf.Root.PageLabels.Nums[1].St) == 19
    assert report.changes["page labels set"] == 1


# --- what it refuses ---------------------------------------------------------

def test_an_untagged_file_is_reported_and_not_written(tmp_path):
    _src, dst, report = run(tmp_path, untagged=True)
    assert report.skipped
    assert not dst.exists()


def test_the_original_is_never_written(tmp_path):
    src = build(tmp_path / "chapter.pdf")
    before = src.read_bytes()
    pdf_remediate.remediate(src, tmp_path / "out" / "chapter.pdf", CONFIG,
                            claim=True)
    assert src.read_bytes() == before


def test_the_command_line_refuses_to_write_over_its_input(tmp_path, monkeypatch,
                                                          capsys):
    src = build(tmp_path / "chapter.pdf")
    monkeypatch.setattr(sys, "argv", ["pdf_remediate.py", str(src),
                                      "--out", str(tmp_path), "--no-validate"])
    assert pdf_remediate.main() == 2


# --- cutting pages out of a tagged file -------------------------------------

def build_book(path: Path) -> Path:
    """Three tagged pages, labelled i, 10, 11. Page 1 has a heading and an
    element with an ID; a paragraph runs from page 1 onto page 2; page 2
    has a web link; page 3 has a link back to page 1 and a footnote with
    an ID. Named destinations land on pages 1 and 2, and a bookmark on 1."""
    pdf = pikepdf.new()
    font = _font(pdf)
    texts = [
        [b"A Heading", b"An aside.", b"A paragraph that runs"],
        [b"Contributors", b"on to this page.", b"example.org"],
        [b"See page i.", b"1. A note."],
    ]
    for page_texts in texts:
        body = b"".join(
            b"/P <</MCID %d>> BDC BT /F1 12 Tf 72 %d Td (%s) Tj ET EMC\n"
            % (m, 700 - 30 * m, t) for m, t in enumerate(page_texts))
        pdf.pages.append(pikepdf.Page(Dictionary(
            Type=Name.Page, MediaBox=Array([0, 0, 612, 792]),
            Resources=Dictionary(Font=Dictionary(F1=font)),
            Contents=pdf.make_stream(body))))
    p1, p2, p3 = (pdf.pages[i].obj for i in range(3))

    web = pdf.make_indirect(Dictionary(
        Type=Name.Annot, Subtype=Name.Link, Rect=Array([70, 635, 200, 652]),
        A=Dictionary(S=Name.URI, URI=pikepdf.String("https://example.org")),
        StructParent=3, P=p2))
    back = pdf.make_indirect(Dictionary(
        Type=Name.Annot, Subtype=Name.Link, Rect=Array([70, 695, 200, 712]),
        Dest=Array([p1, Name.Fit]), StructParent=4, P=p3))
    p2.Annots = Array([web])
    p3.Annots = Array([back])

    tree = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot))
    pdf.Root.StructTreeRoot = tree
    pdf.Root.MarkInfo = Dictionary(Marked=True)
    doc = pdf.make_indirect(Dictionary(Type=Name.StructElem, S=Name.Document,
                                       P=tree))
    tree.K = doc
    tree.RoleMap = Dictionary(Chapter_Title=Name.H2)
    art = pdf.make_indirect(Dictionary(Type=Name.StructElem, S=Name.Art, P=doc))
    doc.K = Array([art])

    def elem(role, kids, page=None, parent=art, **extra):
        e = pdf.make_indirect(Dictionary(Type=Name.StructElem, S=Name(role),
                                         P=parent, K=kids, **extra))
        if page is not None:
            e.Pg = page
        return e

    heading = elem("/Chapter_Title", 0, p1)
    aside = elem("/P", 1, p1, ID=pikepdf.String("aside"))
    running = elem("/P", Array([
        Dictionary(Type=Name.MCR, Pg=p1, MCID=2),
        Dictionary(Type=Name.MCR, Pg=p2, MCID=1)]))
    title = elem("/Chapter_Title", 0, p2)
    web_link = elem("/Link", Array([2, Dictionary(Type=Name.OBJR, Obj=web)]), p2)
    web_para = elem("/P", Array([web_link]))
    web_link.P = web_para
    back_link = elem("/Link", Array([0, Dictionary(Type=Name.OBJR, Obj=back)]), p3)
    back_para = elem("/P", Array([back_link]))
    back_link.P = back_para
    note_body = elem("/P", 1, p3)
    note = elem("/Note", Array([note_body]), ID=pikepdf.String("note-1"))
    note_body.P = note
    art.K = Array([heading, aside, running, title, web_para, back_para, note])

    ids = pikepdf.NameTree.new(pdf)
    ids["aside"] = aside
    ids["note-1"] = note
    tree.IDTree = ids.obj
    p1.StructParents, p2.StructParents, p3.StructParents = 0, 1, 2
    tree.ParentTree = pdf.make_indirect(Dictionary(Nums=Array([
        0, pdf.make_indirect(Array([heading, aside, running])),
        1, pdf.make_indirect(Array([title, running, web_link])),
        2, pdf.make_indirect(Array([back_link, note_body])),
        3, web_link, 4, back_link])))
    tree.ParentTreeNextKey = 5

    dests = pikepdf.NameTree.new(pdf)
    dests["start"] = Array([p1, Name.Fit])
    dests["contributors"] = Array([p2, Name.Fit])
    pdf.Root.Names = Dictionary(Dests=dests.obj)
    pdf.Root.PageLabels = Dictionary(Nums=Array([
        0, Dictionary(S=Name.r), 1, Dictionary(S=Name.D, St=10)]))
    with pdf.open_outline() as outline:
        outline.root.append(pikepdf.OutlineItem("A Heading", 0))
    pdf.Root.PageMode = Name.UseOutlines
    pdf.save(path)
    return path


def test_page_spec_counts_from_one_and_runs_forward():
    assert pdf_remediate.page_spec("213-215") == [212, 213, 214]
    assert pdf_remediate.page_spec("2–3, 5") == [1, 2, 4]
    assert pdf_remediate.page_spec(4) == [3]
    assert pdf_remediate.page_spec([1, 2]) == [0, 1]
    for bad in ("3-1", "0", "2, 2", "4, 2", "", "x"):
        with pytest.raises(ValueError):
            pdf_remediate.page_spec(bad)


def test_a_cut_keeps_the_pages_structure_and_nothing_else(tmp_path):
    src = build_book(tmp_path / "book.pdf")
    dst = tmp_path / "piece.pdf"
    notes = pdf_remediate.cut(src, dst, [1, 2])
    with pikepdf.open(dst) as pdf:
        assert len(pdf.pages) == 2
        assert sum(1 for o in pdf.objects if isinstance(o, Dictionary)
                   and o.get("/Type") == Name.Page) == 2
        tree = pdf.Root.StructTreeRoot
        roles = [str(e.S) for e, _p in pdf_remediate._walk(tree)]
        assert roles == ["/Document", "/Art", "/P", "/Chapter_Title", "/P",
                         "/Link", "/P", "/Link", "/Note", "/P"]
        pages = pdf_remediate._page_index(pdf)
        claimed = sorted(k for e, _p in pdf_remediate._walk(tree)
                         for k in pdf_remediate._mcids(e, pages, deep=False))
        assert claimed == [(0, 0), (0, 1), (0, 2), (1, 0), (1, 1)]
        running = next(e for e, _p in pdf_remediate._walk(tree)
                       if e.S == Name.P and isinstance(e.K, Array)
                       and len(e.K) and isinstance(e.K[0], Dictionary)
                       and e.K[0].get("/Type") == Name.MCR)
        assert len(running.K) == 1

        rows = dict(pikepdf.NumberTree(tree.ParentTree).items())
        assert sorted(rows) == [1, 2, 3, 4]
        assert rows[1][1].objgen == running.objgen
        ids = dict(pikepdf.NameTree(tree.IDTree).items())
        assert sorted(ids) == ["note-1"]

        assert list(dict(pikepdf.NameTree(pdf.Root.Names.Dests).items())) \
            == ["contributors"]
        assert [p.label for p in pdf.pages] == ["10", "11"]
        assert "/Outlines" not in pdf.Root
        assert "/PageMode" not in pdf.Root
        back = pdf.pages[1].obj.Annots[0]
        assert "/Dest" not in back
        assert str(pdf.pages[0].obj.Annots[0].A.URI) == "https://example.org"
    assert notes == ["p.2: a link into a page that is not in this file lost "
                     "its target"]


def test_a_cut_drops_a_form_with_no_fields_and_refuses_one_with_fields(tmp_path):
    src = build_book(tmp_path / "book.pdf")
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:
        pdf.Root.AcroForm = Dictionary(Fields=Array(), DA=pikepdf.String("/Helv 0 Tf"))
        pdf.save(src)
    pdf_remediate.cut(src, tmp_path / "piece.pdf", [1, 2])
    with pikepdf.open(tmp_path / "piece.pdf") as pdf:
        assert "/AcroForm" not in pdf.Root
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:
        pdf.Root.AcroForm.Fields.append(pdf.make_indirect(Dictionary(FT=Name.Tx)))
        pdf.save(src)
    with pytest.raises(ValueError, match="form fields"):
        pdf_remediate.cut(src, tmp_path / "piece2.pdf", [1, 2])


def test_a_cut_refuses_pages_that_are_not_there_or_not_tagged(tmp_path):
    src = build_book(tmp_path / "book.pdf")
    with pytest.raises(ValueError):
        pdf_remediate.cut(src, tmp_path / "x.pdf", [2, 3])
    untagged = build(tmp_path / "chapter.pdf", untagged=True)
    with pytest.raises(ValueError):
        pdf_remediate.cut(untagged, tmp_path / "y.pdf", [0])


def _untagged_copy(book: Path, path: Path, drop_first: bool = True) -> Path:
    """The book's pages 2-3 the way InDesign exports a chapter untagged."""
    with pikepdf.open(book) as pdf:
        if drop_first:
            del pdf.pages[0]
        del pdf.Root["/StructTreeRoot"]
        del pdf.Root["/MarkInfo"]
        for page in pdf.pages:
            for key in ("/StructParents", "/Annots"):
                if key in page.obj:
                    del page.obj[key]
        pdf.save(path)
    return path


def test_an_untagged_file_is_replaced_by_the_same_pages_cut_from_the_book(tmp_path):
    book = build_book(tmp_path / "book.pdf")
    src = _untagged_copy(book, tmp_path / "contributors.pdf")
    config = {"language": "en-US",
              "files": {"contributors.pdf": {"title": "Contributors",
                                             "cut_from": "book.pdf",
                                             "pages": "2-3"}}}
    dst = tmp_path / "out" / "contributors.pdf"
    report = pdf_remediate.fix_file(src, dst, config, claim=False)
    assert not report.skipped
    assert report.path == str(src)
    assert list(report.changes)[0] == "tagged pages cut from book.pdf (pp. 2–3)"
    assert any("lost its target" in n for n in report.needs_person)
    with pikepdf.open(dst) as pdf:
        assert str(pdf.docinfo.Title) == "Contributors"
        assert [p.label for p in pdf.pages] == ["10", "11"]
        roles = [str(e.S) for e, _p in pdf_remediate._walk(pdf.Root.StructTreeRoot)]
        assert "/H1" in roles


def test_a_cut_that_does_not_read_the_same_is_refused(tmp_path):
    book = build_book(tmp_path / "book.pdf")
    src = _untagged_copy(book, tmp_path / "contributors.pdf")
    config = {"files": {"contributors.pdf": {"cut_from": "book.pdf",
                                             "pages": "1-2"}}}
    dst = tmp_path / "out" / "contributors.pdf"
    report = pdf_remediate.fix_file(src, dst, config, claim=False)
    assert "do not read the same" in report.skipped
    assert not dst.exists()


def _plain(path: Path, *pages: str) -> Path:
    """An untagged file, one line of text per page ("" for a blank page)."""
    pdf = pikepdf.new()
    font = _font(pdf)
    for words in pages:
        body = (b"BT /F1 12 Tf 72 700 Td (%s) Tj ET" % words.encode()
                if words else b"")
        page = pdf.add_blank_page(page_size=(612, 792))
        page.obj.Contents = pdf.make_stream(body)
        page.obj.Resources = Dictionary(Font=Dictionary(F1=font))
    pdf.save(path)
    return path


def test_pages_are_found_by_reading_and_a_blank_page_may_be_passed_over(tmp_path):
    book = _plain(tmp_path / "book.pdf", "Title", "Ada wrote", "",
                  "Bo wrote", "Index")
    piece = _plain(tmp_path / "piece.pdf", "Ada wrote", "Bo wrote")
    # the cut leaves the blank page out, as the chapter file did
    assert pdf_remediate.find_pages(piece, book) == [1, 3]
    # a blank page the chapter carries has to be in the book too
    lead = _plain(tmp_path / "lead.pdf", "", "Ada wrote")
    with pytest.raises(ValueError, match="no run of pages"):
        pdf_remediate.find_pages(lead, book)


def test_pages_that_read_the_same_in_two_places_are_not_found(tmp_path):
    book = _plain(tmp_path / "book.pdf", "Notes", "Ada", "Notes", "Ada")
    piece = _plain(tmp_path / "piece.pdf", "Notes", "Ada")
    with pytest.raises(ValueError, match="more than one run"):
        pdf_remediate.find_pages(piece, book)
    other = _plain(tmp_path / "other.pdf", "Notes", "Bo")
    with pytest.raises(ValueError, match="reads most like p.1") as err:
        pdf_remediate.find_pages(other, book)
    assert "its p.2 parts from the book's p.2 at word 1" in str(err.value)


def test_cut_from_without_pages_finds_them(tmp_path):
    book = build_book(tmp_path / "book.pdf")
    src = _untagged_copy(book, tmp_path / "contributors.pdf")
    config = {"files": {"contributors.pdf": {"cut_from": "book.pdf"}}}
    report = pdf_remediate.fix_file(src, tmp_path / "out" / "contributors.pdf",
                                    config, claim=False)
    assert not report.skipped
    assert list(report.changes)[0] == (
        "tagged pages cut from book.pdf (pp. 2–3, found by reading)")


def test_a_book_cuts_every_untagged_file_from_its_full_file(tmp_path):
    book = build_book(tmp_path / "book.pdf")
    untagged = _untagged_copy(book, tmp_path / "contributors.pdf")
    tagged = build(tmp_path / "chapter.pdf")
    config = {"language": "en-US", "cut_untagged_from": "book.pdf"}
    out = tmp_path / "out"
    report = pdf_remediate.fix_file(untagged, out / "contributors.pdf",
                                    config, claim=False)
    assert list(report.changes)[0].startswith("tagged pages cut from book.pdf")
    for src in (tagged, book):
        report = pdf_remediate.fix_file(src, out / src.name, config, claim=False)
        assert not any(k.startswith("tagged pages cut")
                       for k in report.changes)
    stray = _plain(tmp_path / "flyer.pdf", "Not in the book")
    report = pdf_remediate.fix_file(stray, out / "flyer.pdf", config, claim=False)
    assert report.skipped.startswith("Could not find flyer.pdf in book.pdf")


# --- structure repairs found across the WAC Clearinghouse run ---------------

class Doc:
    """A small tagged file built element by element, top down. Its
    ParentTree is written from the MCIDs the elements hold, so marked content
    left out of every element is an untagged story, as in the run."""

    def __init__(self, *pages: bytes, forms=None, roles=None):
        self.pdf = pikepdf.new()
        font = _font(self.pdf)
        xobjects = Dictionary()
        self.forms = {}
        for name, body in (forms or {}).items():
            form = self.pdf.make_stream(body)
            form.Type, form.Subtype = Name.XObject, Name.Form
            form.BBox = Array([0, 0, 612, 792])
            form.Resources = Dictionary(Font=Dictionary(F1=font))
            xobjects[name] = form
            self.forms[name] = form
        for body in pages:
            self.pdf.pages.append(pikepdf.Page(Dictionary(
                Type=Name.Page, MediaBox=Array([0, 0, 612, 792]),
                Resources=Dictionary(Font=Dictionary(F1=font), XObject=xobjects),
                Contents=self.pdf.make_stream(body))))
        self.tree = self.pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot))
        self.pdf.Root.StructTreeRoot = self.tree
        self.pdf.Root.MarkInfo = Dictionary(Marked=True)
        self.doc = self.pdf.make_indirect(Dictionary(
            Type=Name.StructElem, S=Name.Document, P=self.tree, K=Array([])))
        self.tree.K = self.doc
        if roles:
            self.tree.RoleMap = Dictionary(
                {"/" + k: Name("/" + v) for k, v in roles.items()})
        self.held = {}
        self.keys = {}

    def page(self, index=0):
        return self.pdf.pages[index].obj

    def el(self, role, *mcids, parent=None, page=0, **extra):
        parent = self.doc if parent is None else parent
        e = self.pdf.make_indirect(Dictionary(
            Type=Name.StructElem, S=Name(role), P=parent, Pg=self.page(page),
            K=Array([]), **extra))
        parent.K.append(e)
        for m in mcids:
            self.mcid(e, m, page)
        return e

    def mcid(self, elem, m, page=0):
        elem.K.append(m)
        self.held[(page, m)] = elem

    def link(self, rect, uri="https://example.org", page=0):
        annot = self.pdf.make_indirect(Dictionary(
            Type=Name.Annot, Subtype=Name.Link, Rect=Array(rect),
            A=Dictionary(S=Name.URI, URI=pikepdf.String(uri))))
        obj = self.page(page)
        if "/Annots" not in obj:
            obj.Annots = Array([])
        obj.Annots.append(annot)
        return annot

    def save(self, path: Path) -> Path:
        nums = []
        for index in range(len(self.pdf.pages)):
            held = {m: e for (p, m), e in self.held.items() if p == index}
            self.page(index).StructParents = index
            arr = [None] * (max(held) + 1 if held else 0)
            for m, e in held.items():
                arr[m] = e
            nums += [index, self.pdf.make_indirect(Array(arr))]
        for key in sorted(self.keys):
            nums += [key, self.keys[key]]
        self.tree.ParentTree = self.pdf.make_indirect(Dictionary(Nums=Array(nums)))
        self.tree.ParentTreeNextKey = max([len(self.pdf.pages)]
                                          + [k + 1 for k in self.keys])
        self.pdf.save(path)
        return path


def text_line(mcid, x, y, words, tag="P", size=10):
    return (b"/%s <</MCID %d>> BDC BT /F1 %d Tf %d %d Td (%s) Tj ET EMC\n"
            % (tag.encode(), mcid, size, x, y, words.encode()))


def fix(tmp_path, doc: Doc, config=None):
    src = doc.save(tmp_path / "in.pdf")
    dst = tmp_path / "out" / "in.pdf"
    report = pdf_remediate.remediate(src, dst, config or {"language": "en-US"},
                                     claim=False)
    return dst, report


def opened(path):
    pdf = pikepdf.open(path)
    tree = pdf.Root.StructTreeRoot
    return pdf, tree, pdf_remediate._rolemap(tree)


def held_by(pdf, tree, page, mcid):
    """The element the ParentTree says holds an MCID."""
    key = int(pdf.pages[page].obj.StructParents)
    arr = pikepdf.NumberTree(tree.ParentTree)[key]
    return arr[mcid] if mcid < len(arr) else None


def roles_of(elem, rolemap=None):
    return [str(k.S) if pdf_remediate._is_elem(k)
            else ("MCID" if isinstance(k, int) else str(k.get("/Type")))
            for k in pdf_remediate._kids(elem)]


def test_a_nested_list_goes_inside_the_item_body(tmp_path):
    doc = Doc(text_line(0, 72, 700, "1.", "Lbl")
              + text_line(1, 90, 700, "First item")
              + text_line(2, 90, 680, "a.", "Lbl")
              + text_line(3, 108, 680, "A nested item")
              + text_line(4, 90, 660, "A stray paragraph"))
    lst = doc.el("/L")
    item = doc.el("/LI", parent=lst)
    doc.el("/Lbl", 0, parent=item)
    doc.el("/LBody", 1, parent=item)
    nested = doc.el("/L", parent=item)
    inner = doc.el("/LI", parent=nested)
    doc.el("/Lbl", 2, parent=inner)
    doc.el("/LBody", 3, parent=inner)
    doc.mcid(item, 4)
    dst, report = fix(tmp_path, doc)
    assert report.changes["list items repaired"] == 1
    pdf, tree, _rm = opened(dst)
    with pdf:
        li = next(e for e, _p in pdf_remediate._walk(tree) if str(e.S) == "/LI")
        assert roles_of(li) == ["/Lbl", "/LBody"]
        body = pdf_remediate._kids(li)[1]
        assert roles_of(body) == ["MCID", "/L", "MCID"]
        assert held_by(pdf, tree, 0, 4).objgen == body.objgen
        assert pdf_remediate._kids(body)[1].P.objgen == body.objgen


def _table(doc, rows, head=None):
    """rows: list of (section, [(role, mcid), ...])."""
    table = doc.el("/Table")
    sections = {}
    for section, cells in rows:
        if section not in sections or section == "/THead":
            sections[section] = doc.el(section, parent=table)
        tr = doc.el("/TR", parent=sections[section])
        for role, m in cells:
            doc.el(role, m, parent=tr)
    return table


def test_a_repeated_header_row_becomes_an_artifact_and_headers_get_a_scope(tmp_path):
    content = (text_line(0, 72, 700, "Name") + text_line(1, 200, 700, "Score")
               + text_line(2, 72, 680, "Ada") + text_line(3, 200, 680, "1")
               + text_line(4, 72, 600, "Name") + text_line(5, 200, 600, "Score")
               + text_line(6, 72, 580, "Total") + text_line(7, 200, 580, "2"))
    doc = Doc(content)
    table = doc.el("/Table")
    head = doc.el("/THead", parent=table)
    tr = doc.el("/TR", parent=head)
    doc.el("/TH", 0, parent=tr)
    doc.el("/TH", 1, parent=tr)
    body = doc.el("/TBody", parent=table)
    tr = doc.el("/TR", parent=body)
    doc.el("/TD", 2, parent=tr)
    doc.el("/TD", 3, parent=tr)
    again = doc.el("/THead", parent=table)
    tr = doc.el("/TR", parent=again)
    doc.el("/TH", 4, parent=tr)
    doc.el("/TH", 5, parent=tr)
    body = doc.el("/TBody", parent=table)
    tr = doc.el("/TR", parent=body)
    doc.el("/TH", 6, parent=tr)
    doc.el("/TD", 7, parent=tr)
    dst, report = fix(tmp_path, doc)
    assert report.changes["repeated table headers made artifacts"] == 1
    assert report.changes["table header scopes set"] == 3
    pdf, tree, _rm = opened(dst)
    with pdf:
        table = next(e for e, _p in pdf_remediate._walk(tree) if str(e.S) == "/Table")
        assert roles_of(table) == ["/THead", "/TBody", "/TBody"]
        scopes = [str(pdf_remediate._attr(e, "/Scope"))
                  for e, _p in pdf_remediate._walk(tree) if str(e.S) == "/TH"]
        assert scopes == ["/Column", "/Column", "/Row"]
        assert held_by(pdf, tree, 0, 4) is None
    content = page_content(dst)
    assert content.count(b"/Artifact") == 2
    assert b"/MCID 4" not in content and b"/MCID 6" in content


def test_a_header_row_that_reads_differently_is_body(tmp_path):
    doc = Doc(text_line(0, 72, 700, "Name") + text_line(1, 72, 600, "Other"))
    table = doc.el("/Table")
    for m in (0, 1):
        tr = doc.el("/TR", parent=doc.el("/THead", parent=table))
        doc.el("/TH", m, parent=tr)
    dst, report = fix(tmp_path, doc)
    assert report.changes["extra table headers made body rows"] == 1
    pdf, tree, _rm = opened(dst)
    with pdf:
        table = next(e for e, _p in pdf_remediate._walk(tree) if str(e.S) == "/Table")
        assert roles_of(table) == ["/THead", "/TBody"]


def test_an_empty_cell_left_out_of_a_row_is_put_back_where_its_column_is(tmp_path):
    # The corner cell over the row labels is empty and was left out, so
    # the header row is one short and each header sits over the wrong column.
    content = b"".join(text_line(m, x, 700, t) for m, x, t in
                       ((0, 200, "Expected"), (1, 300, "Observed"), (2, 400, "Gap")))
    cells, m = [], 3
    for y in (680, 660):
        row = []
        for x, t in ((72, "16. A skill"), (210, "2.15"), (310, "1.83"), (405, "0.32")):
            content += text_line(m, x, y, t)
            row.append(("/TD", m))
            m += 1
        cells.append(("/TBody", row))
    doc = Doc(content)
    _table(doc, [("/TBody", [("/TD", 0), ("/TD", 1), ("/TD", 2)])] + cells)
    dst, report = fix(tmp_path, doc)
    assert report.changes["empty table cells added"] == 1
    assert any("Table on page 1: 1 empty cell(s) put back" in n
               for n in report.needs_person)
    pdf, tree, rm = opened(dst)
    with pdf:
        first = next(e for e, _p in pdf_remediate._walk(tree) if str(e.S) == "/TR")
        kids = pdf_remediate._kids(first)
        assert len(kids) == 4
        assert pdf_remediate._kids(kids[0]) == []
        assert pdf_remediate._kids(kids[1]) == [0]


def test_a_span_across_a_column_nobody_filled_is_trimmed(tmp_path):
    content = text_line(0, 72, 700, "Part One")
    m = 1
    rows = [("/TBody", [])]
    for y in (680, 660):
        row = []
        for x in (72, 200, 300):
            content += text_line(m, x, y, "x")
            row.append(("/TD", m))
            m += 1
        rows.append(("/TBody", row))
    doc = Doc(content)
    table = _table(doc, rows[1:])
    span_row = doc.el("/TR", parent=doc.el("/TBody", parent=table))
    doc.el("/TD", 0, parent=span_row,
           A=Dictionary(O=Name.Table, ColSpan=4))
    dst, report = fix(tmp_path, doc)
    assert report.changes["table column spans trimmed"] == 1
    pdf, tree, _rm = opened(dst)
    with pdf:
        spans = [pdf_remediate._int_attr(e, "/ColSpan")
                 for e, _p in pdf_remediate._walk(tree) if str(e.S) == "/TD"]
        assert max(spans) == 3


def test_a_table_whose_cells_cannot_be_placed_is_left_for_a_person(tmp_path):
    # The full row's two cells overlap on the page, so it gives no
    # column boundary to place the short row's cell by.
    doc = Doc(text_line(0, 72, 700, "a") + text_line(1, 72, 680, "b" * 34)
              + text_line(2, 200, 680, "c"))
    _table(doc, [("/TBody", [("/TD", 0)]),
                 ("/TBody", [("/TD", 1), ("/TD", 2)])])
    _dst, report = fix(tmp_path, doc)
    assert "empty table cells added" not in report.changes
    assert any("Table on page 1" in n for n in report.needs_person)


def test_a_link_tagged_to_a_copy_of_its_annotation_is_pointed_at_the_page(tmp_path):
    doc = Doc(text_line(0, 72, 700, "example.org"))
    annot = doc.link([70, 695, 140, 712])
    copy = doc.pdf.make_indirect(Dictionary(
        Type=Name.Annot, Subtype=Name.Link, Rect=Array([70, 695, 140, 712]),
        StructParent=7, P=doc.page()))
    para = doc.el("/P")
    link = doc.el("/Link", 0, parent=para)
    link.K.append(Dictionary(Type=Name.OBJR, Obj=copy, Pg=doc.page()))
    doc.keys[7] = link
    dst, report = fix(tmp_path, doc)
    assert report.changes["link tags reconnected to their annotations"] == 1
    pdf, tree, _rm = opened(dst)
    with pdf:
        annot = pdf.pages[0].obj.Annots[0]
        held = pikepdf.NumberTree(tree.ParentTree)[int(annot.StructParent)]
        assert str(held.S) == "/Link"
        objr = pdf_remediate._kids(held)[1]
        assert objr.Obj.objgen == annot.objgen


def test_a_link_with_no_element_gets_one_around_the_text_it_covers(tmp_path):
    doc = Doc(text_line(0, 72, 700, "See")
              + text_line(1, 100, 700, "example.org")
              + text_line(2, 170, 700, "for more."))
    doc.link([98, 695, 165, 712])
    doc.el("/P", 0, 1, 2)
    dst, report = fix(tmp_path, doc)
    assert report.changes["links tagged"] == 1
    pdf, tree, _rm = opened(dst)
    with pdf:
        para = next(e for e, _p in pdf_remediate._walk(tree) if str(e.S) == "/P")
        assert roles_of(para) == ["MCID", "/Link", "MCID"]
        link = pdf_remediate._kids(para)[1]
        assert roles_of(link) == ["MCID", "/OBJR"]
        assert held_by(pdf, tree, 0, 1).objgen == link.objgen
        annot = pdf.pages[0].obj.Annots[0]
        assert int(annot.StructParent) not in (0,)
        held = pikepdf.NumberTree(tree.ParentTree)[int(annot.StructParent)]
        assert held.objgen == link.objgen


def test_a_link_over_part_of_a_line_gets_an_element_beside_it(tmp_path):
    doc = Doc(text_line(0, 72, 700, "See example.org for more."))
    doc.link([90, 695, 150, 712])
    doc.el("/P", 0)
    dst, report = fix(tmp_path, doc)
    assert report.changes["links tagged"] == 1
    pdf, tree, _rm = opened(dst)
    with pdf:
        para = next(e for e, _p in pdf_remediate._walk(tree) if str(e.S) == "/P")
        assert roles_of(para) == ["MCID", "/Link"]
        assert roles_of(pdf_remediate._kids(para)[1]) == ["/OBJR"]
        assert held_by(pdf, tree, 0, 0).objgen == para.objgen


def test_a_link_held_by_an_element_outside_the_tree_is_tagged_again(tmp_path):
    doc = Doc(text_line(0, 72, 700, "example.org"))
    annot = doc.link([70, 695, 140, 712])
    annot.StructParent = 9
    lost = doc.pdf.make_indirect(Dictionary(Type=Name.StructElem, S=Name.Link,
                                            K=Array([])))
    doc.keys[9] = lost
    doc.el("/P", 0)
    dst, report = fix(tmp_path, doc)
    assert report.changes["links tagged"] == 1
    pdf, tree, _rm = opened(dst)
    with pdf:
        annot = pdf.pages[0].obj.Annots[0]
        held = pikepdf.NumberTree(tree.ParentTree)[int(annot.StructParent)]
        alive = {e.objgen for e, _p in pdf_remediate._walk(tree)}
        assert str(held.S) == "/Link" and held.objgen in alive


LONG = "x" * 60
SHORT = "x" * 20


def test_a_story_left_out_of_the_tree_becomes_paragraphs_after_what_precedes_it(tmp_path):
    content = (text_line(0, 72, 740, "The last chapter ends here.")
               + text_line(1, 72, 700, "CONTRIBUTORS", "H3", 12)
               + text_line(2, 72, 680, LONG) + text_line(3, 72, 668, LONG)
               + text_line(4, 72, 656, SHORT)
               + text_line(5, 72, 640, LONG) + text_line(6, 72, 628, SHORT))
    doc = Doc(content)
    art = doc.el("/Art")
    doc.el("/P", 0, parent=art)
    before = page_content(doc.save(tmp_path / "check.pdf"))
    dst, report = fix(tmp_path, doc)
    assert report.changes["untagged stories added to the structure"] == 1
    assert report.changes["paragraphs added from untagged stories"] == 3
    assert any("Check the paragraph breaks" in n for n in report.needs_person)
    assert page_content(dst) == before
    pdf, tree, _rm = opened(dst)
    with pdf:
        art = next(e for e, _p in pdf_remediate._walk(tree) if str(e.S) == "/Art")
        assert roles_of(art) == ["/P", "/Div"]
        div = pdf_remediate._kids(art)[1]
        # Tagged H3 on the page; the first heading in the file, so H1.
        assert roles_of(div) == ["/H1", "/P", "/P"]
        paras = pdf_remediate._kids(div)
        assert pdf_remediate._kids(paras[1]) == [2, 3, 4]
        assert held_by(pdf, tree, 0, 5).objgen == paras[2].objgen


def test_a_hanging_indent_decides_where_entries_start(tmp_path):
    # Five references set ragged with a hanging indent. The fifth starts
    # with a short line, so line ends alone would split it in two.
    entries = [[LONG, "y" * 30], ["y" * 25], [LONG, LONG, SHORT],
               [LONG, "y" * 15], ["y" * 40, "y" * 10]]
    content, m, y, sizes = b"", 0, 700, []
    for entry in entries:
        sizes.append(len(entry))
        for i, words in enumerate(entry):
            content += text_line(m, 72 if i == 0 else 84, y, words)
            m += 1
            y -= 12
    doc = Doc(text_line(m, 72, 740, "References", "H2", 12) + content)
    doc.el("/H2", m)
    dst, report = fix(tmp_path, doc)
    assert report.changes["paragraphs added from untagged stories"] == 5
    pdf, tree, _rm = opened(dst)
    with pdf:
        div = next(e for e, _p in pdf_remediate._walk(tree) if str(e.S) == "/Div")
        assert [len(pdf_remediate._kids(p)) for p in pdf_remediate._kids(div)] == sizes


def test_marked_content_that_draws_nothing_becomes_an_artifact(tmp_path):
    doc = Doc(text_line(0, 72, 700, "Text") + b"/Span <</MCID 1>> BDC EMC\n")
    doc.el("/P", 0)
    dst, report = fix(tmp_path, doc)
    assert report.changes["empty marked content made artifacts"] == 1
    assert "untagged stories added to the structure" not in report.changes
    assert b"/MCID 1" not in page_content(dst)


def test_an_element_named_artifact_becomes_an_artifact(tmp_path):
    doc = Doc(text_line(0, 72, 700, "Text")
              + b"/Artifact <</MCID 1>> BDC 0 0 m 10 0 l S EMC\n")
    doc.el("/P", 0)
    doc.el("/Artifact", 1)
    dst, report = fix(tmp_path, doc)
    assert report.changes["Artifact tags made artifacts"] == 1
    assert not any("Artifact" in n for n in report.needs_person)
    pdf, tree, _rm = opened(dst)
    with pdf:
        assert [str(e.S) for e, _p in pdf_remediate._walk(tree)] == ["/Document", "/P"]
    assert b"/MCID 1" not in page_content(dst)


def test_a_remapped_standard_type_takes_the_type_it_was_mapped_to(tmp_path):
    doc = Doc(text_line(0, 72, 700, "Figure 1. A caption"),
              roles={"Caption": "P", "Body_Text": "P"})
    doc.el("/Caption", 0)
    dst, report = fix(tmp_path, doc)
    assert report.changes["standard types no longer remapped"] == 1
    pdf, tree, rm = opened(dst)
    with pdf:
        assert "/Caption" not in rm and rm["/Body_Text"] == "/P"
        assert [str(e.S) for e, _p in pdf_remediate._walk(tree)] == ["/Document", "/P"]


def test_a_tag_with_no_role_map_is_reported_until_the_config_maps_it(tmp_path):
    doc = Doc(text_line(0, 72, 700, "Body"))
    doc.el("/Text", 0)
    _dst, report = fix(tmp_path, doc)
    assert any("Tag Text (1 element(s))" in n for n in report.needs_person)

    doc = Doc(text_line(0, 72, 700, "Body"))
    doc.el("/Text", 0)
    (tmp_path / "again").mkdir()
    dst, report = fix(tmp_path / "again", doc,
                      {"language": "en-US", "role_map": {"Text": "P"}})
    assert not any("Tag Text" in n for n in report.needs_person)
    pdf, _tree, rm = opened(dst)
    with pdf:
        assert rm["/Text"] == "/P"


def test_a_running_head_drawn_from_one_form_on_two_pages_becomes_an_artifact(tmp_path):
    head = b"BT /Span <</MCID 0>> BDC /F1 9 Tf 48 760 Td (Introduction) Tj EMC ET\n"
    page = text_line(0, 72, 700, "Body") + b"q /Fm0 Do Q\n"
    doc = Doc(page, page, forms={"/Fm0": head})
    form = doc.forms["/Fm0"]
    form.StructParents = 5
    doc.el("/P", 0)
    doc.el("/P", 0, page=1)
    span = doc.el("/Span")
    span.K.append(Dictionary(Type=Name.MCR, Stm=form, MCID=0, Pg=doc.page()))
    doc.keys[5] = doc.pdf.make_indirect(Array([span]))
    dst, report = fix(tmp_path, doc)
    assert report.changes["running heads in forms made artifacts"] == 1
    pdf, tree, _rm = opened(dst)
    with pdf:
        form = pdf.pages[0].obj.Resources.XObject["/Fm0"]
        assert "/StructParents" not in form
        assert b"/Artifact" in form.read_bytes() and b"MCID" not in form.read_bytes()
        assert "/Span" not in [str(e.S) for e, _p in pdf_remediate._walk(tree)]
        with pytest.raises((KeyError, IndexError)):
            pikepdf.NumberTree(tree.ParentTree)[5]


def test_an_untagged_rule_in_a_form_drawn_outside_any_tag_is_wrapped(tmp_path):
    rule = b"q 0.5 w 48 70 m 120 70 l S Q\n"
    doc = Doc(text_line(0, 72, 700, "Body") + b"/Fm0 Do\n", forms={"/Fm0": rule})
    doc.el("/P", 0)
    dst, report = fix(tmp_path, doc)
    assert report.changes["untagged rules marked as artifacts"] == 1
    with pikepdf.open(dst) as pdf:
        assert b"/Artifact BMC" in pdf.pages[0].obj.Resources.XObject["/Fm0"].read_bytes()


def test_layer_configurations_are_named(tmp_path):
    doc = Doc(text_line(0, 72, 700, "Body"))
    doc.el("/P", 0)
    layer = doc.pdf.make_indirect(Dictionary(Type=Name.OCG, Name=pikepdf.String("L")))
    doc.pdf.Root.OCProperties = Dictionary(OCGs=Array([layer]),
                                           D=Dictionary(Order=Array([layer])))
    dst, report = fix(tmp_path, doc)
    assert report.changes["layer configurations named"] == 1
    with pikepdf.open(dst) as pdf:
        assert str(pdf.Root.OCProperties.D.Name) == "Layers"


def test_a_run_in_the_same_language_without_a_region_is_not_reported(tmp_path):
    doc = Doc(b"/P <</Lang (en)/MCID 0>> BDC BT /F1 10 Tf 72 700 Td (Hello) Tj ET EMC\n"
              b"/P <</Lang (fr-FR)/MCID 1>> BDC BT /F1 10 Tf 72 680 Td (Bonjour) Tj ET EMC\n")
    doc.el("/P", 0, 1)
    _dst, report = fix(tmp_path, doc)
    assert [k.split(" ")[0] for k in report.languages] == ["fr-FR"]


def test_a_link_whose_annotation_points_at_a_lost_element_rejoins_its_live_link(tmp_path):
    # The live Link references the page's annotation, but the annotation's
    # StructParent leads to an element the tree no longer holds.
    doc = Doc(text_line(0, 72, 700, "example.org"))
    annot = doc.link([70, 695, 140, 712])
    annot.StructParent = 9
    doc.keys[9] = doc.pdf.make_indirect(Dictionary(Type=Name.StructElem,
                                                   S=Name.Link, K=Array([])))
    para = doc.el("/P")
    link = doc.el("/Link", 0, parent=para)
    link.K.append(Dictionary(Type=Name.OBJR, Obj=annot, Pg=doc.page()))
    dst, report = fix(tmp_path, doc)
    assert report.changes["link annotations pointed back at their Link"] == 1
    pdf, tree, _rm = opened(dst)
    with pdf:
        annot = pdf.pages[0].obj.Annots[0]
        held = pikepdf.NumberTree(tree.ParentTree)[int(annot.StructParent)]
        link = next(e for e, _p in pdf_remediate._walk(tree) if str(e.S) == "/Link")
        assert held.objgen == link.objgen
        assert roles_of(link) == ["MCID", "/OBJR"]


def test_a_header_reference_to_a_cell_that_does_not_exist_is_removed(tmp_path):
    doc = Doc(text_line(0, 72, 700, "Group") + text_line(1, 72, 680, "Ada"))
    table = doc.el("/Table")
    tr = doc.el("/TR", parent=doc.el("/THead", parent=table))
    doc.el("/TH", 0, parent=tr, ID=pikepdf.String("pth_3_r0_c0"))
    tr = doc.el("/TR", parent=doc.el("/TBody", parent=table))
    doc.el("/TD", 1, parent=tr, A=Dictionary(O=Name.Table, Headers=Array([
        pikepdf.String("pth_3_r0_c0"), pikepdf.String("pth_3_r1_c0")])))
    dst, report = fix(tmp_path, doc)
    assert report.changes["table header references that named nothing removed"] == 1
    pdf, tree, _rm = opened(dst)
    with pdf:
        td = next(e for e, _p in pdf_remediate._walk(tree) if str(e.S) == "/TD")
        assert [str(h) for h in pdf_remediate._attr(td, "/Headers")] == ["pth_3_r0_c0"]


def test_a_table_with_no_header_cells_is_left_for_a_person(tmp_path):
    doc = Doc(text_line(0, 72, 700, "a") + text_line(1, 200, 700, "b"))
    _table(doc, [("/TBody", [("/TD", 0), ("/TD", 1)])])
    _dst, report = fix(tmp_path, doc)
    assert any("has no header cells" in n for n in report.needs_person)


def test_text_in_a_sequence_with_no_mcid_is_reported_as_untagged(tmp_path):
    doc = Doc(text_line(0, 72, 700, "Body")
              + b"/Span <<>> BDC BT /F1 10 Tf 72 680 Td (Index entry) Tj ET EMC\n"
              + b"/P <</MCID 1>> BDC /Span <<>> BDC BT /F1 10 Tf 72 660 Td (Inner) Tj ET EMC EMC\n")
    doc.el("/P", 0, 1)
    _dst, report = fix(tmp_path, doc)
    notes = [n for n in report.needs_person if "outside any tag" in n]
    assert notes == [notes[0]] and notes[0].startswith("Page 1: 1 run(s)")


def test_a_cut_comes_from_the_book_after_its_stories_are_adopted(tmp_path):
    lines = [text_line(i, 72, 700 - 14 * i, f"Ada Lovelace wrote notes {i}.")
             for i in range(3)]
    doc = Doc(text_line(0, 72, 700, "Chapter One", tag="H1"), b"".join(lines))
    doc.el("/H1", 0)
    book = doc.save(tmp_path / "book.pdf")      # page 2's story is in no element
    with pytest.raises(ValueError, match="is tagged"):
        pdf_remediate.cut(book, tmp_path / "raw.pdf", [1])
    src = _plain(tmp_path / "contributors.pdf",
                 " ".join(f"Ada Lovelace wrote notes {i}." for i in range(3)))
    config = {"language": "en-US", "cut_untagged_from": "book.pdf"}
    report = pdf_remediate.fix_file(src, tmp_path / "out" / src.name, config,
                                    claim=False)
    assert not report.skipped, report.skipped
    assert list(report.changes)[0] == (
        "tagged pages cut from book.pdf (p. 2, found by reading)")
    with pikepdf.open(report.output) as pdf:
        roles = [str(e.S) for e, _p in pdf_remediate._walk(pdf.Root.StructTreeRoot)]
        assert "/P" in roles
    assert [n for n in report.needs_person if "no structure element" in n] == [
        n for n in report.needs_person if n.startswith(
            "In book.pdf, which this file was cut from: p.2: text that was")]
    assert any("no structure element" in n for n in report.needs_person)


def test_book_notes_on_other_pages_stay_with_the_book():
    book = pdf_remediate.Report(path="book.pdf", needs_person=[
        "pp.4-6: text that was in no structure element now is, ...",
        "Table on page 9: 2 empty cell(s) put back ...",
        "Figure on page 5 has no alt text (image ab12).",
        "Tag Foo (3 element(s)) maps to no standard type."])
    own = ["Figure on page 2 has no alt text (image ab12)."]
    assert pdf_remediate._notes_on(book, [5, 6], own) == [
        "pp.4-6: text that was in no structure element now is, ..."]


# --- fonts ------------------------------------------------------------------

def _type1_font(pdf, program_widths, page_widths, first=65):
    """A Type 1 font embedded the way the Writing Spaces 2 license page has
    it: glyphs named in the program's own encoding from `first` on, each
    with the width `program_widths` gives, and /Widths from `page_widths`."""
    from fontTools.misc import eexec
    from fontTools.misc.psCharStrings import T1CharString

    names = list(program_widths)
    clear = (b"%!PS-AdobeFont-1.0: Test 001\n11 dict begin\n/FontName /Test def\n"
             b"/Encoding 256 array\n0 1 255 {1 index exch /.notdef put} for\n"
             + b"".join(b"dup %d /%s put\n" % (first + i, n.encode())
                        for i, n in enumerate(names))
             + b"readonly def\n/FontType 1 def\n"
             b"/FontMatrix [0.001 0 0 0.001 0 0] readonly def\n"
             b"/FontBBox {0 0 1000 1000} readonly def\n"
             b"currentdict end\ncurrentfile eexec\n")
    entries = b""
    for name in ["notdef"] + names:
        glyph = T1CharString(program=[0, program_widths.get(name, 500), "hsbw",
                                      100, "hmoveto", "endchar"])
        glyph.compile()
        blob, _ = eexec.encrypt(b"\0\0\0\0" + glyph.bytecode, 4330)
        label = b".notdef" if name == "notdef" else name.encode()
        entries += b"/%s %d RD " % (label, len(blob)) + blob + b" ND\n"
    private = (b"\0\0\0\0dup /Private 8 dict dup begin\n"
               b"/RD{string currentfile exch readstring pop}executeonly def\n"
               b"/ND{noaccess def}executeonly def\n/lenIV 4 def\n"
               b"2 index /CharStrings %d dict dup begin\n" % (len(names) + 1)
               + entries + b"end\nend\nreadonly put\nnoaccess put\n"
               b"dup /FontName get exch definefont pop\nmark currentfile closefile\n")
    secret, _ = eexec.encrypt(private, 55665)
    rest = b"0" * 512 + b"\ncleartomark\n"
    program = pdf.make_stream(clear + secret + rest)
    program.Length1, program.Length2, program.Length3 = len(clear), len(secret), len(rest)
    descriptor = pdf.make_indirect(Dictionary(
        Type=Name.FontDescriptor, FontName=Name("/Test"), Flags=32,
        FontBBox=Array([0, 0, 1000, 1000]), ItalicAngle=0, Ascent=800,
        Descent=-200, CapHeight=700, StemV=80, FontFile=program))
    return pdf.make_indirect(Dictionary(
        Type=Name.Font, Subtype=Name.Type1, BaseFont=Name("/Test"),
        FirstChar=first, LastChar=first + len(page_widths) - 1,
        Widths=Array(page_widths), FontDescriptor=descriptor))


def _program_widths(font):
    from fontTools.misc import eexec
    from fontTools.misc.psCharStrings import T1CharString

    stream = font.FontDescriptor.FontFile
    data = stream.read_bytes()
    l1, l2 = int(stream.Length1), int(stream.Length2)
    assert len(data) == l1 + l2 + int(stream.Length3)
    plain, _ = eexec.decrypt(data[l1:l1 + l2], 55665)
    out, pos = {}, plain.find(b"begin", plain.find(b"/CharStrings")) + 5
    while True:
        m = pdf_remediate.T1_CHARSTRING.match(plain, pos)
        if not m:
            return out
        size, start = int(m.group(2)), m.end()
        body, _ = eexec.decrypt(plain[start:start + size], 4330)
        glyph = T1CharString(body[4:])
        glyph.decompile()
        out[m.group(1).decode()] = glyph.program[1]
        pos = start + size


def test_a_type1_program_gets_the_widths_the_page_is_drawn_with(tmp_path):
    pdf = pikepdf.new()
    font = _type1_font(pdf, {"A": 1000, "B": 500}, [600, 500])
    report = pdf_remediate.Report(path="x")
    pdf_remediate._match_type1_widths(font, report)
    assert report.changes == {"Type 1 glyph widths set to the page's": 1}
    assert _program_widths(font) == {".notdef": 500, "A": 600, "B": 500}


def test_a_type1_program_that_agrees_with_the_page_is_left_alone(tmp_path):
    pdf = pikepdf.new()
    font = _type1_font(pdf, {"A": 600, "B": 500}, [600, 500.4])
    before = font.FontDescriptor.FontFile.read_bytes()
    report = pdf_remediate.Report(path="x")
    pdf_remediate._match_type1_widths(font, report)
    assert report.changes == {}
    assert font.FontDescriptor.FontFile.read_bytes() == before


def test_differences_decide_which_glyph_a_code_draws(tmp_path):
    pdf = pikepdf.new()
    font = _type1_font(pdf, {"A": 1000, "B": 1000}, [700, 300])
    font.Encoding = Dictionary(Type=Name.Encoding,
                               Differences=Array([65, Name("/B"), Name("/A")]))
    pdf_remediate._match_type1_widths(font, pdf_remediate.Report(path="x"))
    assert _program_widths(font) == {".notdef": 500, "A": 300, "B": 700}


def test_the_pass_repairs_an_embedded_type1_font(tmp_path):
    doc = Doc(text_line(0, 72, 700, "AB"))
    doc.el("/P", 0)
    font = _type1_font(doc.pdf, {"A": 1000, "B": 1000}, [600, 500])
    doc.page().Resources.Font.F1 = font
    dst, report = fix(tmp_path, doc)
    assert report.changes["Type 1 glyph widths set to the page's"] == 2
    with pikepdf.open(dst) as pdf:
        assert _program_widths(pdf.pages[0].Resources.Font.F1) == {
            ".notdef": 500, "A": 600, "B": 500}


# --- table headers from the config -------------------------------------------

def _plain_grid(doc, start=0):
    """A three-by-two table of TD cells, MCIDs from `start`, in one TBody."""
    rows = [("/TBody", [("/TD", start + r * 2), ("/TD", start + r * 2 + 1)])
            for r in range(3)]
    return _table(doc, rows)


def _grid_content(start, top, words):
    return b"".join(text_line(start + i, 72 + 128 * (i % 2), top - 20 * (i // 2), w)
                    for i, w in enumerate(words))


def test_the_config_says_which_row_and_column_head_a_table(tmp_path):
    doc = Doc(_grid_content(0, 700, ["Name", "Score", "Ada", "1", "Grace", "2"])
              + _grid_content(6, 500, ["Year", "Event", "1843", "Notes", "1952", "A-0"]))
    _plain_grid(doc, 0)
    _plain_grid(doc, 6)
    config = {"language": "en-US", "files": {"in.pdf": {"tables": [
        {"page": 1, "starts": "Year Event", "header_rows": 1},
        {"page": 1, "starts": "Name", "header_rows": 1, "header_columns": 1}]}}}
    dst, report = fix(tmp_path, doc, config)
    assert report.changes["table header cells set from the config"] == 6
    assert not any("has no header cells" in n for n in report.needs_person)
    pdf, tree, _rm = opened(dst)
    with pdf:
        tables = [e for e, _p in pdf_remediate._walk(tree) if str(e.S) == "/Table"]
        grids = [[[(str(c.S), str(pdf_remediate._attr(c, "/Scope")))
                   for c in pdf_remediate._cells(r, {})]
                  for r, _s in pdf_remediate._table_rows(t, {})] for t in tables]
    assert grids[0] == [[("/TH", "/Column"), ("/TH", "/Column")],
                        [("/TH", "/Row"), ("/TD", "None")],
                        [("/TH", "/Row"), ("/TD", "None")]]
    assert grids[1] == [[("/TH", "/Column"), ("/TH", "/Column")],
                        [("/TD", "None"), ("/TD", "None")],
                        [("/TD", "None"), ("/TD", "None")]]


def test_a_config_entry_for_another_page_or_first_row_changes_nothing(tmp_path):
    doc = Doc(_grid_content(0, 700, ["Name", "Score", "Ada", "1", "Grace", "2"]))
    _plain_grid(doc, 0)
    config = {"language": "en-US", "files": {"in.pdf": {"tables": [
        {"page": 2, "header_rows": 1},
        {"page": 1, "starts": "Year", "header_rows": 1}]}}}
    _dst, report = fix(tmp_path, doc, config)
    assert "table header cells set from the config" not in report.changes
    assert any("has no header cells" in n for n in report.needs_person)


def test_a_table_the_config_calls_layout_reads_as_blocks(tmp_path):
    doc = Doc(text_line(0, 72, 700, "Useful tip: plan ahead.")
              + text_line(1, 72, 680, "Second paragraph of the box."))
    table = _table(doc, [("/TBody", [("/TD", 0)]), ("/TBody", [("/TD", 1)])])
    cell = next(e for e, _p in pdf_remediate._walk(table) if str(e.S) == "/TD")
    pdf_remediate._set_table_attr(cell, "/ColSpan", 1)
    config = {"language": "en-US", "files": {"in.pdf": {"tables": [
        {"page": 1, "starts": "Useful tip", "layout": True}]}}}
    dst, report = fix(tmp_path, doc, config)
    assert report.changes["layout tables read as blocks"] == 1
    assert not any("Table on page" in n for n in report.needs_person)
    pdf, tree, _rm = opened(dst)
    with pdf:
        roles = [str(e.S) for e, _p in pdf_remediate._walk(tree)]
        # table, its one TBody, and two rows of one cell each
        assert roles == ["/Document", "/Div", "/Div", "/Div", "/P", "/Div", "/P"]
        assert all("/A" not in e for e, _p in pdf_remediate._walk(tree))
        assert held_by(pdf, tree, 0, 1).S == Name.P


def test_a_blank_put_back_into_a_header_row_is_a_header_with_a_scope(tmp_path):
    content = b"".join(text_line(m, x, 700, t) for m, x, t in
                       ((0, 200, "Expected"), (1, 300, "Observed"), (2, 400, "Gap")))
    cells, m = [], 3
    for y in (680, 660):
        row = []
        for x, t in ((72, "16. A skill"), (210, "2.15"), (310, "1.83"), (405, "0.32")):
            content += text_line(m, x, y, t)
            row.append(("/TD", m))
            m += 1
        cells.append(("/TBody", row))
    doc = Doc(content)
    _table(doc, [("/THead", [("/TH", 0), ("/TH", 1), ("/TH", 2)])] + cells)
    dst, report = fix(tmp_path, doc)
    assert report.changes["empty table cells added"] == 1
    pdf, tree, _rm = opened(dst)
    with pdf:
        heads = [e for e, _p in pdf_remediate._walk(tree) if str(e.S) == "/TH"]
        assert len(heads) == 4
        assert all(str(pdf_remediate._attr(h, "/Scope")) == "/Column" for h in heads)
