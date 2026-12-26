"""A book's IDML made into Markdown and an EPUB (`idml_book.py`).

Each test builds the IDML it needs on the fly: a zip of the few parts the
reader looks at, in the shape InDesign writes them, with the house
template's style names. The PDFs that give the page starts and the figures
are built with pikepdf the same way. Pandoc runs only in the tests marked
for it; they build the Markdown and the EPUB from one small book and check
what a reader relies on: every printed page in the page list, in order, and
the print source named in the package.
"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from dataclasses import replace
from xml.sax.saxutils import escape, quoteattr

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import idml_book as ib  # noqa: E402

needs_pandoc = pytest.mark.skipif(shutil.which(ib.PANDOC) is None,
                                  reason="Pandoc is not on PATH")

PKG = "http://ns.adobe.com/AdobeInDesign/idml/1.0/packaging"
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'

# --------------------------------------------------------------------------
# Building an IDML
# --------------------------------------------------------------------------

# The house template's paragraph styles, with the settings the reader uses.
PSTYLES = {
    "Headings:Section Title": {"FontStyle": "Bold"},
    "Headings:Chapter Title": {"FontStyle": "Bold"},
    "Headings:Heading A": {"FontStyle": "Bold"},
    "Headings:Heading B": {"FontStyle": "Bold Italic"},
    "Body Text:Body Text": {},
    "Body Text:Abstract": {"FontStyle": "Italic"},
    "Body Text:Numbered List - First": {
        "BulletsAndNumberingListType": "NumberedList",
        "NumberingExpression": "^1.^t", "NumberingFormat": "a, b, c, d..."},
    "Body Text:Numbered List - Interior": {
        "BasedOn": "Body Text:Numbered List - First"},
    "Body Text:Numbered List - Last": {
        "BasedOn": "Body Text:Numbered List - First"},
}


class X(str):
    """Raw XML, as opposed to text to be set."""


def pid(name: str) -> str:
    return "ParagraphStyle/" + name.replace(":", "%3a")


def styles_xml(extra: dict = None) -> str:
    styles = {"$ID/NormalParagraphStyle": {"FontStyle": "Regular"}, **PSTYLES,
              **(extra or {})}
    out = []
    for name, attrs in styles.items():
        attrs = dict(attrs)
        based = attrs.pop("BasedOn", None if name.startswith("$ID") else "$ID/NormalParagraphStyle")
        fmt = attrs.pop("NumberingFormat", None)
        listname = attrs.pop("AppliedNumberingList", None)
        props = f'<BasedOn type="object">{pid(based)}</BasedOn>' if based else ""
        if fmt:
            props += f'<NumberingFormat type="string">{escape(fmt)}</NumberingFormat>'
        if listname:
            props += f'<AppliedNumberingList type="object">{escape(listname)}</AppliedNumberingList>'
        a = "".join(f" {k}={quoteattr(v)}" for k, v in attrs.items())
        out.append(f"<ParagraphStyle Self={quoteattr(pid(name))} Name={quoteattr(name)}{a}>"
                   f"<Properties>{props}</Properties></ParagraphStyle>")
    chars = ('<CharacterStyle Self="CharacterStyle/$ID/[No character style]" '
             'Name="$ID/[No character style]"/>')
    return (f'{HEAD}<idPkg:Styles xmlns:idPkg="{PKG}">'
            f"<RootCharacterStyleGroup>{chars}</RootCharacterStyleGroup>"
            f"<RootParagraphStyleGroup>{''.join(out)}</RootParagraphStyleGroup>"
            f"</idPkg:Styles>")


def C(text: str = "", inner: str = "", **attrs) -> X:
    """A character range: text, then whatever XML sits in it."""
    a = "".join(f" {k}={quoteattr(v)}" for k, v in attrs.items())
    content = f"<Content>{escape(text)}</Content>" if text else ""
    return X(f'<CharacterStyleRange AppliedCharacterStyle="CharacterStyle/$ID/[No character style]"'
             f"{a}>{content}{inner}</CharacterStyleRange>")


def P(style: str, *parts, br: bool = True, **attrs) -> X:
    """A paragraph in `style`; plain strings are set as text."""
    a = "".join(f" {k}={quoteattr(v)}" for k, v in attrs.items())
    body = "".join(p if isinstance(p, X) else C(p) for p in parts)
    return X(f"<ParagraphStyleRange AppliedParagraphStyle={quoteattr(pid(style))}{a}>"
             f"{body}{'<Br/>' if br else ''}</ParagraphStyleRange>")


def footnote(text: str) -> X:
    """A footnote the way InDesign writes one: its number a processing
    instruction, then a tab, then the note."""
    return C(inner=f"<Footnote>{P('Body Text:Footnote Text', C(inner='<Content><?ACE 4?></Content>'), C(chr(9) + text), br=False)}</Footnote>")


def link(source: str, text: str) -> X:
    return C(inner=f'<HyperlinkTextSource Self="{source}" Name="{source}">'
                   f"<Content>{escape(text)}</Content></HyperlinkTextSource>")


def picture(name: str, alt: str = "", ai: bool = False, artifact: bool = False,
            self_id: str = "r1") -> X:
    uri = "file:C:/Books/Links/" + name.replace(" ", "%20")
    oe = (f'<ObjectExportOption AltTextSourceType="{"SourceCustom" if alt else "SourceXMLStructure"}" '
          f"CustomAltText={quoteattr(alt)} AIGeneratedAltText=\"{str(ai).lower()}\" "
          f'ApplyTagType="{"TagArtifact" if artifact else "TagFromStructure"}"/>')
    return C(inner=f'<Rectangle Self="{self_id}"><Image Self="i{self_id}">'
                   f'<Link Self="l{self_id}" LinkResourceURI="{uri}"/></Image>{oe}</Rectangle>')


def table_xml(rows: list, head: int = 0, foot: int = 0, widths: list = None,
              self_id: str = "t1", cell_style: str = "$ID/[None]") -> X:
    """A table in InDesign's shape. Each row lists its cells as XML, or as
    (XML, rows, columns) for a cell that spans; a cell another one spans
    over is not listed, as InDesign does not list it."""
    ncols = max(sum(c[2] if isinstance(c, tuple) else 1 for c in row) for row in rows)
    widths = widths or [100.0] * ncols
    out = [f'<Table Self="{self_id}" HeaderRowCount="{head}" FooterRowCount="{foot}" '
           f'BodyRowCount="{len(rows) - head - foot}" ColumnCount="{ncols}" '
           f'AppliedTableStyle="TableStyle/Standard Table">']
    out += [f'<Row Self="{self_id}Row{r}" Name="{r}"/>' for r in range(len(rows))]
    out += [f'<Column Self="{self_id}Column{k}" Name="{k}" SingleColumnWidth="{w}"/>'
            for k, w in enumerate(widths)]
    taken = set()
    for r, row in enumerate(rows):
        col = 0
        for cell in row:
            while (r, col) in taken:
                col += 1
            xml, nr, nc = cell if isinstance(cell, tuple) else (cell, 1, 1)
            taken |= {(r + a, col + b) for a in range(nr) for b in range(nc)}
            out.append(f'<Cell Self="{self_id}i{r}_{col}" Name="{col}:{r}" RowSpan="{nr}" '
                       f'ColumnSpan="{nc}" AppliedCellStyle="CellStyle/{cell_style}">{xml}</Cell>')
            col += nc
    return C(inner="".join(out) + "</Table>")


def TC(style: str, *texts: str) -> X:
    """A cell's paragraphs, the last one with no break after it, as
    InDesign writes them."""
    return X("".join(P(style, t, br=k < len(texts) - 1) for k, t in enumerate(texts)))


def page_xml(name: str, x: float = 0, master: str = "", overrides: str = "") -> str:
    """A page 432 points wide whose left edge is at `x` on its spread."""
    extra = (f' AppliedMaster="{master}"' if master else "") + (
        f' OverrideList="{overrides}"' if overrides else "")
    return (f'<Page Self="p{name}" Name="{name}" GeometricBounds="0 0 648 432" '
            f'ItemTransform="1 0 0 1 {x} -324"{extra}/>')


def frame_xml(story: str, x: float, y: float, self_id: str = "", prev: str = "n",
              nxt: str = "n", w: float = 300, h: float = 100) -> str:
    """A text frame whose top left corner is at (x, y) on its spread."""
    pts = "".join(f'<PathPointType Anchor="{a} {b}" LeftDirection="{a} {b}" '
                  f'RightDirection="{a} {b}"/>' for a, b in ((0, 0), (0, h), (w, h), (w, 0)))
    return (f'<TextFrame Self="{self_id or "f" + story}" ParentStory="{story}" '
            f'PreviousTextFrame="{prev}" NextTextFrame="{nxt}" ItemTransform="1 0 0 1 {x} {y}">'
            f"<Properties><PathGeometry><GeometryPathType PathOpen=\"false\"><PathPointArray>"
            f"{pts}</PathPointArray></GeometryPathType></PathGeometry></Properties></TextFrame>")


def build_idml(path: Path, stories: list, spreads: list = None, links: dict = None,
               styles: dict = None, masters: dict = None) -> Path:
    """`stories` is (id, xml) pairs. Each spread lists the stories its
    frames hold, in frame order, or is the XML inside it as a string (its
    pages and frames); by default one spread holds them all in the order
    given. `links` maps a text source to its URL; `masters` maps a master
    spread's id to the XML inside it."""
    spreads = spreads if spreads is not None else [[sid for sid, _ in stories]]
    design = [f'{HEAD}<Document xmlns:idPkg="{PKG}" DOMVersion="20.0">']
    design += [f'<idPkg:MasterSpread src="MasterSpreads/MasterSpread_{m}.xml"/>'
               for m in (masters or {})]
    design += [f'<idPkg:Spread src="Spreads/Spread_s{k}.xml"/>' for k in range(len(spreads))]
    for n, (source, url) in enumerate((links or {}).items()):
        design.append(f'<HyperlinkURLDestination Self="HyperlinkURLDestination/d{n}" '
                      f"DestinationURL={quoteattr(url)}/>")
        design.append(f'<Hyperlink Self="h{n}" Source="{source}"><Properties>'
                      f'<Destination type="object">HyperlinkURLDestination/d{n}</Destination>'
                      f"</Properties></Hyperlink>")
    design.append("</Document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/vnd.adobe.indesign-idml-package")
        z.writestr("designmap.xml", "".join(design))
        z.writestr("Resources/Styles.xml", styles_xml(styles))
        for m, inner in (masters or {}).items():
            z.writestr(f"MasterSpreads/MasterSpread_{m}.xml",
                       f'{HEAD}<idPkg:MasterSpread xmlns:idPkg="{PKG}">'
                       f'<MasterSpread Self="{m}" Name="A-Master">{inner}</MasterSpread>'
                       f"</idPkg:MasterSpread>")
        for k, ids in enumerate(spreads):
            frames = ids if isinstance(ids, str) else "".join(
                f'<TextFrame Self="tf{k}{sid}" ParentStory="{sid}"/>' for sid in ids)
            z.writestr(f"Spreads/Spread_s{k}.xml",
                       f'{HEAD}<idPkg:Spread xmlns:idPkg="{PKG}"><Spread Self="s{k}">'
                       f"{frames}</Spread></idPkg:Spread>")
        for sid, xml in stories:
            z.writestr(f"Stories/Story_{sid}.xml",
                       f'{HEAD}<idPkg:Story xmlns:idPkg="{PKG}" DOMVersion="20.0">'
                       f'<Story Self="{sid}">{xml}</Story></idPkg:Story>')
    return path


DOI_1 = "10.37514/PER-B.2026.3071.2.01"
SITE = "https://example.org/site"


def book_stories() -> list:
    """A small book in the house template: the front matter, a part with one
    chapter in it, and the contributors after it."""
    body = "".join([
        P("Headings:Section Title", "Part One. Openings"),
        P("Headings:Chapter Title", "Chapter 1. Starting Out"),
        P("Body Text:Author Name", "Ana Author"),
        P("Body Text:Author Affiliation", "Example State University"),
        P("Body Text:Abstract", "This chapter asks what moves."),
        P("Body Text:Abstract", "Keywords: transfer, frameworks"),
        P("Headings:Heading A", "Background"),
        P("Body Text:Body Text", "We read ", C("Writing Across Contexts", FontStyle="Italic"),
          " closely", footnote("1 On March 4, 2026, we met."), " and visit ",
          link("hts1", "the site"), ", ",
          C(inner='<Change ChangeType="DeletedText"><Content>struck </Content></Change>'),
          C(inner='<Change ChangeType="InsertedText"><Content>kept</Content></Change>'),
          ".", C(inner='<TextFrame Self="side" ParentStory="usidebar"/>')),
        P("Body Text:Numbered List - First", "First thing"),
        P("Body Text:Numbered List - Interior", "Second thing"),
        P("Body Text:Numbered List - Last", "Third thing"),
        P("Body Text:Figure", picture("Figure 1-1.tif", alt="A map of the campus.")),
        P("Body Text:Figure Caption", "Figure 1.1. The campus."),
        P("Body Text:Text Message Name", "Student"),
        P("Body Text:Text Message Left", "Can I have an extension?"),
        P("Body Text:Text Message Right First", "Sure. When"),
        P("Body Text:Text Message Right", "do you need it?"),
        P("Body Text:Table Title", "Table 1.1. Minimum Expectations"),
        P("Body Text:Table Notes", table_xml([
            [TC("Body Text:Figure", ""), TC("Body Text:Table Header", "A"),
             TC("Body Text:Table Header", "B")],
            [(TC("Body Text:Table Header", "Participation"), 1, 3)],
            [TC("Body Text:Table Text", "Weekly reflections"), TC("Body Text:Table Text", "13+"),
             TC("Body Text:Table Text", "11")],
            [TC("Body Text:Table Text", "Late projects"), TC("Body Text:Table Text", "1"),
             TC("Body Text:Table Text", "2", "or more")],
        ], widths=[150, 75, 75]), "* Projects may overlap."),
        P("Body Text:Table Notes", "Source: the authors."),
        P("Body Text:Mystery", "An odd paragraph."),
        P("Headings:Chapter Title", "Contributors"),
        P("Body Text:Body Text", "Ana Author teaches."),
    ])
    return [
        ("ucover", P("Front Matter:Book Title", "Radical Things")),
        ("useries", P("Front Matter:Series Title", "Perspectives on Writing")
         + P("Front Matter:Series Editor", "Series Editor: Pat Example")),
        ("utitle", P("Front Matter:Page 3 Press Info", "Radical Things")
         + P("Front Matter:Page 3 Press Info", "The WAC Clearinghouse")),
        ("ucopy", P("Front Matter:Copyright Page",
                    "© 2026 by Ana Author. This book is licensed under CC BY-NC-ND 4.0.")
         + P("Front Matter:Copyright Page",
             "ISBN 978-1-64215-307-1 (PDF) | 978-1-64215-308-8 (ePub)")
         + P("Front Matter:Copyright Page", "DOI 10.37514/PER-B.2026.3071")),
        ("utoc", P("TOC:TOC Title", "Contents") + P("TOC:TOC Chapter", "Chapter 1\t1")),
        ("umaster", P("Master Pages:Running Head", "Radical Things")),
        ("udoi", P("Body Text:DOI", f"DOI: https://doi.org/{DOI_1}")),
        ("ubody", body),
    ]


@pytest.fixture
def book_idml(tmp_path) -> Path:
    stories = book_stories() + [("uorphan", P("Body Text:Body Text", "On no page."))]
    spreads = [[sid for sid, _ in stories if sid != "uorphan"]]
    return build_idml(tmp_path / "book.idml", stories, spreads, links={"hts1": SITE})


# --------------------------------------------------------------------------
# Reading the Pandoc AST
# --------------------------------------------------------------------------


def walk(node):
    if isinstance(node, dict):
        yield node
        yield from walk(node.get("c"))
    elif isinstance(node, list):
        for n in node:
            yield from walk(n)


def of_type(node, t: str) -> list:
    return [n for n in walk(node) if n.get("t") == t]


def divs(node, cls: str) -> list:
    return [d for d in of_type(node, "Div") if cls in d["c"][0][1]]


def words(node) -> str:
    """The text in a piece of AST, as a screen reader would meet it."""
    if isinstance(node, list):
        return "".join(words(n) for n in node)
    if isinstance(node, dict):
        t = node.get("t")
        if t == "Str":
            return node["c"]
        if t in ("Space", "SoftBreak"):
            return " "
        if t == "LineBreak":
            return "\n"
        if t in ("RawInline", "Note"):
            return ""
        return words(node.get("c"))
    return ""


def page_labels(node) -> list:
    return [re.search(r'aria-label="([^"]*)"', r["c"][1]).group(1)
            for r in of_type(node, "RawInline")]


BOLD = (False, True) + (False,) * 5
ITALIC = (True,) + (False,) * 6
BOLD_ITALIC = (True, True) + (False,) * 5


def para(style: str, *items, base=ib.PLAIN, numbering=None) -> ib.Para:
    """A paragraph as the reader makes one: text set in the style's own look
    unless a Run says otherwise."""
    items = [ib.Run(x, base) if isinstance(x, str) else x for x in items]
    role = ib.role_of(style)
    numbering = dict(numbering or {})
    if role[:2] in ("ol", "ul"):
        # As InDesign's list styles say how they mark their items.
        numbering.setdefault("BulletsAndNumberingListType",
                             "NumberedList" if role[:2] == "ol" else "BulletList")
    return ib.Para(style, role, base, items, "u1", numbering)


def convert(paras: list, figures: dict = None):
    book = ib.Book({}, [], paras, [])
    return ib.Converter(book, figures or {}).blocks(paras), book.report


# --------------------------------------------------------------------------
# Styles
# --------------------------------------------------------------------------


def test_style_name_decodes_the_group_separator():
    assert ib.style_name("ParagraphStyle/Body Text%3aBody Text") == "Body Text:Body Text"
    assert ib.style_name("ParagraphStyle/$ID/NormalParagraphStyle") == "$ID/NormalParagraphStyle"
    assert ib.style_name(None) == ""


@pytest.mark.parametrize("settings,look", [
    ({}, ib.PLAIN),
    ({"FontStyle": "Italic"}, ITALIC),
    ({"FontStyle": "Semibold Italic"}, BOLD_ITALIC),
    ({"FontStyle": "Black"}, BOLD),
    ({"Capitalization": "SmallCaps"}, (False, False, True) + (False,) * 4),
    ({"Position": "OTSuperscript"}, (False,) * 3 + (True,) + (False,) * 3),
    ({"Underline": "true", "StrikeThru": "true"}, (False,) * 5 + (True, True)),
])
def test_look(settings, look):
    assert ib._look(settings) == look


def test_a_style_inherits_through_based_on(tmp_path):
    import xml.etree.ElementTree as ET
    root = ET.fromstring(styles_xml({
        "Body Text:Child": {"BasedOn": "Body Text:Abstract", "Underline": "true"},
        "Body Text:Loop A": {"BasedOn": "Body Text:Loop B", "Underline": "true"},
        "Body Text:Loop B": {"BasedOn": "Body Text:Loop A"},
    }))
    resolve = ib._resolver({el.get("Self"): el for el in root.iter("ParagraphStyle")})
    child = resolve(pid("Body Text:Child"))
    assert child["FontStyle"] == "Italic" and child["Underline"] == "true"
    # The list format is a property, not an attribute, and still inherited.
    assert resolve(pid("Body Text:Numbered List - Last"))["NumberingFormat"] == "a, b, c, d..."
    # A loop in the chain ends rather than recursing forever.
    assert resolve(pid("Body Text:Loop A")) == {"Underline": "true"}
    assert resolve("ParagraphStyle/Nowhere") == {}


# --------------------------------------------------------------------------
# Reading the package
# --------------------------------------------------------------------------


def test_read_book_sorts_the_stories(book_idml):
    book = ib.read_book(book_idml)
    assert book.meta["title_full"] == "Radical Things"
    assert book.meta["title_page"] == ["Radical Things", "The WAC Clearinghouse"]
    assert [p.text() for p in book.front][:2] == ["Perspectives on Writing",
                                                 "Series Editor: Pat Example"]
    assert len(book.front) == 5
    texts = [p.text() for p in book.body]
    # The contents, the running heads and a story set on no page are left out.
    assert "Contents" not in texts and "Radical Things" not in texts
    assert "On no page." not in texts
    assert texts[:5] == ["Part One. Openings", "Chapter 1. Starting Out", "Ana Author",
                         "Example State University", f"DOI: https://doi.org/{DOI_1}"]


def test_copyright_facts(book_idml):
    meta = ib.read_book(book_idml).meta
    assert meta["isbns"] == {"PDF": "978-1-64215-307-1", "ePub": "978-1-64215-308-8"}
    assert meta["doi"] == "10.37514/PER-B.2026.3071"
    assert meta["year"] == "2026"
    assert meta["rights"].startswith("© 2026 by Ana Author.")


def test_the_doi_goes_under_the_chapter_authors_and_is_reported(book_idml):
    book = ib.read_book(book_idml)
    doi = book.body[4]
    assert doi.role == "doi"
    assert any(f"DOI {DOI_1} given to “Chapter 1. Starting Out”" in r for r in book.report)
    # The contributors are back matter and get none, and the counts agree.
    assert not any("DOI lines for" in r for r in book.report)


def test_a_doi_count_that_does_not_match_is_reported(tmp_path):
    stories = [("ua", P("Body Text:DOI", "DOI: https://doi.org/10.1/a")),
               ("ub", P("Body Text:DOI", "DOI: https://doi.org/10.1/b")),
               ("uc", P("Headings:Chapter Title", "Chapter 1. Only")
                + P("Body Text:Body Text", "Text."))]
    book = ib.read_book(build_idml(tmp_path / "b.idml", stories))
    assert "2 DOI lines for 1 chapters: check the pairing above." in book.report
    assert [p.role for p in book.body] == ["chapter", "doi", "p"]


def test_runs_notes_links_and_tracked_changes(book_idml):
    book = ib.read_book(book_idml)
    p = next(p for p in book.body if p.text().startswith("We read"))
    assert p.text() == "We read Writing Across Contexts closely and visit the site, kept."
    runs = [x for x in p.items if isinstance(x, ib.Run)]
    assert next(r for r in runs if r.text == "Writing Across Contexts").look == ITALIC
    assert [r.href for r in runs if r.text == "the site"] == [SITE]
    notes = [x for x in p.items if isinstance(x, ib.Note)]
    assert len(notes) == 1
    # The note's number is InDesign's, so only the tab before the text is left.
    assert notes[0].paras[0].text() == "\t1 On March 4, 2026, we met."


def test_lists_keep_their_numbering_format(book_idml):
    book = ib.read_book(book_idml)
    first = next(p for p in book.body if p.text() == "First thing")
    assert first.numbering["NumberingFormat"] == "a, b, c, d..."
    assert ib._list_attrs(first) == [1, {"t": "LowerAlpha"}, {"t": "Period"}]


def test_pictures_carry_their_link_name_and_alt(book_idml):
    book = ib.read_book(book_idml)
    fig = next(p for p in book.body if p.role == "figure")
    pic = fig.items[0]
    assert isinstance(pic, ib.Picture)
    assert (pic.link, pic.alt, pic.ai, pic.artifact) == (
        "Figure 1-1.tif", "A map of the campus.", False, False)


def test_what_is_left_out_is_reported(book_idml):
    report = ib.read_book(book_idml).report
    assert any("anchored text frame in story ubody (story usidebar)" in r for r in report)
    assert "Paragraph style “Body Text:Mystery” (1) has no role; set as body text." in report


def test_stories_follow_the_spreads(tmp_path):
    stories = [("ua", P("Body Text:Body Text", "Alpha.")),
               ("ub", P("Body Text:Body Text", "Beta.")),
               ("uc", P("Body Text:Body Text", "Gamma."))]
    # Beta is on the first spread; Alpha threads across both and takes the
    # place of its first frame.
    path = build_idml(tmp_path / "b.idml", stories, spreads=[["ub", "ua"], ["uc", "ua"]])
    assert [p.text() for p in ib.read_book(path).body] == ["Beta.", "Alpha.", "Gamma."]


def test_frames_are_read_by_page_then_top_to_bottom(tmp_path):
    stories = [("ubody", P("Body Text:Body Text", "The chapter's text.")),
               ("utitle", P("Headings:Chapter Title", "Chapter 2. Second")),
               ("uleft", P("Body Text:Body Text", "The end of chapter 1."))]
    # The file lists the right-hand page's text frame before the title drawn
    # above it, and both before the left-hand page.
    spread = (page_xml("4", -432) + page_xml("5", 0)
              + frame_xml("ubody", 36, -100) + frame_xml("utitle", 36, -300)
              + frame_xml("uleft", -400, -300))
    book = ib.read_book(build_idml(tmp_path / "b.idml", stories, spreads=[spread]))
    assert [p.text() for p in book.body] == [
        "The end of chapter 1.", "Chapter 2. Second", "The chapter's text."]


def test_a_story_that_opens_with_a_page_break_starts_in_its_next_frame(tmp_path):
    stories = [("uch", P("Body Text:Body Text", C(inner="<Br/>", ParagraphBreakType="NextPage"),
                         br=False) + P("Body Text:Body Text", "Chapter 3 starts here.")),
               ("uend", P("Body Text:Body Text", "The end of chapter 2."))]
    # Chapter 3's thread starts in an empty frame on a left-hand page, beside
    # the end of chapter 2; its text starts on the next spread.
    spreads = [page_xml("6", -432) + page_xml("7", 0)
               + frame_xml("uch", -400, -300, "c1", nxt="c2") + frame_xml("uend", 36, -300),
               page_xml("8", -432) + frame_xml("uch", -400, -300, "c2", prev="c1")]
    book = ib.read_book(build_idml(tmp_path / "b.idml", stories, spreads=spreads))
    assert [p.text() for p in book.body] == ["The end of chapter 2.", "Chapter 3 starts here."]


def test_a_title_in_an_anchored_frame_is_read_in_place_as_one_heading(tmp_path):
    stories = [("ubody", P("Body Text:Body Text",
                           C(inner='<TextFrame Self="a1" ParentStory="utitle"/>'))
                + P("Body Text:Body Text", "The chapter's text.")),
               ("utitle", P("Headings:Chapter Title", "2 Starts, False Starts,")
                + P("Headings:Chapter Title", "and Getting Started"))]
    book = ib.read_book(build_idml(tmp_path / "b.idml", stories, spreads=[["ubody"]]))
    assert [(p.role, p.text()) for p in book.body] == [
        ("chapter", "2 Starts, False Starts, and Getting Started"), ("p", "The chapter's text.")]
    assert any("read where it is anchored" in r for r in book.report)


def test_the_front_matter_keeps_the_order_of_its_pages(tmp_path):
    stories = [("useries", P("Front Matter:Series Title", "Perspectives on Writing")),
               ("ucopy", P("Front Matter:Copyright Page", "© 2026 by Ana Author.")),
               ("udedic", P("Body Text:Body Text", "For Cheryl")),
               ("utoc", P("TOC:TOC Title", "Contents") + P("TOC:TOC Chapter", "Chapter 1\t1")),
               ("ubody", P("Headings:Chapter Title", "Chapter 1. One"))]
    book = ib.read_book(build_idml(tmp_path / "b.idml", stories))
    # The dedication (page v) follows the copyright page (iv); before, the
    # front matter no style names went before the series page.
    assert [p.text() for p in book.front] == [
        "Perspectives on Writing", "© 2026 by Ana Author.", "For Cheryl"]


def test_a_running_head_set_in_a_frame_of_its_own_is_left_out(tmp_path):
    stories = [("uch", P("Headings:Chapter Title", "Preface")
                + P("Body Text:Body Text", "Some words about the book.")),
               ("urh", P("Body Text:Body Text", "Preface")),
               ("upq", P("Body Text:Body Text", "A box that says something else."))]
    book = ib.read_book(build_idml(tmp_path / "b.idml", stories))
    assert [p.text() for p in book.body] == [
        "Preface", "Some words about the book.", "A box that says something else."]
    assert "“Preface”, a running head set in a frame of its own, was left out." in book.report


def _paged_book(tmp_path, half_title: bool = False) -> Path:
    """One story threaded across three one-page spreads, with a table set in
    a frame of its own on the second page, and with `half_title`, the
    book's title in another there."""
    host = (P("Body Text:Body Text", "Page one text runs here for a good long while.")
            + P("Body Text:Body Text", "A paragraph that starts on page one and runs on "
                                       "past the table onto page three.")
            + P("Body Text:Body Text", "Page three's next paragraph."))
    stories = [("uhost", host),
               ("utable", P("Body Text:Body Text", "Table 1. The box set on page two.")),
               ("udoi", P("Body Text:DOI", "DOI: https://doi.org/10.1/x.2.02"))]
    if half_title:
        stories.append(("uhalf", P("Front Matter:Book Title", "Radical Things")))
    spreads = [page_xml("1") + frame_xml("uhost", 36, -300, "h1", nxt="h2"),
               page_xml("2") + frame_xml("uhost", 36, -300, "h2", prev="h1", nxt="h3")
               + frame_xml("utable", 36, 0) + frame_xml("udoi", 36, 250)
               + (frame_xml("uhalf", 36, 200) if half_title else ""),
               page_xml("3") + frame_xml("uhost", 36, -300, "h3", prev="h2")]
    return build_idml(tmp_path / "b.idml", stories, spreads=spreads)


def test_a_frame_among_another_storys_pages_goes_where_it_prints(tmp_path):
    path = _paged_book(tmp_path)
    pages = [_start("1", "Page one text runs here for a good long while."),
             _start("2", "Table 1. The box set on page two."),
             _start("3", "onto page three. Page three's next paragraph.")]
    # Without the PDF, the table follows the whole of the text it sits in.
    assert [p.text()[:9] for p in ib.read_book(path).body] == [
        "Page one ", "A paragra", "Page thre", "Table 1. "]
    # A DOI line goes with its chapter, so it is not moved.
    pkg = ib.Package(path)
    assert pkg.floats(pkg.stories()) == {"utable": ("uhost", "2")}
    pieces = ib.place_floats(pkg.stories(), pkg.floats(pkg.stories()), pages, [])
    assert [(st.id, st.cont, len(st.paras)) for st in pieces] == [
        ("uhost", False, 1), ("utable", False, 1), ("uhost", True, 2), ("udoi", False, 1)]
    book = ib.read_book(path, pages=pages)
    # With it, the table goes before the paragraph that runs across its page,
    # so each page still starts after the one before.
    assert [p.text()[:9] for p in book.body] == [
        "Page one ", "Table 1. ", "A paragra", "Page thre"]
    assert ("“Table 1. The box set on page two.”, set in a frame of its own on page 2, "
            "moved into the text where that page prints it." in book.report)
    assert ib.place_pages(book.body, pages) == []
    assert [x.label for x in book.body[1].items if isinstance(x, ib.Marker)] == ["2"]


def test_a_frame_whose_page_is_not_found_stays_after_the_text(tmp_path):
    pages = [_start("1", "Words that are not in this book at all, anywhere."),
             _start("2", "Table 1. The box set on page two."),
             _start("3", "More words that are not in this book anywhere at all.")]
    book = ib.read_book(_paged_book(tmp_path), pages=pages)
    assert book.body[-1].text().startswith("Table 1.")
    assert ("Frame set among the pages of another story, on page 2, could not be placed "
            "in its text, so it follows that story." in book.report)
    # A frame whose text is left out anyway (a half-title) is not reported.
    path = _paged_book(tmp_path, half_title=True)
    pkg = ib.Package(path)
    assert set(pkg.floats(pkg.stories())) == {"utable", "uhalf"}
    book = ib.read_book(path, pages=pages)
    assert [r for r in book.report if "could not be placed" in r] == [
        "Frame set among the pages of another story, on page 2, could not be placed "
        "in its text, so it follows that story."]


def test_doi_lines_go_with_the_chapter_that_opens_on_their_page(tmp_path):
    stories = [("uch1", P("Headings:Chapter Title", "Chapter 1. One")
                + P("Body Text:Body Text", "Text of one.")),
               ("udoi1", P("Body Text:DOI", "DOI: https://doi.org/10.1/x.2.01")),
               ("uch2", P("Headings:Chapter Title", "Chapter 2. Two")
                + P("Body Text:Body Text", "Text of two.")),
               ("uch3", P("Headings:Chapter Title", "Chapter 3. Three")
                + P("Body Text:Body Text", "Text of three.")),
               ("udoi3", P("Body Text:DOI", "DOI: https://doi.org/10.1/x.2.03")),
               ("umdoi", P("Body Text:DOI", "DOI: https://doi.org/10.1/x.2.02"))]
    # Every opening page uses a master with a DOI frame. Chapters 1 and 3
    # override it with their own; chapter 2's page shows the master's.
    master = frame_xml("umdoi", 36, 250, "mdoi")
    spreads = [page_xml("1", 0, "um", "mdoi") + frame_xml("uch1", 36, -300)
               + frame_xml("udoi1", 36, 250, "d1"),
               page_xml("2", 0, "um") + frame_xml("uch2", 36, -300),
               page_xml("3", 0, "um", "mdoi") + frame_xml("uch3", 36, -300)
               + frame_xml("udoi3", 36, 250, "d3")]
    book = ib.read_book(build_idml(tmp_path / "b.idml", stories, spreads=spreads,
                                   masters={"um": master}))
    assert [p.text()[-4:] for p in book.body if p.role == "doi"] == ["2.01", "2.02", "2.03"]
    assert [book.body[i - 1].text() for i, p in enumerate(book.body) if p.role == "doi"] == [
        "Chapter 1. One", "Chapter 2. Two", "Chapter 3. Three"]
    assert "The DOI line on page 2 is set on its master page; read as that page's." in book.report
    assert ("DOI 10.1/x.2.02 given to “Chapter 2. Two”, the chapter that opens on its page."
            in book.report)


def test_tables_are_read(book_idml):
    book = ib.read_book(book_idml)
    anchor = next(p for p in book.body if ib._has_table(p))
    assert anchor.role == "table-note"
    table = next(x for x in anchor.items if isinstance(x, ib.Table))
    assert anchor.text() == "* Projects may overlap."
    assert (table.columns, table.header_rows, table.footer_rows, table.row_count) == (3, 0, 0, 4)
    assert table.widths == [150.0, 75.0, 75.0]
    grid = table.grid()
    assert [[c.col for c in row] for row in grid] == [[0, 1, 2], [0], [0, 1, 2], [0, 1, 2]]
    assert (grid[1][0].rows, grid[1][0].cols) == (1, 3)
    assert [q.role for q in grid[0][1].paras] == ["table-head"]
    # The empty corner cell keeps no paragraph; the last cell keeps two.
    assert grid[0][0].paras == [] and not grid[0][0].filled()
    assert [q.text() for q in grid[3][2].paras] == ["2", "or more"]
    # The cells are read where the table stands.
    texts = [q.text() for q in ib.walk_paras(book.body)]
    k = texts.index("* Projects may overlap.")
    assert texts[k + 1:k + 4] == ["A", "B", "Participation"]


@pytest.mark.parametrize("name,role", [
    ("Body Text:Body Text", "p"),
    ("Body:Body Text", "p"),
    ("Body Text List:Table Title", "table-title"),
    ("Body:Table Header", "table-head"),
    ("Body Text:Table Text - Bulleted", "ul"),
    ("Headings:Heading A", "head1"),
    ("Table Text", "p"),
    ("Body Text:Mystery", ""),
])
def test_role_of(name, role):
    assert ib.role_of(name) == role


@pytest.mark.parametrize("url,address", [
    ("https://example.org/x", "https://example.org/x"),
    ("www.example.org", "https://www.example.org"),
    ("mailto:someone%40example.org?subject=", "mailto:someone%40example.org?subject="),
    ("http://doi:10.1108/S1572-6304(2012)0000024014", ""),
    ("file:///C:/Books/x.pdf", ""),
    ("http://localhost/", ""),
])
def test_link_address(url, address):
    assert ib._link_address(url) == address


def test_a_link_that_goes_nowhere_keeps_its_text(tmp_path):
    stories = [("ua", P("Body Text:Body Text", "See ", link("hts1", "the chapter"), "."))]
    book = ib.read_book(build_idml(tmp_path / "b.idml", stories,
                                   links={"hts1": "http://doi:10.1108/x"}))
    assert [r.href for r in book.body[0].items] == [None, None, None]
    assert any("is not a valid address" in r for r in book.report)


# --------------------------------------------------------------------------
# Page starts
# --------------------------------------------------------------------------


def _pdf(path: Path, pages: list, labels=None) -> Path:
    """`pages` is content-stream bodies, one per page, drawn in Helvetica."""
    pikepdf = pytest.importorskip("pikepdf")
    from pikepdf import Array, Dictionary, Name

    pdf = pikepdf.new()
    font = pdf.make_indirect(Dictionary(Type=Name.Font, Subtype=Name.Type1,
                                        BaseFont=Name.Helvetica,
                                        Encoding=Name.WinAnsiEncoding))
    for content in pages:
        page = pikepdf.Page(Dictionary(
            Type=Name.Page, MediaBox=Array([0, 0, 612, 792]),
            Resources=Dictionary(Font=Dictionary(F1=font)),
            Contents=pdf.make_stream(content.encode("latin-1"))))
        pdf.pages.append(page)
    if labels is not None:
        pdf.Root.PageLabels = Dictionary(Nums=Array(labels))
    pdf.save(path)
    return path


def _line(text: str, y: int, artifact: bool = False) -> str:
    text = text.replace("(", r"\(").replace(")", r"\)")
    draw = f"BT /F1 11 Tf 72 {y} Td ({text}) Tj ET"
    return f"/Artifact BMC {draw} EMC\n" if artifact else f"/P <</MCID 0>> BDC {draw} EMC\n"


def test_page_labels(tmp_path):
    from pikepdf import Dictionary, Name, String
    import pikepdf

    path = _pdf(tmp_path / "l.pdf", [""] * 7, labels=[
        0, Dictionary(S=Name.r), 3, Dictionary(S=Name.D),
        5, Dictionary(S=Name.D, P=String("A-"), St=7)])
    with pikepdf.open(path) as pdf:
        assert ib._page_labels(pdf) == ["i", "ii", "iii", "1", "2", "A-7", "A-8"]
    path = _pdf(tmp_path / "n.pdf", [""] * 3)
    with pikepdf.open(path) as pdf:
        assert ib._page_labels(pdf) == ["1", "2", "3"]


@pytest.mark.parametrize("n,roman", [(1, "i"), (4, "iv"), (9, "ix"), (14, "xiv"),
                                     (40, "xl"), (1994, "mcmxciv")])
def test_roman(n, roman):
    assert ib._roman(n) == roman


def test_page_starts_read_the_page_and_not_its_furniture(tmp_path):
    from pikepdf import Dictionary, Name

    pages = [
        _line("Radical Things", 750, artifact=True)
        + _line("The first page of the book begins here and goes on.", 700)
        + _line("1", 40, artifact=True),
        _line("DOI: https://doi.org/10.1234/abc.1", 720)
        + _line("Chapter 2. The Next One", 690),
        _line("Radical Things", 700),
        "",
        # A DOI broken across two lines (WRAB 2023).
        _line("DOI: https://doi.org/", 720) + _line("10.1234/abc.3", 705)
        + _line("Chapter 3. Wrapped", 690),
    ]
    path = _pdf(tmp_path / "p.pdf", pages, labels=[0, Dictionary(S=Name.D)])
    starts = ib.page_starts(path, title="Radical Things")
    assert [s.label for s in starts] == ["1", "2", "3", "4", "5"]
    assert starts[4].probe == "chapter3wrapped"
    assert starts[0].probe == ib._alnum("The first page of the book begins here and goes on.")[:48]
    # The DOI goes and the title under it stays whole.
    assert starts[1].probe.startswith("chapter2thenextone")
    # A page that opens with the book's title is a title page.
    assert starts[2].blank and starts[3].blank


def test_find_start():
    text = ib._alnum("Introduction. First item text continues for a while longer still.")
    probe = ib._alnum("First item text continues for a while longer still.")
    assert ib._find_start(text, probe, 0, len(text)) == text.index("firstitem")
    # The page prints the list's letter, which the IDML numbers itself.
    assert ib._find_start(text, "a" + probe, 0, len(text)) == text.index("firstitem")
    # A note's number printed at the head of the page.
    assert ib._find_start(text, "3" + probe, 0, len(text)) == text.index("firstitem")
    assert ib._find_start(text, ib._alnum("Not in this book at all, anywhere."), 0, len(text)) == -1
    # Nor before where the search starts.
    assert ib._find_start(text, probe, text.index("item"), len(text)) == -1


def _start(label: str, text: str) -> ib.PageStart:
    probe = ib._alnum(text)[:48]
    return ib.PageStart(label, probe, not probe)


def test_place_pages():
    paras = [para("Body Text:Body Text", "The opening words of the book run on here."),
             para("Body Text:Body Text", "Then a sentence whose continuation turns the page."),
             para("Body Text:Body Text", "A last paragraph of the book.")]
    pages = [_start("Cover", ""),
             _start("1", "The opening words of the book"),
             _start("2", ""),
             _start("3", "ation turns the page. A last"),
             _start("4", "Words that are nowhere in the text at all"),
             _start("5", "A last paragraph of the book."),
             _start("6", ""),
             _start("7", "Back matter that is not in the IDML")]
    missed = ib.place_pages(paras, pages)
    # 7 is listed once, with the pages after the last one found, which are
    # marked at the end of the text so the page list still has them.
    assert missed == ["4", "6, 7 (after the last page found, so marked at the end)"]
    assert page_labels(convert(paras)[0]) == ["1", "2", "3", "4", "5", "6", "7"]
    assert [type(x).__name__ for x in paras[2].items][-2:] == ["Marker", "Marker"]
    assert [type(x).__name__ for x in paras[0].items] == ["Marker", "Run"]
    # A page that turns inside a word is marked at the next word, so the
    # marker never splits one.
    second = paras[1].items
    assert [x.text if isinstance(x, ib.Run) else x.label for x in second] == [
        "Then a sentence whose continuation ", "2", "3", "turns the page."]
    # A blank or missing page goes with the next page that is found.
    assert [x.label for x in paras[2].items if isinstance(x, ib.Marker)] == ["4", "5", "6", "7"]


def test_place_pages_knows_the_contents_running_heads_and_dois():
    body = [para("Headings:Chapter Title", "Preface"),
            para("Body Text:Body Text", "The preface opens."),
            para("Body Text:DOI", "DOI: https://doi.org/10.1/x.1"),
            para("Body Text:Body Text", "Its second paragraph goes on from here to the end."),
            para("Body Text:Body Text", "A third page opens with this sentence."),
            para("Headings:Chapter Title", "Chapter 1. First Things"),
            para("Body Text:Body Text", "Table 1. Frames compared across the pages of a book.")]
    body[2].role = "doi"
    caption = "Table 1. Frames compared across the pages of a book 3"
    contents = ib._alnum("Contents Preface ix Chapter 1. First Things 1 Tables " + caption)
    pages = [ib.PageStart("vii", ib._alnum("Contents Preface ix Chapter 1. First Things 1"),
                          False),
             # A list of tables whose second line is a caption in the text.
             ib.PageStart("viii", ib._alnum("Tables " + caption), False, ib._alnum(caption)),
             # The PDF drops the DOI line, which the IDML sets under the title.
             _start("ix", "Preface The preface opens. Its second paragraph goes on"),
             # A running head the PDF does not mark as one.
             ib.PageStart("x", ib._alnum("Preface A third page opens with this sentence."),
                          False, ib._alnum("A third page opens with this sentence.")),
             _start("1", "Chapter 1. First Things Table 1. Frames compared across")]
    listed = []
    assert ib.place_pages(body, pages, contents=contents, in_contents=listed) == []
    assert listed == ["vii", "viii"]
    marks = {x.label: k for k, p in enumerate(body) for x in p.items if isinstance(x, ib.Marker)}
    # The contents pages go with the next page found, the preface's.
    assert marks == {"vii": 0, "viii": 0, "ix": 0, "x": 4, "1": 5}


def test_printed_labels_follow_the_folios():
    labels = ["i", "ii", "iii", "iv", "v", "1", "2", "3"]
    pages = [[], ["A Title"], ["Contents", "Chapter 1 1", "ii"], ["Preface", "Words.", "iii"],
             ["iv", "Preface", "More words."], ["Chapter text.", "1"], ["More text.", "2"],
             ["1", "Chapter One", "3"]]
    report = []
    # A page before the book's first (a cover) puts the front matter one
    # ahead; the chapter's number over its title does not move the body.
    assert ib._printed_labels(pages, labels, report) == ["", "i", "ii", "iii", "iv", "1", "2", "3"]
    assert report == ["The PDF labels pages i–v 1 ahead of the numbers printed on them; the page "
                      "list gives the printed numbers. The PDF's own labels need the same fix."]
    report = []
    assert ib._printed_labels([["ii"], ["Words."], ["iv"]], ["i", "ii", "iii"], report) == [
        "i", "ii", "iii"]           # too few folios to go on
    assert report == []


def test_title_pages():
    pages = [_start("i", "Radical Things: A Book"), _start("ii", "Other words here at all.")]
    out = ib.title_pages(pages, "Radical Things: A Book")
    assert [(p.label, p.blank) for p in out] == [("i", True), ("ii", False)]
    assert ib.title_pages(pages, "") == pages


def test_place_pages_passes_over_notes():
    note = ib.Note([para("Body Text:Footnote Text", "Then text that begins the same way.")])
    paras = [para("Body Text:Body Text", "Text before.", note, " Then text that begins the same way.")]
    ib.place_pages(paras, [_start("1", "Then text that begins the same way.")])
    items = paras[0].items
    assert isinstance(items[1], ib.Note)
    assert [x.label for x in items if isinstance(x, ib.Marker)] == ["1"]
    assert items.index(next(x for x in items if isinstance(x, ib.Marker))) > 1


# --------------------------------------------------------------------------
# Inline text
# --------------------------------------------------------------------------


def test_emphasis_is_what_differs_from_the_paragraph():
    # A roman word in an italic paragraph is the emphasised one.
    inl = ib._styled("Moby-Dick", ib.PLAIN, ITALIC)
    assert inl == [{"t": "Emph", "c": [{"t": "Str", "c": "Moby-Dick"}]}]
    assert ib._styled("plain", ITALIC, ITALIC) == [{"t": "Str", "c": "plain"}]
    # Bold in a bold style is the style's.
    assert ib._styled("word", BOLD, BOLD) == [{"t": "Str", "c": "word"}]
    sup = ib._styled("2", (False,) * 3 + (True,) + (False,) * 3, ib.PLAIN)
    assert sup == [{"t": "Superscript", "c": [{"t": "Str", "c": "2"}]}]
    assert ib._styled(" two\u2028lines ", ib.PLAIN, ib.PLAIN) == [
        {"t": "Space"}, {"t": "Str", "c": "two"}, {"t": "LineBreak"},
        {"t": "Str", "c": "lines"}, {"t": "Space"}]


def test_runs_that_look_alike_are_one_word_and_links_wrap_theirs():
    conv = ib.Converter(ib.Book({}, [], [], []), {})
    items = [ib.Run("trans"), ib.Run("fer, see "), ib.Run("the ", href=SITE),
             ib.Run("site", ITALIC, SITE), ib.Run(". "), ib.Marker("12"), ib.Run(" More.  ")]
    inl = ib._Inlines(conv, ib.PLAIN)(items)
    assert inl[0] == {"t": "Str", "c": "transfer,"}
    links = of_type(inl, "Link")
    assert len(links) == 1 and links[0]["c"][2] == [SITE, ""]
    assert words(links[0]) == "the site"
    assert page_labels(inl) == ["12"]
    assert " ".join(words(inl).split()) == "transfer, see the site. More."
    assert inl[-1]["t"] == "Str"


def test_a_link_set_on_no_text_is_dropped():
    # Inclusive STEM sets two links on a space alone, which print does not
    # show; on screen they would be links a reader could not name.
    book = ib.Book({}, [], [], [])
    conv = ib.Converter(book, {})
    items = [ib.Run("[archived]."), ib.Run(" ", href=SITE), ib.Run("tinyurl", href="https://tinyurl.com/x")]
    inl = ib._Inlines(conv, ib.PLAIN)(items)
    assert [x["c"][2][0] for x in of_type(inl, "Link")] == ["https://tinyurl.com/x"]
    assert words(inl) == "[archived]. tinyurl"
    assert book.report == [f"A link to “{SITE}” is set on no text; dropped."]


def test_trim():
    S, SP, LB = {"t": "Str", "c": "a"}, {"t": "Space"}, {"t": "LineBreak"}
    assert ib._trim([SP, S, SP, SP, LB, SP, S, SP, LB]) == [S, LB, S]


def test_marker_html():
    assert ib._marker_html("xii") == ('<span id="page-xii" role="doc-pagebreak" '
                                      'epub:type="pagebreak" aria-label="xii"></span>')
    odd = ib._marker_html('A "1"')
    assert 'id="page-A-1-"' in odd and 'aria-label="A &quot;1&quot;"' in odd


@pytest.mark.parametrize("numbering,attrs", [
    ({}, [1, "Decimal", "Period"]),
    ({"NumberingFormat": "A, B, C, D..."}, [1, "UpperAlpha", "Period"]),
    ({"NumberingFormat": "i, ii, iii, iv...", "NumberingExpression": "(^1)^t"},
     [1, "LowerRoman", "TwoParens"]),
    ({"NumberingExpression": "^1)^t", "NumberingContinue": "false", "NumberingStartAt": "4"},
     [4, "Decimal", "OneParen"]),
    # A start that is not a restart is the list carrying on: Pandoc starts at 1.
    ({"NumberingStartAt": "4"}, [1, "Decimal", "Period"]),
])
def test_list_attrs(numbering, attrs):
    p = para("Body Text:Numbered List - First", "x", numbering=numbering)
    start, style, delim = ib._list_attrs(p)
    assert [start, style["t"], delim["t"]] == attrs


# --------------------------------------------------------------------------
# Blocks
# --------------------------------------------------------------------------


def test_outline_levels():
    paras = [para("Headings:Section Title", "Part One", base=BOLD),
             para("Headings:Chapter Title", "Chapter 1", base=BOLD),
             para("Headings:Heading A", "A head", base=BOLD),
             para("Headings:Heading B", "B head", base=BOLD_ITALIC),
             para("Headings:Chapter Title", "Chapter 2", base=BOLD),
             para("Headings:Chapter Title", "Contributors", base=BOLD),
             para("Headings:Heading A", "Ana Author", base=BOLD)]
    blocks, _ = convert(paras)
    heads = [(b["c"][0], words(b["c"][2]), b["c"][1][1]) for b in blocks]
    assert heads == [(1, "Part One", ["part"]), (2, "Chapter 1", ["chapter"]),
                     (3, "A head", []), (4, "B head", []), (2, "Chapter 2", ["chapter"]),
                     (1, "Contributors", ["chapter"]), (2, "Ana Author", [])]
    # The style's own bold and italic are not markup in the outline.
    assert not of_type(blocks, "Strong") and not of_type(blocks, "Emph")


def test_a_heading_keeps_only_a_change_of_slant():
    p = para("Headings:Chapter Title", ib.Run("On Reading the Novel ", BOLD),
             ib.Run("Moby-Dick", BOLD_ITALIC), base=BOLD)
    head = convert([p])[0][0]
    assert not of_type(head, "Strong")
    assert [words(e) for e in of_type(head, "Emph")] == ["Moby-Dick"]
    assert words(head["c"][2]) == "On Reading the Novel Moby-Dick"


def test_a_page_that_starts_on_a_heading_is_marked_after_it():
    p = para("Headings:Chapter Title", ib.Marker("7"), "Chapter\u2028 3.  The   Title", base=BOLD)
    blocks, _ = convert([p])
    assert blocks[0]["t"] == "Header" and not of_type(blocks[0], "RawInline")
    assert words(blocks[0]["c"][2]) == "Chapter 3. The Title"
    assert blocks[1]["t"] == "Para" and page_labels(blocks[1]) == ["7"]


def test_authors_abstract_and_keywords():
    paras = [para("Body Text:Author Name", "Ana Author"),
             para("Body Text:Author Affiliation", "Example State University"),
             para("Body Text:Author Name", "Bo Writer"),
             para("Body Text:Author Affiliation - Interior", "Another College"),
             para("Body Text:Abstract", "We ask ", ib.Run("what", ib.PLAIN), " moves here.",
                  base=ITALIC),
             para("Body Text:Abstract", "Keywords: transfer", base=ITALIC)]
    blocks, _ = convert(paras)
    authors = divs(blocks, "chapter-authors")[0]
    assert [words(p) for p in authors["c"][1]] == ["Ana Author\nExample State University",
                                                   "Bo Writer\nAnother College"]
    abstract = divs(blocks, "abstract")[0]
    assert abstract["c"][0][2] == [["role", "doc-abstract"]]
    # The roman word in the italic abstract is the emphasised one.
    assert [words(e) for e in of_type(abstract, "Emph")] == ["what"]
    keywords = divs(blocks, "keywords")[0]
    assert keywords["c"][0][2] == [] and words(keywords) == "Keywords: transfer"


def test_grouped_blocks():
    paras = [para("Body Text:Block Quote - First", "One."),
             para("Body Text:Block Quote - Internal", "Two."),
             para("Body Text:Block Quote - Last", "Three."),
             para("Body Text:Block Quote - Single Paragraph", "Alone."),
             para("Body Text:Bulleted List - First", "Dot one"),
             para("Body Text:Bulleted List - Last", "Dot two"),
             para("Body Text:Reference/Works Cited List", "Author, A. (2020)."),
             para("Works Cited List", "Writer, B. (2021)."),
             para("Body Text:Epigraph Text", "A saying."),
             para("Body Text:Epigraph Source", "Somebody"),
             para("Body Text:Syllabus First", "Week 1"),
             para("Body Text:Syllabus", "Week 2")]
    blocks, _ = convert(paras)
    assert [b["t"] for b in blocks] == ["BlockQuote", "BlockQuote", "BulletList", "Div",
                                        "Div", "Div"]
    assert [len(b["c"]) for b in blocks[:2]] == [3, 1]
    assert len(blocks[2]["c"]) == 2
    assert len(divs(blocks, "references")[0]["c"][1]) == 2
    epigraph = divs(blocks, "epigraph")[0]
    assert words(divs(epigraph, "epigraph-source")) == "Somebody"
    assert len(divs(blocks, "syllabus")[0]["c"][1]) == 2


def test_text_messages():
    paras = [para("Body Text:Text Message Name", ib.Marker("29"), "Student"),
             para("Body Text:Text Message Left", "Can I have an extension?"),
             para("Body Text:Text Message Right First", "Sure. When"),
             para("Body Text:Text Message Right", "do you need it?"),
             para("Body Text:Text Message Left", "Friday?")]
    blocks, report = convert(paras)
    exchange = divs(blocks, "text-messages")[0]
    msgs = exchange["c"][1]
    assert [m["c"][0][1] for m in msgs] == [["message", "received"], ["message", "sent"],
                                            ["message", "received"]]
    # Heard as "Student: Can I…" and "Me: Sure…"; the colon and the label
    # are hidden on screen, where the bubbles' sides say it.
    assert [words(m) for m in msgs] == ["Student: Can I have an extension?",
                                        "Me: Sure. When do you need it?",
                                        "Student: Friday?"]
    hidden = [words(s) for s in of_type(exchange, "Span") if "visually-hidden" in s["c"][0][1]]
    assert hidden == [":", "Me:", ":"]
    # The page that starts on the sender's name is marked in the message.
    assert page_labels(msgs[0]) == ["29"]
    assert any("reads “Me:” to a screen reader" in r for r in report)


def test_a_typed_note_number_is_dropped_and_reported():
    note = ib.Note([para("Body Text:Footnote Text", "\t7 On March 4, 2026, we met.")])
    blocks, report = convert([para("Body Text:Body Text", "Text.", note)])
    body = of_type(blocks, "Note")[0]["c"]
    assert words(body) == "On March 4, 2026, we met."
    assert any("Dropped the number “7”" in r for r in report)
    note = ib.Note([para("Body Text:Footnote Text", "\tSee page 7 for more.")])
    blocks, report = convert([para("Body Text:Body Text", "Text.", note)])
    assert words(of_type(blocks, "Note")[0]["c"]) == "See page 7 for more." and not report


def test_figure():
    pic = ib.Picture("Figure 2-1.tif", "A map of the campus.", False, False, "r1")
    paras = [para("Body Text:Figure", ib.Marker("40"), pic),
             para("Body Text:Figure Caption", "Figure 2.1. The ", ib.Run("campus", ITALIC), ".")]
    blocks, report = convert(paras, {"Figure 2-1.tif": "assets/figure-2-1.jpg"})
    assert page_labels(blocks[0]) == ["40"]
    image = of_type(blocks, "Image")[0]
    (fid, _, kv), caption, (src, _) = image["c"]
    assert (fid, kv, src) == ("figure-2-1", [["fig-alt", "A map of the campus."]],
                              "assets/figure-2-1.jpg")
    assert words(caption) == "Figure 2.1. The campus."
    assert len(blocks) == 2 and not report


def test_figure_problems_are_reported():
    paras = [para("Body Text:Figure", ib.Picture("Figure 3-1.tif", "", False, False, "r1")),
             para("Body Text:Figure", ib.Picture("Figure 3-2.tif", "A chart.", True, False, "r2")),
             para("Body Text:Body Text", "Text", ib.Picture("logo.ai", "", False, True, "r3"),
                  ib.Picture("stray.png", "", False, False, "r4"))]
    blocks, report = convert(paras, {"Figure 3-2.tif": "assets/figure-3-2.png"})
    images = of_type(blocks, "Image")
    assert images[0]["c"][2][0] == "assets/missing.png" and images[0]["c"][0][2] == []
    assert report == [
        "No image file for Figure 3-1.tif.",
        "Figure 3-1.tif has no alt text.",
        "Figure 3-2.tif's alt text was generated by InDesign: check it.",
        "A picture (stray.png) in a Body Text:Body Text paragraph was left out.",
    ]


def test_a_picture_in_its_own_caption_is_a_figure():
    # Writing Pathways anchors each picture in its caption paragraph.
    pic = ib.Picture("Table 6-1.tif", "Bar chart of values.", False, False, "r1")
    paras = [para("Body Text List:Figure Caption", pic, "Figure 6.1. Percentage of students"),
             para("Body Text List:Body Text", "The issue of greatest concern.")]
    blocks, report = convert(paras, {"Table 6-1.tif": "assets/figure-6-1.png"})
    image = of_type(blocks, "Image")[0]
    assert image["c"][0][0] == "figure-6-1" and image["c"][2][0] == "assets/figure-6-1.png"
    assert words(image["c"][1]) == "Figure 6.1. Percentage of students"
    assert not divs(blocks, "caption") and report == []


def test_a_picture_no_branch_places_is_reported():
    pic = ib.Picture("chart.png", "A chart.", False, False, "r1")
    book = ib.Book({}, [], [para("Body Text:Table Title", "Table 2.1. Rates", pic)], [])
    ib.to_ast(book, {}, [1, 23, 1])
    assert "A picture (chart.png) in a Body Text:Table Title paragraph was left out." in book.report


def test_front_matter_gets_a_hidden_heading(book_idml):
    book = ib.read_book(book_idml)
    ast = ib.to_ast(book, {}, [1, 23, 1])
    head = ast["blocks"][0]
    assert head["t"] == "Header" and head["c"][0] == 1
    assert head["c"][1][1] == ["front-matter-heading", "visually-hidden"]
    assert words(head["c"][2]) == ib.FRONT_HEADING
    front = ast["blocks"][1]
    assert front["c"][0][1] == ["front-matter"]
    assert [d["c"][0][1][0] for d in front["c"][1]] == [
        "series-title", "series-editor", "copyright", "copyright", "copyright"]


def test_front_matter_yaml_types_a_subtitle():
    book = ib.Book({}, [], [], [])
    import yaml
    fm = yaml.safe_load(ib._front_matter_yaml(book, {"title": "T", "subtitle": "S"}).strip("-\n"))
    assert fm["title"] == [{"type": "main", "text": "T"}, {"type": "subtitle", "text": "S"}]
    assert "subtitle" not in fm
    fm = yaml.safe_load(ib._front_matter_yaml(book, {"title": "T"}).strip("-\n"))
    assert fm["title"] == "T"


# --------------------------------------------------------------------------
# Tables
# --------------------------------------------------------------------------

TH = "Body Text:Table Header"
TD = "Body Text:Table Text"


def tcell(row: int, col: int, *texts: str, style: str = TD, cols: int = 1,
          cell_style: str = "$ID/[None]") -> ib.Cell:
    return ib.Cell(row, col, 1, cols, [para(style, t) for t in texts if t], cell_style)


def trow(r: int, *texts: str, heads: int = 0) -> list:
    """A row of single cells; the first `heads` set in the header style."""
    return [tcell(r, k, t, style=TH if k < heads else TD) for k, t in enumerate(texts)]


def mk_table(rows: list, head: int = 0, widths: list = None) -> ib.Table:
    ncols = max(sum(c.cols for c in r) for r in rows)
    return ib.Table("t1", ncols, head, 0, len(rows), widths or [], [c for r in rows for c in r])


def convert_table(t: ib.Table, caption: str = "Table 3.1. Things", *after: ib.Para):
    paras = ([para("Body Text:Table Title", caption)] if caption else []) + \
        [para("Body Text:Body Text", t)] + list(after)
    blocks, report = convert(paras)
    div = divs(blocks, "table")[0]
    return blocks, div, of_type(div, "Table")[0], report


def head_rows(table: dict) -> int:
    return len(table["c"][3][1])


def test_a_table_with_its_caption_and_widths():
    t = mk_table([trow(0, "Name", "Count", heads=2), trow(1, "Alpha", "3")], widths=[150, 50])
    blocks, div, table, report = convert_table(t)
    assert div["c"][0][2] == [["widths", "0.750 0.250"]]
    assert table["c"][0][0] == "table-3-1"
    assert words(table["c"][1][1]) == "Table 3.1. Things"
    assert head_rows(table) == 1
    # A cell of one paragraph is plain text in the table, not a paragraph.
    body = table["c"][4][0][3]
    assert body[0][1][0][4] == [{"t": "Plain", "c": [{"t": "Str", "c": "Alpha"}]}]
    assert report == ["Table “Table 3.1. Things”: the first row is set in a header style "
                      "but not made a header row in InDesign; made a header row."]


def test_header_rows_set_in_indesign_are_kept():
    t = mk_table([trow(0, "Name", "Count"), trow(1, "Alpha", "3")], head=1)
    _, _, table, report = convert_table(t)
    assert head_rows(table) == 1 and report == []


def test_a_header_count_past_the_rows_set_as_headers_is_cut_back():
    # TPC's Table 9.1 sets nine header rows; only the first is set as one.
    t = mk_table([trow(0, "Journal", "Audience", heads=2)] +
                 [trow(r, f"Journal {r}", "teachers") for r in range(1, 10)], head=9)
    _, _, table, report = convert_table(t)
    assert head_rows(table) == 1
    assert report == ["Table “Table 3.1. Things”: InDesign sets 9 header rows but only "
                      "the first 1 are set as headers; kept 1."]


def test_a_table_with_no_header_is_reported():
    t = mk_table([trow(0, "Alpha", "3"), trow(1, "Beta", "4")])
    _, div, table, report = convert_table(t)
    assert head_rows(table) == 0
    assert report == ["Table “Table 3.1. Things” has no header row: check whether its "
                      "first row or column should be one."]


def test_a_first_row_set_bold_by_hand_is_a_header_row():
    # Long's tables: every cell in Table Text, the first row set semibold.
    def row(r, *texts, bold=False):
        return [ib.Cell(r, k, 1, 1, [para(TD, ib.Run(x, BOLD if bold else ib.PLAIN))], "$ID/[None]")
                for k, x in enumerate(texts)]
    t = mk_table([row(0, "Literacy Scholar/s", "Metaphor", bold=True),
                  row(1, "Shirley Brice Heath", "an impromptu street theater")])
    _, _, table, report = convert_table(t)
    assert head_rows(table) == 1
    assert report == ["Table “Table 3.1. Things”: the first row is set bold, apart from the rows "
                      "under it, but not made a header row in InDesign; made a header row."]
    # A table bold throughout has nothing set apart.
    t = mk_table([row(0, "A", "B", bold=True), row(1, "C", "D", bold=True)])
    _, _, table, report = convert_table(t)
    assert head_rows(table) == 0 and "has no header row" in report[0]


def test_a_first_column_set_as_headers_heads_the_rows():
    # Pretty Girl's participant tables: a header row and a header column.
    t = mk_table([[tcell(0, 0, ""), tcell(0, 1, "Eva", style=TH), tcell(0, 2, "Min", style=TH)],
                  trow(1, "Generation", "2nd", "1st", heads=1),
                  trow(2, "Age", "22", "24", heads=1)])
    _, div, table, report = convert_table(t)
    assert head_rows(table) == 1
    assert ["row-heads", "1"] in div["c"][0][2]
    # WRAB's Table 6.5 has the header column and no header row: not a fault.
    t = mk_table([trow(0, "Language", "L1", "L2", heads=1), trow(1, "Time", "1:16", "1:13", heads=1)])
    _, div, table, report = convert_table(t)
    assert head_rows(table) == 0 and ["row-heads", "1"] in div["c"][0][2] and report == []


def test_a_row_across_the_table_heads_the_rows_under_it():
    t = mk_table([trow(0, "", "A", "B", heads=3),
                  [tcell(1, 0, "Participation", style=TH, cols=3)],
                  trow(2, "Weekly reflections", "13+", "11"),
                  [tcell(3, 0, "Projects", style=TH, cols=3)],
                  trow(4, "Late projects", "1", "2")])
    _, div, table, _ = convert_table(t)
    assert head_rows(table) == 1
    spans = [words(x) for x in of_type(table, "Span") if "table-section" in x["c"][0][1]]
    assert spans == ["Participation", "Projects"]
    # For the EPUB: each section row heads a body of its own, and every
    # header cell says what it heads.
    ib.epub_tables([div])
    head, bodies = table["c"][3], table["c"][4]
    assert [cell[0][2] for cell in head[1][0][1]] == [[["scope", "col"]]] * 3
    assert [(words(b[2]), len(b[3])) for b in bodies] == [("Participation", 1), ("Projects", 1)]
    assert bodies[0][2][0][1][0][0][2] == [["scope", "rowgroup"]]
    assert not of_type(table, "Span")
    assert [spec[1] for spec in table["c"][2]] == [{"t": "ColWidthDefault"}] * 3


def test_epub_tables_widths_and_row_heads():
    t = mk_table([[tcell(0, 0, ""), tcell(0, 1, "Eva", style=TH)],
                  trow(1, "Age", "22", heads=1)], widths=[100, 300])
    _, div, table, _ = convert_table(t)
    ib.epub_tables([div])
    assert [spec[1] for spec in table["c"][2]] == [{"t": "ColWidth", "c": 0.25},
                                                   {"t": "ColWidth", "c": 0.75}]
    body = table["c"][4][0]
    assert body[1] == 1
    assert body[3][0][1][0][0][2] == [["scope", "row"]] and body[3][0][1][1][0][2] == []


def test_a_title_reaches_past_a_lead_in_line():
    t = mk_table([trow(0, "Score", "Descriptor", heads=2), trow(1, "0", "Fails")])
    paras = [para("Body Text:Table Title", "Table 8.3. Descriptors"),
             para("Body Text:Body Text", "Schematic structure: the stages."),
             para("Body Text:Body Text", t),
             para("Body Text:Table Title", "Table 8.4. Lost"),
             para("Headings:Heading A", "Results")]
    blocks, report = convert(paras)
    assert blocks[0]["t"] == "Para" and words(blocks[0]) == "Schematic structure: the stages."
    assert words(of_type(blocks[1], "Table")[0]["c"][1][1]) == "Table 8.3. Descriptors"
    assert "A table title with no table after it: “Table 8.4. Lost”." in report


def test_table_ids_stay_unique():
    t1 = mk_table([trow(0, "A", "B", heads=2), trow(1, "1", "2")])
    t2 = mk_table([trow(0, "A", "B", heads=2), trow(1, "3", "4")])
    paras = [para("Body Text:Table Title", "Table 1. One"), para("Body Text:Body Text", t1),
             para("Body Text:Table Title", "Table 1. Again"), para("Body Text:Body Text", t2)]
    blocks, _ = convert(paras)
    assert [t["c"][0][0] for t in of_type(blocks, "Table")] == ["table-1", "table-1-2"]


def test_text_beside_a_table():
    t = mk_table([trow(0, "A", heads=1), trow(1, "1")])
    note = para("Body Text:Table Notes", t, "* A note set in the table's paragraph.")
    blocks, _ = convert([note, para("Body Text:Table Notes", "Source: us.")])
    assert [words(x) for x in divs(blocks, "table-notes")[0]["c"][1]] == [
        "* A note set in the table's paragraph.", "Source: us."]
    body = para("Body Text:Body Text", "Fill out the table.", t, "Then go on.")
    blocks, _ = convert([body])
    assert [b["t"] for b in blocks] == ["Para", "Div", "Para"]
    assert words(blocks[2]) == "Then go on."


def test_pages_are_found_in_tables_and_past_repeated_headers():
    rows = [trow(0, "Language proficiency", "Mean words", heads=2)] + \
        [trow(r, f"Level {r} learners", f"{r * 111} words per text") for r in range(1, 9)]
    t = mk_table(rows, head=1)
    paras = [para("Body Text:Body Text", "The results are in the table below, as follows."),
             para("Body Text:Body Text", t),
             para("Body Text:Body Text", "After the table the discussion resumes.")]
    pages = [_start("1", "The results are in the table below"),
             # The table goes on to the next page and repeats its header row.
             _start("2", "Language proficiency Mean words Level 5 learners 555 words per text"),
             _start("3", "After the table the discussion resumes.")]
    assert ib.place_pages(paras, pages) == []
    cell = t.grid()[5][0].paras[0]
    assert isinstance(cell.items[0], ib.Marker) and cell.items[0].label == "2"
    assert page_labels(convert(paras)[0]) == ["1", "2", "3"]


def test_running_heads_left_in_the_text_are_found():
    # Long's PDF marks no artifacts: each page starts with its running head.
    labels = ["2", "3", "4", "5", "6", "7", "8", "9", "12"]
    pages = [["Elenore Long2", "the work of the"],
             ["3", "1 Introduction and Overview", "Over the past"],       # a chapter opens
             ["Elenore Long4", "porting the literacies"],
             ["Introduction and Overview5", "Among the questions"],
             ["Elenore Long6", "vein, Jeffery Grabill"],
             ["Introduction and Overview7", "sponsorship"],
             ["8 students took part, and", "the rest"],                   # body text
             ["Introduction and Overview9", "and classrooms"],
             ["12", "Introduction and Overview12"]]                       # a folio alone
    assert ib._running_heads(pages, labels) == {0, 1, 2, 3, 4, 5, 7, 8}
    # A PDF that marks them has none left.
    assert ib._running_heads([["the work of the"], ["Over the past"]], ["2", "3"]) == set()


def test_pages_are_found_where_accents_are_combined():
    # "Barré" with its accent as a combining character, as InDesign keeps
    # some imported text; the PDF's text has the letter whole.
    paras = [para("Body Text:Body Text", "Text before the references."),
             para("Headings:Heading A", "References"),
             para("Body Text:Reference/Works Cited List", "Barre\u0301-de Miniac, C. (2015).")]
    pages = [_start("1", "Text before the references."),
             _start("2", "References Barr\u00e9-de Miniac, C. (2015).")]
    assert ib.place_pages(paras, pages) == []


# --------------------------------------------------------------------------
# Figures from the PDF
# --------------------------------------------------------------------------


def _figure_pdf(path: Path, figures: list) -> Path:
    """One page per figure: its image, then its caption under it.
    `figures` is (caption, width, height, RGB bytes or None)."""
    pikepdf = pytest.importorskip("pikepdf")
    from pikepdf import Array, Dictionary, Name

    pdf = pikepdf.new()
    font = pdf.make_indirect(Dictionary(Type=Name.Font, Subtype=Name.Type1,
                                        BaseFont=Name.Helvetica,
                                        Encoding=Name.WinAnsiEncoding))
    for caption, w, h, data in figures:
        xobjects = Dictionary()
        content = ""
        if data is not None:
            image = pdf.make_stream(data)
            image.Type, image.Subtype = Name.XObject, Name.Image
            image.Width, image.Height = w, h
            image.ColorSpace, image.BitsPerComponent = Name.DeviceRGB, 8
            xobjects.Im0 = image
            content += "q 200 0 0 200 72 450 cm /Im0 Do Q\n"
        content += _line("As the next figure shows, Figure 9.9 is not a caption.", 700)
        content += _line(caption, 420)
        pdf.pages.append(pikepdf.Page(Dictionary(
            Type=Name.Page, MediaBox=Array([0, 0, 612, 792]),
            Resources=Dictionary(Font=Dictionary(F1=font), XObject=xobjects),
            Contents=pdf.make_stream(content.encode("latin-1")))))
    pdf.save(path)
    return path


def _figure_idml(path: Path, captions: list, in_caption: bool = False) -> Path:
    """Each figure a picture and its caption: the picture in a paragraph of
    its own, or anchored in the caption, as Writing Pathways sets them."""
    def fig(k, cap):
        pic = picture(f"Figure 1-{k}.tif", alt=f"Figure {k}.", self_id=f"r{k}")
        if in_caption:
            return P("Body Text:Figure Caption", pic, cap)
        return P("Body Text:Figure", pic) + P("Body Text:Figure Caption", cap)
    return build_idml(path, [("ua", "".join(fig(k, cap) for k, cap in enumerate(captions, 1)))])


def test_figures_from_pdf(tmp_path):
    pytest.importorskip("PIL")
    from PIL import Image

    flat = bytes([200, 30, 30]) * 32 + bytes([30, 30, 200]) * 32       # 8 x 8, two colours
    rng = random.Random(0)
    noise = bytes(rng.randrange(256) for _ in range(80 * 80 * 3))       # a photograph
    caps = ["Figure 1.1. Two colours.", "Figure 1.2: Noise."]
    pdf = _figure_pdf(tmp_path / "f.pdf", [(caps[0], 8, 8, flat), (caps[1], 80, 80, noise)])
    idml = _figure_idml(tmp_path / "f.idml", caps)
    out = tmp_path / "assets"
    result = ib.figures_from_pdf(pdf, idml, out)
    # Flat drawings keep their edges as PNG; photographs go to JPEG.
    assert result == {"Figure 1-1.tif": "assets/figure-1-1.png",
                      "Figure 1-2.tif": "assets/figure-1-2.jpg"}
    with Image.open(out / "figure-1-1.png") as im:
        assert im.mode == "RGB" and im.size == (8, 8)
        assert im.getpixel((0, 0)) == (200, 30, 30) and im.getpixel((7, 7)) == (30, 30, 200)
    with Image.open(out / "figure-1-2.jpg") as im:
        assert im.size == (80, 80)


def test_figures_from_pdf_with_pictures_in_their_captions(tmp_path):
    pytest.importorskip("PIL")
    caps = ["Figure 6.1. Values.", "Figure 6.2. Issues."]
    pdf = _figure_pdf(tmp_path / "f.pdf", [(c, 4, 4, bytes([9, 9, 9]) * 16) for c in caps])
    idml = _figure_idml(tmp_path / "f.idml", caps, in_caption=True)
    assert ib.figures_from_pdf(pdf, idml, tmp_path / "assets") == {
        "Figure 1-1.tif": "assets/figure-6-1.png", "Figure 1-2.tif": "assets/figure-6-2.png"}


def test_a_figure_with_no_image_on_its_page_is_an_error(tmp_path):
    pytest.importorskip("PIL")
    caps = ["Figure 1.1. Two colours.", "Figure 1.2. Missing."]
    pdf = _figure_pdf(tmp_path / "f.pdf", [(caps[0], 1, 1, bytes(3)), (caps[1], 0, 0, None)])
    idml = _figure_idml(tmp_path / "f.idml", caps)
    with pytest.raises(ValueError, match=r"No image on the page that prints Figure 1\.2 "
                                         r"\(Figure 1-2\.tif\)"):
        ib.figures_from_pdf(pdf, idml, tmp_path / "assets")


# --------------------------------------------------------------------------
# Markdown and EPUB, through Pandoc
# --------------------------------------------------------------------------

PAGES = [_start("Cover", ""),
         _start("i", "Perspectives on Writing Series Editor"),
         _start("ii", "© 2026 by Ana Author. This book"),
         _start("iii", ""),
         _start("1", "Part One. Openings Chapter 1. Starting Out"),
         _start("2", "Background We read Writing Across Contexts"),
         _start("3", "Student Can I have an extension?"),
         _start("4", "Late projects 1 2 or more * Projects may overlap."),
         _start("5", "Contributors Ana Author teaches.")]

META = {"title": "Radical Things", "subtitle": "A Test Book", "lang": "en-US",
        "creator": [{"role": "edt", "text": "Ana Author"}],
        "identifier": [{"scheme": "ISBN-13", "text": "978-1-64215-308-8"}],
        "page-source": "urn:isbn:9781642153071"}


@pytest.fixture
def book_dir(tmp_path, book_idml, monkeypatch) -> Path:
    from PIL import Image

    monkeypatch.setattr(ib, "page_starts", lambda pdf, title="", report=None: PAGES)
    out = tmp_path / "out"
    (out / "assets").mkdir(parents=True)
    Image.new("RGB", (8, 8), (30, 90, 160)).save(out / "assets" / "figure-1-1.png")
    report = ib.to_markdown(book_idml, out, META, {"Figure 1-1.tif": "assets/figure-1-1.png"},
                            pdf=tmp_path / "book.pdf")
    assert "Pages not found in the text, so marked at the next page that was: " not in " ".join(report)
    return out


@needs_pandoc
def test_to_markdown(book_dir):
    raw = (book_dir / "book.md").read_bytes()
    assert b"\r" not in raw                      # LF only, whatever the platform
    md = raw.decode("utf-8")
    assert md.startswith("---\ntitle:\n- type: main\n  text: Radical Things\n- type: subtitle\n")
    assert re.findall(r'aria-label="([^"]+)"', md) == ["i", "ii", "iii", "1", "2", "3", "4", "5"]
    # The table: a grid table in a div that keeps the print's widths, with
    # its section row marked and its notes beside it.
    assert '::: {.table widths="0.500 0.250 0.250"}' in md
    assert "[Participation]{.table-section}" in md
    assert ": Table 1.1. Minimum Expectations {#table-1-1}" in md
    assert re.search(r"::: table-notes\n\\\* Projects may overlap\.\n\nSource: the authors\.\n:::", md)
    assert '{#figure-1-1 fig-alt="A map of the campus."}' in md
    assert "(assets/figure-1-1.png)" in md
    assert f"[the site]({SITE})" in md
    assert "struck" not in md
    facts = (book_dir / "idml-facts.yaml").read_text(encoding="utf-8")
    assert "978-1-64215-307-1" in facts


@needs_pandoc
@needs_pandoc
def test_a_blank_form_stays_a_table(tmp_path):
    # TPC's Table 9.2: a header row over empty rows, a form to fill in. As a
    # simple table its empty rows end it, and it reads back as paragraphs.
    head = [TC("Body Text:Table Header", h) for h in ("Citation", "Notes")]
    blank = [TC("Body Text:Table Text", ""), TC("Body Text:Table Text", "")]
    stories = [("ua", P("Body Text:Table Title", "Table 9.2. Synthesis Matrix")
                + P("Body Text:Body Text", table_xml([head, blank, blank], head=1)))]
    idml = build_idml(tmp_path / "b.idml", stories)
    ib.to_markdown(idml, tmp_path / "out", {"title": "T"}, {})
    md = (tmp_path / "out" / "book.md").read_text(encoding="utf-8")
    back = json.loads(subprocess.run([ib.PANDOC, "-f", "markdown", "-t", "json"],
                                     input=md.encode("utf-8"), capture_output=True).stdout)
    tables = of_type(back["blocks"], "Table")
    assert len(tables) == 1 and len(tables[0]["c"][4][0][3]) == 2     # both empty rows


def test_a_page_marker_lost_on_the_way_is_an_error(tmp_path, book_idml, monkeypatch):
    monkeypatch.setattr(ib, "page_starts", lambda pdf, title="", report=None: PAGES)
    real = ib.to_ast

    def drop_pages(book, figures, api):
        ast = real(book, figures, api)
        ast["blocks"] = [b for b in ast["blocks"] if not of_type(b, "RawInline")]
        return ast
    monkeypatch.setattr(ib, "to_ast", drop_pages)
    with pytest.raises(ValueError, match="Page markers lost on the way to Markdown"):
        ib.to_markdown(book_idml, tmp_path / "out", META, {}, pdf=tmp_path / "book.pdf")


@needs_pandoc
def test_build_epub(book_dir, tmp_path):
    css = tmp_path / "book.css"
    css.write_text(".visually-hidden { position: absolute; }\n", encoding="utf-8")
    epub = tmp_path / "book.epub"
    ib.build_epub(book_dir, epub, css)
    with zipfile.ZipFile(epub) as z:
        first = z.infolist()[0]
        assert first.filename == "mimetype" and first.compress_type == zipfile.ZIP_STORED
        names = z.namelist()
        opf = z.read(next(n for n in names if n.endswith(".opf"))).decode("utf-8")
        nav = z.read(next(n for n in names if n.endswith("nav.xhtml"))).decode("utf-8")
        pages = {n: z.read(n).decode("utf-8") for n in names if n.endswith(".xhtml")}
    page_list = re.search(r'<nav epub:type="page-list".*?</nav>', nav, re.S).group(0)
    entries = re.findall(r'<a href="([^"#]+)#(page-[^"]+)">([^<]+)</a>', page_list)
    assert [label for _, _, label in entries] == ["i", "ii", "iii", "1", "2", "3", "4", "5"]
    for href, pid_, _ in entries:
        target = next(n for n in pages if n.endswith(href))
        assert f'id="{pid_}"' in pages[target]
    assert '<dc:source id="print-source">urn:isbn:9781642153071</dc:source>' in opf
    assert '<meta property="pageBreakSource">urn:isbn:9781642153071</meta>' in opf
    assert '<meta property="schema:accessibilityFeature">printPageNumbers</meta>' in opf
    assert '<meta property="schema:accessibilityFeature">pageNavigation</meta>' in opf
    assert "Page numbers follow the print and PDF editions." in opf
    assert "A Test Book" in opf and ">subtitle<" in opf
    assert 'alt="A map of the campus."' in "".join(pages.values())
    xhtml = "".join(pages.values())
    table = re.search(r"<table id=\"table-1-1\">.*?</table>", xhtml, re.S).group(0)
    assert "<caption>Table 1.1. Minimum Expectations</caption>" in table
    assert re.search(r'<col style="width: 50%" />', table)
    assert re.search(r'<th[^>]*scope="col"[^>]*>A</th>', table)
    # The empty corner is a data cell: a header with no text names nothing.
    assert re.search(r"<thead>\s*<tr[^>]*>\s*<td[^>]*></td>", table)
    assert not re.search(r"<th[^>]*>\s*</th>", xhtml)
    assert re.search(r'<tbody>\s*<tr>\s*<th[^>]*colspan="3"[^>]*>Participation</th>', table) \
        and 'scope="rowgroup"' in table
    # The page that starts in the table is marked in its cell.
    assert re.search(r'<td[^>]*><span id="page-4"[^>]*></span>Late projects</td>', table)

    epubcheck = os.environ.get("EPUBCHECK_PATH")
    if epubcheck and Path(epubcheck).exists() and shutil.which("java"):
        res = subprocess.run(["java", "-jar", epubcheck, str(epub)], capture_output=True,
                             text=True, encoding="utf-8", errors="replace")
        assert res.returncode == 0, res.stdout + res.stderr


# --------------------------------------------------------------------------
# Roles: the house template's variants, and templates of their own
# --------------------------------------------------------------------------


def bare(style: str, role: str, text: str, base=ib.PLAIN) -> ib.Para:
    """A paragraph in a style that sets no bullet or number of its own, as
    in the older templates, with its role given."""
    return ib.Para(style, role, base, [ib.Run(text, base)], "u1", {})


def test_a_book_map_names_roles_the_house_map_does_not():
    roles = {"Text": "p", "Section Heading": "head1", "Headings:A Head": "head1"}
    assert ib.role_of("Section Heading", roles) == "head1"
    assert ib.role_of("Headings:A Head", roles) == "head1"
    assert ib.role_of("Headings:Heading A", roles) == "head1"      # the house map still holds
    assert ib.role_of("Mystery", roles) == ""
    # The book's map comes first.
    assert ib.role_of("Headings:Heading A", {"Headings:Heading A": "head2"}) == "head2"


def test_a_book_map_with_a_role_that_does_not_exist_is_refused(tmp_path):
    path = build_idml(tmp_path / "b.idml", [("ua", P("Text", "Hello."))], styles={"Text": {}})
    with pytest.raises(ValueError, match="Unknown roles in the book's role map: Heading 1"):
        ib.Package(path, {"Text": "Heading 1"})


def test_book_roles_come_from_the_book_or_a_shared_file(tmp_path):
    (tmp_path / "roles").mkdir()
    (tmp_path / "roles" / "early.yaml").write_text("Text: p\nSection Heading: head1\n",
                                                   encoding="utf-8")
    assert ib.book_roles({"roles": "roles/early.yaml"}, tmp_path) == {
        "Text": "p", "Section Heading": "head1"}
    assert ib.book_roles({"roles": {"Text": "p"}}, tmp_path) == {"Text": "p"}
    assert ib.book_roles({}, tmp_path) == {}


def test_quoted_paragraphs_run_on_to_the_last_one():
    blocks, _ = convert([para("Block Quote - Initial Paragraphs", "First."),
                         para("Block Quote - Initial Paragraphs", "Second."),
                         para("Block Quote", "Last."),
                         para("Body Text:Body Text", "After."),
                         para("Block Quote", "Alone.")])
    assert [b["t"] for b in blocks] == ["BlockQuote", "Para", "BlockQuote"]
    assert [words(q) for q in blocks[0]["c"]] == ["First.", "Second.", "Last."]


def test_a_second_level_item_is_a_list_inside_the_item_above():
    blocks, _ = convert([para("Bulleted List - First Line", "One"),
                         para("Bulleted List Level 2", "One a"),
                         para("Bulleted List Level 2", "One b"),
                         para("Bulleted List - Last Line", "Two"),
                         para("Numbered List Level 2", "Two a"),
                         para("Numbered List Level 2", "Two b")])
    assert [b["t"] for b in blocks] == ["BulletList"]
    one, two = blocks[0]["c"]
    assert one[1]["t"] == "BulletList" and [words(i) for i in one[1]["c"]] == ["One a", "One b"]
    assert two[1]["t"] == "OrderedList" and two[1]["c"][0][0] == 1


def test_list_numbers_go_on_where_print_goes_on():
    # InDesign counts on through a paragraph between items of a story, and
    # starts again where the paragraph says so.
    blocks, _ = convert([para("Numbered List - First Line", "One"),
                         para("Numbered List - Last Line", "Two"),
                         para("Body Text:Body Text", "A word between."),
                         para("Numbered List - Last Line", "Three"),
                         para("Body Text:Body Text", "Another list."),
                         para("Numbered List - First Line", "One again",
                              numbering={"NumberingContinue": "false"}),
                         para("Numbered List - Last Line", "Two again")])
    lists = of_type(blocks, "OrderedList")
    assert [(l["c"][0][0], len(l["c"][1])) for l in lists] == [(1, 2), (3, 1), (1, 2)]


def test_a_restart_at_the_next_number_is_the_same_list():
    blocks, _ = convert([para("Numbered List - First Line", "a thing"),
                         para("Numbered List - Last Line", "b thing",
                              numbering={"NumberingContinue": "false", "NumberingStartAt": "2"})])
    assert [b["t"] for b in blocks] == ["OrderedList"] and len(blocks[0]["c"][1]) == 2


def test_bullets_and_numbers_typed_into_the_text_are_taken_from_it():
    paras = [bare("Bulleted List", "ul", "•\tOne"), bare("Bulleted List", "ul", "• Two"),
             bare("Numbered List", "ol", "3) Three"), bare("Numbered List", "ol", "4) Four"),
             bare("Numbered List", "ol", "A step with no number.")]
    book = ib.Book({}, [], paras, [])
    conv = ib.Converter(book, {})
    blocks = conv.blocks(paras)
    assert [b["t"] for b in blocks] == ["BulletList", "OrderedList", "Para"]
    assert [words(i) for i in blocks[0]["c"]] == ["One", "Two"]
    assert blocks[1]["c"][0] == [3, {"t": "Decimal"}, {"t": "OneParen"}]
    assert [words(i) for i in blocks[1]["c"][1]] == ["Three", "Four"]
    assert words(blocks[2]) == "A step with no number."
    assert conv.plain_list == {"Numbered List": 1}


def test_a_list_paragraph_print_sets_with_no_mark_is_reported():
    book = ib.Book({}, [], [bare("Bulleted List", "ul", "Just words.")], [])
    ib.to_ast(book, {}, [1, 23])
    assert ("1 paragraph in the list style “Bulleted List” has no bullet or number in "
            "print; kept as a paragraph.") in book.report


def test_chapter_numbers_section_breaks_and_index_entries():
    blocks, _ = convert([bare("Chapter Number", "chapter-number", "3", BOLD),
                         para("Headings:Chapter Title", "Basic Writing", base=BOLD),
                         para("Body Text:Body Text", "Text."),
                         para("Separator", "* * *"),
                         para("Body Text:Body Text", "More."),
                         bare("Index", "index", "access, 12"),
                         bare("Index", "index", "audience, 40")])
    head = blocks[0]
    assert head["t"] == "Header" and head["c"][1][1] == ["chapter"]
    assert head["c"][2][0] == {"t": "Span", "c": [["", ["chapter-number"], []],
                                                  [{"t": "Str", "c": "3"}]]}
    assert words(head) == "3 Basic Writing"
    assert [b["t"] for b in blocks[1:]] == ["Para", "HorizontalRule", "Para", "Div"]
    assert blocks[-1]["c"][0][1] == ["index"] and len(blocks[-1]["c"][1]) == 2


def test_a_caption_that_names_a_table_is_its_title():
    t = mk_table([trow(0, "Head", "Other", heads=2), trow(1, "a", "b")], head=1)
    blocks, _ = convert([bare("Caption Text", "caption", "Table 1. Things"),
                         para("Body Text:Body Text", t)])
    assert [b["t"] for b in blocks] == ["Div"]
    assert words(of_type(blocks, "Table")[0]["c"][1]) == "Table 1. Things"


def test_small_capitals_and_back_matter_after_the_parts():
    sc = (False, True, True) + (False,) * 4
    blocks, _ = convert([para("Headings:Section Title", "Part One", base=BOLD),
                         para("Headings:Chapter Title", "Chapter 1", base=BOLD),
                         bare("Section Heading", "head1", "works cited", sc),
                         para("Headings:Chapter Title", "References", base=BOLD)])
    assert [(h["c"][0], h["c"][1][1]) for h in of_type(blocks, "Header")] == [
        (1, ["part"]), (2, ["chapter"]), (3, ["smallcaps"]), (1, ["chapter"])]


def test_front_matter_no_style_names_is_what_comes_before_the_contents(tmp_path):
    styles = {n: {} for n in ("Text", "Title", "Contents Text", "Contents Heading",
                              "Chapter Titles")}
    stories = [("ua", P("Title", "Design Matters: A Book") + P("Text", "Edited by Someone")),
               ("ub", P("Text", "A Series Name") + P("Text", "Series editor, Someone")),
               ("uc", P("Text", "Copyright © 2010 Someone.")),
               ("ud", P("Contents Heading", "Contents") + P("Contents Text", "1 Starting\t1")),
               ("ue", P("Contents Heading", "Tables") + P("Contents Text", "Table 1. Things\t4")),
               ("uf", P("Title", "Design Matters")),
               ("ug", P("Chapter Titles", "1 Starting") + P("Text", "Body."))]
    path = build_idml(tmp_path / "b.idml", stories, styles=styles)
    book = ib.read_book(path, {"Text": "p", "Chapter Titles": "chapter"}, "Design Matters: A Book")
    assert [p.text() for p in book.front] == [
        "A Series Name", "Series editor, Someone", "Copyright © 2010 Someone."]
    assert [p.text() for p in book.body] == ["1 Starting", "Body."]
    # With no printed contents, nothing is taken for front matter.
    path = build_idml(tmp_path / "c.idml", [stories[2], stories[6]], styles=styles)
    book = ib.read_book(path, {"Text": "p", "Chapter Titles": "chapter"})
    assert [p.text() for p in book.body] == ["Copyright © 2010 Someone.", "1 Starting", "Body."]


def test_a_title_page_and_series_heading_in_house_styles(tmp_path):
    stories = [("ua", P("Front Matter:Book Title", "A Book")
                + P("Front Matter:Press Info", "The WAC Clearinghouse")),
               ("ub", P("Front Matter:Front Matter Headings", "Perspectives on Writing")
                + P("Front Matter:Series Editor", "Series Editor, Someone")),
               ("uc", P("Headings:Chapter Title", "Chapter 1. Starting")
                + P("Body Text:Body Text", "Body."))]
    book = ib.read_book(build_idml(tmp_path / "b.idml", stories))
    assert book.meta["title_page"] == ["A Book", "The WAC Clearinghouse"]
    assert [p.text() for p in book.front] == ["Perspectives on Writing", "Series Editor, Someone"]
    assert not any("has no role" in r for r in book.report)


def test_a_named_list_counts_apart_from_the_default_one(tmp_path):
    # MENA: two endnotes in a list of their own, then the appendix's
    # questions in InDesign's default list, which print numbers from 1.
    styles = {"Body Text:Endnotes Text": {
                  "BulletsAndNumberingListType": "NumberedList",
                  "AppliedNumberingList": "NumberingList/Word Imported List 1"},
              "Body Text:Numbered List - First Line": {
                  "BulletsAndNumberingListType": "NumberedList"}}
    stories = [("ua", P("Body Text:Endnotes Text", "A note.", NumberingContinue="false")
                + P("Body Text:Endnotes Text", "Another note.")
                + P("Body Text:Body Text", "Appendix.")
                + P("Body Text:Numbered List - First Line", "A question?"))]
    book = ib.read_book(build_idml(tmp_path / "b.idml", stories, styles=styles))
    assert book.body[0].numbering["AppliedNumberingList"] == "NumberingList/Word Imported List 1"
    blocks = ib.Converter(book, {}).blocks(book.body)
    assert [(l["c"][0][0], len(l["c"][1])) for l in of_type(blocks, "OrderedList")] == [
        (1, 2), (1, 1)]


def test_body_text_numbered_by_hand_is_a_list_item(tmp_path):
    # MENA's focus-group questions: the first in a list style, the rest in
    # Body Text with numbering switched on, numbered 1, 2, 3 in print.
    styles = {"Body Text:Numbered List - No Indent": {"BulletsAndNumberingListType": "NumberedList"}}
    stories = [("ua", P("Body Text:Numbered List - No Indent", "First?", NumberingContinue="false")
                + P("Body Text:Body Text", "Second?", BulletsAndNumberingListType="NumberedList")
                + P("Body Text:Body Text", "Third?", BulletsAndNumberingListType="NumberedList")
                + P("Body Text:Body Text", "After."))]
    book = ib.read_book(build_idml(tmp_path / "b.idml", stories, styles=styles))
    assert [p.role for p in book.body] == ["ol", "ol", "ol", "p"]
    assert ("2 paragraphs in the body style “Body Text:Body Text” are numbered or bulleted "
            "in print; made list items.") in book.report
    blocks = ib.Converter(book, {}).blocks(book.body)
    assert [b["t"] for b in blocks] == ["OrderedList", "Para"]
    assert [words(i) for i in blocks[0]["c"][1]] == ["First?", "Second?", "Third?"]


# --------------------------------------------------------------------------
# Tables of an older make: sub-rows stacked in one row, captions under the
# table, notes in a frame of their own
# --------------------------------------------------------------------------

SUP = (False,) * 3 + (True,) + (False,) * 3
BODY = "Body Text:Body Text"


def line(text: str, indent: float = 0, base=ib.PLAIN) -> ib.Para:
    return replace(para(TD, ib.Run(text, base)), indent=indent)


def stacked(r: int, labels: list, *columns: list) -> list:
    """A row as Design Discourse sets one: its labels stacked in the first
    cell, each column's figures stacked beside them."""
    return [ib.Cell(r, 0, 1, 1, list(labels), "$ID/[None]")] + [
        ib.Cell(r, k, 1, 1, [para(TD, x) for x in col], "$ID/[None]")
        for k, col in enumerate(columns, 1)]


def marked_head(*names: str) -> list:
    """A header row whose cells after the first carry note marks: "#R¹"."""
    cells = [tcell(0, 0, names[0], style=TH)]
    for k, name in enumerate(names[1:], 1):
        cells.append(ib.Cell(0, k, 1, 1, [para(TH, name, ib.Run(str(k), SUP))], "$ID/[None]"))
    return cells


def stacked_table() -> ib.Table:
    return mk_table([trow(0, "course category", "#R", "%R", heads=3),
                     stacked(1, [line("Other Writing", base=BOLD), line("Composition\t\t\t", 20),
                                 line("Introductory Service Course", 40), line("Other\t", 40),
                                 line("Creative Writing\tOther\t\t", 20)],
                             ["18", "12", "10", "1", "0", "2"],
                             ["29%", "19%", "16%", "2%", "0%", "3%"]),
                     stacked(2, [line("Editing", base=BOLD), line("Grammar", 20)],
                             ["28", "8"], ["45%", "13%"])], head=1)


def test_sub_rows_stacked_in_one_row_become_rows_of_their_own():
    # The labels' paragraphs do not agree with the figures (a tab sets
    # "Other" on a line of its own), so the labels are cut at their tabs.
    new, levels, split = ib.unstack(stacked_table())
    assert split == 2 and new.row_count == 9
    grid = new.grid()
    assert [ib._clean(r[0].paras[0].text()) for r in grid] == [
        "course category", "Other Writing", "Composition", "Introductory Service Course",
        "Other", "Creative Writing", "Other", "Editing", "Grammar"]
    assert [ib._clean(r[2].paras[0].text()) for r in grid[1:]] == [
        "29%", "19%", "16%", "2%", "0%", "3%", "45%", "13%"]
    assert [levels.get(r) for r in range(9)] == [None, 1, 2, 3, 3, 2, 2, 1, 2]


def test_a_page_start_on_a_line_of_tabs_goes_with_the_next_line():
    labels = [line("Editing", base=BOLD),
              replace(para(TD, "\t", ib.Marker("163")), indent=20), line("Grammar", 20)]
    new, _, split = ib.unstack(mk_table([trow(0, "Course", "#R", heads=2),
                                         stacked(1, labels, ["28", "8"])], head=1))
    grid = new.grid()
    assert split == 1 and [x.label for x in grid[2][0].paras[0].items
                           if isinstance(x, ib.Marker)] == ["163"]


def test_lines_of_text_side_by_side_are_not_sub_rows():
    # Design Discourse's Figure 2a sets two curricula side by side.
    t = mk_table([trow(0, "English", "Writing", heads=2),
                  stacked(1, [line("Six English electives"), line("(excludes writing courses)")],
                          ["One English elective", "(excludes writing courses)"])], head=1)
    assert ib.unstack(t) == (t, {}, 0)


def test_stacked_sub_rows_in_the_epub():
    _, div, table, report = convert_table(stacked_table())
    assert report[0].endswith("2 rows stack their sub-rows as lines in each cell; made one row "
                              "per line (3 rows became 9), with the indents as levels.")
    assert ["row-heads", "1"] in div["c"][0][2]
    ib.epub_tables([div])
    tid, bodies = table["c"][0][0], table["c"][4]
    assert tid == "table-3-1" and "levelled" in table["c"][0][1]
    # A body for each category, its first row heading the group.
    assert [len(b[3]) for b in bodies] == [6, 2]
    rows = [row for b in bodies for row in b[3]]
    labels = [row[1][0] for row in rows]
    assert [c[0][1] for c in labels] == [["level-1"], ["level-2"], ["level-3"], ["level-3"],
                                         ["level-2"], ["level-2"], ["level-1"], ["level-2"]]
    assert [dict(c[0][2])["scope"] for c in labels] == [
        "rowgroup", "row", "row", "row", "row", "row", "rowgroup", "row"]
    # "Other" under "Composition" is heard with it and with its category,
    # not as the category's own "Other".
    other = rows[3]
    assert words(other[1][0][4]) == "Other"
    assert dict(other[1][1][0][2])["headers"] == (
        f"{tid}-col-1-2 {tid}-row-1 {tid}-row-2 {tid}-row-4")
    assert dict(other[1][0][0][2])["headers"] == f"{tid}-col-1-1 {tid}-row-1 {tid}-row-2"
    assert dict(rows[5][1][1][0][2])["headers"] == f"{tid}-col-1-2 {tid}-row-1 {tid}-row-6"
    assert [c[0][0] for c in table["c"][3][1][0][1]] == [f"{tid}-col-1-{k}" for k in (1, 2, 3)]
    assert not [s for s in of_type(table, "Span") if any(
        c.startswith("table-level") for c in s["c"][0][1])]


@needs_pandoc
def test_stacked_sub_rows_reach_the_epub(tmp_path):
    _, div, _, _ = convert_table(stacked_table())
    doc = {"pandoc-api-version": ib._pandoc_api(), "meta": {}, "blocks": [div]}
    md = tmp_path / "t.md"
    subprocess.run([ib.PANDOC, "-f", "json", "-t", "markdown-smart-simple_tables-multiline_tables",
                    "-o", str(md)], input=json.dumps(doc).encode("utf-8"), check=True)
    back = json.loads(subprocess.run([ib.PANDOC, str(md), "-f", "markdown-smart", "-t", "json"],
                                     capture_output=True, check=True).stdout)
    ib.epub_tables(back["blocks"])
    html_out = subprocess.run([ib.PANDOC, "-f", "json", "-t", "html"],
                              input=json.dumps(back).encode("utf-8"),
                              capture_output=True, check=True).stdout.decode("utf-8")
    assert html_out.count("<tbody>") == 2
    assert ('<th id="table-3-1-row-4" class="level-3" '
            'headers="table-3-1-col-1-1 table-3-1-row-1 table-3-1-row-2" scope="row">Other</th>'
            in re.sub(r"\s+", " ", html_out))


def test_a_caption_set_under_its_table_and_the_notes_around_it():
    t = mk_table([marked_head("Course", "#R"), trow(1, "Editing", "28")], head=1)
    paras = [para(BODY, t),
             para(BODY, "* indicates a new course"),
             para(BODY, "table 1: the data"),
             para(BODY, ib.Run("1", SUP), " The number requiring one."),
             para(BODY, "After.")]
    blocks, report = convert(paras)
    assert [b["t"] for b in blocks] == ["Div", "Para"]
    table = of_type(blocks[0], "Table")[0]
    assert words(table["c"][1][1]) == "table 1: the data" and table["c"][0][0] == "table-1"
    assert [words(x) for x in divs(blocks[0], "table-notes")[0]["c"][1]] == [
        "* indicates a new course", "1 The number requiring one."]
    assert "Table “table 1: the data”: its caption is set under it; made its caption." in report


def test_a_caption_between_two_tables_goes_where_the_book_sets_them():
    t1 = mk_table([trow(0, "A", "B", heads=2), trow(1, "1", "2")], head=1)
    t2 = mk_table([trow(0, "C", "D", heads=2), trow(1, "3", "4")], head=1)
    # Design Discourse: each caption under its table.
    blocks, _ = convert([para(BODY, t1), para(BODY, "figure 2a: one"),
                         para(BODY, t2), para(BODY, "figure 2b: two")])
    assert [words(t["c"][1][1]) for t in of_type(blocks, "Table")] == [
        "figure 2a: one", "figure 2b: two"]
    # A line naming the table after it, which has no caption under it, is
    # not the first table's.
    blocks, _ = convert([para(BODY, t1), para(BODY, "Table 2. Next"),
                         para(BODY, t2), para(BODY, "More text.")])
    assert [t["c"][1][1] for t in of_type(blocks, "Table")] == [[], []]


def test_notes_in_a_frame_of_their_own_move_under_their_table():
    t = mk_table([marked_head("Course", "#R", "#E"), trow(1, "Editing", "28", "27")], head=1)

    def at(story, *items):
        return replace(para(BODY, *items), story=story)

    body = [at("ua", t), at("ua", "table 1: the data"), at("ua", ib.Run("2", SUP), " Electives."),
            at("ub", "Next chapter."), at("uc", ib.Run("1", SUP), " Required.")]
    report: list = []
    out = ib._gather_notes(body, report)
    assert [q.text() for q in out] == ["", "1 Required.", "table 1: the data", "2 Electives.",
                                       "Next chapter."]
    assert report == ["Note 1 to a table, set in a frame of its own, moved under it."]


def test_a_line_print_sets_where_a_table_runs_on_is_left_out(tmp_path):
    stories = [("ua", P(BODY, "Text.")), ("ub", P(BODY, "(more)"))]
    book = ib.read_book(build_idml(tmp_path / "b.idml", stories))
    assert [p.text() for p in book.body] == ["Text."]
    assert ("“(more)”, which print sets where a table runs on to the next page, was left out."
            in book.report)
