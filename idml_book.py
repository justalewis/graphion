"""A book's IDML, made into Graphion Markdown and an accessible EPUB.

The WAC Clearinghouse sends its books as IDML exported from the InDesign
files they were printed from. The text, the paragraph and character styles,
the footnotes, the links and the alt text somebody wrote in InDesign are all
in the package; what is not in it is the composed page, so nothing here can
know where a line or a page broke. The pages come from the PDF of record
instead (`page_starts`), which is also the edition readers cite.

Three steps, each one a function and a subcommand:

    figures  the interior pictures, taken from the PDF until the linked
             originals arrive, converted to RGB (`figures_from_pdf`)
    md       IDML -> `book.md`, Pandoc Markdown in Graphion's dialect, with
             a page-break marker wherever a printed page starts (`to_markdown`)
    epub     `book.md` -> EPUB 3 through Pandoc with Graphion's figure and
             accessibility filters and the tables restored, then the page
             list, the print source and the accessibility metadata written
             into the package (`build_epub`)

`book.md` is the canonical source the way `article.md` is for an article:
the EPUB is always built from it, so an edit made there is an edit to the
book, and a rebuilt EPUB never drifts from the file somebody corrected.

Paragraph styles are read by name through `ROLES`, which holds the house
template's names (142 of the series' books share them), and then by the
name without its group (`LEAF_ROLES`), since the series file the same
styles under "Body:", "Body Text:" or "Body Text List:". A style neither
names is set as body text and reported, never dropped.

Tables become Pandoc grid tables, which keep spanned cells and cells of
several paragraphs. What a grid table cannot say rides on the `table` div
around it, and `epub_tables` gives it back before the EPUB is written: the
print's column widths, a header column, and rows that head the rows under
them (marked `table-section`). Header rows are InDesign's, corrected from
the Table Header style where the two disagree, and every correction is
reported (`Converter.table`).
"""
from __future__ import annotations

import argparse
from collections import Counter
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import urllib.parse
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import yaml

HERE = Path(__file__).resolve().parent
PANDOC = os.environ.get("PANDOC_PATH", "pandoc")

# --------------------------------------------------------------------------
# Styles
# --------------------------------------------------------------------------

# The house template's paragraph styles, by what they are for.
ROLES = {
    "Headings:Section Title": "part",
    "Headings:Chapter Title": "chapter",
    "Headings:Heading A": "head1",
    "Headings:Heading B": "head2",
    "Headings:Heading C": "head3",
    "Headings:Heading D": "head4",
    "Body Text:Body Text": "p",
    "Body Text:Body Text No Indent": "p",
    "Body Text:Author Name": "author",
    "Body Text:Author Affiliation": "affiliation",
    "Body Text:Author Affiliation - Interior": "affiliation",
    "Body Text:Abstract": "abstract",
    "Body Text:Block Quote - Single Paragraph": "quote-only",
    "Body Text:Block Quote - First": "quote-first",
    "Body Text:Block Quote - Internal": "quote",
    "Body Text:Block Quote - Last": "quote",
    "Body Text:Numbered List - First": "ol-first",
    "Body Text:Numbered List - Interior": "ol",
    "Body Text:Numbered List - Last": "ol",
    "Body Text:Bulleted List - First": "ul-first",
    "Body Text:Bulleted List - Interior": "ul",
    "Body Text:Bulleted List - Last": "ul",
    "Body Text:Reference/Works Cited List": "ref",
    "Works Cited List": "ref",
    "Body Text:Figure": "figure",
    "Body Text:Figure Caption": "caption",
    "Body Text:Epigraph Text": "epigraph",
    "Body Text:Epigraph Source": "epigraph-source",
    "Body Text:Text Message Name": "sms-name",
    "Body Text:Text Message Left": "sms-left",
    "Body Text:Text Message Right First": "sms-right-first",
    "Body Text:Text Message Right": "sms-right",
    "Body Text:Syllabus First": "syllabus-first",
    "Body Text:Syllabus": "syllabus",
    "Body Text:Footnote Text": "note",
}

# The series' templates share these names but file them in different groups
# ("Body:" in ATD, "Body Text:" in IE, "Body Text List:" in Practices and
# TPC), so a style the table does not name is read by its name alone.
LEAF_ROLES = {name.rsplit(":", 1)[-1]: role for name, role in ROLES.items()}
LEAF_ROLES.update({
    "Table Title": "table-title",
    "Table Header": "table-head",
    "Table Text": "p",
    "Table Text - Bulleted": "ul",
    "Table Text Numbered": "ol",
    "Table Notes": "table-note",
    # The house template's other names for its quotes and lists. A quote
    # set in "Initial Paragraphs" goes on into the next paragraph; "Block
    # Quote" is a quote's last paragraph, or all of a one-paragraph quote.
    "Block Quote": "quote-only",
    "Block Quote - Initial Paragraphs": "quote-open",
    "Bulleted List - First Line": "ul-first",
    "Bulleted List - Last Line": "ul",
    "Numbered List - First Line": "ol-first",
    "Numbered List - Last Line": "ol",
    "Numbered List - No Indent": "ol",
    "Block Quote Numbered": "ol",
    "Bulleted List Level 2": "ul2",
    "Bulleted List - 2nd Level": "ul2",
    "Numbered List Level 2": "ol2",
    "Block Quote Numbered L2": "ol2",
    "Endnotes Text": "ol",
    "Separator": "separator",
})

# Paragraph roles, for a book's own `roles:` map, beyond the ones above:
#   p            body text, named so that it is not reported
#   index        an index entry
#   chapter-number  a chapter's number set apart above its title
#   caption      a figure's caption, or a table's when it says "Table"
ALL_ROLES = sorted(set(ROLES.values()) | set(LEAF_ROLES.values())
                   | {"p", "index", "chapter-number", "caption", "doi"})


def role_of(name: str, book: Optional[Dict[str, str]] = None) -> str:
    """A paragraph style's role: from the book's own map (a style named
    in full or by its name alone), then the house template's names."""
    leaf = name.rsplit(":", 1)[-1]
    for table in (book or {}, ROLES):
        if name in table:
            return table[name]
    return (book or {}).get(leaf) or LEAF_ROLES.get(leaf, "")

# Chapter titles that close a part: back matter sits beside the parts in the
# outline rather than inside the last of them.
BACK_MATTER = {"contributors", "index", "about the contributors",
               "about the authors", "about the editors", "contributor biographies",
               "about the author", "about the editor", "author", "authors", "editors",
               "references", "works cited", "bibliography", "glossary"}

# The label a reader hears for the side of a text-message exchange that the
# page shows only by setting it on the right. Reported, because it is words
# the print book does not have.
SENT_LABEL = "Me:"

# The heading over the series and copyright pages, which print leaves
# unheaded.
FRONT_HEADING = "Series and Copyright Information"

_LOOK_KEYS = ("FontStyle", "Position", "Capitalization", "Underline", "StrikeThru",
              "BulletsAndNumberingListType", "NumberingExpression", "NumberingStartAt",
              "NumberingContinue", "LeftIndent")
_DROP = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\ufeff\ufffc"), None)
_SPACES = dict.fromkeys(map(ord, "\t\u2000\u2001\u2002\u2003\u2004\u2005\u2006"
                                 "\u2007\u2008\u2009\u200a\u205f\u3000"), " ")
_SKIP = {"Properties", "Note", "TextFrame", "GraphicLine", "Oval", "Polygon",
         "Button", "FormField", "MultiStateObject"}
_HEADING_ROLES = ("part", "chapter", "chapter-number", "head1", "head2", "head3", "head4")
# A break that sends the text after it to the next frame: a story that
# opens with one starts in its second frame.
_FRAME_BREAKS = ("NextPage", "NextFrame", "NextOddPage", "NextEvenPage", "NextColumn")


def style_name(self_id: Optional[str]) -> str:
    """`ParagraphStyle/Body Text%3aBody Text` -> `Body Text:Body Text`."""
    if not self_id:
        return ""
    return self_id.split("/", 1)[-1].replace("%3a", ":")


def _resolver(styles: Dict[str, ET.Element]):
    memo: dict = {}

    def resolve(self_id: Optional[str]) -> dict:
        if not self_id or self_id not in styles:
            return {}
        if self_id in memo:
            return memo[self_id]
        memo[self_id] = {}
        el = styles[self_id]
        based = el.find("Properties/BasedOn")
        out = dict(resolve(based.text)) if based is not None and based.text != self_id else {}
        out.update(_local(el))
        memo[self_id] = out
        return out
    return resolve


def _look(d: dict) -> Tuple[bool, ...]:
    """(emph, strong, smallcaps, superscript, subscript, underline, strike)."""
    face = (d.get("FontStyle") or "Regular").lower()
    pos = d.get("Position") or "Normal"
    return (
        "italic" in face or "oblique" in face,
        any(w in face for w in ("bold", "semibold", "black", "heavy", "demi")),
        (d.get("Capitalization") or "") in ("SmallCaps", "CapToSmallCap"),
        pos in ("Superscript", "OTSuperscript"),
        pos in ("Subscript", "OTSubscript"),
        d.get("Underline") == "true",
        d.get("StrikeThru") == "true",
    )


PLAIN = (False,) * 7

# --------------------------------------------------------------------------
# Reading the package
# --------------------------------------------------------------------------


@dataclass
class Run:
    text: str
    look: tuple = PLAIN
    href: Optional[str] = None


@dataclass
class Note:
    paras: list


@dataclass
class Picture:
    link: str            # the linked file's name, "Figure 2-1.tif"
    alt: str
    ai: bool             # alt text InDesign generated
    artifact: bool       # tagged as an artifact in InDesign
    self_id: str


@dataclass
class Marker:
    """A printed page starting here."""
    label: str


@dataclass
class Para:
    style: str
    role: str
    base: tuple
    items: list = field(default_factory=list)
    story: str = ""
    numbering: dict = field(default_factory=dict)
    indent: float = 0.0     # its left indent, in points

    def text(self) -> str:
        return "".join(i.text for i in self.items if isinstance(i, Run))

    def empty(self) -> bool:
        return not self.text().strip() and not any(
            isinstance(i, (Note, Picture, Table)) for i in self.items)


@dataclass
class Cell:
    row: int
    col: int
    rows: int            # rows and columns it spans
    cols: int
    paras: list
    style: str = ""      # the cell style's name

    def filled(self) -> bool:
        return any(not p.empty() for p in self.paras)


@dataclass
class Table:
    """A table as InDesign keeps it: the cells it lists (a cell another one
    spans over is not listed), the rows it sets as header and footer rows,
    and the column widths in points."""
    self_id: str
    columns: int
    header_rows: int
    footer_rows: int
    row_count: int
    widths: list
    cells: list

    def grid(self) -> List[List[Cell]]:
        """The cells row by row, in reading order."""
        n = max([self.row_count] + [c.row + 1 for c in self.cells])
        rows: List[List[Cell]] = [[] for _ in range(n)]
        for c in self.cells:
            rows[c.row].append(c)
        return [sorted(r, key=lambda c: c.col) for r in rows]

    def paras(self) -> List["Para"]:
        return [p for row in self.grid() for c in row for p in c.paras]


def walk_paras(paras: List["Para"]):
    """Every paragraph, with those in table cells where the table stands."""
    for p in paras:
        yield p
        for item in p.items:
            if isinstance(item, Table):
                yield from walk_paras(item.paras())


@dataclass
class Story:
    id: str
    order: tuple
    paras: list
    cont: bool = False      # a later piece of a story that `place_floats` cut

    def styles(self) -> set:
        return {p.style for p in self.paras}

    def words(self) -> int:
        return sum(len(p.text().split()) for p in self.paras)


class _Walker:
    def __init__(self, pkg: "Package", story: str):
        self.pkg, self.story = pkg, story
        self.paras: List[Para] = []
        self.cur: Optional[Para] = None
        self.p: tuple = (None, {})
        self.c: tuple = (None, {})
        self.href: Optional[str] = None

    def walk(self, el) -> None:
        for child in el:
            tag = child.tag
            if tag == "ParagraphStyleRange":
                saved, self.p = self.p, (child.get("AppliedParagraphStyle"), _local(child))
                self.walk(child)
                self.p = saved
            elif tag == "CharacterStyleRange":
                saved, self.c = self.c, (child.get("AppliedCharacterStyle"), _local(child))
                self.walk(child)
                self.c = saved
            elif tag == "Content":
                self.add(child.text or "")
            elif tag == "Br":
                self.end()
            elif tag == "Footnote":
                sub = _Walker(self.pkg, self.story)
                sub.walk(child)
                sub.end()
                self.para().items.append(Note(sub.paras))
            elif tag == "HyperlinkTextSource":
                saved, self.href = self.href, self.pkg.links.get(child.get("Self"))
                self.walk(child)
                self.href = saved
            elif tag in ("Rectangle", "Group"):
                for pic in self.pkg.pictures(child):
                    self.para().items.append(pic)
            elif tag == "Table":
                self.para().items.append(self.table(child))
            elif tag == "Change" and child.get("ChangeType") == "DeletedText":
                continue
            elif tag in _SKIP:
                if tag == "TextFrame":
                    inner = self.pkg.anchored(child.get("ParentStory"))
                    if any(q.role in _HEADING_ROLES for q in inner):
                        # A chapter's title set in a frame anchored in its
                        # text (Design Discourse's chapter 2): read in place,
                        # a title broken into paragraphs made one again.
                        self.end()
                        for q in inner:
                            last = self.paras[-1] if self.paras else None
                            if (last is not None and q.role in _HEADING_ROLES
                                    and last.role == q.role and last.story == q.story):
                                self.paras[-1] = replace(last, items=last.items + [Run(" ")]
                                                         + q.items)
                            else:
                                self.paras.append(q)
                        self.pkg.report.append(
                            f"A heading in an anchored text frame in story {self.story} "
                            f"(story {child.get('ParentStory')}) was read where it is anchored.")
                    else:
                        self.pkg.report.append(
                            f"An anchored text frame in story {self.story} "
                            f"(story {child.get('ParentStory')}) was left out.")
                continue
            else:
                self.walk(child)

    def para(self) -> Para:
        if self.cur is None:
            pdict = dict(self.pkg.pstyle(self.p[0]))
            pdict.update(self.p[1])
            name = style_name(self.p[0])
            role = role_of(name, self.pkg.roles)
            shown_as = pdict.get("BulletsAndNumberingListType")
            if role == "p" and shown_as in ("NumberedList", "BulletList"):
                # Body text numbered or bulleted by hand: an item in print.
                role = "ol" if shown_as == "NumberedList" else "ul"
                self.pkg.listed[name] = self.pkg.listed.get(name, 0) + 1
            self.cur = Para(style=name, role=role, base=_look(pdict),
                            indent=float(pdict.get("LeftIndent") or 0),
                            story=self.story,
                            numbering={k: v for k, v in pdict.items() if "Numbering" in k})
        return self.cur

    def add(self, text: str) -> None:
        text = text.translate(_DROP)
        if not text:
            return
        para = self.para()
        d = dict(self.pkg.pstyle(self.p[0]))
        d.update(self.p[1])
        d.update(self.pkg.cstyle(self.c[0]))
        d.update(self.c[1])
        para.items.append(Run(text, _look(d), self.href))

    def end(self) -> None:
        if self.cur is not None and not self.cur.empty():
            self.paras.append(self.cur)
        self.cur = None

    def table(self, el) -> Table:
        cells = []
        for c in el.findall("Cell"):
            col, row = (int(x) for x in c.get("Name", "0:0").split(":"))
            sub = _Walker(self.pkg, self.story)
            sub.walk(c)
            sub.end()
            cells.append(Cell(row, col, int(c.get("RowSpan") or 1), int(c.get("ColumnSpan") or 1),
                              sub.paras, style_name(c.get("AppliedCellStyle"))))
        head, body, foot = (int(el.get(k) or 0) for k in
                            ("HeaderRowCount", "BodyRowCount", "FooterRowCount"))
        widths = [float(c.get("SingleColumnWidth") or 0) for c in el.findall("Column")]
        return Table(el.get("Self") or "", int(el.get("ColumnCount") or len(widths)),
                     head, foot, head + body + foot, widths, cells)


def _local(el) -> dict:
    out = {k: el.get(k) for k in _LOOK_KEYS if el.get(k) is not None}
    for key in ("NumberingFormat", "AppliedNumberingList"):
        # Kept as properties, not attributes. A named list counts apart
        # from InDesign's default one (MENA's endnotes and its survey).
        prop = el.find("Properties/" + key)
        if prop is not None and prop.text:
            out[key] = prop.text
    if el.get("AppliedNumberingList"):
        out["AppliedNumberingList"] = el.get("AppliedNumberingList")
    return out


_IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _transform(el) -> tuple:
    t = (el.get("ItemTransform") or "").split()
    return tuple(float(x) for x in t) if len(t) == 6 else _IDENTITY


def _then(inner: tuple, outer: tuple) -> tuple:
    """The transform that applies `inner`, then `outer`."""
    a1, b1, c1, d1, e1, f1 = inner
    a2, b2, c2, d2, e2, f2 = outer
    return (a1 * a2 + b1 * c2, a1 * b2 + b1 * d2, c1 * a2 + d1 * c2, c1 * b2 + d1 * d2,
            e1 * a2 + f1 * c2 + e2, e1 * b2 + f1 * d2 + f2)


def _apply(m: tuple, x: float, y: float) -> Tuple[float, float]:
    a, b, c, d, e, f = m
    return a * x + c * y + e, b * x + d * y + f


def _frames_in_order(spread) -> List[tuple]:
    """The text frames of a spread in reading order, each as its key (page,
    top, left, place in the file), its story, its id, the frames before
    and after it in the story's thread, and the name of its page.

    A spread's file lists its frames in the order they were made, not where
    they stand: a chapter's title frame, drawn after the frame its text runs
    in, would come after the whole chapter. So the frames are read page by
    page, top to bottom, then left to right.
    """
    pages: List[Tuple[float, float, str]] = []
    frames: List[Tuple[float, float, float, int, tuple]] = []

    def walk(el, m: tuple) -> None:
        for child in el:
            cm = _then(_transform(child), m)
            if child.tag == "Page":
                b = [float(v) for v in (child.get("GeometricBounds") or "0 0 0 0").split()]
                xs = [_apply(cm, x, y)[0] for x in (b[1], b[3]) for y in (b[0], b[2])]
                pages.append((min(xs), max(xs), child.get("Name") or ""))
            elif child.tag == "TextFrame":
                pts = [_apply(cm, *map(float, a.get("Anchor").split()))
                       for a in child.iter("PathPointType") if a.get("Anchor")]
                link = (child.get("ParentStory"), child.get("Self"),
                        child.get("PreviousTextFrame"), child.get("NextTextFrame"))
                if pts:
                    xs, ys = [x for x, _ in pts], [y for _, y in pts]
                    frames.append(((min(xs) + max(xs)) / 2, min(ys), min(xs), len(frames), link))
                else:
                    frames.append((0.0, 0.0, 0.0, len(frames), link))
            elif child.tag in ("Spread", "Group"):
                walk(child, cm if child.tag == "Group" else _IDENTITY)

    walk(spread, _IDENTITY)

    def page_of(cx: float) -> int:
        for k, (lo, hi, _) in enumerate(pages):
            if lo <= cx <= hi:
                return k
        return (min(range(len(pages)), key=lambda k: abs(cx - (pages[k][0] + pages[k][1]) / 2))
                if pages else 0)

    keyed = []
    for cx, top, left, n, link in frames:
        k = page_of(cx)
        keyed.append(((k, round(top, 1), round(left, 1), n),) + link
                     + (pages[k][2] if pages else "",))
    return sorted(keyed, key=lambda f: f[0])


def _leading_breaks(root) -> int:
    """How many page or frame breaks a story opens with, before any text."""
    n = 0
    for csr in root.iter("CharacterStyleRange"):
        for child in csr:
            if child.tag == "Content" and (child.text or "").strip():
                return n
            if child.tag == "Br" and csr.get("ParagraphBreakType") in _FRAME_BREAKS:
                n += 1
    return n


def _link_address(url: str) -> str:
    """The address a link can go to, or "" where it cannot go anywhere: a
    reading system has no page to open for "http://doi:10.1108/…"."""
    url = url.strip()
    if url.lower().startswith("www."):
        url = "https://" + url
    try:
        parts = urllib.parse.urlsplit(url)
        parts.port
    except ValueError:
        return ""
    if parts.scheme in ("http", "https", "ftp"):
        return url if parts.hostname and "." in parts.hostname else ""
    return url if parts.scheme == "mailto" and "@" in urllib.parse.unquote(parts.path) else ""


class Package:
    """An IDML package, read once."""

    def __init__(self, path: Path, roles: Optional[Dict[str, str]] = None):
        self.path = Path(path)
        self.zip = zipfile.ZipFile(self.path)
        self.report: List[str] = []
        bad = sorted(r for r in (roles or {}).values() if r not in ALL_ROLES)
        if bad:
            raise ValueError(f"Unknown roles in the book's role map: {', '.join(bad)}. "
                             f"Roles: {', '.join(ALL_ROLES)}.")
        self.roles = dict(roles or {})
        self.listed: Dict[str, int] = {}   # body paragraphs numbered by hand, by style
        styles = ET.fromstring(self.zip.read("Resources/Styles.xml"))
        self.pstyle = _resolver({el.get("Self"): el for el in styles.iter("ParagraphStyle")})
        self.cstyle = _resolver({el.get("Self"): el for el in styles.iter("CharacterStyle")})
        design = ET.fromstring(self.zip.read("designmap.xml"))
        urls = {el.get("Self"): el.get("DestinationURL")
                for el in design.iter("HyperlinkURLDestination")}
        self.links: Dict[str, str] = {}
        for h in design.iter("Hyperlink"):
            dest = h.find("Properties/Destination")
            if dest is None or not dest.text:
                continue
            kind, _, key = dest.text.partition("/")
            if kind == "HyperlinkURLDestination" and urls.get(dest.text):
                url = _link_address(urls[dest.text])
                if url:
                    self.links[h.get("Source")] = url
                else:
                    self.report.append(f"A link to “{urls[dest.text]}” is not a valid address; "
                                       f"its text is kept without the link.")
        self.order: Dict[str, tuple] = {}
        spreads = [el.get("src") for el in design
                   if (el.get("src") or "").startswith("Spreads/")]
        # Each story's frames, in the order its text runs through them.
        frames: Dict[str, List[tuple]] = {}
        for si, src in enumerate(spreads):
            for key, story, fid, prev, nxt, page in _frames_in_order(
                    ET.fromstring(self.zip.read(src))):
                self.order.setdefault(story, (si,) + key)
                frames.setdefault(story, []).append(((si,) + key, fid, prev, nxt, page))
        # Each story's frames in thread order: (key, page name).
        self.chains: Dict[str, List[Tuple[tuple, str]]] = {}
        for story, fs in frames.items():
            by_id = {f[1]: f for f in fs}
            first = [f for f in fs if f[2] in (None, "", "n") or f[2] not in by_id]
            chain, f, seen = [], (first or fs)[0], set()
            while f is not None and f[1] not in seen:
                seen.add(f[1])
                chain.append((f[0], f[4]))
                f = by_id.get(f[3])
            self.chains[story] = (chain if len(chain) == len(fs)
                                  else sorted((x[0], x[4]) for x in fs))
        self._master_dois(design, spreads)

    def _master_dois(self, design, spreads: List[str]) -> None:
        """A DOI line set on a master page, read as the page's that shows it,
        at its foot. Design Discourse's chapter openers share a master with
        a DOI frame, which every opener overrides with its own but chapter
        1's: the master's text is chapter 1's DOI. A frame that more than
        one page shows is left out, with a report."""
        on: Dict[str, List[Tuple[str, str]]] = {}   # master -> its (frame, DOI story)
        for el in design:
            if not (el.get("src") or "").startswith("MasterSpreads/"):
                continue
            master = ET.fromstring(self.zip.read(el.get("src"))).find("MasterSpread")
            for frame in master.iter("TextFrame") if master is not None else ():
                sid = frame.get("ParentStory")
                if sid in self.order:
                    continue
                try:
                    root = ET.fromstring(self.zip.read(f"Stories/Story_{sid}.xml"))
                except KeyError:
                    continue
                if _DOI.match(_clean("".join(c.text or "" for c in root.iter("Content")))):
                    on.setdefault(master.get("Self"), []).append((frame.get("Self"), sid))
        if not on:
            return
        shown: Dict[str, list] = {}             # DOI story -> the pages that show it
        for si, src in enumerate(spreads):
            for k, page in enumerate(ET.fromstring(self.zip.read(src)).iter("Page")):
                overridden = set((page.get("OverrideList") or "").split())
                for frame, sid in on.get(page.get("AppliedMaster"), []):
                    if frame not in overridden:
                        shown.setdefault(sid, []).append((si, k, page.get("Name") or ""))
        for n, (sid, where) in enumerate(shown.items()):
            names = ", ".join(name for _, _, name in where)
            if len(where) > 1:
                self.report.append(f"A DOI line set on a master page shows on pages {names}; "
                                   f"left out.")
                continue
            si, k, name = where[0]
            key = (si, k, 1e9, 0.0, n)
            self.order[sid] = key
            self.chains[sid] = [(key, name)]
            self.report.append(f"The DOI line on page {name} is set on its master page; "
                               f"read as that page's.")

    def pictures(self, el) -> List[Picture]:
        out = []
        frames = [el] if el.tag == "Rectangle" else list(el.iter("Rectangle"))
        for rect in frames:
            link = rect.find(".//Link")
            if link is None:
                continue
            uri = link.get("LinkResourceURI") or ""
            name = re.split(r"[/\\]", uri.replace("%20", " "))[-1]
            oe = rect.find("ObjectExportOption")
            alt, ai, artifact = "", False, False
            if oe is not None:
                if oe.get("AltTextSourceType") == "SourceCustom":
                    alt = (oe.get("CustomAltText") or "").strip()
                ai = oe.get("AIGeneratedAltText") == "true"
                artifact = oe.get("ApplyTagType") == "TagArtifact"
            out.append(Picture(name, alt, ai, artifact, rect.get("Self")))
        return out

    def stories(self) -> List[Story]:
        """Every story that is set on a page, in the order it first appears:
        where its first frame stands, or the frame its text starts in when
        it opens with a page break (a chapter that starts on the right-hand
        page, its first frame left empty on the left)."""
        out = []
        for sid, order in self.order.items():
            try:
                root = ET.fromstring(self.zip.read(f"Stories/Story_{sid}.xml"))
            except KeyError:
                continue
            chain = [key for key, _ in self.chains.get(sid, [])] or [order]
            order = chain[min(_leading_breaks(root), len(chain) - 1)]
            w = _Walker(self, sid)
            for st in root.iter("Story"):
                w.walk(st)
            w.end()
            if w.paras:
                out.append(Story(sid, order, w.paras))
        return sorted(out, key=lambda st: st.order)

    def floats(self, stories: List[Story]) -> Dict[str, Tuple[str, str]]:
        """The stories set in frames among the pages of another story's text,
        as a table or a box on a page of a book set as one long story: each
        with that story and the name of the page it starts on. In story
        order they would come after the whole of the text they sit in."""
        span = {}
        for st in stories:
            spreads = [key[0] for key, _ in self.chains.get(st.id, [])]
            if spreads:
                span[st.id] = (min(spreads), max(spreads))
        out = {}
        for st in stories:
            if st.id not in span or (len(st.paras) == 1 and _DOI.match(st.paras[0].text())):
                continue                # a DOI line goes with its chapter (see read_book)
            lo, hi = span[st.id]
            if hi - lo > 2:
                continue                # a run of pages of its own, not a box
            hosts = [h for h, (a, b) in span.items() if h != st.id and a < lo and b > hi]
            if hosts:
                host = max(hosts, key=lambda h: span[h][0])
                out[st.id] = (host, self.chains[st.id][0][1])
        return out

    def anchored(self, sid: Optional[str]) -> List[Para]:
        """The paragraphs of a story set in an anchored frame."""
        try:
            root = ET.fromstring(self.zip.read(f"Stories/Story_{sid}.xml"))
        except KeyError:
            return []
        w = _Walker(self, sid or "")
        for st in root.iter("Story"):
            w.walk(st)
        w.end()
        return w.paras


# --------------------------------------------------------------------------
# The book: which stories are what
# --------------------------------------------------------------------------


@dataclass
class Book:
    meta: dict
    front: List[Para]          # series page, copyright page
    body: List[Para]
    report: List[str]
    contents: str = ""         # the printed contents' text, as `_alnum` reads it


_DOI = re.compile(r"^\s*DOI:\s*(https?://doi\.org/)?(10\.\S+)\s*$")


def read_book(idml: Path, roles: Optional[Dict[str, str]] = None, title: str = "",
              pages: Optional[List[PageStart]] = None) -> Book:
    """The book's text in reading order, sorted into front matter and body.

    `roles` is the book's own map of paragraph styles to roles, for a book
    set in a template other than the house one. `title` is the book's
    title, by which a title page or a half-title repeated inside the book
    is known where its styles do not say so. With the PDF's `pages`, a
    frame set among the pages of another story is moved into its text
    where the PDF prints it (see `place_floats`).
    """
    pkg = Package(idml, roles)
    report = pkg.report
    meta: dict = {}
    front: List[Para] = []
    series: List[Para] = []
    copyright: List[Para] = []
    body: List[Para] = []
    dois: List[Para] = []
    page_of: Dict[int, tuple] = {}      # a DOI line or a chapter's title: the page it opens on
    full = re.sub(r"[^0-9a-z]", "", title.lower())
    full = full if len(full) >= 8 else ""

    def is_title(story: Story, first: str) -> bool:
        """A title page (before the contents: it opens with the title) or
        a half-title set again inside the book (all of it is the title,
        with its subtitle at most)."""
        if not full:
            return False
        if not contents_seen:
            return first.startswith(full[:30])
        whole = re.sub(r"[^0-9a-z]", "", _clean(" ".join(p.text() for p in story.paras)).lower())
        return (whole.startswith(full) and len(whole) <= len(full) + 80
                or len(whole) >= 8 and full.startswith(whole))      # the main title alone

    def is_contents(story: Story) -> bool:
        leaves = [p.style.rsplit(":", 1)[-1] for p in story.paras[1:]]
        return (any(s.startswith("TOC:") for s in story.styles())
                or any(p.text().strip() == "Contents" for p in story.paras[:1])
                or bool(leaves) and all(l.startswith(("Contents", "TOC")) for l in leaves))

    stories = pkg.stories()
    unplaced: Dict[str, str] = {}
    if pages:
        stories = place_floats(stories, pkg.floats(stories), pages, report, unplaced)
    contents: List[str] = []
    # Front matter that no style names is what comes before the printed
    # contents; a book with no printed contents has none of it.
    contents_seen = not any(is_contents(st) for st in stories if not st.cont)
    # The front matter in reading order, whatever kind each page is: a
    # dedication (page v) after the copyright page (iv), not before the
    # series page.
    matter: List[Para] = []
    went: Dict[str, List[List[Para]]] = {}    # a story: the lists its paragraphs went to
    for story in stories:
        if story.cont and story.id in went:
            # The text after a frame set among its pages goes on where the
            # story's first piece went, with none of the tests for a story.
            for dest in went[story.id]:
                dest.extend(story.paras)
            continue
        styles = story.styles()
        text = " ".join(p.text() for p in story.paras).strip()
        first = re.sub(r"[^0-9a-z]", "", _clean(story.paras[0].text()).lower()) if story.paras else ""
        if is_contents(story):
            contents_seen = True
            contents.append(_alnum(text))
            continue                                    # the printed contents, or its list of tables
        if styles <= {"Front Matter:Book Title"}:
            meta.setdefault("title_full", _clean(text))
            continue                                    # a half-title
        if "Front Matter:Page 3 Press Info" in styles or "Front Matter:Press Info" in styles:
            meta["title_page"] = [_clean(p.text()) for p in story.paras]
            continue                                    # the title page
        if all(s.startswith("Master Pages:") for s in styles):
            continue
        if is_title(story, first):
            continue                                    # a title page, or a half-title again
        if "Front Matter:Series Title" in styles or "Front Matter:Front Matter Headings" in styles:
            series.extend(story.paras)
            matter.extend(story.paras)
            went[story.id] = [series, matter]
            continue
        if "Front Matter:Copyright Page" in styles:
            copyright.extend(story.paras)
            matter.extend(story.paras)
            went[story.id] = [copyright, matter]
            continue
        if len(story.paras) == 1 and _DOI.match(story.paras[0].text()):
            dois.append(story.paras[0])
            page_of[id(story.paras[0])] = story.order[:2]
            continue
        if len(story.paras) == 1 and _RUNS_ON.fullmatch(_clean(text)):
            report.append(f"“{_clean(text)}”, which print sets where a table runs on to the "
                          f"next page, was left out.")
            continue
        if _running_head(story, body):
            report.append(f"“{_clean(text)}”, a running head set in a frame of its own, "
                          f"was left out.")
            continue
        if not contents_seen:
            # Before the printed contents: a series page, a copyright page,
            # a dedication, set in a template that does not name them.
            front.extend(story.paras)
            matter.extend(story.paras)
            went[story.id] = [front, matter]
            continue
        body.extend(story.paras)
        went[story.id] = [body]
        head = next((p for p in story.paras[:3] if p.role == "chapter"), None)
        if head is not None:
            page_of[id(head)] = story.order[:2]
    kept = [page for sid, page in unplaced.items() if sid in went]
    if kept:
        report.append(f"Frame{'s' if len(kept) > 1 else ''} set among the pages of another "
                      f"story, on page{'s' if len(kept) > 1 else ''} {', '.join(kept)}, "
                      f"could not be placed in its text, so "
                      f"{'they follow' if len(kept) > 1 else 'it follows'} that story.")
    body = _gather_notes(body, report)

    # The DOI lines sit in frames of their own on each chapter's first page.
    # They are given to the chapters that open after the front matter, in
    # order, and the pairing is reported so somebody can check it.
    def bare(p: Para) -> str:
        """A title without the mark print sets before it ("§ Acknowledgments")."""
        return re.sub(r"^[^\w]+", "", _clean(p.text())).lower()

    chapters = [i for i, p in enumerate(body) if p.role == "chapter"
                and bare(p) not in BACK_MATTER and not bare(p).startswith("acknowledg")]
    # Each DOI line goes with the chapter whose title is on its page, where
    # every one has such a chapter; otherwise they go in order.
    opens = {page_of[id(body[i])]: i for i in chapters if id(body[i]) in page_of}
    by_page = [(opens.get(page_of.get(id(d))), d) for d in dois]
    if dois and all(i is not None for i, _ in by_page) \
            and len({i for i, _ in by_page}) == len(by_page):
        pairs = sorted(by_page, key=lambda x: x[0])
        paired_by_page = True
    else:
        pairs = list(zip(chapters, dois))
        paired_by_page = False
    for i, d in pairs:
        report.append(f"DOI {_DOI.match(d.text()).group(2)} given to "
                      f"“{_clean(body[i].text())[:70]}”"
                      f"{', the chapter that opens on its page' if paired_by_page else ''}.")
    if dois and len(dois) != len(chapters) and not paired_by_page:
        report.append(f"{len(dois)} DOI lines for {len(chapters)} chapters: "
                      f"check the pairing above.")
    elif paired_by_page and len(dois) != len(chapters):
        given = {i for i, _ in pairs}
        none = [_clean(body[i].text())[:50] for i in chapters if i not in given]
        report.append(f"No DOI line on the opening page of: "
                      f"{'; '.join(f'“{t}”' for t in none)}.")
    for i, d in reversed(pairs):
        d.role = "doi"
        j = i + 1
        while j < len(body) and body[j].role in ("author", "affiliation"):
            j += 1
        body.insert(j, d)

    for style, n in sorted(pkg.listed.items()):
        report.append(f"{n} paragraph{'s' if n > 1 else ''} in the body style “{style}” "
                      f"{'are' if n > 1 else 'is'} numbered or bulleted in print; made list "
                      f"item{'s' if n > 1 else ''}.")
    unknown: Dict[str, int] = {}
    for p in walk_paras(body + series + copyright):
        if not p.role and p.style not in ("Front Matter:Series Title",
                                          "Front Matter:Front Matter Headings",
                                          "Front Matter:Series Editor",
                                          "Front Matter:Page 2 Text",
                                          "Front Matter:Page 2 Book List",
                                          "Front Matter:Copyright Page"):
            unknown[p.style] = unknown.get(p.style, 0) + 1
    for name, n in sorted(unknown.items()):
        report.append(f"Paragraph style “{name}” ({n}) has no role; "
                      f"set as body text.")
    meta.update(_copyright_facts(copyright))
    return Book(meta, matter, body, report, "".join(contents))


def _clean(text: str) -> str:
    text = text.translate(_DROP).replace("\u2028", " ").translate(_SPACES)
    return re.sub(r"\s+", " ", text).strip()


def _copyright_facts(paras: List[Para]) -> dict:
    text = "\n".join(_clean(p.text()) for p in paras)
    out: dict = {}
    isbns = re.findall(r"(97[89][-\d]{10,16}\d)\s*\(([^)]*)\)", text)
    if isbns:
        out["isbns"] = {kind.strip(): num for num, kind in isbns}
    m = re.search(r"\bDOI\s+(10\.\S+)", text)
    if m:
        out["doi"] = m.group(1).rstrip(".")
    m = re.search(r"©\s*(\d{4})", text)
    if m:
        out["year"] = m.group(1)
    m = re.search(r"^©[^\n]*", text, re.M)
    if m:
        out["rights"] = m.group(0)
    return out


# --------------------------------------------------------------------------
# Page starts, from the PDF of record
# --------------------------------------------------------------------------


def _alnum(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return "".join(ch for ch in text.casefold() if ch.isalnum())


@dataclass
class PageStart:
    label: str
    probe: str         # the page's first letters and digits (40 are searched for)
    blank: bool
    alt: str = ""      # the same, from its second line


def page_starts(pdf: Path, title: str = "",
                report: Optional[List[str]] = None) -> List[PageStart]:
    """Each page's label and the text it starts with.

    A tagged PDF marks running heads and folios as artifacts, so the page's
    own text is what is left; a DOI line printed above a chapter title is
    dropped, since the EPUB sets it under the title. A run of labels that
    disagrees with the numbers printed on its pages is put right, and
    said so in `report`.
    """
    import pdfplumber
    import pikepdf

    labels = _page_labels(pikepdf.open(pdf))
    pages: List[List[str]] = []
    with pdfplumber.open(pdf) as doc:
        for page in doc.pages:
            # The page's lines, in the order they are drawn. A new line is a
            # break between words even where the PDF draws no space, so the
            # DOI line is not read into the title set under it.
            lines: List[List[str]] = []
            prev = None
            for c in page.chars:
                if c.get("tag") == "Artifact":
                    continue
                if prev is None or abs(c["top"] - prev["top"]) > 1:
                    lines.append([])
                lines[-1].append(c["text"])
                prev = c
            pages.append(["".join(line) for line in lines])
    labels = _printed_labels(pages, labels, report if report is not None else [])
    heads = _running_heads(pages, labels)
    out = []
    for i, lines in enumerate(pages):
        if i in heads:
            lines = lines[1:]

        def letters(ls: List[str]) -> str:
            return _alnum(re.sub(r"DOI:\s*https?://doi\.org/\s*\S+", " ", " ".join(ls)))[:240]

        probe = letters(lines)
        out.append(PageStart(labels[i], probe, not probe, letters(lines[1:])))
    return title_pages(out, title)


def title_pages(pages: List[PageStart], title: str) -> List[PageStart]:
    """`pages` with those that start with the book's title made blank: a
    title page, which takes the next page's place."""
    head = _alnum(title)[:40]
    if not head:
        return pages
    return [PageStart(p.label, "", True) if p.probe.startswith(head) else p for p in pages]


def _printed_labels(pages: List[List[str]], labels: List[str], report: List[str]) -> List[str]:
    """`labels`, with a run of them in one style that disagrees with the
    numbers printed on its pages moved to agree. A PDF with a page added
    before its first (Long's cover) labels every front-matter page one
    ahead of its folio, and the page list should give the printed number.

    A folio is a first or last line that is a number alone in the run's
    style; most of those found have to give the same difference, and at
    least three, so a chapter's number over its title does not count.
    """
    romans = {_roman(n): n for n in range(1, 400)}

    def value(label: str) -> Tuple[Optional[str], int]:
        if label.isdigit():
            return "d", int(label)
        if label.lower() in romans:
            return "r", romans[label.lower()]
        return None, 0

    out = list(labels)
    k = 0
    while k < len(labels):
        style = value(labels[k])[0]
        end = k
        while end < len(labels) and value(labels[end])[0] == style:
            end += 1
        if style is not None:
            votes: Counter = Counter()
            for i in range(k, end):
                v = value(labels[i])[1]
                for line in {pages[i][0], pages[i][-1]} if pages[i] else ():
                    a = _alnum(line)
                    if style == "d" and a.isdigit():
                        votes[int(a) - v] += 1
                    elif style == "r" and a in romans:
                        votes[romans[a] - v] += 1
            if votes:
                d, n = votes.most_common(1)[0]
                if d and n >= 3 and n >= 0.8 * sum(votes.values()):
                    for i in range(k, end):
                        v = value(labels[i])[1] + d
                        if v < 1:
                            out[i] = ""         # a page before the book's first
                        elif style == "d":
                            out[i] = str(v)
                        else:
                            r = _roman(v)
                            out[i] = r.upper() if labels[i].isupper() else r
                    report.append(
                        f"The PDF labels pages {labels[k]}–{labels[end - 1]} {abs(d)} "
                        f"{'ahead of' if d < 0 else 'behind'} the numbers printed on them; "
                        f"the page list gives the printed numbers. The PDF's own labels "
                        f"need the same fix.")
        k = end
    return out


def _running_heads(pages: List[List[str]], labels: List[str]) -> set:
    """The pages whose first line is a running head or a folio left in the
    text, as in a PDF that does not mark them as artifacts.

    A first line is one if it is the page's number alone, or if it holds
    the number and what is left of it starts another two pages (the
    author's name over the even pages, the chapter's over the odd).
    """
    def bare(i: int) -> Optional[str]:
        if not pages[i]:
            return None
        line, num = _alnum(pages[i][0]), _alnum(labels[i])
        if not num:
            return None
        if line.startswith(num):
            return line[len(num):]
        if line.endswith(num):
            return line[:-len(num)]
        return None

    rest = {i: bare(i) for i in range(len(pages))}
    count = Counter(r for r in rest.values() if r)
    return {i for i, r in rest.items() if r == "" or (r and count[r] >= 3)}


def _page_labels(pdf) -> List[str]:
    n = len(pdf.pages)
    nums = pdf.Root.get("/PageLabels", {}).get("/Nums") if "/PageLabels" in pdf.Root else None
    if not nums:
        return [str(i + 1) for i in range(n)]
    ranges = [(int(nums[k]), nums[k + 1]) for k in range(0, len(nums), 2)]
    out = []
    for i in range(n):
        start, d = [r for r in ranges if r[0] <= i][-1]
        num = int(d.get("/St", 1)) + i - start
        style = str(d.get("/S", "")).lstrip("/")
        prefix = str(d.get("/P", ""))
        if style == "D":
            s = str(num)
        elif style in ("r", "R"):
            s = _roman(num)
            s = s.upper() if style == "R" else s
        elif style in ("a", "A"):
            s = chr(ord("a") + (num - 1) % 26) * ((num - 1) // 26 + 1)
            s = s.upper() if style == "A" else s
        else:
            s = ""
        out.append(prefix + s)
    return out


def _roman(n: int) -> str:
    vals = [(1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"),
            (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")]
    out = ""
    for v, s in vals:
        while n >= v:
            out += s
            n -= v
    return out


def _find_start(text: str, probe: str, lo: int, hi: int) -> int:
    """Where `probe` starts in `text[lo:hi]`, allowing the probe to hold a few
    characters the text does not: a list's letter, or a note's number printed
    in the line. Returns -1 when it is not there."""
    at = text.find(probe[:40], lo, hi)
    if at >= 0:
        return at
    for k in (1, 2, 3, 4, 6, 8, 12, 16, 20, 24):
        tail = probe[k:k + 24]
        if len(tail) < 16:
            break
        at = text.find(tail, lo, hi)
        if at < 0:
            continue
        # The page starts up to k characters before; take the start whose
        # text is the probe's head with the fewest characters left out.
        head = probe[:k]
        for extra in range(0, 4):
            start = at - (k - extra)
            if start >= lo and _subsequence(text[start:at], head):
                return start
    return -1


def _subsequence(short: str, long: str) -> bool:
    it = iter(long)
    return all(ch in it for ch in short)


def _read_text(paras: List[Para]) -> Tuple[str, List[Tuple[Para, int, int]], List[str],
                                           List[int]]:
    """The letters and digits of `paras` as the PDF's text gives them: the
    text, the (paragraph, item, offset) of each character, the header rows
    of the tables, longest first, and where each paragraph starts.

    The notes are left out, because a note sits at the foot of its page in
    the PDF and so does not start one. A table is read where it stands, row
    by row. A DOI line is left out, as `page_starts` drops it.
    """
    stream: List[Tuple[Para, int, int]] = []   # (paragraph, item, offset) per character
    chars: List[str] = []
    heads: List[str] = []
    starts: List[int] = []

    def read(p: Para) -> None:
        if p.role == "doi":
            return
        for ii, item in enumerate(p.items):
            if isinstance(item, Run):
                t, oi = item.text, 0
                while oi < len(t):
                    # A letter and the accents combined with it are read
                    # together, as the PDF's text is: "e" and U+0301 are "é".
                    end = oi + 1
                    while end < len(t) and unicodedata.combining(t[end]):
                        end += 1
                    for a in _alnum(t[oi:end]):
                        chars.append(a)
                        stream.append((p, ii, oi))
                    oi = end
            elif isinstance(item, Table):
                grid = item.grid()
                head = "".join(_alnum(x.text) for row in grid[:item.header_rows] for c in row
                               for q in c.paras for x in q.items if isinstance(x, Run))
                if len(head) >= 8:
                    heads.append(head)
                for row in grid:
                    for c in row:
                        for q in c.paras:
                            read(q)

    for p in paras:
        starts.append(len(chars))
        read(p)
    heads.sort(key=len, reverse=True)
    return "".join(chars), stream, heads, starts


def place_floats(stories: List[Story], floats: Dict[str, Tuple[str, str]],
                 pages: List[PageStart], report: List[str],
                 unplaced: Optional[Dict[str, str]] = None) -> List[Story]:
    """The stories in `floats` moved into the text of the story they sit in,
    where the PDF prints them.

    A box is put at the last paragraph that starts after the page before
    its own starts, and no later than the page after it: before the
    paragraph that runs across it, so each page still starts after the one
    before. A box whose neighbouring pages are not found in the text it
    sits in stays where it was, after that text: reported, or with
    `unplaced` given, put there (story: page) for the caller to report if
    it keeps the box's text.
    """
    if not floats or not pages:
        return stories
    index = {p.label: k for k, p in enumerate(pages)}
    by_id = {st.id: st for st in stories}
    moves: Dict[str, List[Tuple[int, str]]] = {}     # host -> [(paragraph, float)]
    kept: List[str] = []
    for sid, (host, page) in floats.items():
        if host not in by_id or sid not in by_id:
            continue
        hst = by_id[host]
        text, _, _, starts = _read_text(hst.paras)
        k = index.get(page)
        at = None
        if k is not None:
            prev = nxt = -1
            for j in range(k, max(k - 4, -1), -1):          # this page, or one before it
                probe = pages[j].probe
                if len(probe) >= 24:
                    prev = text.find(probe[:40])
                    if prev >= 0:
                        break
            for j in range(k + 1, min(k + 4, len(pages))):    # a page after it
                probe = pages[j].probe
                if prev >= 0 and len(probe) >= 24:
                    nxt = text.find(probe[:40], prev + 1, prev + 20000)
                    if nxt >= 0:
                        break
            if prev >= 0 and nxt >= 0:
                inside = [i for i, b in enumerate(starts) if prev < b <= nxt]
                after = [i for i, b in enumerate(starts) if b > nxt]
                at = inside[-1] if inside else (after[0] if after else len(starts))
        if at is None:
            if unplaced is not None:
                unplaced[sid] = page or "?"
            else:
                kept.append(page or "?")
            continue
        moves.setdefault(host, []).append((at, sid))
    if kept:
        report.append(f"Frame{'s' if len(kept) > 1 else ''} set among the pages of another "
                      f"story, on page{'s' if len(kept) > 1 else ''} {', '.join(kept)}, "
                      f"could not be placed in its text, so "
                      f"{'they follow' if len(kept) > 1 else 'it follows'} that story.")
    if not moves:
        return stories
    moved = {sid for m in moves.values() for _, sid in m}
    out: List[Story] = []
    for st in stories:
        if st.id in moved:
            continue
        if st.id not in moves:
            out.append(st)
            continue
        last = 0
        for at, sid in sorted(moves[st.id], key=lambda m: (m[0], by_id[m[1]].order)):
            if at > last:
                out.append(Story(st.id, st.order, st.paras[last:at], cont=last > 0))
                last = at
            out.append(by_id[sid])
            report.append(f"“{_clean(by_id[sid].paras[0].text())[:50]}”, set in a frame of its "
                          f"own on page {floats[sid][1]}, moved into the text where that page "
                          f"prints it.")
        if last < len(st.paras):
            out.append(Story(st.id, st.order, st.paras[last:], cont=last > 0))
    return out


def place_pages(paras: List[Para], pages: List[PageStart], first: int = 0,
                window: int = 15000, contents: str = "",
                in_contents: Optional[List[str]] = None) -> List[str]:
    """Put a Marker where each page starts. Returns what it could not place.

    A page of the printed contents, which the EPUB does not carry (it has
    its own), is known by its text in `contents`: it is not looked for, so
    its list of titles cannot be taken for a chapter's text, and it goes
    with the next page found. Such pages are added to `in_contents`. The
    pages after the last one found are marked at the end of the text.

    The text is read as `_read_text` reads it. Each page is looked for after
    the one before it, within `window` characters, as it starts and then
    without its first line; a page that is blank, or not found there, takes
    the place of the next page that is found, so every number a reader might
    cite still goes somewhere.

    A table continued onto a page repeats its header rows there, as text, so
    a page that is not found as it reads is looked for again without them.
    """
    text, stream, heads, _ = _read_text(paras)
    pos = 0
    waiting: List[str] = []
    placed: List[Tuple[int, List[str]]] = []
    missed = []
    tail_missed = 0                         # of `missed`, those still waiting at the end
    for page in pages[first:]:
        if not re.fullmatch(r"\d+|[ivxlcdm]+|[IVXLCDM]+", page.label):
            continue                        # a cover: not a page of the book
        if page.blank:
            waiting.append(page.label)
            continue
        hi = pos + window + len(page.probe)
        at = text.find(page.probe[:40], pos, hi)
        if at < 0 and contents and len(page.probe) >= 24 and (
                page.probe[:120] in contents or (len(page.alt) >= 24
                                                 and page.alt[:120] in contents)):
            waiting.append(page.label)
            if in_contents is not None:
                in_contents.append(page.label)
            continue
        # Before a looser search, which would find the header rows where the
        # table starts: a page that opens with them repeated.
        for head in heads if at < 0 else []:
            rest = page.probe[len(head):]
            if page.probe.startswith(head) and len(rest) >= 16:
                at = _find_start(text, rest, pos, pos + window + len(rest))
                if at >= 0:
                    break
        if at < 0:
            at = _find_start(text, page.probe, pos, hi)
        if at < 0 and len(page.alt) >= 24:
            # Without its first line: a running head the PDF does not mark.
            at = text.find(page.alt[:40], pos, hi)
        if at < 0:
            missed.append(page.label)
            waiting.append(page.label)
            tail_missed += 1
            continue
        placed.append((at, waiting + [page.label]))
        waiting = []
        tail_missed = 0
        pos = at + 1
    if waiting and stream:
        # After the last page found (blank pages, a page of notices): at
        # the end of the text, so the page list still has them.
        last, ii, oi = stream[-1]
        last.items[ii + 1:ii + 1] = [Marker(l) for l in waiting]
    # Insert from the end so earlier positions stay good.
    for at, labels in reversed(placed):
        para, ii, oi = stream[at]
        run = para.items[ii]
        # A page that starts inside a word broken across the page turn is
        # marked after that word, so the marker never splits a word.
        while oi > 0 and oi < len(run.text) and run.text[oi - 1].isalnum():
            oi += 1
        markers = [Marker(l) for l in labels]
        if oi >= len(run.text):
            para.items[ii + 1:ii + 1] = markers
        elif oi == 0:
            para.items[ii:ii] = markers
        else:
            head, tail = Run(run.text[:oi], run.look, run.href), Run(run.text[oi:], run.look, run.href)
            para.items[ii:ii + 1] = [head] + markers + [tail]
    # A page after the last one found is listed once, with those after it.
    missed = missed[:len(missed) - tail_missed]
    return missed + ([f"{', '.join(waiting)} (after the last page found, so marked at the end)"]
                     if waiting else [])


# --------------------------------------------------------------------------
# Pandoc AST
# --------------------------------------------------------------------------


def _tokens(text: str) -> list:
    out = []
    for part in re.split(r"( +|\u2028)", text):
        if not part:
            continue
        if part == "\u2028":
            out.append({"t": "LineBreak"})
        elif part.startswith(" "):
            out.append({"t": "Space"})
        else:
            out.append({"t": "Str", "c": part})
    return out


_WRAP = ["Emph", "Strong", "SmallCaps", "Superscript", "Subscript", "Underline", "Strikeout"]


def _styled(text: str, look: tuple, base: tuple) -> list:
    text = text.translate(_SPACES)
    lead = len(text) - len(text.lstrip(" "))
    trail = len(text) - len(text.rstrip(" "))
    core = text.strip(" ")
    out = [{"t": "Space"}] if lead else []
    if core:
        inl = _tokens(core)
        for k in reversed(range(len(_WRAP))):
            # Emphasis is what differs from the paragraph's own setting, so a
            # roman word in an italic paragraph is the one that is emphasised.
            on = look[k] != base[k] if k < 2 else look[k] and not base[k]
            if on:
                inl = [{"t": _WRAP[k], "c": inl}]
        out.extend(inl)
    if trail:
        out.append({"t": "Space"})
    return out


def _marker_html(label: str) -> str:
    safe = html.escape(label, quote=True)
    return (f'<span id="page-{re.sub(r"[^A-Za-z0-9]+", "-", label)}" '
            f'role="doc-pagebreak" epub:type="pagebreak" aria-label="{safe}"></span>')


class _Inlines:
    def __init__(self, conv: "Converter", base: tuple, strip_lead: bool = False):
        self.conv, self.base, self.strip_lead = conv, base, strip_lead

    def __call__(self, items: list) -> list:
        out: list = []
        group: list = []
        href = None

        def flush():
            nonlocal group
            if not group:
                return
            inl = []
            # Runs that look alike are one span of text, so a word split
            # across two InDesign ranges is still one word to Pandoc.
            merged: List[Run] = []
            for r in group:
                if merged and merged[-1].look == r.look:
                    merged[-1] = Run(merged[-1].text + r.text, r.look, r.href)
                else:
                    merged.append(r)
            for r in merged:
                inl.extend(_styled(r.text, r.look, self.base))
            if href and _trim(inl):
                inl = [{"t": "Link", "c": [["", [], []], _trim(inl), [href, ""]]}]
            elif href:
                # Set on a space alone: a link nobody can see in print, and
                # one a screen reader would announce with no name.
                self.conv.report.append(f"A link to “{href}” is set on no text; dropped.")
            out.extend(inl)
            group = []

        for item in items:
            if isinstance(item, Run):
                if item.href != href:
                    flush()
                    href = item.href
                group.append(item)
            else:
                flush()
                href = None
                if isinstance(item, Note):
                    out.append({"t": "Note", "c": self.conv.note(item)})
                elif isinstance(item, Marker):
                    out.append({"t": "RawInline", "c": ["html", _marker_html(item.label)]})
                # Pictures are taken by the figure that holds them.
        flush()
        return _trim(out)


def _trim(inl: list) -> list:
    """No Space at either end, and never two together."""
    out = []
    for x in inl:
        if x["t"] in ("Space", "SoftBreak") and (not out or out[-1]["t"] in ("Space", "LineBreak")):
            continue
        if x["t"] == "LineBreak" and out and out[-1]["t"] == "Space":
            out.pop()
        out.append(x)
    while out and out[-1]["t"] in ("Space", "LineBreak"):
        out.pop()
    return out


_NUMBER_STYLES = {"1": "Decimal", "a": "LowerAlpha", "A": "UpperAlpha",
                  "i": "LowerRoman", "I": "UpperRoman"}


def _list_attrs(p: Para, start: Optional[int] = None) -> list:
    """Pandoc's (start, style, delimiter) for a numbered list, from the first
    item's numbering: InDesign keeps the format ("a, b, c, d..."), the
    expression around the number ("^1.^t") and a start where it restarts.
    `start` is the number counted to, where the list goes on from another."""
    n = p.numbering
    fmt = (n.get("NumberingFormat") or "1").strip()[:1]
    style = _NUMBER_STYLES.get(fmt, "Decimal")
    expr = n.get("NumberingExpression") or "^1.^t"
    delim = "TwoParens" if re.search(r"\(\^\d\)", expr) else (
        "OneParen" if re.search(r"\^\d\)", expr) else "Period")
    if start is None:
        start = int(n.get("NumberingStartAt") or 1) if n.get("NumberingContinue") == "false" else 1
    return [start, {"t": style}, {"t": delim}]


# A bullet or a number typed at the start of a list item, where the style
# sets none (older templates): "•<tab>", "1) ", "2. ".
_TYPED_BULLET = re.compile(r"[•◦▪▫‣·](?:\t|\s+)")
_TYPED_NUMBER = re.compile(r"\(?(\d{1,3})([.)])(?:\t|\s+)")


def _lead_text(p: Para) -> str:
    return next((x.text for x in p.items if isinstance(x, Run) and x.text.strip()), "").lstrip()


def _strip_typed(p: Para, mark: "re.Pattern") -> Optional[Para]:
    """`p` without the bullet or number typed at its start, or None if it
    has none."""
    items = list(p.items)
    for k, x in enumerate(items):
        if isinstance(x, Run) and x.text.strip():
            m = mark.match(x.text.lstrip())
            if not m:
                return None
            items[k] = Run(x.text.lstrip()[m.end():], x.look, x.href)
            return replace(p, items=items)
    return None


def _para(inl: list) -> dict:
    return {"t": "Para", "c": inl}


def _div(classes: list, blocks: list, kv: Optional[list] = None) -> dict:
    return {"t": "Div", "c": [["", classes, kv or []], blocks]}


def _header(level: int, inl: list, classes: list) -> dict:
    return {"t": "Header", "c": [level, ["", classes, []], inl]}


def _has_table(p: Para) -> bool:
    return any(isinstance(x, Table) for x in p.items)


# A caption under a table names it; the roles a caption set there has in
# the older templates (Design Discourse sets one in its epigraph source).
_CAPTION_BELOW = re.compile(r"(?:table|figure|exhibit)\s+[\w.-]+\s*(?:[:.]|$)", re.I)
_CAPTION_ROLES = ("p", "", "caption", "epigraph-source", "table-note")
# A line print sets where a table runs on to the next page.
def _running_head(story: Story, body: List[Para]) -> bool:
    """Whether `story` is a running head set by hand in a frame of its own:
    one short paragraph, not a heading, that repeats the start of the title
    of the chapter it sits in (Design Discourse's "Preface" on page xv)."""
    if len(story.paras) != 1 or story.paras[0].role in _HEADING_ROLES:
        return False
    words = _alnum(story.paras[0].text())
    if not 4 <= len(words) <= 80:
        return False
    title = next((p for p in reversed(body) if p.role == "chapter"), None)
    return title is not None and _alnum(title.text()).lstrip("0123456789").startswith(words)


_RUNS_ON = re.compile(r"\(?(?:more|continued|cont(?:inued|’d|'d)? on next page)\)?\.?", re.I)


def _note_mark(p: Para) -> Optional[str]:
    """The mark a note opens with, set as a superscript ("¹ The number of
    …"), or None."""
    first = next((x for x in p.items if isinstance(x, Run) and x.text.strip()), None)
    return first.text.strip() if first is not None and first.look[3] else None


def _table_marks(t: Table) -> set:
    """The note marks set as superscripts in a table's cells."""
    return {x.text.strip() for q in walk_paras(t.paras()) for x in q.items
            if isinstance(x, Run) and x.look[3] and x.text.strip()}


def _gather_notes(body: List[Para], report: List[str]) -> List[Para]:
    """Notes to a table that print sets in a frame of their own, which the
    reading order puts somewhere else, moved under the table: a story
    whose every paragraph is a note keyed to a mark in the table that no
    note near it has."""
    i = 0
    while i < len(body):
        p = body[i]
        marks = set().union(*(_table_marks(x) for x in p.items if isinstance(x, Table)))
        missing = marks - {_note_mark(q) for q in body[i + 1:i + 8] if q.story == p.story}
        j = i + 1
        while missing and j < min(len(body), i + 400):
            k = j
            while k < len(body) and body[k].story == body[j].story:
                k += 1
            found = [_note_mark(q) for q in body[j:k]]
            if body[j].story != p.story and all(m in missing for m in found):
                body = body[:i + 1] + body[j:k] + body[i + 1:j] + body[k:]
                report.append(f"Note{'s' if len(found) > 1 else ''} {', '.join(found)} to a table, "
                              f"set in a frame of {'their' if len(found) > 1 else 'its'} own, "
                              f"moved under it.")
                break
            j = k
        i += 1
    return body


def _split_at_tabs(p: Para) -> List[Para]:
    """`p` cut wherever a tab stands between two pieces of its text."""
    pieces: List[list] = [[]]
    for x in p.items:
        if isinstance(x, Run) and "\t" in x.text:
            for k, part in enumerate(re.split(r"\t+", x.text)):
                if k:
                    pieces.append([])
                if part:
                    pieces[-1].append(Run(part, x.look, x.href))
        else:
            pieces[-1].append(x)
    return [replace(p, items=items) for items in pieces]


def _lines(c: Cell, at_tabs: bool) -> List[Para]:
    """A cell's printed lines: its paragraphs with text in them, or with
    `at_tabs`, each piece of text a tab sets apart. A page start on a line
    with no text goes with the next line."""
    out: List[Para] = []
    held: list = []
    for p in c.paras:
        for q in (_split_at_tabs(p) if at_tabs else [p]):
            if q.empty():
                held += [x for x in q.items if isinstance(x, Marker)]
                continue
            out.append(replace(q, items=held + q.items) if held else q)
            held = []
    if held and out:
        out[-1] = replace(out[-1], items=out[-1].items + held)
    return out


# In a table that stacks its sub-rows as lines in each cell: a line of a
# cell of figures (a count, a percentage, a sum, a dash for none), and
# the longest line of a row's label.
_FIGURE_LINE = re.compile(r"\(?[-–—+±]?[$€£]?\s?\d[\d.,]*\s?%?\)?|[-–—]+|n/?a", re.I)
_STACK_LABEL = 100


def unstack(t: Table) -> Tuple[Table, Dict[int, int], int]:
    """A table that sets its sub-rows as lines stacked in each cell of one
    row (older templates: a category, then the courses under it, each
    line's figures in the cells beside it), made one row per line.

    A row is split where every cell holds the same number of lines, two or
    more, and every cell but the label's holds figures. Where the labels alone
    do not agree, a label that a tab sets on a second line is taken as two
    lines. Returns the table, the level of each row (1 for a row's first
    line; below it, deeper for each further indent of the label), and the
    number of rows split. A table with none split comes back as it was.
    """
    grid = t.grid()
    n = len(grid)
    plan: Dict[int, List[List[Para]]] = {}
    for r in range(t.header_rows, n - t.footer_rows):
        row = grid[r]
        if not row or any(c.rows > 1 or c.cols > 1 for c in row) or any(
                _has_table(q) for c in row for q in c.paras):
            continue
        for at_tabs in (False, True):
            lines = [_lines(c, at_tabs) for c in row]
            k = len(lines[0])
            if k >= 2 and len(row) >= 2 and all(len(l) == k for l in lines) and all(
                    len(_clean(q.text())) <= _STACK_LABEL if j == 0
                    else _FIGURE_LINE.fullmatch(_clean(q.text()))
                    for j, l in enumerate(lines) for q in l):
                plan[r] = lines
                break
    if not plan:
        return t, {}, 0
    sub = sorted({l[0][m].indent for l in plan.values() for m in range(1, len(l[0]))})
    cells: List[Cell] = []
    levels: Dict[int, int] = {}
    at = 0
    for r, row in enumerate(grid):
        if r in plan:
            lines = plan[r]
            for m in range(len(lines[0])):
                for c, l in zip(row, lines):
                    cells.append(Cell(at + m, c.col, 1, 1, [l[m]], c.style))
                levels[at + m] = 1 if m == 0 else 2 + sub.index(lines[0][m].indent)
            at += len(lines[0])
        else:
            for c in row:
                cells.append(replace(c, row=at))
            if t.header_rows <= r < n - t.footer_rows:
                levels[at] = 1
            at += 1
    return replace(t, row_count=at, cells=cells), levels, len(plan)


class Converter:
    def __init__(self, book: Book, figures: Dict[str, str]):
        self.book = book
        self.figures = figures
        self.report = book.report
        self.level = 1          # the level a chapter title takes
        self.ids: set = set()
        self.pictures_seen: set = set()     # placed in a figure, or reported as left out
        self.number = None                  # a chapter number waiting for its title
        self.counts: Dict[tuple, int] = {}  # InDesign's running list numbers
        self.plain_list: Dict[str, int] = {}  # list paragraphs print sets with no mark

    def unique(self, base: str) -> str:
        """`base`, or `base-2` and on where a chapter numbers its tables or
        figures the way another one does."""
        out, k = base, 1
        while out in self.ids:
            k += 1
            out = f"{base}-{k}"
        self.ids.add(out)
        return out

    def inlines(self, p: Para, items: Optional[list] = None) -> list:
        return _Inlines(self, p.base)(p.items if items is None else items)

    def note(self, note: Note) -> list:
        blocks = []
        for k, p in enumerate(note.paras):
            items = list(p.items)
            if k == 0 and items and isinstance(items[0], Run):
                text = items[0].text.lstrip(" \t")
                m = re.match(r"(\d{1,2}) (?=[A-Z“])", text)
                if m:
                    # A number typed into the note where InDesign already
                    # numbers it: the print shows both.
                    self.report.append(f"Dropped the number “{m.group(1)}” typed at "
                                       f"the start of the note “{_clean(text)[:50]}…”.")
                    text = text[m.end():]
                items[0] = Run(text, items[0].look, items[0].href)
            blocks.append(_para(self.inlines(p, items)))
        return blocks

    def heading_text(self, p: Para) -> list:
        items = [Run(re.sub(r"\s+", " ", i.text.translate(_DROP).replace("\u2028", " ")
                            .translate(_SPACES)), i.look, i.href)
                 if isinstance(i, Run) else i for i in p.items]
        # A heading's emphasis is the style's, and its line break is the
        # layout's: neither belongs in the outline.
        items = [Run(i.text.replace("\u2028", " "), i.look, None) if isinstance(i, Run) else i
                 for i in items if not isinstance(i, Marker)]
        markers = [i for i in p.items if isinstance(i, Marker)]
        # The heading's own setting is whatever most of it is set in, and
        # only a change of slant inside it means anything: a book title.
        weight: Dict[tuple, int] = {}
        for x in items:
            if isinstance(x, Run):
                weight[x.look] = weight.get(x.look, 0) + len(x.text.strip())
        base = max(weight, key=weight.get) if weight else p.base
        items = [Run(x.text, (x.look[0],) + base[1:], x.href) if isinstance(x, Run) else x
                 for x in items]
        inl = _Inlines(self, base)(items)
        return inl, markers

    def blocks(self, paras: List[Para]) -> list:
        out: list = []
        i = 0
        in_part = False
        while i < len(paras):
            p = paras[i]
            role = p.role or "p"
            caption = None
            if role == "table-title" or (role == "caption"
                                         and re.match(r"Table\s+\w", _clean(p.text()))):
                # A title may have a line of its own between it and its
                # table, a lead-in set in the body style; that line stays
                # where it is, above the table.
                lead = (i + 2 < len(paras) and not _has_table(paras[i + 1])
                        and _has_table(paras[i + 2])
                        and paras[i + 1].role not in ("table-title", "part", "chapter", "head1",
                                                      "head2", "head3", "head4"))
                if lead:
                    out.extend(self.blocks([paras[i + 1]]))
                if lead or (i + 1 < len(paras) and _has_table(paras[i + 1])):
                    caption, i = p, i + 1 + lead
                    p = paras[i]
                    role = p.role or "p"
            if _has_table(p):
                notes = []
                while (i + 1 < len(paras) and paras[i + 1].role == "table-note"
                       and not _has_table(paras[i + 1])):
                    i += 1
                    notes.append(paras[i])
                below = self.caption_below(paras, i, p) if caption is None and not notes else None
                if below:
                    caption, notes, i = below
                out.extend(self.table_para(p, caption, notes))
                i += 1
                continue
            if role == "chapter-number" and i + 1 < len(paras) and paras[i + 1].role == "chapter":
                # The number set above a chapter's title: one heading with it.
                self.number = self.heading_text(p)
                i += 1
                continue
            if role in ("part", "chapter", "head1", "head2", "head3", "head4"):
                inl, markers = self.heading_text(p)
                if role == "chapter" and self.number:
                    num, held = self.number
                    inl = [{"t": "Span", "c": [["", ["chapter-number"], []], num]},
                           {"t": "Space"}] + inl
                    markers = held + markers
                self.number = None
                title = _clean(p.text()).lower()
                if role == "part":
                    in_part = True
                    level, cls = 1, ["part"]
                elif role == "chapter":
                    if title in BACK_MATTER:
                        in_part = False
                    level, cls = (2 if in_part else 1), ["chapter"]
                    self.level = level
                else:
                    level, cls = self.level + int(role[-1]), []
                if p.base[2]:
                    # Set in small capitals by its style, over text typed
                    # in lower case: the class shows it so.
                    cls = cls + ["smallcaps"]
                out.append(_header(level, inl, cls))
                if markers:
                    out.append(_para([{"t": "RawInline", "c": ["html", _marker_html(m.label)]}
                                      for m in markers]))
                i += 1
                continue
            if role in ("author", "affiliation"):
                people = []
                while i < len(paras) and paras[i].role in ("author", "affiliation"):
                    q = paras[i]
                    if q.role == "author" or not people:
                        people.append(self.inlines(q))
                    else:
                        people[-1] = people[-1] + [{"t": "LineBreak"}] + self.inlines(q)
                    i += 1
                out.append(_div(["chapter-authors"], [_para(x) for x in people]))
                continue
            if role == "doi":
                out.append(_div(["doi"], [_para(self.inlines(p))]))
            elif role == "abstract":
                if re.match(r"\s*keywords?\s*:", p.text(), re.I):
                    out.append(_div(["keywords"], [_para(self.inlines(p))]))
                else:
                    out.append(_div(["abstract"], [_para(self.inlines(p))],
                                    [["role", "doc-abstract"]]))
            elif role in ("quote-only", "quote-first", "quote", "quote-open"):
                group = [p]
                if role in ("quote-first", "quote"):
                    while i + 1 < len(paras) and paras[i + 1].role == "quote":
                        i += 1
                        group.append(paras[i])
                while (group[-1].role == "quote-open" and i + 1 < len(paras)
                       and paras[i + 1].role in ("quote-open", "quote-only", "quote")):
                    i += 1
                    group.append(paras[i])
                out.append({"t": "BlockQuote", "c": [_para(self.inlines(q)) for q in group]})
            elif role in ("ol-first", "ol", "ul-first", "ul", "ol2", "ul2"):
                blocks, i = self.list_blocks(paras, i)
                out.extend(blocks)
                continue
            elif role == "separator":
                # A row of ornaments between sections ("~~~"): a break a
                # screen reader names, not text.
                markers = [x for x in p.items if isinstance(x, Marker)]
                if markers:
                    out.append(_para([{"t": "RawInline", "c": ["html", _marker_html(m.label)]}
                                      for m in markers]))
                out.append({"t": "HorizontalRule"})
            elif role == "index":
                group = [p]
                while i + 1 < len(paras) and paras[i + 1].role == "index":
                    i += 1
                    group.append(paras[i])
                out.append(_div(["index"], [_para(self.inlines(q)) for q in group]))
            elif role == "ref":
                group = [p]
                while i + 1 < len(paras) and paras[i + 1].role == "ref":
                    i += 1
                    group.append(paras[i])
                out.append(_div(["references"], [_para(self.inlines(q)) for q in group]))
            elif role == "figure":
                pics = [x for x in p.items if isinstance(x, Picture)]
                caption = None
                if i + 1 < len(paras) and paras[i + 1].role == "caption":
                    i += 1
                    caption = paras[i]
                markers = [x for x in p.items if isinstance(x, Marker)]
                if markers:
                    out.append(_para([{"t": "RawInline", "c": ["html", _marker_html(m.label)]}
                                      for m in markers]))
                for k, pic in enumerate(pics):
                    out.append(self.figure(pic, caption if k == len(pics) - 1 else None))
            elif role == "epigraph":
                group = [_para(self.inlines(p))]
                if i + 1 < len(paras) and paras[i + 1].role == "epigraph-source":
                    i += 1
                    group.append(_div(["epigraph-source"], [_para(self.inlines(paras[i]))]))
                out.append(_div(["epigraph"], [{"t": "BlockQuote", "c": group}]))
            elif role.startswith("sms-"):
                msgs = []
                sender = ""
                held: list = []         # page starts that fell on a sender's name
                while i < len(paras) and paras[i].role.startswith("sms-"):
                    q = paras[i]
                    if held and q.role != "sms-name":
                        q = replace(q, items=held + q.items)
                        held = []
                    if q.role == "sms-name":
                        sender = _clean(q.text())
                        held.extend(x for x in q.items if isinstance(x, Marker))
                    elif q.role == "sms-left":
                        label = [{"t": "Span", "c": [["", ["sender"], []],
                                                    [{"t": "Str", "c": sender}]]},
                                 {"t": "Span", "c": [["", ["visually-hidden"], []],
                                                    [{"t": "Str", "c": ":"}]]},
                                 {"t": "Space"}] if sender else []
                        msgs.append(_div(["message", "received"], [_para(label + self.inlines(q))]))
                    elif q.role == "sms-right-first" or not msgs or "sent" not in msgs[-1]["c"][0][1]:
                        label = [{"t": "Span", "c": [["", ["visually-hidden"], []],
                                                    [{"t": "Str", "c": SENT_LABEL}]]},
                                 {"t": "Space"}]
                        msgs.append(_div(["message", "sent"], [_para(label + self.inlines(q))]))
                    else:
                        # Print breaks a long reply over several paragraphs
                        # to fit the bubble; it is one message.
                        last = msgs[-1]["c"][1][-1]["c"]
                        last.extend([{"t": "Space"}] + self.inlines(q))
                    i += 1
                out.append(_div(["text-messages"], msgs))
                self.report.append(
                    f"A text-message exchange (“{_clean(paras[i - 1].text())[:40]}…”): "
                    f"the reply side, which print shows only by position, reads "
                    f"“{SENT_LABEL}” to a screen reader. Check the label.")
                continue
            elif role in ("syllabus-first", "syllabus"):
                group = [p]
                while i + 1 < len(paras) and paras[i + 1].role == "syllabus":
                    i += 1
                    group.append(paras[i])
                out.append(_div(["syllabus"], [_para(self.inlines(q)) for q in group]))
            elif role == "caption":
                pics = [x for x in p.items if isinstance(x, Picture) and not x.artifact]
                if pics:
                    # The picture anchored in its own caption, as some books
                    # set it: the figure is the picture with that caption.
                    for k, pic in enumerate(pics):
                        out.append(self.figure(pic, p if k == len(pics) - 1 else None))
                else:
                    out.append(_div(["caption"], [_para(self.inlines(p))]))
            elif role == "table-title":
                self.report.append(f"A table title with no table after it: "
                                   f"“{_clean(p.text())[:60]}”.")
                out.append(_div(["table-title"], [_para(self.inlines(p))]))
            elif role == "table-note":
                out.append(_div(["table-notes"], [_para(self.inlines(p))]))
            elif role == "note":
                self.report.append(f"A footnote paragraph outside a footnote: "
                                   f"“{_clean(p.text())[:50]}”.")
                out.append(_para(self.inlines(p)))
            else:
                inl = self.inlines(p)
                if inl:
                    out.append(_para(inl))
                pics = [x for x in p.items if isinstance(x, Picture)]
                for pic in pics:
                    if not pic.artifact:
                        self.pictures_seen.add(id(pic))
                        self.report.append(f"A picture ({pic.link}) in a {p.style} paragraph "
                                           f"was left out.")
            i += 1
        return out

    def caption_below(self, paras: List[Para], i: int, p: Para, peek: bool = False):
        """A caption set under its table, as older templates do: the line
        that names the table ("table 1: the data …", "Figure 2a. …"), after
        at most two short lines (its notes). Notes keyed to the table's
        marks that follow the caption are its notes too. Returns (caption,
        notes, index of the last of them), or None."""
        marks = set().union(*(_table_marks(x) for x in p.items if isinstance(x, Table)))
        between: List[Para] = []
        j = i + 1
        while j < len(paras) and len(between) <= 2:
            q = paras[j]
            text = _clean(q.text())
            if (q.empty() or _has_table(q) or q.role not in _CAPTION_ROLES
                    or any(isinstance(x, Picture) for x in q.items)):
                return None
            if _CAPTION_BELOW.match(text) and len(text) <= 200:
                nxt = paras[j + 1] if j + 1 < len(paras) else None
                if nxt is not None and any(isinstance(x, Picture) for x in nxt.items):
                    return None                 # a figure's caption
                if nxt is not None and _has_table(nxt) and (
                        peek or not self.caption_below(paras, j + 1, nxt, peek=True)):
                    return None                 # the title of the table after it
                notes = list(between)
                while (j + 1 < len(paras) and marks
                       and _note_mark(paras[j + 1]) in marks):
                    j += 1
                    notes.append(paras[j])
                if not peek:
                    self.report.append(f"Table “{text[:60]}”: its caption is set under it; "
                                       f"made its caption.")
                return q, notes, j
            if len(text) > 120:
                return None
            between.append(q)
            j += 1
        return None

    def list_blocks(self, paras: List[Para], i: int) -> Tuple[list, int]:
        """The list that starts at `paras[i]`, and the index after it. Items
        set at the second level are a list inside the item above them."""
        level = 2 if paras[i].role in ("ol2", "ul2") else 1
        kind = paras[i].role[:2]
        firsts = ("ol", "ul", "ol-first", "ul-first") if level == 1 else ("ol2", "ul2")
        run: List[Tuple[Para, List[Para]]] = []
        j = i
        while j < len(paras):
            r = paras[j].role
            if level == 1 and r in ("ol2", "ul2") and run:
                run[-1][1].append(paras[j])
            elif r in firsts and r[:2] == kind and (j == i or not r.endswith("-first")):
                run.append((paras[j], []))
            else:
                break
            j += 1
        return self.list_level(run, level), j

    def list_level(self, run: List[Tuple[Para, List[Para]]], level: int) -> list:
        """One level of a list. Its numbers are InDesign's count, so a list
        broken by a paragraph between its items goes on where it left off;
        a number typed into the text is taken from the text. A paragraph in
        a list style that print sets with no bullet or number is kept as a
        paragraph."""
        out: list = []
        items: list = []
        kind = None
        attrs: list = []
        last = None

        def flush():
            nonlocal items
            if items:
                out.append({"t": "OrderedList", "c": [attrs, items]} if kind == "ol"
                           else {"t": "BulletList", "c": items})
            items = []

        for q, children in run:
            k = q.role[:2]
            shown, n, restart, typed = self.list_mark(q, k, level)
            if shown is None:
                flush()
                self.plain_list[q.style] = self.plain_list.get(q.style, 0) + 1
                out.append(_para(self.inlines(q)))
                out.extend(self.list_level([(c, []) for c in children], 2))
                continue
            # A restart at the number that comes next anyway (Radical's
            # "b." set to start at 2) goes on with the same list.
            if items and (k != kind or (k == "ol" and n != last + 1)):
                flush()
            if not items:
                kind = k
                attrs = ([n, {"t": "Decimal"}, {"t": typed}] if typed
                         else _list_attrs(q, n)) if k == "ol" else []
            body = [{"t": "Plain", "c": self.inlines(shown)}]
            body += self.list_level([(c, []) for c in children], 2)
            items.append(body)
            last = n
        flush()
        return out

    def list_mark(self, q: Para, kind: str, level: int) -> tuple:
        """(the paragraph as set, its number, whether its number starts
        again, the delimiter of a number typed into it), or Nones for a
        paragraph print sets with no bullet or number."""
        shown_as = q.numbering.get("BulletsAndNumberingListType", "")
        listname = q.numbering.get("AppliedNumberingList", "")
        if level == 1:
            # InDesign starts the count of the level below again here.
            self.counts[(q.story, listname, 2)] = 0
        if kind == "ul":
            if shown_as == "BulletList":
                return q, None, False, None
            bare = _strip_typed(q, _TYPED_BULLET)
            return (bare, None, False, None) if bare else (None, None, False, None)
        if shown_as == "NumberedList":
            key = (q.story, listname, level)
            restart = q.numbering.get("NumberingContinue") == "false"
            n = int(q.numbering.get("NumberingStartAt") or 1) if restart else self.counts.get(key, 0) + 1
            self.counts[key] = n
            return q, n, restart, None
        m = _TYPED_NUMBER.match(_lead_text(q))
        if m:
            return (_strip_typed(q, _TYPED_NUMBER), int(m.group(1)), False,
                    "OneParen" if m.group(2) == ")" else "Period")
        return None, None, False, None

    def table_para(self, p: Para, caption: Optional[Para], notes: List[Para]) -> list:
        """A paragraph that holds a table: the text around the table, the
        table, and the notes set after it. Text after the table in a Table
        Notes paragraph is a note."""
        segs: list = []
        cur: list = []
        for x in p.items:
            if isinstance(x, Table):
                segs.extend([cur, x])
                cur = []
            else:
                cur.append(x)
        as_note = p.role == "table-note"
        tables = [x for x in segs if isinstance(x, Table)]
        out = []
        for x in segs:
            if isinstance(x, Table):
                extra = []
                if x is tables[-1]:
                    tail = self.inlines(p, cur) if as_note else []
                    extra = ([_para(tail)] if tail else []) + [_para(self.inlines(q)) for q in notes]
                out.append(self.table(x, caption if x is tables[0] else None, extra))
            else:
                inl = self.inlines(p, x)
                if inl:
                    out.append(_para(inl))
        if not as_note:
            inl = self.inlines(p, cur)
            if inl:
                out.append(_para(inl))
        return out

    def table(self, t: Table, caption: Optional[Para], notes: list) -> dict:
        """A table, in a `table` div that carries what Markdown cannot: the
        print's column widths and whether the first column heads its rows.
        `epub_tables` puts them back for the EPUB.

        Header rows are InDesign's. A table set without one whose first
        rows are set in the Table Header style has them made header rows (or
        its first row, where only that row is set bold); a
        count of header rows that runs past the rows set as headers is cut
        back to them. A row of the body set as a header is the head of the
        rows under it, and is marked so with a `table-section` span.
        """
        if caption is not None:
            name = f"“{_clean(caption.text())[:60]}”"
        else:
            first = next((_clean(q.text()) for row in t.grid() for c in row for q in c.paras
                          if q.text().strip()), "")
            name = f"starting “{first[:40]}”"
        before = t.row_count
        t, levels, split = unstack(t)
        if split:
            self.report.append(
                f"Table {name}: {split} row{'s' if split > 1 else ''} stack{'' if split > 1 else 's'} "
                f"{'their' if split > 1 else 'its'} sub-rows as lines in each cell; made one row "
                f"per line ({before} rows became {t.row_count}), with the indents as levels.")
        grid = t.grid()
        n = len(grid)

        def head_cell(c: Cell) -> bool:
            filled = [q for q in c.paras if not q.empty()]
            return bool(filled) and (all(q.role == "table-head" for q in filled)
                                     or "head" in c.style.rsplit(":", 1)[-1].lower())

        def head_row(r: int) -> bool:
            cells = [c for c in grid[r] if c.filled()]
            return bool(cells) and all(head_cell(c) for c in cells)

        def full_width(r: int) -> bool:
            return len(grid[r]) == 1 and grid[r][0].cols >= t.columns

        def bold_row(r: int) -> bool:
            """Every word of the row set bold, by hand rather than by style."""
            runs = [x for c in grid[r] for q in c.paras for x in q.items
                    if isinstance(x, Run) and x.text.strip()]
            return bool(runs) and all(x.look[1] for x in runs)

        foot = min(t.footer_rows, n)
        head = t.header_rows
        styled = any(head_cell(c) for row in grid for c in row)
        set_as_heads = 0
        while set_as_heads < n - foot and head_row(set_as_heads):
            set_as_heads += 1
        # Rows made header rows here stop at a row that is one cell across
        # the table: under the column headers, that row heads the rows
        # below it ("Participation Expectations" above the participation
        # rows), not the columns.
        lead = 0
        while lead < n - foot and head_row(lead) and not (lead and full_width(lead)):
            lead += 1
        if head and styled and 0 < set_as_heads < head:
            self.report.append(f"Table {name}: InDesign sets {head} header rows but only the "
                               f"first {set_as_heads} are set as headers; kept {set_as_heads}.")
            head = set_as_heads
        elif not head and 0 < lead < n - foot:
            head = lead
            self.report.append(f"Table {name}: the first {'row is' if lead == 1 else f'{lead} rows are'} "
                               f"set in a header style but not made a header row in InDesign; "
                               f"made {'a header row' if lead == 1 else 'header rows'}.")
        elif not head and not styled and n - foot > 1 and bold_row(0) and not bold_row(1):
            # Older books set a header row apart by setting it bold.
            head = 1
            self.report.append(f"Table {name}: the first row is set bold, apart from the rows "
                               f"under it, but not made a header row in InDesign; made a "
                               f"header row.")
        head = min(head, n - foot)
        body = list(range(head, n - foot))
        sections = {r for r in body if head_row(r)}
        if len(sections) == len(body):
            sections = set()
        plain = [r for r in body if r not in sections and grid[r]]
        row_heads = bool(plain) and all(grid[r][0].col == 0 and head_cell(grid[r][0])
                                        for r in plain)
        # A table of stacked sub-rows names its rows in its first column.
        row_heads = row_heads or bool(split)
        if not head and not row_heads:
            self.report.append(f"Table {name} has no header row: check whether its first row "
                               f"or column should be one.")

        def row(r: int) -> list:
            cells, marked = [], r not in sections
            for k, c in enumerate(grid[r]):
                blocks = self.blocks(c.paras)
                if len(blocks) == 1 and blocks[0]["t"] == "Para":
                    blocks = [{"t": "Plain", "c": blocks[0]["c"]}]
                for b in blocks if not marked else []:
                    if b["t"] in ("Plain", "Para"):
                        b["c"] = [{"t": "Span", "c": [["", ["table-section"], []], b["c"]]}]
                        marked = True
                        break
                if (k == 0 and r in levels and head <= r < n - foot and blocks
                        and blocks[0]["t"] in ("Plain", "Para")):
                    # The row's level, for epub_tables to make the label
                    # head its row and the rows under it.
                    blocks[0]["c"] = [{"t": "Span", "c": [["", [f"table-level-{levels[r]}"], []],
                                                          blocks[0]["c"]]}]
                cells.append([["", [], []], {"t": "AlignDefault"}, c.rows, c.cols, blocks])
            return [["", [], []], cells]

        tid = ""
        cap: list = []
        if caption is not None:
            cap = [{"t": "Plain", "c": self.inlines(caption)}]
            m = re.match(r"Table\s+([A-Z]?\d+(?:\.\d+)*)", _clean(caption.text()), re.I)
            if m:
                tid = self.unique("table-" + m.group(1).lower().replace(".", "-"))
        attr = ["", [], []]
        table = {"t": "Table", "c": [
            [tid, [], []], [None, cap],
            [[{"t": "AlignDefault"}, {"t": "ColWidthDefault"}]] * t.columns,
            [attr, [row(r) for r in range(head)]],
            [[attr, 0, [], [row(r) for r in body]]],
            [attr, [row(r) for r in range(n - foot, n)]],
        ]}
        kv = []
        total = sum(t.widths)
        if total > 0 and len(t.widths) == t.columns:
            kv.append(["widths", " ".join(f"{w / total:.3f}" for w in t.widths)])
        if row_heads:
            kv.append(["row-heads", "1"])
        return _div(["table"], [table] + ([_div(["table-notes"], notes)] if notes else []), kv)

    def figure(self, pic: Picture, caption: Optional[Para]) -> dict:
        self.pictures_seen.add(id(pic))
        src = self.figures.get(pic.link)
        if not src:
            self.report.append(f"No image file for {pic.link}.")
            src = "assets/missing.png"
        if not pic.alt:
            self.report.append(f"{pic.link} has no alt text.")
        elif pic.ai:
            self.report.append(f"{pic.link}'s alt text was generated by InDesign: check it.")
        cap = self.inlines(caption) if caption is not None else []
        kv = [["fig-alt", pic.alt]] if pic.alt else []
        m = re.match(r"Figure\s+(\d+[.\d]*)", _clean(caption.text())) if caption else None
        fid = self.unique("figure-" + m.group(1).rstrip(".").replace(".", "-")) if m else ""
        image = {"t": "Image", "c": [[fid, [], kv], cap, [src, ""]]}
        # Graphion's dialect: an image alone in a paragraph is a figure, its
        # bracket the caption and `fig-alt` the description.
        return _para([image])


def to_ast(book: Book, figures: Dict[str, str], api: list) -> dict:
    conv = Converter(book, figures)
    blocks = []
    if book.front:
        # Print has no heading here; without one the contents would list the
        # series and copyright pages under the book's own title.
        head = _header(1, _tokens(FRONT_HEADING), ["front-matter-heading", "visually-hidden"])
        blocks.append(head)
        blocks.append(_div(["front-matter"], _front_blocks(conv, book.front)))
        book.report.append(f"Added a heading, \u201c{FRONT_HEADING}\u201d, over the series "
                           f"and copyright pages: hidden on screen, heard and listed in the "
                           f"contents.")
    blocks.extend(conv.blocks(book.body))
    for style, n in sorted(conv.plain_list.items()):
        book.report.append(f"{n} paragraph{'s' if n > 1 else ''} in the list style “{style}” "
                           f"{'have' if n > 1 else 'has'} no bullet or number in print; kept as "
                           f"{'paragraphs' if n > 1 else 'a paragraph'}.")
    # A picture no part of the conversion placed or reported: say so,
    # rather than let a figure go missing from the EPUB unremarked.
    for p in walk_paras(book.body):
        for x in p.items:
            if isinstance(x, Picture) and not x.artifact and id(x) not in conv.pictures_seen:
                book.report.append(f"A picture ({x.link}) in a {p.style} paragraph was left out.")
    return {"pandoc-api-version": api, "meta": {}, "blocks": blocks}


def _count(node, kind: str) -> int:
    """How many Pandoc elements of `kind` are in `node`, at any depth."""
    if isinstance(node, dict):
        return (node.get("t") == kind) + sum(_count(v, kind) for v in node.values())
    if isinstance(node, list):
        return sum(_count(v, kind) for v in node)
    return 0


def _front_blocks(conv: Converter, paras: List[Para]) -> list:
    out = []
    for p in paras:
        cls = {"Front Matter:Series Title": "series-title",
               "Front Matter:Front Matter Headings": "series-title",
               "Front Matter:Series Editor": "series-editor",
               "Front Matter:Page 2 Book List": "book-list",
               "Front Matter:Copyright Page": "copyright"}.get(p.style, "front")
        out.append(_div([cls], [_para(conv.inlines(p))]))
    return out


def _pandoc_api() -> list:
    out = subprocess.run([PANDOC, "-f", "markdown", "-t", "json"], input=b"",
                         capture_output=True, check=True).stdout
    return json.loads(out)["pandoc-api-version"]


def _title_text(title) -> str:
    """The main title, from book.yaml's title as a string or as Pandoc's
    typed list of titles."""
    if isinstance(title, list):
        return next((t.get("text", "") for t in title if t.get("type") == "main"), "")
    return str(title or "")


def book_roles(cfg: dict, book_dir: Path) -> Dict[str, str]:
    """book.yaml's `roles:`, a map of style names to roles, or the path
    (from the book's folder) of a YAML file that holds one, as a template
    shared by several books."""
    roles = cfg.get("roles") or {}
    if isinstance(roles, str):
        roles = yaml.safe_load((book_dir / roles).read_text(encoding="utf-8")) or {}
    return {str(k): str(v) for k, v in roles.items()}


def _front_matter_yaml(book: Book, extra: dict) -> str:
    meta = dict(extra)
    if meta.get("subtitle") and isinstance(meta.get("title"), str):
        # Pandoc writes a subtitle into the package only from a typed title.
        meta["title"] = [{"type": "main", "text": meta["title"]},
                         {"type": "subtitle", "text": meta.pop("subtitle")}]
    return "---\n" + yaml.safe_dump(meta, sort_keys=False, allow_unicode=True,
                                    width=10_000) + "---\n\n"


def to_markdown(idml: Path, out_dir: Path, meta: dict, figures: Dict[str, str],
                pdf: Optional[Path] = None, roles: Optional[Dict[str, str]] = None) -> List[str]:
    """Write `book.md` and return the report. `roles` is the book's own map
    of paragraph styles to roles (see `role_of`)."""
    title = _title_text(meta.get("title", ""))
    early: List[str] = []
    pages = page_starts(pdf, report=early) if pdf else []
    book = read_book(idml, roles, title, pages)
    book.report[:0] = early
    if pdf:
        pages = title_pages(pages, book.meta.get("title_full") or title)
        order = book.front + book.body
        listed: List[str] = []
        missed = place_pages(order, pages, contents=book.contents, in_contents=listed)
        if listed:
            book.report.append(f"Page{'s' if len(listed) > 1 else ''} {', '.join(listed)} "
                               f"print{'' if len(listed) > 1 else 's'} the contents, which the "
                               f"EPUB gives as its own; marked at the next page.")
        if missed:
            book.report.append("Pages not found in the text, so marked at the next page "
                               "that was: " + ", ".join(missed) + ".")
        book.report.append(f"{len(pages)} pages in the PDF; page list made from its labels.")
    api = _pandoc_api()
    ast = to_ast(book, figures, api)
    md = subprocess.run(
        # No simple or multiline tables: neither can hold an empty row (a
        # blank form, TPC's Table 9.2), which reads back as paragraphs.
        # Pipe tables stay, and with them the escaping of `|` in text.
        [PANDOC, "-f", "json", "-t", "markdown-smart-simple_tables-multiline_tables",
         "--wrap=none"],
        input=json.dumps(ast).encode("utf-8"), capture_output=True, check=True,
    ).stdout.decode("utf-8").replace("\r\n", "\n")    # Pandoc writes CRLF on Windows
    if pdf:
        # Every page placed has to reach the Markdown: a paragraph folded into
        # another (a sender's name, a heading) can drop what it held.
        placed = [m.label for p in walk_paras(book.front + book.body) for m in p.items
                  if isinstance(m, Marker)]
        written = set(re.findall(r'aria-label="([^"]+)"', md))
        lost = [l for l in placed if l not in written]
        if lost:
            raise ValueError(f"Page markers lost on the way to Markdown: {', '.join(lost)}")
    # Every table has to read back as one: Markdown has table forms that
    # cannot hold every table, and what they drop reads back as paragraphs.
    back = json.loads(subprocess.run([PANDOC, "-f", "markdown-smart", "-t", "json"],
                                     input=md.encode("utf-8"), capture_output=True,
                                     check=True).stdout)
    made, read = _count(ast["blocks"], "Table"), _count(back["blocks"], "Table")
    if read != made:
        raise ValueError(f"Tables lost on the way to Markdown: {made} made, {read} read back.")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "book.md").write_text(_front_matter_yaml(book, meta) + md, encoding="utf-8",
                                     newline="\n")
    (out_dir / "idml-facts.yaml").write_text(
        yaml.safe_dump(book.meta, sort_keys=False, allow_unicode=True, width=10_000),
        encoding="utf-8", newline="\n")
    return book.report


# --------------------------------------------------------------------------
# Figures from the PDF
# --------------------------------------------------------------------------


def figures_from_pdf(pdf: Path, idml: Path, out_dir: Path,
                     profile: Optional[Path] = None,
                     roles: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """The interior figures, taken from the PDF in the order the IDML places
    them, converted to sRGB. Returns {linked file name: asset path}.

    Pages are matched by their captions: the n-th figure of the IDML is the
    image on the page that prints the n-th figure caption. A count that does
    not agree is an error rather than a guess.
    """
    import pikepdf
    import pdfplumber
    from PIL import Image, ImageChops, ImageCms

    book = read_book(idml, roles)
    pics = []
    for i, p in enumerate(book.body):
        for x in p.items:
            if isinstance(x, Picture) and not x.artifact:
                if p.role == "caption":
                    cap = p             # the picture anchored in its own caption
                elif i + 1 < len(book.body) and book.body[i + 1].role == "caption":
                    cap = book.body[i + 1]
                else:
                    cap = None
                m = re.match(r"Figure\s+(\d+(?:\.\d+)*)", _clean(cap.text())) if cap else None
                pics.append((x, m.group(1) if m else None))
    found: List[Tuple[str, object]] = []
    doc = pikepdf.open(pdf)
    with pdfplumber.open(pdf) as pl:
        for i, page in enumerate(pl.pages):
            caps = list(dict.fromkeys(re.findall(r"(?m)^Figure (\d+(?:\.\d+)*)[.:]\s", page.extract_text() or "")))
            if not caps:
                continue
            placed = sorted(page.images, key=lambda im: im["top"])
            xo = doc.pages[i].Resources.get("/XObject", {})
            for label, im in zip(caps, placed):
                found.append((label, xo[im["name"] if im["name"].startswith("/") else "/" + im["name"]]))
    by_label = dict(found)
    out_dir.mkdir(parents=True, exist_ok=True)
    srgb = ImageCms.createProfile("sRGB")
    cmyk = ImageCms.getOpenProfile(str(profile)) if profile else None
    result: Dict[str, str] = {}
    for pic, label in pics:
        if label not in by_label:
            raise ValueError(f"No image on the page that prints Figure {label} ({pic.link}).")
        img = pikepdf.PdfImage(by_label[label]).as_pil_image()
        if img.mode == "CMYK" and "adobe" in img.info:
            # Photoshop writes CMYK JPEGs with every channel inverted, and
            # says so in its APP14 marker; Pillow hands the values over as
            # they are stored.
            img = ImageChops.invert(img)
        if img.mode == "CMYK":
            img = (ImageCms.profileToProfile(img, cmyk, srgb, outputMode="RGB",
                                             renderingIntent=ImageCms.Intent.PERCEPTUAL)
                   if cmyk else img.convert("RGB"))
        elif img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        stem = "figure-" + label.replace(".", "-")
        # Photographs and maps as JPEG; flat drawings as PNG, which keeps
        # their edges.
        colours = len(img.getcolors(1 << 16) or []) if img.width * img.height < 4_000_000 else 1 << 16
        if colours and colours < 4096:
            name = stem + ".png"
            img.save(out_dir / name, optimize=True)
        else:
            name = stem + ".jpg"
            img.save(out_dir / name, quality=90, optimize=True)
        result[pic.link] = f"assets/{name}"
    return result


# --------------------------------------------------------------------------
# EPUB
# --------------------------------------------------------------------------


def epub_tables(node) -> None:
    """Give each table in a `table` div what its Markdown cannot hold.

    - The print's column widths (`widths`), in place of the ones Pandoc
      reckons from the Markdown's dashes.
    - A row marked with a `table-section` span is the head of the rows
      under it, so it opens a body of its own with that row as its head.
    - With `row-heads`, the first cell of each row is the row's header.
    - Each header cell gets a scope saying what it heads: its column
      (`col`, or `colgroup` where it spans several), its group of rows
      (`rowgroup`) or its row (`row`).
    - Rows marked with a level (`table-level-N`: sub-rows that print
      stacked in one row) are grouped under each first-level row, and
      every cell names all its headers, the rows above its own included,
      so "Other" under "Title Software" is heard as that and not as the
      "Other" of the group. The level is a class on the row's label.
    """
    _tables(node, [0])


def _tables(node, count: list) -> None:
    if isinstance(node, list):
        for x in node:
            _tables(x, count)
        return
    if not isinstance(node, dict):
        return
    if node.get("t") == "Div" and "table" in node["c"][0][1]:
        kv = dict(node["c"][0][2])
        for b in node["c"][1]:
            if b.get("t") == "Table":
                count[0] += 1
                _restore_table(b, kv, count[0])
    _tables(node.get("c"), count)


def _section_row(row: list) -> bool:
    """Whether a row is marked as a section's head; the mark is taken off."""
    found = False
    for cell in row[1]:
        for b in cell[4][:1]:
            if (b["t"] in ("Plain", "Para") and len(b["c"]) == 1 and b["c"][0]["t"] == "Span"
                    and "table-section" in b["c"][0]["c"][0][1]):
                b["c"] = b["c"][0]["c"][1]
                found = True
    return found


def _scope(cell: list, scope: str) -> None:
    attrs = [kv for kv in cell[0][2] if kv[0] != "scope"]
    cell[0] = [cell[0][0], cell[0][1], attrs + [["scope", scope]]]


def _row_level(row: list) -> int:
    """A row's level as Converter.table marked it, or 0; the mark is taken
    off."""
    if not row[1] or not row[1][0][4]:
        return 0
    b = row[1][0][4][0]
    if b["t"] in ("Plain", "Para") and b["c"] and b["c"][0]["t"] == "Span":
        mark = [c for c in b["c"][0]["c"][0][1] if c.startswith("table-level-")]
        if mark:
            b["c"] = b["c"][0]["c"][1] + b["c"][1:]
            return int(mark[0].rsplit("-", 1)[1])
    return 0


def _levelled(prefix: str, head: list, bodies: list, row_heads: int) -> Optional[list]:
    """The bodies regrouped by level, with ids and headers (see
    `epub_tables`), or None where no row is marked with a level."""
    rows = [(battr, row, _row_level(row)) for battr, _, ihead, rs in bodies
            for row in ihead + rs]
    if not any(lv for _, _, lv in rows):
        return None
    cols: Dict[int, List[str]] = {}
    for r, row in enumerate(head[1]):
        j = 0
        for k, cell in enumerate(row[1]):
            cid = f"{prefix}-col-{r + 1}-{k + 1}"
            cell[0] = [cid, cell[0][1], cell[0][2]]
            for jj in range(j, j + cell[3]):
                cols.setdefault(jj, []).append(cid)
            j += cell[3]
    out: list = []
    above: List[str] = []
    for k, (battr, row, lv) in enumerate(rows):
        lv = lv or 1
        if lv == 1 or not out:
            out.append([battr, row_heads, [], []])
        out[-1][3].append(row)
        rid = f"{prefix}-row-{k + 1}"
        above = above[:lv - 1] + [rid]
        first = row[1][0]
        first[0] = [rid, first[0][1] + [f"level-{lv}"], first[0][2]]
        j = 0
        for c, cell in enumerate(row[1]):
            ids = cols.get(j, []) + (above[:-1] if c == 0 else above)
            if ids:
                cell[0] = [cell[0][0], cell[0][1],
                           [a for a in cell[0][2] if a[0] != "headers"] + [["headers", " ".join(ids)]]]
            j += cell[3]
    return out


def _restore_table(t: dict, kv: dict, number: int = 0) -> None:
    attr, caption, specs, head, bodies, foot = t["c"]
    widths = kv.get("widths", "").split()
    if len(widths) == len(specs):
        specs = [[s[0], {"t": "ColWidth", "c": float(w)}] for s, w in zip(specs, widths)]
    row_heads = 1 if kv.get("row-heads") == "1" else 0
    out: list = []
    for battr, _, ihead, rows in bodies:
        cur = None
        for row in rows:
            if _section_row(row):
                if cur is None or cur[3]:
                    cur = [battr, row_heads, [], []]
                    out.append(cur)
                cur[2].append(row)
            else:
                if cur is None:
                    cur = [battr, row_heads, list(ihead), []]
                    out.append(cur)
                cur[3].append(row)
    out = out or bodies
    levelled = _levelled(attr[0] or f"t{number}", head, out, row_heads)
    if levelled:
        out = levelled
        attr = [attr[0], attr[1] + ["levelled"], attr[2]]
    for row in head[1]:
        for cell in row[1]:
            _scope(cell, "colgroup" if cell[3] > 1 else "col")
    for body in out:
        for row in body[2]:
            for cell in row[1]:
                _scope(cell, "rowgroup")
        for k, row in enumerate(body[3]):
            for cell in row[1][:body[1]]:
                _scope(cell, "rowgroup" if levelled and k == 0 else "row")
    t["c"] = [attr, caption, specs, head, out, foot]


def build_epub(book_dir: Path, out: Path, css: Path, certifier: str = "") -> List[str]:
    """`book.md` -> EPUB 3, then the package finished by hand where Pandoc
    cannot: the page list, its source, and the accessibility claim."""
    sys.path.insert(0, str(HERE))
    import conversion
    import epub_a11y

    md = book_dir / "book.md"
    text = md.read_text(encoding="utf-8")
    fm = yaml.safe_load(text.split("\n---\n", 1)[0].lstrip("-\n"))
    # Read once, so the tables can be given back what Markdown does not
    # keep before the EPUB is written.
    res = subprocess.run([PANDOC, str(md), "-f", "markdown-smart+yaml_metadata_block",
                          "-t", "json"], capture_output=True, cwd=str(book_dir))
    if res.returncode:
        raise RuntimeError(res.stderr.decode("utf-8", "replace"))
    notes = [l for l in res.stderr.decode("utf-8", "replace").splitlines() if l.strip()]
    ast = json.loads(res.stdout)
    epub_tables(ast["blocks"])
    args = [
        PANDOC, "-f", "json", "-t", "epub3",
        "--split-level=2", "--toc", "--toc-depth=2",
        "--resource-path", str(book_dir), "--css", str(css),
        "-o", str(out),
    ]
    args.extend(conversion._fig_alt_filter_args())
    args.extend(conversion._heading_levels_filter_args())
    args.extend(conversion._long_description_filter_args())
    if fm.get("cover-image"):
        args.extend(["--epub-cover-image", str(book_dir / fm["cover-image"])])
    res = subprocess.run(args, input=json.dumps(ast).encode("utf-8"), capture_output=True,
                         cwd=str(book_dir))
    if res.returncode:
        raise RuntimeError(res.stderr.decode("utf-8", "replace"))
    notes += [l for l in res.stderr.decode("utf-8", "replace").splitlines() if l.strip()]
    body = text.split("\n---\n", 1)[1]
    claim = epub_a11y.describe(fm, body, certifier=certifier)
    claim.summary = claim.summary.replace("the chapter carries", "the book carries")
    if "doc-pagebreak" in body:
        claim.summary += " Page numbers follow the print and PDF editions."
    claim.features = sorted(set(claim.features) | {"printPageNumbers", "pageNavigation"})
    _finish(out, fm, claim)
    return notes


def _finish(epub: Path, fm: dict, claim) -> None:
    import epub_a11y

    with zipfile.ZipFile(epub) as z:
        names = z.namelist()
        files = {n: z.read(n) for n in names}
    opf_name = [n for n in names if n.endswith(".opf")][0]
    nav_name = [n for n in names if n.endswith("nav.xhtml")][0]
    base = nav_name.rsplit("/", 1)[0] + "/"

    # The page list: every marker, in reading order, by the file it is in.
    spine = re.findall(r'<itemref idref="([^"]+)"', files[opf_name].decode("utf-8"))
    hrefs = dict(re.findall(r'<item id="([^"]+)" href="([^"]+)"', files[opf_name].decode("utf-8")))
    opf_dir = opf_name.rsplit("/", 1)[0] + "/" if "/" in opf_name else ""
    entries = []
    for idref in spine:
        href = hrefs.get(idref, "")
        path = opf_dir + href
        if path not in files:
            continue
        for pid, label in re.findall(r'<span id="(page-[^"]+)" role="doc-pagebreak" '
                                     r'epub:type="pagebreak" aria-label="([^"]*)">',
                                     files[path].decode("utf-8")):
            rel = os.path.relpath(path, base.rstrip("/")).replace("\\", "/")
            entries.append(f'<li><a href="{rel}#{pid}">{label}</a></li>')
    # An empty header cell (the corner over a header column) is a data
    # cell: a header with no text names nothing, and Pandoc makes every
    # cell of a header row a header.
    for n in names:
        if n.endswith(".xhtml") and n != nav_name and b"<th" in files[n]:
            files[n] = re.sub(rb'<th((?: (?!scope=)[a-z-]+="[^"]*")*)(?: scope="[^"]*")?'
                              rb'((?: [a-z-]+="[^"]*")*)>\s*</th>', rb"<td\1\2></td>", files[n])
    nav = files[nav_name].decode("utf-8")
    if entries:
        page_list = ('<nav epub:type="page-list" role="doc-pagelist" id="page-list" hidden="hidden">\n'
                     '<h2>Pages</h2>\n<ol>\n' + "\n".join(entries) + "\n</ol>\n</nav>\n")
        nav = nav.replace("</body>", page_list + "</body>")
    files[nav_name] = nav.encode("utf-8")

    opf = files[opf_name].decode("utf-8")
    extra = ""
    source = fm.get("page-source")
    if source and entries:
        extra += f'  <dc:source id="print-source">{html.escape(source)}</dc:source>\n'
        extra += f'    <meta property="pageBreakSource">{html.escape(source)}</meta>\n'
    opf = re.sub(r"\s*</metadata>", "\n  " + extra.rstrip() + "\n  </metadata>", opf, count=1)
    files[opf_name] = opf.encode("utf-8")
    tmp = epub.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", files["mimetype"], compress_type=zipfile.ZIP_STORED)
        for n in names:
            if n != "mimetype":
                z.writestr(n, files[n])
    shutil.move(str(tmp), str(epub))
    epub_a11y.stamp(epub, claim)


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("figures", help="take the interior figures from the PDF")
    f.add_argument("idml", type=Path)
    f.add_argument("pdf", type=Path)
    f.add_argument("book_dir", type=Path)
    f.add_argument("--cmyk-profile", type=Path)
    m = sub.add_parser("md", help="IDML -> book.md")
    m.add_argument("idml", type=Path)
    m.add_argument("book_dir", type=Path)
    m.add_argument("--pdf", type=Path, help="the PDF of record, for the page list")
    e = sub.add_parser("epub", help="book.md -> EPUB")
    e.add_argument("book_dir", type=Path)
    e.add_argument("out", type=Path)
    e.add_argument("--css", type=Path, required=True)
    e.add_argument("--certifier", default="")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if a.cmd == "figures":
        cfg = a.book_dir / "book.yaml"
        data = yaml.safe_load(cfg.read_text(encoding="utf-8")) if cfg.exists() else {}
        res = figures_from_pdf(a.pdf, a.idml, a.book_dir / "assets", a.cmyk_profile,
                               book_roles(data, a.book_dir))
        data["figures"] = res
        cfg.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
        for k, v in res.items():
            print(f"{k} -> {v}")
    elif a.cmd == "md":
        cfg = yaml.safe_load((a.book_dir / "book.yaml").read_text(encoding="utf-8"))
        report = to_markdown(a.idml, a.book_dir, cfg.get("metadata", {}),
                             cfg.get("figures", {}), a.pdf, book_roles(cfg, a.book_dir))
        (a.book_dir / "report.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
        print("\n".join(report))
    elif a.cmd == "epub":
        notes = build_epub(a.book_dir, a.out, a.css, a.certifier)
        print("\n".join(notes) or "built", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
