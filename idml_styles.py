"""Hold a rebuilt chapter to the styling its InDesign layout records.

The rebuild reads its text and its styling from the printed PDF, and a PDF
only shows styling: a bold word is a word set in a bold face, an underline is
a stroke drawn under some glyphs, a link's colour is the fill of its glyphs.
`pdf_ingest` infers what it can and loses the rest. Volume 7, for one, prints
a chapter that teaches summary, paraphrase and quotation by setting each in
bold, underline and italic, and the rebuild had lost most of the bold and
every underline; its URLs print in colour and the rebuild set them black.

When the publisher's layout is to hand, the styling need not be inferred. An
IDML package is the InDesign document as XML: every story's text in paragraph
and character style ranges, the local overrides on each range, and the styles
they name. This module

- reads the package (`read`): each story's paragraphs, with every
  character's look (bold, italic, underline, strike-through, colour) resolved
  through its character style, its paragraph style and the overrides;
- finds each chapter's stories by the words they share with its
  `article.md` (`assign`);
- aligns the two texts word by word (difflib, as `line_lock` does) and
  marks in the Markdown the look the layout gives each aligned character
  (`restyle`).

Only a look that differs from its paragraph's own is marked: a head's
semibold belongs to the head and the template sets it; an italic
paragraph's italic belongs to the paragraph. Where the texts disagree (the
layout is a later revision, or the ingest read a word another way) nothing
is changed. The result is still the series' Markdown, rendered and tagged by
the same pipeline, so the PDF's structure is the pipeline's and not
InDesign's: InDesign's own export of volume 7 fails PDF/UA-1.

A colour is written `[text]{color="#3474ba" cmyk="81 52 0 0"}`: the Typst
template fills the glyphs with the layout's own process colour, and HTML gets
the sRGB that MuPDF renders it as. Line breaks are not in an IDML file
(InDesign composes them when it opens one) and stay `line_lock`'s, from the
PDF.

    python idml_styles.py <issue-dir> --idml layout.idml [--only NAME]
        [--report report.json] [--apply]
    python idml_styles.py <issue-dir> --print <folder of printed PDFs> ...

Where there is no layout (volumes 1-6), `--print` reads the printed PDF
instead (`read_print`): the same alignment and marking, from the looks the
audit reads print as, with each line a paragraph of no style of its own.
"""
from __future__ import annotations

import argparse
import difflib
import itertools
import json
import re
import subprocess
import sys
import unicodedata
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
import xml.etree.ElementTree as ET


# ---------- the layout ----------

@dataclass(frozen=True)
class Look:
    """How a character is set, as far as the Markdown can say it."""
    strong: bool = False
    emph: bool = False
    underline: bool = False
    strike: bool = False
    color: Optional[str] = None     # "#rrggbb", or None for black
    cmyk: Optional[str] = None      # "c m y k" when the layout's colour is process
    caps: str = "Normal"


@dataclass
class Para:
    style: str                      # paragraph style name, "Body Copy"
    text: str = ""
    looks: list = field(default_factory=list)   # a Look per character of text
    base: Look = Look()             # the paragraph style's own look
    note: bool = False


@dataclass
class Story:
    id: str
    paras: list
    notes: list
    order: tuple                    # (spread, frame) where the story first appears

    def words(self) -> int:
        return sum(len(p.text.split()) for p in self.paras + self.notes)


_LOOK_KEYS = ("FontStyle", "Underline", "StrikeThru", "FillColor", "Capitalization")
# Paragraphs that are the layout's furniture, or text the Markdown keeps in
# its front matter (title, byline), not in its body.
FURNITURE = re.compile(r"^(Running Headers|Contents Styles|Frontmatter|Chapter Titles"
                       r"|Author$|Separator$)")


def _local(el) -> dict:
    return {k: el.get(k) for k in _LOOK_KEYS if el.get(k) is not None}


def _resolver(styles: dict):
    memo: dict = {}

    def resolve(self_id: Optional[str]) -> dict:
        if not self_id or self_id not in styles:
            return {}
        if self_id in memo:
            return memo[self_id]
        memo[self_id] = {}              # a cycle in BasedOn resolves to nothing
        el = styles[self_id]
        based = el.find("Properties/BasedOn")
        out = dict(resolve(based.text)) if based is not None and based.text != self_id else {}
        out.update(_local(el))
        memo[self_id] = out
        return out
    return resolve


def _colours(graphic: ET.Element) -> dict:
    """Swatch id -> (sRGB "#rrggbb", "c m y k" or None); black is absent."""
    out = {}
    for el in graphic.iter("Color"):
        space = el.get("Space")
        try:
            vals = [float(v) for v in (el.get("ColorValue") or "").split()]
        except ValueError:
            continue
        if space == "RGB" and len(vals) == 3:
            r, g, b = (round(v) for v in vals)
            # Text pasted from Word brings its own near-blacks (#424242,
            # #444746): black at text size, and black here.
            if (max(r, g, b) <= 80 and max(r, g, b) - min(r, g, b) <= 24) or min(r, g, b) >= 250:
                continue                # black, or near it, and paper
            out[el.get("Self")] = (f"#{r:02x}{g:02x}{b:02x}", None)
        elif space == "CMYK" and len(vals) == 4:
            c, m, y, k = (round(v) for v in vals)
            if k >= 90 or max(c, m, y, k) == 0:
                continue
            out[el.get("Self")] = (_cmyk_srgb(c, m, y, k), f"{c} {m} {y} {k}")
    for el in graphic.iter("Tint"):
        base = el.find("Properties/BaseColor")
        if base is not None and base.text in out:
            out[el.get("Self")] = out[base.text]
    return out


def _cmyk_srgb(c: int, m: int, y: int, k: int) -> str:
    """The sRGB MuPDF renders a process colour as, which is what the audit
    reads print's colour as."""
    import fitz
    doc = fitz.open()
    page = doc.new_page(width=4, height=4)
    page.draw_rect(page.rect, color=None, fill=(c / 100, m / 100, y / 100, k / 100))
    return "#%02x%02x%02x" % page.get_pixmap().pixel(2, 2)[:3]


def _look(d: dict, colours: dict) -> Look:
    face = (d.get("FontStyle") or "Regular").lower()
    colour = colours.get(d.get("FillColor"))
    return Look(
        strong=any(w in face for w in ("bold", "semibold", "black", "heavy", "demi")),
        emph="italic" in face or "oblique" in face or re.search(r"\bit\b", face) is not None,
        underline=d.get("Underline") == "true",
        strike=d.get("StrikeThru") == "true",
        color=colour[0] if colour else None,
        cmyk=colour[1] if colour else None,
        caps=d.get("Capitalization") or "Normal",
    )


# Characters InDesign stores that print nothing, or print as a space.
_DROP_CHARS = "\u00ad\u200b\u200c\u200d\ufeff\ufffc"
_DROP = dict.fromkeys(map(ord, _DROP_CHARS), None)
_SPACE = dict.fromkeys(map(ord, "  \t      "), " ")
# Objects anchored in the text: their text, if any, is a story of its own.
_SKIP = {"Properties", "Note", "Table", "Rectangle", "Oval", "Polygon", "Group",
         "TextFrame", "GraphicLine", "Image", "EPS", "PDF", "WMF", "PICT"}


class _Reader:
    def __init__(self, pstyle, cstyle, colours, note=False):
        self.pstyle, self.cstyle, self.colours, self.note = pstyle, cstyle, colours, note
        self.paras: list = []
        self.notes: list = []
        self.cur: Optional[Para] = None
        self.p = (None, {})
        self.c = (None, {})

    def walk(self, el) -> None:
        for child in el:
            tag = child.tag
            if tag == "ParagraphStyleRange":
                saved = self.p
                self.p = (child.get("AppliedParagraphStyle"), _local(child))
                self.walk(child)
                self.p = saved
            elif tag == "CharacterStyleRange":
                saved = self.c
                self.c = (child.get("AppliedCharacterStyle"), _local(child))
                self.walk(child)
                self.c = saved
            elif tag == "Content":
                self.add(child.text or "")
            elif tag == "Br":
                self.end()
            elif tag == "Footnote":
                sub = _Reader(self.pstyle, self.cstyle, self.colours, note=True)
                sub.walk(child)
                sub.end()
                self.notes.extend(sub.paras)
            elif tag in _SKIP:
                continue
            elif tag == "Change" and child.get("ChangeType") == "DeletedText":
                continue
            else:                       # XMLElement, HyperlinkTextSource, Change
                self.walk(child)

    def add(self, text: str) -> None:
        text = text.translate(_DROP).translate(_SPACE)
        if not text:
            return
        pdict = dict(self.pstyle(self.p[0]))
        pdict.update(self.p[1])
        if self.cur is None:
            name = (self.p[0] or "").split("/", 1)[-1].replace("%3a", ":")
            self.cur = Para(style=name, base=_look(pdict, self.colours), note=self.note)
        d = dict(pdict)
        d.update(self.cstyle(self.c[0]))
        d.update(self.c[1])
        look = _look(d, self.colours)
        self.cur.text += text
        self.cur.looks.extend([look] * len(text))

    def end(self) -> None:
        if self.cur is not None and self.cur.text.strip():
            self.paras.append(self.cur)
        self.cur = None


def read(path: Path) -> list:
    """The stories of an IDML package (a .idml file or its unpacked folder),
    in the order they first appear in the layout."""
    path = Path(path)
    if path.is_dir():
        def get(name):
            return (path / name).read_bytes()
        names = [p.relative_to(path).as_posix() for p in path.rglob("*.xml")]
    else:
        z = zipfile.ZipFile(path)
        get = z.read
        names = z.namelist()
    styles = ET.fromstring(get("Resources/Styles.xml"))
    pstyle = _resolver({el.get("Self"): el for el in styles.iter("ParagraphStyle")})
    cstyle = _resolver({el.get("Self"): el for el in styles.iter("CharacterStyle")})
    colours = _colours(ET.fromstring(get("Resources/Graphic.xml")))
    design = ET.fromstring(get("designmap.xml"))
    order: dict = {}
    spreads = [el.get("src") for el in design.iter() if el.tag.endswith("Spread") and el.get("src")
               and el.get("src").startswith("Spreads/")]
    for si, src in enumerate(spreads):
        for fi, frame in enumerate(ET.fromstring(get(src)).iter("TextFrame")):
            order.setdefault(frame.get("ParentStory"), (si, fi))
    stories = []
    for name in sorted(n for n in names if n.startswith("Stories/")):
        root = ET.fromstring(get(name))
        for st in root.iter("Story"):
            r = _Reader(pstyle, cstyle, colours)
            r.walk(st)
            r.end()
            stories.append(Story(st.get("Self"), r.paras, r.notes,
                                 order.get(st.get("Self"), (10 ** 6, 0))))
    stories.sort(key=lambda s: s.order)
    return stories


# ---------- words ----------

_FOLD = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'",
                       "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"',
                       "–": "-", "—": "-", "‒": "-", "―": "-", "‐": "-",
                       "‑": "-"})


def fold(text: str) -> str:
    """One character for one: case, quotes and dashes folded, so that two
    spellings of a word line up character by character."""
    return text.lower().translate(_FOLD)


def key(word: str) -> str:
    """What two words are compared by: letters and digits only."""
    return "".join(c for c in unicodedata.normalize("NFKC", fold(word)) if c.isalnum())


def _split(text: str) -> list:
    """(start, end) of each word of a paragraph."""
    return [(m.start(), m.end()) for m in re.finditer(r"\S+", text)]


def _bag(words) -> Counter:
    return Counter(k for k in (key(w) for w in words) if k)


def assign(stories: list, articles: dict, share: float = 0.6) -> dict:
    """Article name -> its stories, in layout order. A story goes to the
    article whose body holds the largest share of its words, if that share
    is `share` or more; furniture stories match nothing."""
    bags = {name: _bag(words) for name, words in articles.items()}
    out: dict = {name: [] for name in articles}
    for st in stories:
        words = [w for p in st.paras + st.notes if not FURNITURE.match(p.style) for w in p.text.split()]
        if len(words) < 20:
            continue
        sb = _bag(words)
        total = sum(sb.values())
        best = max(bags, key=lambda n: sum((sb & bags[n]).values()), default=None)
        if best and sum((sb & bags[best]).values()) >= share * total:
            out[best].append(st)
    return out


# ---------- the Markdown ----------

NOTE_DEF = re.compile(r"^\[\^([^\]\s]+)\]:[ \t]?")
NOTE_REF = re.compile(r"\[\^([^\]\s]+)\]")
_HOLD = "FNREFQ{}Q"
_HOLD_RE = re.compile(r"FNREFQ(\d+)Q")
SEP = "<!--IDMLCHUNK {}-->"
# What a chunk may open with to be read here: a paragraph, a head, a list, a
# quotation. Tables, figures, fenced blocks and divs, indented continuations
# and raw markup keep the styling they have.
_OPAQUE = re.compile(r"^(\s|\||\+-|!\[|<|```|~~~|:::|[-=_*]{3,}\s*$)")
_TABLE_RULE = re.compile(r"^\s*-{3,}(\s+-{3,})+\s*$", re.M)


@dataclass
class Chunk:
    text: str                       # as it stands in article.md
    start: int                      # its first line in the body
    note: Optional[str] = None      # the label, for a note's definition
    refs: list = field(default_factory=list)   # labels held by FNREFQnQ
    held: str = ""                  # the text as pandoc reads it here
    blocks: list = field(default_factory=list)


def split_body(md: str) -> tuple:
    """(front matter, body lines, chunks): the chunks are the body's
    blank-line separated blocks this module can restyle."""
    m = re.match(r"(?s)\A(---\r?\n.*?\r?\n(?:---|\.\.\.)\r?\n)", md)
    front = m.group(1) if m else ""
    lines = md[len(front):].split("\n")
    chunks, block, fence = [], [], None

    def close(at: int) -> None:
        if block:
            text = "\n".join(block)
            if not fence and not _OPAQUE.match(text) and not _TABLE_RULE.search(text) \
                    and not any(l.startswith(":::") or l.startswith("```") for l in block):
                chunks.append(Chunk(text=text, start=at - len(block)))
            block.clear()

    for i, line in enumerate(lines):
        bare = line.rstrip("\r")
        if fence:
            if bare.startswith(fence):
                fence = None
            continue
        if bare.startswith("```") or bare.startswith("~~~"):
            close(i)
            fence = bare[:3]
            continue
        if not bare.strip():
            close(i)
            continue
        block.append(bare)
    close(len(lines))
    return front, lines, chunks


def _pandoc(args: list, text: str) -> str:
    try:
        from config import PANDOC_PATH
    except Exception:                   # pragma: no cover - outside the app
        PANDOC_PATH = "pandoc"
    r = subprocess.run([PANDOC_PATH, *args], input=text.encode("utf-8"),
                       capture_output=True, check=True)
    # pandoc on Windows writes CRLF; the caller decides the line ends
    return r.stdout.decode("utf-8").replace("\r\n", "\n")


READ = ["-f", "markdown-auto_identifiers", "-t", "json"]
WRITE = ["-f", "json", "-t", "markdown-smart", "--wrap=none", "--markdown-headings=atx"]


def parse(chunks: list) -> None:
    """Read every chunk in one pandoc run; each gets its blocks."""
    for c in chunks:
        first = c.text
        m = NOTE_DEF.match(first)
        if m:
            c.note = m.group(1)
            first = first[m.end():]
        c.refs = []

        def hold(mm):
            c.refs.append(mm.group(1))
            return _HOLD.format(len(c.refs) - 1)
        c.held = NOTE_REF.sub(hold, first)
    if not chunks:
        return
    doc = "\n\n".join(SEP.format(i) + "\n\n" + c.held for i, c in enumerate(chunks))
    blocks = json.loads(_pandoc(READ, doc))["blocks"]
    cur = None
    for b in blocks:
        if b["t"] == "RawBlock" and re.fullmatch(r"<!--IDMLCHUNK (\d+)-->", b["c"][1].strip()):
            cur = chunks[int(re.fullmatch(r"<!--IDMLCHUNK (\d+)-->", b["c"][1].strip()).group(1))]
            continue
        if cur is not None:
            cur.blocks.append(b)


# A character's place in a run of inlines: its text, how it is wrapped, and
# whether it is a word's character ("c"), a space ("s") or something the
# alignment passes over ("o": a held note reference, an inline the module
# does not open).
ORDER = ("link", "span", "color", "strong", "emph", "underline", "strike", "smallcaps", "sup", "sub")
_TOGGLE = {"Strong": "strong", "Emph": "emph", "Underline": "underline", "Strikeout": "strike",
           "SmallCaps": "smallcaps", "Superscript": "sup", "Subscript": "sub"}


@dataclass
class Atom:
    kind: str                       # "c", "s" or "o"
    text: str
    style: dict
    node: Optional[dict] = None     # an inline kept whole


def flatten(inlines: list, style: Optional[dict] = None) -> list:
    style = style or {k: None for k in ORDER}
    out: list = []
    for el in inlines:
        t = el["t"]
        if t == "Str":
            text = el["c"]
            pos = 0
            for m in _HOLD_RE.finditer(text):
                out += [Atom("c", ch, style) for ch in text[pos:m.start()]]
                out.append(Atom("o", m.group(0), style))
                pos = m.end()
            out += [Atom("c", ch, style) for ch in text[pos:]]
        elif t in ("Space", "SoftBreak"):
            out.append(Atom("s", " ", style))
        elif t in _TOGGLE:
            out += flatten(el["c"], {**style, _TOGGLE[t]: True})
        elif t == "Span":
            attr, content = el["c"]
            kv = dict(attr[2])
            if not attr[0] and not attr[1] and set(kv) <= {"color", "cmyk"} and "color" in kv:
                out += flatten(content, {**style, "color": (kv["color"], kv.get("cmyk"))})
            else:
                out += flatten(content, {**style, "span": json.dumps(attr)})
        elif t == "Link":
            attr, content, target = el["c"]
            out += flatten(content, {**style, "link": json.dumps([attr, target])})
        elif t == "Quoted":
            q = ("“", "”") if el["c"][0]["t"] == "DoubleQuote" else ("‘", "’")
            out += [Atom("c", q[0], style)] + flatten(el["c"][1], style) + [Atom("c", q[1], style)]
        else:                           # Code, Math, RawInline, Image, Cite, Note, LineBreak
            out.append(Atom("o", "", style, node=el))
    return out


def _wrap(dim: str, value, inner: list) -> list:
    if not value:
        return inner
    if dim == "link":
        attr, target = json.loads(value)
        return [{"t": "Link", "c": [attr, inner, target]}]
    if dim == "span":
        return [{"t": "Span", "c": [json.loads(value), inner]}]
    if dim == "color":
        kv = [["color", value[0]]] + ([["cmyk", value[1]]] if value[1] else [])
        return [{"t": "Span", "c": [["", [], kv], inner]}]
    name = {v: k for k, v in _TOGGLE.items()}[dim]
    return [{"t": name, "c": inner}]


def _leaf(atoms: list) -> list:
    out: list = []
    for a in atoms:
        if a.node is not None:
            out.append(a.node)
        elif a.kind == "s":
            out.append({"t": "Space"})
        elif out and out[-1]["t"] == "Str":
            out[-1]["c"] += a.text
        else:
            out.append({"t": "Str", "c": a.text})
    return out


def rebuild(atoms: list, level: int = 0) -> list:
    """Inlines from atoms, each wrapper as wide as it can be: a link stays one
    link however its words are styled inside it."""
    if level == len(ORDER):
        return _leaf(atoms)
    dim = ORDER[level]
    out: list = []
    for value, group in itertools.groupby(atoms, key=lambda a: a.style[dim]):
        out += _wrap(dim, value, rebuild(list(group), level + 1))
    return out


def _settle_spaces(atoms: list) -> None:
    """A space, or a held note reference, takes only the styling of both the
    word before it and the word after: an emphasis then always opens and
    closes on a word, which Markdown requires."""
    words = [i for i, a in enumerate(atoms) if a.kind == "c" or a.node is not None]
    for i, a in enumerate(atoms):
        if a.kind == "c" or a.node is not None:
            continue
        before = max((w for w in words if w < i), default=None)
        after = min((w for w in words if w > i), default=None)
        if before is None or after is None:
            a.style = {**a.style, **{d: None for d in ORDER if d not in ("link", "span")}}
            continue
        sb, sa = atoms[before].style, atoms[after].style
        a.style = {d: (sb[d] if sb[d] == sa[d] else None) for d in ORDER}


def containers(blocks: list) -> list:
    """Every run of inlines in the blocks, with the kind of block it is in."""
    out: list = []

    def walk(bs, inside):
        for b in bs:
            t = b["t"]
            if t in ("Para", "Plain"):
                out.append((inside or t, b["c"]))
            elif t == "Header":
                out.append(("Header", b["c"][2]))
            elif t == "BulletList":
                for item in b["c"]:
                    walk(item, "Item")
            elif t == "OrderedList":
                for item in b["c"][1]:
                    walk(item, "Item")
            elif t == "BlockQuote":
                walk(b["c"], "Quote")
    walk(blocks, None)
    return out


# ---------- holding the Markdown to the layout ----------

URL = re.compile(r"(https?://|www\.|doi\.org/)", re.I)
HEAD_LEVELS = {"Header A": 1, "Header B": 2, "Header C": 3, "Header D Italics": 4,
               "Print Centred Head": 1,
               "Teacher Resources Title": 1}


@dataclass
class Unit:
    """One run of inlines of the Markdown and its atoms."""
    chunk: int
    path: int
    kind: str
    atoms: list
    inlines: list


def _md_words(units: list) -> list:
    """(unit, [atom index...], text) of each word of the units."""
    out = []
    for ui, u in enumerate(units):
        cur: list = []
        for ai, a in enumerate(u.atoms):
            if a.kind == "c":
                cur.append(ai)
            elif a.kind == "s" or a.node is not None:
                if cur:
                    out.append((ui, cur, "".join(u.atoms[i].text for i in cur)))
                cur = []
        if cur:
            out.append((ui, cur, "".join(u.atoms[i].text for i in cur)))
    return out


def _idml_words(paras: list) -> list:
    """(para index, start, end, text) of each word of the paragraphs."""
    return [(pi, s, e, p.text[s:e]) for pi, p in enumerate(paras) for s, e in _split(p.text)]


def _groups(a: list, b: list) -> list:
    """The words that line up, compared by `key`: ([i], [j]) one for one,
    or a run of words on one side whose letters are a run on the other (a
    URL the PDF broke at a line end, which the ingest read as two words)."""
    ka = [key(w[-1]) for w in a]
    kb = [key(w[-1]) for w in b]
    sm = difflib.SequenceMatcher(None, ka, kb, autojunk=False)
    out = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            out += [([i], [j]) for i, j in zip(range(i1, i2), range(j1, j2))]
        elif op == "replace" and i2 - i1 == j2 - j1:
            # a word read with other punctuation, or another case
            out += [([i], [j]) for i, j in zip(range(i1, i2), range(j1, j2))
                    if difflib.SequenceMatcher(None, ka[i], kb[j]).ratio() >= 0.8]
        elif op == "replace":
            i, j = i1, j1
            while i < i2 and j < j2:
                gi, gj, sa, sb = [i], [j], ka[i], kb[j]
                while sa != sb:
                    if len(sa) < len(sb) and sb.startswith(sa) and gi[-1] + 1 < i2:
                        gi.append(gi[-1] + 1)
                        sa += ka[gi[-1]]
                    elif len(sb) < len(sa) and sa.startswith(sb) and gj[-1] + 1 < j2:
                        gj.append(gj[-1] + 1)
                        sb += kb[gj[-1]]
                    else:
                        break
                if sa != sb or not sa:
                    break
                out.append((gi, gj))
                i, j = gi[-1] + 1, gj[-1] + 1
    return out


def _char_pairs(md_chars: list, lay: list) -> Optional[list]:
    """(atom, look, para) for the characters of one Markdown word, given the
    layout's characters (char, look, para) for it: one for one where the two
    spell it alike, else by its letters, a mark between letters taking the
    look of the letter before it. None when the letters do not line up."""
    if len(md_chars) == len(lay) and all(fold(a.text) == fold(c) for a, (c, _, _) in zip(md_chars, lay)):
        return [(a, lk, p) for a, (_, lk, p) in zip(md_chars, lay)]
    letters = [(lk, p) for c, lk, p in lay if c.isalnum()]
    if sum(a.text.isalnum() for a in md_chars) != len(letters) or not letters:
        return None
    out, k = [], 0
    for a in md_chars:
        if a.text.isalnum():
            k += 1
        out.append((a,) + letters[max(k - 1, 0)])
    return out


def _want(cur: dict, look: Look, base: Look, kind: str) -> dict:
    """The styling a character should have: the layout's, where it differs
    from what its paragraph sets anyway. A head's weight and slope are the
    template's (a third-level head is italic, and an emphasis inside it
    would set it upright), so a head takes only underline and colour."""
    want = dict(cur)
    if not base.strong and kind != "Header":
        want["strong"] = True if look.strong else None
    if not base.emph and kind != "Header":
        want["emph"] = True if look.emph else None
    if not base.underline:
        want["underline"] = True if look.underline else None
    if not base.strike:
        want["strike"] = True if look.strike else None
    if base.color is None:
        want["color"] = (look.color, look.cmyk) if look.color else None
    return want


@dataclass
class Result:
    name: str
    stories: int = 0
    md_words: int = 0
    idml_words: int = 0
    aligned: int = 0
    changed: Counter = field(default_factory=Counter)   # dim -> words gained/lost
    examples: list = field(default_factory=list)
    heads: list = field(default_factory=list)            # (md level, layout style, text)
    refused: list = field(default_factory=list)          # chunks pandoc would not round-trip
    md: Optional[str] = None                             # the restyled article.md


def restyle(md: str, paras: list, notes: list, name: str = "", levels: bool = True) -> Result:
    """Hold `md` (an article.md) to the looks of the layout's paragraphs,
    and, with `levels`, its heads to the layout's head levels."""
    res = Result(name)
    relevel: dict = {}
    front, lines, chunks = split_body(md)
    parse(chunks)
    units: list = []
    for ci, c in enumerate(chunks):
        for path, (kind, inlines) in enumerate(containers(c.blocks)):
            units.append(Unit(ci, path, kind, flatten(inlines), inlines))
    body = [u for u in units if chunks[u.chunk].note is None]
    nts = [u for u in units if chunks[u.chunk].note is not None]
    paras = [p for p in paras if not FURNITURE.match(p.style)]
    res.idml_words = sum(len(p.text.split()) for p in paras + notes)
    touched: set = set()
    for md_units, lay in ((body, paras), (nts, notes)):
        mw, lw = _md_words(md_units), _idml_words(lay)
        res.md_words += len(mw)
        head_styles: dict = {}
        for gi, gj in _groups(mw, lw):
            lay_chars = [(c, lk, lay[pi]) for pi, s, e, _ in (lw[j] for j in gj)
                         for c, lk in zip(lay[pi].text[s:e], lay[pi].looks[s:e])]
            if len(gi) == 1:
                per_word = [lay_chars]
            else:
                # Words the Markdown splits that the layout does not: each
                # takes as many of the layout's letters as it has.
                letters = [x for x in lay_chars if x[0].isalnum()]
                per_word, k = [], 0
                for i in gi:
                    n = sum(mw[i][2][q].isalnum() for q in range(len(mw[i][2])))
                    per_word.append(letters[k:k + n])
                    k += n
            for i, lay_word in zip(gi, per_word):
                ui, ais, wtext = mw[i]
                u = md_units[ui]
                res.aligned += 1
                if u.kind == "Header" and lay_word:
                    head_styles.setdefault(id(u), Counter())[lay_word[0][2].style] += 1
                pairs = _char_pairs([u.atoms[a] for a in ais], lay_word)
                if not pairs:
                    continue
                if URL.match(wtext):
                    # A URL is one word to the filter that lets it break;
                    # styled in pieces it would be several. It takes its
                    # letters' look; the full stop after it keeps its own.
                    tail = len(re.search(r"[.,;:)\]]*$", wtext).group(0))
                    core = pairs[:len(pairs) - tail]
                    common = Counter((lk, p.base) for _, lk, p in core).most_common(1)[0][0]
                    para = next(p for _, lk, p in core if (lk, p.base) == common)
                    pairs = [(a, common[0], para) for a, _, _ in core] + pairs[len(core):]
                word_changes = set()
                for atom, look, p in pairs:
                    want = _want(atom.style, look, p.base, u.kind)
                    if want != atom.style:
                        word_changes |= {d for d in ORDER if want[d] != atom.style[d]}
                        atom.style = want
                if word_changes:
                    touched.add(id(u))
                    for d in word_changes:
                        res.changed[d] += 1
                    if len(res.examples) < 40:
                        res.examples.append((wtext, sorted(word_changes)))
        for u in md_units:
            if u.kind == "Header" and id(u) in head_styles:
                style = head_styles[id(u)].most_common(1)[0][0]
                level = chunks[u.chunk].blocks[0]["c"][0] if chunks[u.chunk].blocks else None
                want = HEAD_LEVELS.get(style)
                # read from print, only a head whose level print settles is
                # reported; the layout's other head styles are all worth a look
                if want != level and (want is not None or not style.startswith("Print")):
                    text = "".join(a.text for a in u.atoms)
                    res.heads.append((level, style, text[:60]))
                    if want and levels:
                        relevel[u.chunk] = want
    # A head the layout sets at another level takes the layout's: its look
    # is fitted from print either way, but its level is its tag, and the
    # outline a screen reader moves by.
    for ci, want in relevel.items():
        chunks[ci].blocks[0]["c"][0] = want
    changed = sorted({u.chunk for u in units if id(u) in touched})
    for ci, want in relevel.items():
        if ci not in changed:
            old = chunks[ci].text
            new = re.sub(r"^#+", "#" * want, old)
            lines[chunks[ci].start] = lines[chunks[ci].start].replace(old.split("\n")[0], new.split("\n")[0], 1)
    # Rewrite the chunks whose styling changed.
    if not changed:
        res.md = front + "\n".join(lines)
        return res
    for u in units:
        if id(u) in touched:
            _settle_spaces(u.atoms)
            u.inlines[:] = rebuild(u.atoms)
    doc = {"pandoc-api-version": [1, 23, 1], "meta": {}, "blocks": []}
    for ci in changed:
        doc["blocks"].append({"t": "RawBlock", "c": ["html", SEP.format(ci)]})
        doc["blocks"] += chunks[ci].blocks
    out = _pandoc(WRITE, json.dumps(doc))
    parts = re.split(r"<!--IDMLCHUNK (\d+)-->", out)
    new_text: dict = {}
    for i in range(1, len(parts), 2):
        new_text[int(parts[i])] = parts[i + 1].strip("\n")
    # Read each rewritten chunk back: its words and their styling must be
    # what was meant, or the chunk keeps its old text.
    check = [Chunk(text=new_text[ci], start=0) for ci in changed]
    for c in check:
        c.held = c.text
        c.refs = []
    _parse_held(check)
    for ci, c in zip(changed, check):
        meant = [a for u in units if u.chunk == ci for a in u.atoms]
        got = [a for kind, inl in containers(c.blocks) for a in flatten(inl)]
        same = len(meant) == len(got) and all(
            a.text == b.text and a.kind == b.kind and
            all(a.style[d] == b.style[d] for d in ORDER) for a, b in zip(meant, got))
        if not same:
            res.refused.append(chunks[ci].text[:80])
            continue
        text = _HOLD_RE.sub(lambda m: f"[^{chunks[ci].refs[int(m.group(1))]}]", new_text[ci])
        if chunks[ci].note is not None:
            text = f"[^{chunks[ci].note}]: " + text
        nl = "\r" if lines[chunks[ci].start].endswith("\r") else ""
        old = chunks[ci].text.split("\n")
        lines[chunks[ci].start:chunks[ci].start + len(old)] = [l + nl for l in text.split("\n")]
        # later chunks move with the lines
        shift = len(text.split("\n")) - len(old)
        if shift:
            for c2 in chunks:
                if c2.start > chunks[ci].start:
                    c2.start += shift
    res.md = front + "\n".join(lines)
    return res


def _parse_held(chunks: list) -> None:
    if not chunks:
        return
    doc = "\n\n".join(SEP.format(i) + "\n\n" + c.held for i, c in enumerate(chunks))
    blocks = json.loads(_pandoc(READ, doc))["blocks"]
    cur = None
    for b in blocks:
        if b["t"] == "RawBlock" and re.fullmatch(r"<!--IDMLCHUNK (\d+)-->", b["c"][1].strip()):
            cur = chunks[int(re.fullmatch(r"<!--IDMLCHUNK (\d+)-->", b["c"][1].strip()).group(1))]
            continue
        if cur is not None:
            cur.blocks.append(b)


def article_words(md: str) -> list:
    """The words of an article.md's body, for `assign`."""
    _, _, chunks = split_body(md)
    parse(chunks)
    return [w for c in chunks for _, inl in containers(c.blocks)
            for w in "".join(a.text for a in flatten(inl)).split()]


# ---------- print ----------

def read_print(pdf: Path) -> tuple:
    """(paras, notes) of a printed chapter, for `restyle` where there is no
    layout: each line of print a paragraph, each word's characters given the
    look the audit reads print as (fidelity_audit's page model), its face's
    weight and slope, its fill and the rules drawn under or through it.

    A PDF shows no paragraph styles, so nothing is a paragraph's own look and
    every word is held to print as it stands. Heads keep the template's look
    (`restyle` gives a head no weight or slope), and a head print centres,
    upright at the size of a top-level head, is a "Print Centred Head": in
    every volume's design only the top level is centred. Footnote lines are
    the notes; captions, tables, the title block and the Overview are left
    out (the Markdown holds them in figures, tables and the front matter)."""
    import fitz
    import fidelity_audit as fa
    pdf = Path(pdf)
    ch, te = fa.galley_pages(pdf)
    doc = fitz.open(str(pdf))
    flags = fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_PRESERVE_LIGATURES

    def face(font: str, colour: int) -> Look:
        w = fa.Word("", 0, 0, 0, 0, 0, 0, font.split("+")[-1])
        return Look(strong=w.bold, emph=w.italic, color=None if fa._dark(colour) else f"#{colour:06x}")

    paras, notes = [], []
    for idx, opening in ((ch, True), (te, False)):
        pages = [fa.read_page(doc, i) for i in idx]
        fa.assign_roles(pages, opening)
        for pm in pages:
            # each glyph's face and fill, by baseline: the audit's words know
            # only the face most of their letters are set in, and a comma
            # after an italic word is roman
            glyphs: dict = {}
            for block in doc[pm.index].get_text("rawdict", flags=flags)["blocks"]:
                for line in block.get("lines", []):
                    for span in line["spans"]:
                        for c in span["chars"]:
                            if not c["c"].isspace():
                                cx = (c["bbox"][0] + c["bbox"][2]) / 2 - pm.dx
                                oy = c["origin"][1] - pm.dy
                                glyphs.setdefault(round(oy), []).append(
                                    (cx, oy, c["c"], span["font"], span.get("color", 0)))
            dec = fa._decorations(pm)
            body = [ln for ln in pm.lines if ln.role == "body"]
            left = min((ln.x0 for ln in body), default=0.0)
            for ln in pm.lines:
                if ln.role not in ("body", "head", "note"):
                    continue
                text, looks = "", []
                for w in ln.words:
                    if not w.visible:
                        continue
                    near = sorted(g for y in (round(w.base) - 1, round(w.base), round(w.base) + 1)
                                  for g in glyphs.get(y, ()) if abs(g[1] - w.base) < 1.2
                                  and w.x0 - 0.3 <= g[0] <= w.x1 + 0.3)
                    if "".join(g[2] for g in near) == w.text:
                        own = [(g[2], face(g[3], g[4]), g[0]) for g in near]
                    else:
                        lk = face(w.font, w.color)
                        own = [(c, lk, None) for c in w.text]
                    marks = dec.get(id(w), ())
                    rules = [r for r in pm.rules if marks and r.x0 - 0.5 <= w.x1 and w.x0 <= r.x1 + 0.5
                             and w.top - 1 <= r.y <= w.base + 4]
                    chars = []
                    for c, lk, cx in own:
                        if c in _DROP_CHARS:
                            continue
                        if marks:
                            # only the glyphs a rule runs under or through
                            under = cx is None or any(r.x0 - 0.5 <= cx <= r.x1 + 0.5 for r in rules)
                            lk = Look(lk.strong, lk.emph, under and "underline" in marks,
                                      under and "strike" in marks, lk.color)
                        chars.append((c, lk))
                    if not chars:
                        continue
                    if text:
                        text += " "
                        looks.append(Look())
                    text += "".join(c for c, _ in chars)
                    looks += [lk for _, lk in chars]
                if not text:
                    continue
                style = "Print"
                if ln.role == "head":
                    centred = abs((ln.x0 + ln.x1) / 2 - pm.width / 2) <= 2 and ln.x0 > left + 2
                    upright = not any(lk.emph for lk in looks)
                    style = "Print Centred Head" if centred and upright and ln.size >= 11.9 else "Print Head"
                (notes if ln.role == "note" else paras).append(Para(style, text, looks, note=ln.role == "note"))
    return paras, notes


# ---------- the command ----------

def run_print(issue: Path, originals: Path, only: Optional[str] = None, apply: bool = False) -> list:
    """`run` with each chapter's printed PDF in place of a layout."""
    import visual_diff as vd
    arts = sorted(p.parent for p in (Path(issue) / "articles").glob("*/article.md"))
    if only:
        arts = [a for a in arts if any(o in a.name for o in only.split(","))]
    results = []
    for a in arts:
        original = vd.find_original(a, Path(originals))
        if original is None:
            continue
        md = (a / "article.md").read_text(encoding="utf-8")
        paras, notes = read_print(original)
        res = restyle(md, paras, notes, a.name)
        res.stories = 1
        if apply and res.md is not None and res.md != md:
            (a / "article.md").write_bytes(res.md.encode("utf-8"))
        results.append(res)
    return results


def run(issue: Path, idml: Path, only: Optional[str] = None, apply: bool = False) -> list:
    stories = read(idml)
    arts = sorted(p.parent for p in (Path(issue) / "articles").glob("*/article.md"))
    if only:
        arts = [a for a in arts if only in a.name]
    texts = {a.name: (a / "article.md").read_text(encoding="utf-8") for a in arts}
    owned = assign(stories, {n: article_words(t) for n, t in texts.items()})
    results = []
    for a in arts:
        sts = owned.get(a.name, [])
        res = restyle(texts[a.name], [p for s in sts for p in s.paras],
                      [p for s in sts for p in s.notes], a.name)
        res.stories = len(sts)
        if apply and res.md is not None and res.md != texts[a.name]:
            (a / "article.md").write_bytes(res.md.encode("utf-8"))
        results.append(res)
    return results


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="Hold an issue's chapters to an IDML layout's styling.")
    ap.add_argument("issue", type=Path)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--idml", type=Path, help="the book's InDesign layout (.idml)")
    src.add_argument("--print", dest="originals", type=Path,
                     help="a folder of the printed chapter PDFs, read where there is no layout")
    ap.add_argument("--only")
    ap.add_argument("--report", type=Path)
    ap.add_argument("--apply", action="store_true", help="write the restyled article.md files")
    args = ap.parse_args(argv)
    if args.idml:
        results = run(args.issue, args.idml, args.only, args.apply)
    else:
        results = run_print(args.issue, args.originals, args.only, args.apply)
    rows = []
    for r in results:
        print(f"{r.name:36s} stories {r.stories}  words {r.aligned}/{r.md_words} aligned"
              f"  changed {dict(r.changed)}  heads {len(r.heads)}  refused {len(r.refused)}")
        rows.append({"name": r.name, "stories": r.stories, "md_words": r.md_words,
                     "idml_words": r.idml_words, "aligned": r.aligned, "changed": dict(r.changed),
                     "examples": r.examples, "heads": r.heads, "refused": r.refused})
    if args.report:
        args.report.write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
