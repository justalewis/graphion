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
             accessibility filters, then the page list, the print source and
             the accessibility metadata written into the package (`build_epub`)

`book.md` is the canonical source the way `article.md` is for an article:
the EPUB is always built from it, so an edit made there is an edit to the
book, and a rebuilt EPUB never drifts from the file somebody corrected.

Paragraph styles are read by name through `ROLES`, which holds the house
template's names (142 of the series' books share them). A style the table
does not name is set as body text and reported, never dropped.
"""
from __future__ import annotations

import argparse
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
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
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

# Chapter titles that close a part: back matter sits beside the parts in the
# outline rather than inside the last of them.
BACK_MATTER = {"contributors", "index", "about the contributors",
               "about the authors", "about the editors", "contributor biographies"}

# The label a reader hears for the side of a text-message exchange that the
# page shows only by setting it on the right. Reported, because it is words
# the print book does not have.
SENT_LABEL = "Me:"

# The heading over the series and copyright pages, which print leaves
# unheaded.
FRONT_HEADING = "Series and Copyright Information"

_LOOK_KEYS = ("FontStyle", "Position", "Capitalization", "Underline", "StrikeThru",
              "BulletsAndNumberingListType", "NumberingExpression", "NumberingStartAt",
              "NumberingContinue")
_DROP = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\ufeff\ufffc"), None)
_SPACES = dict.fromkeys(map(ord, "\t\u2000\u2001\u2002\u2003\u2004\u2005\u2006"
                                 "\u2007\u2008\u2009\u200a\u205f\u3000"), " ")
_SKIP = {"Properties", "Note", "TextFrame", "GraphicLine", "Oval", "Polygon",
         "Button", "FormField", "MultiStateObject"}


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

    def text(self) -> str:
        return "".join(i.text for i in self.items if isinstance(i, Run))

    def empty(self) -> bool:
        return not self.text().strip() and not any(
            isinstance(i, (Note, Picture)) for i in self.items)


@dataclass
class Story:
    id: str
    order: tuple
    paras: list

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
                raise NotImplementedError(
                    f"story {self.story} holds a table ({child.get('Self')}); "
                    f"tables are not read yet")
            elif tag == "Change" and child.get("ChangeType") == "DeletedText":
                continue
            elif tag in _SKIP:
                if tag == "TextFrame":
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
            self.cur = Para(style=name, role=ROLES.get(name, ""), base=_look(pdict),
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


def _local(el) -> dict:
    out = {k: el.get(k) for k in _LOOK_KEYS if el.get(k) is not None}
    fmt = el.find("Properties/NumberingFormat")
    if fmt is not None and fmt.text:
        out["NumberingFormat"] = fmt.text
    return out


class Package:
    """An IDML package, read once."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.zip = zipfile.ZipFile(self.path)
        self.report: List[str] = []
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
                self.links[h.get("Source")] = urls[dest.text]
        self.order: Dict[str, tuple] = {}
        spreads = [el.get("src") for el in design
                   if (el.get("src") or "").startswith("Spreads/")]
        for si, src in enumerate(spreads):
            for fi, frame in enumerate(ET.fromstring(self.zip.read(src)).iter("TextFrame")):
                self.order.setdefault(frame.get("ParentStory"), (si, fi))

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
        """Every story that is set on a page, in the order it first appears."""
        out = []
        for sid, order in sorted(self.order.items(), key=lambda kv: kv[1]):
            try:
                root = ET.fromstring(self.zip.read(f"Stories/Story_{sid}.xml"))
            except KeyError:
                continue
            w = _Walker(self, sid)
            for st in root.iter("Story"):
                w.walk(st)
            w.end()
            if w.paras:
                out.append(Story(sid, order, w.paras))
        return out


# --------------------------------------------------------------------------
# The book: which stories are what
# --------------------------------------------------------------------------


@dataclass
class Book:
    meta: dict
    front: List[Para]          # series page, copyright page
    body: List[Para]
    report: List[str]


_DOI = re.compile(r"^\s*DOI:\s*(https?://doi\.org/)?(10\.\S+)\s*$")


def read_book(idml: Path) -> Book:
    pkg = Package(idml)
    report = pkg.report
    meta: dict = {}
    series: List[Para] = []
    copyright: List[Para] = []
    body: List[Para] = []
    dois: List[Para] = []
    for story in pkg.stories():
        styles = story.styles()
        text = " ".join(p.text() for p in story.paras).strip()
        if any(s.startswith("TOC:") for s in styles) or any(
                p.text().strip() == "Contents" for p in story.paras[:1]):
            continue                                    # the printed contents
        if styles <= {"Front Matter:Book Title"}:
            meta.setdefault("title_full", _clean(text))
            continue                                    # a half-title
        if "Front Matter:Page 3 Press Info" in styles:
            meta["title_page"] = [_clean(p.text()) for p in story.paras]
            continue                                    # the title page
        if all(s.startswith("Master Pages:") for s in styles):
            continue
        if "Front Matter:Series Title" in styles:
            series.extend(story.paras)
            continue
        if "Front Matter:Copyright Page" in styles:
            copyright.extend(story.paras)
            continue
        if len(story.paras) == 1 and _DOI.match(story.paras[0].text()):
            dois.append(story.paras[0])
            continue
        body.extend(story.paras)

    # The DOI lines sit in frames of their own on each chapter's first page.
    # They are given to the chapters that open after the front matter, in
    # order, and the pairing is reported so somebody can check it.
    chapters = [i for i, p in enumerate(body) if p.role == "chapter"
                and _clean(p.text()).lower() not in BACK_MATTER
                and not _clean(p.text()).lower().startswith("acknowledg")]
    pairs = list(zip(chapters, dois))
    for i, d in pairs:
        report.append(f"DOI {_DOI.match(d.text()).group(2)} given to "
                      f"“{_clean(body[i].text())[:70]}”.")
    for i, d in reversed(pairs):
        d.role = "doi"
        j = i + 1
        while j < len(body) and body[j].role in ("author", "affiliation"):
            j += 1
        body.insert(j, d)
    if len(dois) != len(chapters):
        report.append(f"{len(dois)} DOI lines for {len(chapters)} chapters: "
                      f"check the pairing above.")

    unknown: Dict[str, int] = {}
    for p in body + series + copyright:
        if not p.role and p.style not in ("Front Matter:Series Title",
                                          "Front Matter:Series Editor",
                                          "Front Matter:Page 2 Text",
                                          "Front Matter:Page 2 Book List",
                                          "Front Matter:Copyright Page"):
            unknown[p.style] = unknown.get(p.style, 0) + 1
    for name, n in sorted(unknown.items()):
        report.append(f"Paragraph style “{name}” ({n}) has no role; "
                      f"set as body text.")
    meta.update(_copyright_facts(copyright))
    return Book(meta, series + copyright, body, report)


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
    probe: str         # the first characters of the page's text, letters and digits
    blank: bool


def page_starts(pdf: Path, title: str = "") -> List[PageStart]:
    """Each page's label and the text it starts with.

    A tagged PDF marks running heads and folios as artifacts, so the page's
    own text is what is left; a DOI line printed above a chapter title is
    dropped, since the EPUB sets it under the title.
    """
    import pdfplumber
    import pikepdf

    labels = _page_labels(pikepdf.open(pdf))
    out = []
    head = _alnum(title)[:40]
    with pdfplumber.open(pdf) as doc:
        for i, page in enumerate(doc.pages):
            parts: List[str] = []
            prev = None
            for c in page.chars:
                if c.get("tag") == "Artifact":
                    continue
                # A new line is a break between words even where the PDF
                # draws no space, so the DOI line is not read into the
                # title set under it.
                if prev is not None and abs(c["top"] - prev["top"]) > 1:
                    parts.append(" ")
                parts.append(c["text"])
                prev = c
            text = re.sub(r"DOI:\s*https?://doi\.org/\S+", " ", "".join(parts))
            probe = _alnum(text)
            if head and probe.startswith(head):
                probe = ""          # a title page; it takes the next page's place
            out.append(PageStart(labels[i], probe[:48], not probe))
    return out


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


def place_pages(paras: List[Para], pages: List[PageStart], first: int = 0,
                window: int = 15000) -> List[str]:
    """Put a Marker where each page starts. Returns what it could not place.

    The text is read in order with the notes left out, because a note sits at
    the foot of its page in the PDF and so does not start one. Each page is
    looked for after the one before it, within `window` characters; a page
    that is blank, or not found there, takes the place of the next page that
    is found, so every number a reader might cite still goes somewhere.
    """
    stream: List[Tuple[int, int, int]] = []   # (para, item, offset) per character
    chars: List[str] = []
    for pi, p in enumerate(paras):
        for ii, item in enumerate(p.items):
            if isinstance(item, Run):
                for oi, ch in enumerate(item.text):
                    for a in _alnum(ch):
                        chars.append(a)
                        stream.append((pi, ii, oi))
    text = "".join(chars)
    pos = 0
    waiting: List[str] = []
    placed: List[Tuple[int, List[str]]] = []
    missed = []
    for page in pages[first:]:
        if not re.fullmatch(r"\d+|[ivxlcdm]+|[IVXLCDM]+", page.label):
            continue                        # a cover: not a page of the book
        if page.blank:
            waiting.append(page.label)
            continue
        at = _find_start(text, page.probe, pos, pos + window + len(page.probe))
        if at < 0:
            missed.append(page.label)
            waiting.append(page.label)
            continue
        placed.append((at, waiting + [page.label]))
        waiting = []
        pos = at + 1
    # Insert from the end so earlier positions stay good.
    for at, labels in reversed(placed):
        pi, ii, oi = stream[at]
        run = paras[pi].items[ii]
        # A page that starts inside a word broken across the page turn is
        # marked after that word, so the marker never splits a word.
        while oi > 0 and oi < len(run.text) and run.text[oi - 1].isalnum():
            oi += 1
        markers = [Marker(l) for l in labels]
        if oi >= len(run.text):
            paras[pi].items[ii + 1:ii + 1] = markers
        elif oi == 0:
            paras[pi].items[ii:ii] = markers
        else:
            head, tail = Run(run.text[:oi], run.look, run.href), Run(run.text[oi:], run.look, run.href)
            paras[pi].items[ii:ii + 1] = [head] + markers + [tail]
    return missed + ([f"{', '.join(waiting)} (after the last page found)"] if waiting else [])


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
            if href:
                inl = [{"t": "Link", "c": [["", [], []], _trim(inl), [href, ""]]}]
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


def _list_attrs(p: Para) -> list:
    """Pandoc's (start, style, delimiter) for a numbered list, from the first
    item's numbering: InDesign keeps the format ("a, b, c, d..."), the
    expression around the number ("^1.^t") and a start where it restarts."""
    n = p.numbering
    fmt = (n.get("NumberingFormat") or "1").strip()[:1]
    style = _NUMBER_STYLES.get(fmt, "Decimal")
    expr = n.get("NumberingExpression") or "^1.^t"
    delim = "TwoParens" if re.search(r"\(\^\d\)", expr) else (
        "OneParen" if re.search(r"\^\d\)", expr) else "Period")
    start = int(n.get("NumberingStartAt") or 1) if n.get("NumberingContinue") == "false" else 1
    return [start, {"t": style}, {"t": delim}]


def _para(inl: list) -> dict:
    return {"t": "Para", "c": inl}


def _div(classes: list, blocks: list, kv: Optional[list] = None) -> dict:
    return {"t": "Div", "c": [["", classes, kv or []], blocks]}


def _header(level: int, inl: list, classes: list) -> dict:
    return {"t": "Header", "c": [level, ["", classes, []], inl]}


class Converter:
    def __init__(self, book: Book, figures: Dict[str, str]):
        self.book = book
        self.figures = figures
        self.report = book.report
        self.level = 1          # the level a chapter title takes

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
            if role in ("part", "chapter", "head1", "head2", "head3", "head4"):
                inl, markers = self.heading_text(p)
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
            elif role in ("quote-only", "quote-first", "quote"):
                group = [p]
                if role != "quote-only":
                    while i + 1 < len(paras) and paras[i + 1].role == "quote":
                        i += 1
                        group.append(paras[i])
                out.append({"t": "BlockQuote", "c": [_para(self.inlines(q)) for q in group]})
            elif role in ("ol-first", "ol", "ul-first", "ul"):
                kind = role[:2]
                items = [p]
                while i + 1 < len(paras) and paras[i + 1].role == kind:
                    i += 1
                    items.append(paras[i])
                body = [[{"t": "Plain", "c": self.inlines(q)}] for q in items]
                if kind == "ol":
                    out.append({"t": "OrderedList", "c": [_list_attrs(p), body]})
                else:
                    out.append({"t": "BulletList", "c": body})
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
                        q = Para(q.style, q.role, q.base, held + q.items, q.story, q.numbering)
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
                out.append(_div(["caption"], [_para(self.inlines(p))]))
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
                        self.report.append(f"A picture ({pic.link}) in a {p.style} paragraph "
                                           f"was left out.")
            i += 1
        return out

    def figure(self, pic: Picture, caption: Optional[Para]) -> dict:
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
        fid = "figure-" + m.group(1).rstrip(".").replace(".", "-") if m else ""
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
    return {"pandoc-api-version": api, "meta": {}, "blocks": blocks}


def _front_blocks(conv: Converter, paras: List[Para]) -> list:
    out = []
    for p in paras:
        cls = {"Front Matter:Series Title": "series-title",
               "Front Matter:Series Editor": "series-editor",
               "Front Matter:Page 2 Book List": "book-list",
               "Front Matter:Copyright Page": "copyright"}.get(p.style, "front")
        out.append(_div([cls], [_para(conv.inlines(p))]))
    return out


def _pandoc_api() -> list:
    out = subprocess.run([PANDOC, "-f", "markdown", "-t", "json"], input=b"",
                         capture_output=True, check=True).stdout
    return json.loads(out)["pandoc-api-version"]


def _front_matter_yaml(book: Book, extra: dict) -> str:
    meta = dict(extra)
    if meta.get("subtitle") and isinstance(meta.get("title"), str):
        # Pandoc writes a subtitle into the package only from a typed title.
        meta["title"] = [{"type": "main", "text": meta["title"]},
                         {"type": "subtitle", "text": meta.pop("subtitle")}]
    return "---\n" + yaml.safe_dump(meta, sort_keys=False, allow_unicode=True,
                                    width=10_000) + "---\n\n"


def to_markdown(idml: Path, out_dir: Path, meta: dict, figures: Dict[str, str],
                pdf: Optional[Path] = None) -> List[str]:
    """Write `book.md` and return the report."""
    book = read_book(idml)
    if pdf:
        pages = page_starts(pdf, book.meta.get("title_full", ""))
        order = book.front + book.body
        missed = place_pages(order, pages)
        if missed:
            book.report.append("Pages not found in the text, so marked at the next page "
                               "that was: " + ", ".join(missed) + ".")
        book.report.append(f"{len(pages)} pages in the PDF; page list made from its labels.")
    api = _pandoc_api()
    ast = to_ast(book, figures, api)
    md = subprocess.run(
        [PANDOC, "-f", "json", "-t", "markdown-smart", "--wrap=none"],
        input=json.dumps(ast).encode("utf-8"), capture_output=True, check=True,
    ).stdout.decode("utf-8")
    if pdf:
        # Every page placed has to reach the Markdown: a paragraph folded into
        # another (a sender's name, a heading) can drop what it held.
        placed = [m.label for p in book.front + book.body for m in p.items
                  if isinstance(m, Marker)]
        written = set(re.findall(r'aria-label="([^"]+)"', md))
        lost = [l for l in placed if l not in written]
        if lost:
            raise ValueError(f"Page markers lost on the way to Markdown: {', '.join(lost)}")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "book.md").write_text(_front_matter_yaml(book, meta) + md, encoding="utf-8")
    (out_dir / "idml-facts.yaml").write_text(
        yaml.safe_dump(book.meta, sort_keys=False, allow_unicode=True, width=10_000),
        encoding="utf-8")
    return book.report


# --------------------------------------------------------------------------
# Figures from the PDF
# --------------------------------------------------------------------------


def figures_from_pdf(pdf: Path, idml: Path, out_dir: Path,
                     profile: Optional[Path] = None) -> Dict[str, str]:
    """The interior figures, taken from the PDF in the order the IDML places
    them, converted to sRGB. Returns {linked file name: asset path}.

    Pages are matched by their captions: the n-th figure of the IDML is the
    image on the page that prints the n-th figure caption. A count that does
    not agree is an error rather than a guess.
    """
    import pikepdf
    import pdfplumber
    from PIL import Image, ImageChops, ImageCms

    book = read_book(idml)
    pics = []
    for i, p in enumerate(book.body):
        for x in p.items:
            if isinstance(x, Picture) and not x.artifact:
                cap = book.body[i + 1] if i + 1 < len(book.body) and book.body[i + 1].role == "caption" else None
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


def build_epub(book_dir: Path, out: Path, css: Path, certifier: str = "") -> List[str]:
    """`book.md` -> EPUB 3, then the package finished by hand where Pandoc
    cannot: the page list, its source, and the accessibility claim."""
    sys.path.insert(0, str(HERE))
    import conversion
    import epub_a11y

    md = book_dir / "book.md"
    text = md.read_text(encoding="utf-8")
    fm = yaml.safe_load(text.split("\n---\n", 1)[0].lstrip("-\n"))
    args = [
        PANDOC, str(md), "-f", "markdown-smart+yaml_metadata_block", "-t", "epub3",
        "--split-level=2", "--toc", "--toc-depth=2",
        "--resource-path", str(book_dir), "--css", str(css),
        "-o", str(out),
    ]
    args.extend(conversion._fig_alt_filter_args())
    args.extend(conversion._heading_levels_filter_args())
    args.extend(conversion._long_description_filter_args())
    if fm.get("cover-image"):
        args.extend(["--epub-cover-image", str(book_dir / fm["cover-image"])])
    res = subprocess.run(args, capture_output=True, cwd=str(book_dir))
    if res.returncode:
        raise RuntimeError(res.stderr.decode("utf-8", "replace"))
    notes = [l for l in res.stderr.decode("utf-8", "replace").splitlines() if l.strip()]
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
        res = figures_from_pdf(a.pdf, a.idml, a.book_dir / "assets", a.cmyk_profile)
        cfg = a.book_dir / "book.yaml"
        data = yaml.safe_load(cfg.read_text(encoding="utf-8")) if cfg.exists() else {}
        data["figures"] = res
        cfg.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
        for k, v in res.items():
            print(f"{k} -> {v}")
    elif a.cmd == "md":
        cfg = yaml.safe_load((a.book_dir / "book.yaml").read_text(encoding="utf-8"))
        report = to_markdown(a.idml, a.book_dir, cfg.get("metadata", {}),
                             cfg.get("figures", {}), a.pdf)
        (a.book_dir / "report.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
        print("\n".join(report))
    elif a.cmd == "epub":
        notes = build_epub(a.book_dir, a.out, a.css, a.certifier)
        print("\n".join(notes) or "built", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
