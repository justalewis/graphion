"""Does a rebuilt galley look like the PDF it was rebuilt from?

A re-typeset chapter can pass every accessibility check and still not be the
chapter its editors published: a chapter number printed over the first letter
of the title, a bulleted list whose turn lines fell out of the list, an
epigraph that came back as an "Overview". None of that is an accessibility
failure, so nothing upstream of this module looks for it, and an editor finds
it by paging through two PDFs side by side. This module does that paging.

It reads both files as positioned words (pdfplumber), aligns the two word
streams (difflib), and then asks of every page the questions an editor asks:

* **Text.** Which words of the original are missing from the rebuild, and
  which words did the rebuild add? The comparison key drops case,
  punctuation and hyphens, so "else-/where" and "elsewhere" are one word and
  a small-capped head matches its source.
* **Pagination.** Does each page begin with the word the original's page
  begins with, carry the same folio, and the same running head and margin
  tab?
* **Lines.** Of the original's line starts on a page, how many does the
  rebuild reproduce? Where a line starts in both, do its left edge and type
  size agree? A list item whose turn lines lost their indent shows up here,
  and so does a title set 4pt to the right of where it was printed.
* **Style.** Is a word italic, bold or a different size in one and not the
  other? An epigraph that lost its italic, or a byline that gained a head
  style, shows up here.
* **Collisions.** Do two words of the rebuild overprint each other? That is
  how the chapter number reads "14W".
* **Ink.** How much of each page's ink lands in the same place, and an
  overlay picture of where it does not: original-only ink in red,
  rebuild-only ink in blue.

Findings come in two grades. A *defect* is something wrong on the page
whatever the typesetting: missing or added text, a collision, a lost style,
a wrong folio. *Drift* is a page or line that breaks somewhere else, which
any re-typesetting produces until it is held to the original's breaks; it is
measured and scored but it does not by itself put a page in the report.

`compare()` is the whole check for one chapter. `run_issue()` walks an
issue's articles, finds each one's original through its `source-file`, and
`write_report()` turns the results into one HTML page an editor can read.
The CLI at the bottom does both.
"""
from __future__ import annotations

import argparse
import difflib
import html
import json
import re
import statistics
import sys
import unicodedata
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

import pdfplumber
import pypdfium2 as pdfium
from PIL import Image, ImageChops, ImageFilter

# Running heads on a 6 x 9 Writing Spaces page sit at y 34 (top of glyphs);
# the chapter number, the highest thing the opening page prints, starts at
# y 46 and is 20pt. Furniture is therefore small type above this line.
HEAD_ZONE = 50.0
HEAD_MAX_SIZE = 10.0
# The opening page foots its folio at y 601 on a 648pt page.
FOLIO_ZONE = 588.0
# The rotated volume label sits in the outer margins, centred near x 32 and
# x 399; the text block never comes closer to the edge than x 58.5.
TAB_LEFT = 48.0
TAB_RIGHT = 384.0
# Footnotes: smaller than body (9-10pt against 11pt) and below every
# body-size line on the page.
NOTE_MAX_SIZE = 10.2
# A drop cap is set at about 50pt; nothing else on a page comes near.
DROPCAP_MIN_SIZE = 30.0

# Type smaller than this is not on the page to a reader: a rebuild sets a
# figure's long description at 1pt with no ink where the original printed
# none (filters/long-description.lua).
MIN_SIZE = 2.5

# Tolerances, in points. A left edge that moves less than INDENT_TOL is the
# same left edge; a type size within SIZE_TOL is the same size.
INDENT_TOL = 3.0
SIZE_TOL = 0.6
COLLIDE_TOL = 1.0

_COVER_MARKERS = (
    ("is a chapter in", "available for free from the following",
     "print versions of the volume", "to learn about participating in"),
    ("cataloging-in-publication", "includes bibliographical references",
     "library of congress", "p. cm."),
    ("this work is licensed under", "creative commons license subject to"),
)


@dataclass
class Word:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    size: float
    font: str
    # The true baseline (from the text matrix), measured from the page top.
    # `top` and `bottom` come from each file's own font descriptor, which
    # two embeddings of one face need not agree on.
    base: float = 0.0

    @property
    def italic(self) -> bool:
        f = self.font.lower()
        return "italic" in f or f.endswith("-it") or "oblique" in f

    @property
    def bold(self) -> bool:
        f = self.font.lower()
        return any(k in f for k in ("bold", "semibold", "black", "heavy", "demi"))


@dataclass
class Line:
    page: int
    words: list
    note: bool = False
    # A line of a box set beside the text (see _side_column).
    side: bool = False

    @property
    def x0(self) -> float:
        return self.words[0].x0

    @property
    def x1(self) -> float:
        return self.words[-1].x1

    @property
    def top(self) -> float:
        return min(w.top for w in self.words)

    @property
    def size(self) -> float:
        return statistics.median(w.size for w in self.words)

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)


@dataclass
class Page:
    index: int
    lines: list = field(default_factory=list)     # content, in reading order
    head: str = ""                                 # running head, folio removed
    head_x: Optional[float] = None
    folio: str = ""
    tab: str = ""                                  # rotated margin label
    rules: int = 0                                 # horizontal rules drawn
    seps: list = field(default_factory=list)       # tops of short horizontal rules


def key(text: str) -> str:
    """The comparison form of a word: no case, punctuation, or hyphens."""
    text = unicodedata.normalize("NFKC", text).replace("­", "")
    return re.sub(r"[\W_]+", "", text.lower())


# A gap wider than any word space a justified line stretches to.
COLUMN_GAP = 14.0


def side_splits(words: list) -> list:
    """Indices in `words` (one line, left to right) where a box set beside
    the text begins: smaller type, a point or more, past a gap that stands
    out from the word spaces of the text before it (8pt and half as wide
    again as their median, or COLUMN_GAP where that text is one word). A
    line stretched across a narrow column has every space wide, so a
    smaller word in it does not stand out."""
    gaps = [b.x0 - a.x1 for a, b in zip(words, words[1:])]
    out = []
    for i, g in enumerate(gaps):
        if words[i].size - words[i + 1].size < 1.0:
            continue
        left = [h for h in gaps[:i] if h > 0]
        need = max(8.0, 1.5 * statistics.median(left)) if left else COLUMN_GAP
        if g > need:
            out.append(i + 1)
    return out


def _italic(w) -> bool:
    return "Italic" in w.font or w.font.endswith(("-It", "-SemiboldIt", "-BoldIt"))


def rule_splits(words: list, rules) -> list:
    """Where a vertical rule stands in a gap of a line and every word past
    it is italic: a margin note the size of the text, ruled off beside it."""
    out = []
    for i, (a, b) in enumerate(zip(words, words[1:])):
        mid = (b.top + b.bottom) / 2
        if b.x0 - a.x1 < 4 or not all(_italic(w) for w in words[i + 1:]):
            continue
        if any(a.x1 < x < b.x0 and top - 2 <= mid <= bottom + 2 for x, top, bottom in rules):
            out.append(i + 1)
            break
    return out


def _ruled_off(line, rules) -> bool:
    """A line of italic standing whole past a vertical rule that spans it."""
    mid = (line.top + max(w.bottom for w in line.words)) / 2
    return (all(_italic(w) for w in line.words)
            and any(x < line.x0 and line.x0 - x < 15 and top - 2 <= mid <= bottom + 2
                    for x, top, bottom in rules))


def _group_lines(words: list, page_no: int, rules=()) -> list:
    """Words into lines by vertical overlap, so a raised note marker stays on
    its line rather than becoming one of its own. `rules`: the page's
    vertical rules, (x, top, bottom), which can part a margin note from
    the text."""
    lines: list = []
    caps = []
    for w in sorted(words, key=lambda w: (w.top, w.x0)):
        # A drop cap spans three lines; grouping by overlap would fuse them.
        if w.size >= DROPCAP_MIN_SIZE and len(w.text) <= 2:
            caps.append(Line(page_no, [w]))
            continue
        h = max(w.bottom - w.top, 0.1)
        best = None
        for line in lines[-4:]:
            anchor = max(line.words, key=lambda v: v.size)
            overlap = min(w.bottom, anchor.bottom) - max(w.top, anchor.top)
            if overlap >= 0.5 * min(h, anchor.bottom - anchor.top):
                best = line
        if best is None:
            lines.append(Line(page_no, [w]))
        else:
            best.words.append(w)
    for line in lines:
        line.words.sort(key=lambda w: w.x0)
    # A box set beside the text (a callout the text wraps round) sits level
    # with the text's lines: split where a wide gap parts the text from
    # smaller type to its right, so each keeps its own line and line end.
    split: list = []
    side: list = []
    for line in lines:
        cuts = set(side_splits(line.words)) | set(rule_splits(line.words, rules))
        part = [line.words[0]]
        for i, w in enumerate(line.words[1:], 1):
            if i in cuts:
                split.append(Line(page_no, part))
                part = []
            part.append(w)
        split.append(Line(page_no, part))
        if len(part) < len(line.words):
            side.append(split[-1])
    lines = split
    # A box line level with a text line, if not close enough to it to be
    # grouped with it, is beside it all the same.
    for line in lines:
        if line in side:
            continue
        if rules and _ruled_off(line, rules) and any(o.x1 < line.x0 for o in lines if o is not line):
            side.append(line)
            continue
        top, bottom = line.top, max(w.bottom for w in line.words)
        for other in lines:
            if (other is not line and other.size - line.size >= 1.0
                    and other.x1 + 8.0 < line.x0
                    and min(bottom, max(w.bottom for w in other.words)) > max(top, other.top)):
                side.append(line)
                break
    # The box's lines read as one column, after the page's text: read level
    # by level, its lines and the text's interleave, and a word broken at
    # the end of one of its lines joins the text's next word.
    column = _side_column(lines, side)
    for line in column:
        line.side = True
    lines.extend(caps)
    # A cap's top can fall a point below its first line's, which would sort it
    # after the line it opens; it is ordered as though set a little higher.
    lines.sort(key=lambda l: (l in column, round(l.top - (6.0 if l in caps else 0.0), 0), l.x0))
    return lines


def _side_column(lines: list, side: list) -> list:
    """The lines of a box set beside the text: those split off the text's
    lines, and the box's lines above, below and between them (same size, same
    left edge) that no text line is level with."""
    if not side:
        return []
    size = statistics.median(l.size for l in side)
    x0 = min(l.x0 for l in side) - 3
    x1 = max(l.x1 for l in side) + 3
    column = list(side)
    grown = True
    while grown:
        grown = False
        top = min(l.top for l in column) - 15
        bottom = max(max(w.bottom for w in l.words) for l in column) + 15
        for l in lines:
            if (l not in column and abs(l.size - size) < 0.6 and l.x0 >= x0 and l.x1 <= x1
                    and top <= l.top <= bottom):
                column.append(l)
                grown = True
    return column


def _rule_count(page) -> int:
    count = 0
    for obj in list(page.lines) + list(page.rects):
        width = obj["x1"] - obj["x0"]
        height = abs(obj["bottom"] - obj["top"])
        if width >= 30 and height <= 2.0:
            count += 1
    return count


def _trim_offset(page) -> tuple:
    """(left, top) by which a page's trim box stands in from its media box:
    a printer's file with bleed and crop marks (volume 7's contributors) sets
    the page 21pt in on a larger sheet. (0, 0) for an ordinary page."""
    from pdfminer.pdftypes import resolve1
    try:
        media = [float(v) for v in resolve1(page.page_obj.mediabox)]
        trim = page.page_obj.attrs.get("TrimBox")
        trim = [float(resolve1(v)) for v in resolve1(trim)] if trim is not None else None
    except Exception:
        return 0.0, 0.0
    if not trim or len(trim) != 4:
        return 0.0, 0.0
    left, top = trim[0] - media[0], media[3] - trim[3]
    return (left, top) if left > 0.5 or top > 0.5 else (0.0, 0.0)


def _trim_crop(page) -> tuple:
    """What to cut off each side of a pdfium page (left, bottom, right, top)
    to render its trim box; nothing for an ordinary page."""
    try:
        ml, mb, mr, mt = page.get_mediabox()
        tl, tb, tr, tt = page.get_trimbox()
    except Exception:
        return (0, 0, 0, 0)
    crop = (tl - ml, tb - mb, mr - tr, mt - tt)
    if all(c >= 0 for c in crop) and any(c > 0.5 for c in crop):
        return crop
    return (0, 0, 0, 0)


def _baseline(word: dict, height: float) -> float:
    chars = word.get("chars") or []
    m = chars[0].get("matrix") if chars else None
    return round(height - float(m[5]), 2) if m else float(word["bottom"])


def _join_small_caps(raw: list, height: float) -> list:
    """Rejoin a word split where its type size changes on one baseline:
    small caps drawn as capitals at two sizes ("A" + "SK"). A note marker is
    raised off the baseline and an overprint overlaps, so neither joins."""
    out = []
    for w in raw:
        if out:
            prev = out[-1]
            same_base = abs(_baseline(prev, height) - _baseline(w, height)) < 0.4
            touching = -0.2 <= w["x0"] - prev["x1"] <= 0.6
            if (same_base and touching and prev["fontname"] == w["fontname"]
                    and prev.get("upright", True) == w.get("upright", True) and prev["size"] != w["size"]):
                prev = dict(prev)
                prev["text"] += w["text"]
                prev["x1"] = w["x1"]
                prev["top"] = min(prev["top"], w["top"])
                prev["bottom"] = max(prev["bottom"], w["bottom"])
                prev["size"] = max(prev["size"], w["size"])
                prev["chars"] = list(prev.get("chars") or []) + list(w.get("chars") or [])
                out[-1] = prev
                continue
        out.append(w)
    return out


def read_pdf(path: Path, drop_over_images: bool = False) -> list:
    """Every page of `path` as content lines plus its furniture.

    With `drop_over_images`, words printed over a picture are left out: a
    rebuild sets a held table's real cells there with no ink.
    """
    pages = []
    with pdfplumber.open(str(path)) as pdf:
        for i, p in enumerate(pdf.pages):
            # coordinates on the trimmed page, where a file has bleed
            dx, dy = _trim_offset(p)
            height = float(p.height) - dy
            raw = _join_small_caps(p.extract_words(extra_attrs=["fontname", "size", "upright"],
                                                   keep_blank_chars=False, x_tolerance=1.5,
                                                   return_chars=True), height)
            if dx or dy:
                for w in raw:
                    w["x0"] -= dx
                    w["x1"] -= dx
                    w["top"] -= dy
                    w["bottom"] -= dy
            right_edge = min(TAB_RIGHT, float(p.width) - 2 * dx - TAB_LEFT)

            def in_margin(w):
                centre = (w["x0"] + w["x1"]) / 2
                return centre < TAB_LEFT or centre > right_edge
            pics = [(float(i["x0"]), float(i["top"]), float(i["x1"]), float(i["bottom"]))
                    for i in p.images] if drop_over_images else []

            def under_picture(w):
                cx, cy = (w["x0"] + w["x1"]) / 2, (w["top"] + w["bottom"]) / 2
                return any(a <= cx <= c and b <= cy <= d for a, b, c, d in pics)
            upright = [Word(w["text"], w["x0"], w["x1"], w["top"], w["bottom"],
                            round(float(w["size"]), 1), w["fontname"], _baseline(w, height))
                       for w in raw if w.get("upright", True) and not in_margin(w)
                       and not under_picture(w) and float(w["size"]) >= MIN_SIZE]
            rotated = [w["text"] for w in raw if not w.get("upright", True) or in_margin(w)]
            # A rotated label comes out of either PDF as words, letters or
            # reversed runs depending on the producer, so it is kept as the
            # sorted bag of its letters.
            page = Page(i, tab="".join(sorted(key("".join(rotated)))), rules=_rule_count(p))
            for line in _group_lines(upright, i, _verticals(p, dx, dy)):
                is_head = line.top < HEAD_ZONE and line.size <= HEAD_MAX_SIZE
                is_folio = (line.top > FOLIO_ZONE and re.fullmatch(r"[\divxlc]+", line.text.strip(), re.I))
                if is_head:
                    digits = [w for w in line.words if re.fullmatch(r"[\divxlc]+", w.text, re.I)
                              and (w is line.words[0] or w is line.words[-1])]
                    page.folio = page.folio or " ".join(w.text for w in digits)
                    rest = [w for w in line.words if w not in digits]
                    page.head = " ".join(w.text for w in rest)
                    page.head_x = rest[0].x0 if rest else None
                elif is_folio:
                    page.folio = line.text.strip()
                else:
                    page.lines.append(line)
            page.seps = _separators(p, dx, dy)
            _mark_notes(page, page.seps)
            pages.append(page)
    return pages


def _verticals(p, dx: float = 0.0, dy: float = 0.0) -> list:
    """The page's vertical rules 30pt or taller, (x, top, bottom) on the
    trimmed page."""
    out = []
    for o in list(p.lines) + list(p.rects):
        w = float(o["x1"]) - float(o["x0"])
        h = float(o["bottom"]) - float(o["top"])
        if w <= 2 and h >= 30:
            out.append(((float(o["x0"]) + float(o["x1"])) / 2 - dx, float(o["top"]) - dy, float(o["bottom"]) - dy))
    return out


def _separators(p, dx: float = 0.0, dy: float = 0.0) -> list:
    """Tops of the page's short horizontal rules, on the trimmed page: the
    footnote separator among them."""
    out = []
    for o in list(p.lines) + list(p.rects):
        w = float(o["x1"]) - float(o["x0"])
        if abs(float(o["bottom"]) - float(o["top"])) <= 2 and 20 <= w <= 400:
            out.append(float(o["top"]) - dy)
    return out


def _mark_notes(page: Page, separators: list) -> None:
    """Mark the page's footnotes: lines of note size below the body's last
    larger line and under a separator rule drawn just above them. Without
    the rule, small type at the foot is not a note: a Works Cited set at
    10pt below its head, a picture's caption."""
    body_bottom = max((l.top for l in page.lines if l.size > NOTE_MAX_SIZE), default=0.0)
    small = [l for l in page.lines if l.size <= NOTE_MAX_SIZE and l.top > body_bottom]
    cut = None
    if small:
        first = min(l.top for l in small)
        above = [y for y in separators if first - 30 <= y <= first + 1 and y >= body_bottom - 5]
        if above:
            cut = max(above)
    for line in page.lines:
        line.note = cut is not None and line.size <= NOTE_MAX_SIZE and line.top > max(body_bottom, cut)


def is_cover(page: Page) -> bool:
    text = re.sub(r"\s+", " ", " ".join(l.text for l in page.lines)).lower()
    return sum(1 for markers in _COVER_MARKERS if any(m in text for m in markers)) >= 2


def drop_covers(pages: list) -> list:
    out = list(pages)
    while out and len(out) > 1 and out[0].index < 2 and is_cover(out[0]):
        out = out[1:]
    return out


def split_teacher_resources(pages: list) -> tuple:
    """(chapter pages, teacher-resource pages) of an original chapter.

    The series prints a chapter's Teacher Resources after its Works Cited;
    the rebuild publishes them as their own galley. They start on the page
    whose head reads "Teacher Resources".
    """
    for n, page in enumerate(pages):
        for line in page.lines[:6]:
            if line.size >= 11.5 and key(line.text).startswith("teacherresources"):
                return pages[:n], pages[n:]
    return pages, []


@dataclass
class Token:
    key: str
    page: int        # position in the compared page list, not the PDF
    line: int        # index into the flat line list
    word: Word
    starts_line: bool


def tokens(pages: list, vocab: frozenset = frozenset()) -> tuple:
    """The word stream and the flat line list it indexes.

    Words are split at hyphens, so "first-year" is two tokens wherever its
    line breaks. A word the typesetter broke at a line end ("else-" /
    "where") is rejoined when the joined form is a word either file prints
    whole; the second line then starts mid-token and is recorded as starting
    nowhere.
    """
    flat: list = []
    toks: list = []
    # Body first, then notes: a page's footnotes do not interrupt the
    # sentence that runs on to the next page.
    for notes in (False, True):
        for p, page in enumerate(pages):
            for line in page.lines:
                if line.note == notes:
                    flat.append((p, line))
    pending = None
    prev_note = None
    cap = ""
    for li, (p, line) in enumerate(flat):
        if prev_note is not None and line.note != prev_note:
            pending = None
        prev_note = line.note
        if len(line.words) == 1 and line.words[0].size >= DROPCAP_MIN_SIZE:
            cap = key(line.words[0].text)
            continue
        first = True
        for w in line.words:
            for k in _pieces(w.text):
                if cap:
                    k, cap = cap + k, ""
                if (pending is not None and first and w.text[:1].islower()
                        and pending.key + k in vocab):
                    pending.key += k
                    pending = None
                    first = False
                    continue
                pending = None
                toks.append(Token(k, p, li, w, starts_line=first))
                first = False
        last = line.words[-1].text if line.words else ""
        if toks and last.endswith(("-", "‐", "­")) and len(key(last)) > 1:
            pending = toks[-1]
    return toks, flat


def _pieces(text: str) -> list:
    """Comparison tokens of one printed word: runs of letters and runs of
    digits, so "first-year" is two and a note marker set as a superscript
    glyph ("writing1") matches one set as a raised digit ("writing" "1")."""
    text = unicodedata.normalize("NFKC", text).replace("­", "").lower()
    return re.findall(r"[^\W\d_]+|\d+", text)


def vocabulary(*page_lists) -> frozenset:
    """Every word either file prints whole, for rejoining broken ones."""
    words = set()
    for pages in page_lists:
        for page in pages:
            for line in page.lines:
                for w in line.words:
                    if not w.text.endswith(("-", "‐", "­")):
                        words.update(_pieces(w.text))
    return frozenset(words)


@dataclass
class Finding:
    page: int        # 1-based page of the rebuild (or original, for "missing")
    kind: str
    grade: str       # "defect" or "drift"
    detail: str


@dataclass
class PageScore:
    page: int
    folio_orig: str
    folio_rebuild: str
    starts_same: bool
    line_starts: float       # share of the original's line starts reproduced
    ink: float               # 0..1, ink in the same place
    findings: list = field(default_factory=list)


@dataclass
class Report:
    name: str
    original: str
    rebuild: str
    pages_orig: int
    pages_rebuild: int
    page_starts: float = 0.0
    line_starts: float = 0.0
    ink: float = 0.0
    text_missing: int = 0
    text_extra: int = 0
    pages: list = field(default_factory=list)
    findings: list = field(default_factory=list)

    @property
    def defects(self) -> list:
        return [f for f in self.findings if f.grade == "defect"]

    @property
    def identical(self) -> bool:
        return (not self.defects and self.pages_orig == self.pages_rebuild
                and self.page_starts == 1.0 and self.line_starts >= 0.98)


def _snippet(toks: list, i: int, j: int) -> str:
    words = []
    for t in toks[i:j]:
        if not words or words[-1] is not t.word:
            words.append(t.word)
    text = " ".join(w.text for w in words)
    return text if len(text) <= 90 else text[:87] + "..."


def _line_snippet(line: Line) -> str:
    text = line.text
    return text if len(text) <= 60 else text[:57] + "..."


def _runs(indices: list) -> list:
    runs = []
    for i in indices:
        if runs and i == runs[-1][1]:
            runs[-1][1] = i + 1
        else:
            runs.append([i, i + 1])
    return runs


def ink_mask(pdf_path: Path, page_index: int, scale: float) -> Image.Image:
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        page = pdf[page_index]
        img = page.render(scale=scale, grayscale=True, crop=_trim_crop(page)).to_pil().convert("L")
    finally:
        pdf.close()
    return img.point(lambda v: 255 if v < 170 else 0)


def ink_score(a: Image.Image, b: Image.Image) -> tuple:
    """Share of ink that lands within a pixel of ink on the other page, and
    an overlay: ink in both black, original-only red, rebuild-only blue."""
    if a.size != b.size:
        b = b.resize(a.size)
    grow = ImageFilter.MaxFilter(3)
    a_near = ImageChops.logical_and(a.convert("1"), b.filter(grow).convert("1"))
    b_near = ImageChops.logical_and(b.convert("1"), a.filter(grow).convert("1"))
    total = _count(a) + _count(b)
    score = (_count(a_near) + _count(b_near)) / total if total else 1.0
    inv_a = ImageChops.invert(a)
    inv_b = ImageChops.invert(b)
    overlay = Image.merge("RGB", (inv_b, ImageChops.multiply(inv_a, inv_b), inv_a))
    return score, overlay


def _count(img: Image.Image) -> int:
    return sum(img.convert("L").histogram()[1:])


def _mask(pages: list, boxes: dict) -> list:
    """`pages` without the words inside `boxes` (compared page -> boxes)."""
    if not boxes:
        return pages
    out = []
    for p, page in enumerate(pages):
        keep = boxes.get(p)
        if not keep:
            out.append(page)
            continue

        def inside(w):
            cx, cy = (w.x0 + w.x1) / 2, (w.top + w.bottom) / 2
            return any(a - 1 <= cx <= c + 1 and b - 1 <= cy <= d + 1 for a, b, c, d in keep)
        lines = []
        for line in page.lines:
            words = [w for w in line.words if not inside(w)]
            if words:
                lines.append(Line(line.page, words, line.note))
        out.append(Page(page.index, lines, page.head, page.head_x, page.folio, page.tab, page.rules))
    return out


def held_boxes(article_dir: Path, part: str = "chapter") -> dict:
    """The original's regions of the tables a rebuild holds to its drawing
    (table_lock.py), as compared page -> boxes."""
    p = article_dir / "layout.json"
    if not p.exists():
        return {}
    try:
        rec = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    if part == "teacher":
        rec = rec.get("teacher") or {}
    out: dict = {}
    for entry in rec.get("held") or []:
        for r in entry.get("regions") or []:
            out.setdefault(r["page"], []).append(tuple(r["box"]))
    return out


def compare(original: Path, rebuild: Path, name: str = "", *,
            orig_pages: Optional[list] = None, images_dir: Optional[Path] = None,
            scale: float = 0.75, held: Optional[dict] = None) -> Report:
    """Compare one rebuilt galley against its original.

    `held` names the original's table regions the rebuild shows as the
    original's own drawing; their words are compared by ink, not as text.
    """
    o_all = drop_covers(read_pdf(original)) if orig_pages is None else orig_pages
    o_all = _mask(o_all, held or {})
    r_all = read_pdf(rebuild, drop_over_images=bool(held))
    rep = Report(name or rebuild.parent.name, str(original), str(rebuild), len(o_all), len(r_all))

    vocab = vocabulary(o_all, r_all)
    ot, oflat = tokens(o_all, vocab)
    rt, rflat = tokens(r_all, vocab)
    sm = difflib.SequenceMatcher(None, [t.key for t in ot], [t.key for t in rt], autojunk=False)
    o2r: dict = {}
    for block in sm.get_matching_blocks():
        for k in range(block.size):
            o2r[block.a + k] = block.b + k
    r_matched = set(o2r.values())

    def add(page: int, kind: str, grade: str, detail: str):
        rep.findings.append(Finding(page, kind, grade, detail))

    if len(o_all) != len(r_all):
        add(1, "page count", "defect", f"original has {len(o_all)} pages, rebuild {len(r_all)}")

    # Text present in one and not the other. A run missing in one place and
    # added in another is text the rebuild moved (a caption floated to the
    # next page, say), which is a placement question rather than lost words.
    missing = _runs([i for i in range(len(ot)) if i not in o2r])
    added = _runs([i for i in range(len(rt)) if i not in r_matched])
    added_keys = {tuple(t.key for t in rt[i:j]): (i, j) for i, j in added}
    moved = set()
    for i, j in missing:
        hit = added_keys.get(tuple(t.key for t in ot[i:j]))
        if hit and j - i >= 3:
            moved.add(hit)
            add(rt[hit[0]].page + 1, "moved", "drift",
                f"“{_snippet(rt, *hit)}” set on page {rt[hit[0]].page + 1}, original page {ot[i].page + 1}")
            continue
        rep.text_missing += j - i
        add(ot[i].page + 1, "missing text", "defect", f"original page {ot[i].page + 1}: “{_snippet(ot, i, j)}”")
    for i, j in added:
        if (i, j) in moved:
            continue
        rep.text_extra += j - i
        add(rt[i].page + 1, "added text", "defect", f"“{_snippet(rt, i, j)}”")

    # Style and size of matched words, reported as runs on the rebuild.
    style_bad = []
    for oi, ri in o2r.items():
        # A note marker is a raised digit in one file and a superscript
        # glyph at body size in the other; its size says nothing.
        if ot[oi].key.isdigit():
            continue
        a, b = ot[oi].word, rt[ri].word
        diffs = []
        if a.italic != b.italic:
            diffs.append("italic" if a.italic else "not italic")
        if a.bold != b.bold:
            diffs.append("bold" if a.bold else "not bold")
        if abs(a.size - b.size) > SIZE_TOL:
            diffs.append(f"{a.size:g}pt not {b.size:g}pt")
        if diffs:
            style_bad.append((ri, "; ".join(diffs)))
    style_bad.sort()
    run: list = []
    for ri, what in style_bad + [(None, None)]:
        if run and (ri is None or ri != run[-1][0] + 1 or what != run[-1][1]):
            i, j = run[0][0], run[-1][0] + 1
            # A lone footnote marker or a figure-number digit is noise.
            if j - i >= 1 and len(_snippet(rt, i, j)) > 2:
                add(rt[i].page + 1, "style", "defect", f"“{_snippet(rt, i, j)}” should be {run[0][1]}")
            run = []
        if ri is not None:
            run.append((ri, what))

    # Lines: where a line starts in both, compare its left edge.
    o_starts = [i for i, t in enumerate(ot) if t.starts_line]
    by_page_starts: dict = {}
    shifts: dict = {}
    for oi in o_starts:
        page = ot[oi].page
        hit = oi in o2r and rt[o2r[oi]].starts_line
        by_page_starts.setdefault(page, []).append(hit)
        if hit:
            ol = oflat[ot[oi].line][1]
            rl = rflat[rt[o2r[oi]].line][1]
            shifts.setdefault(rt[o2r[oi]].page, []).append((round(rl.x0 - ol.x0, 1), ol, rl))
    # A text block set a few points across moves every line by the same
    # amount; that is one finding, and only lines that move by a different
    # amount (a list, a quotation, a title) are reported on their own.
    for rpage, items in sorted(shifts.items()):
        block = statistics.median(dx for dx, _, _ in items)
        if abs(block) > INDENT_TOL:
            add(rpage + 1, "text block", "defect", f"text set {block:+.1f}pt across from the original")
        for dx, ol, rl in items:
            if abs(dx - block) > INDENT_TOL:
                add(rpage + 1, "indent", "defect",
                    f"“{_line_snippet(rl)}” starts at x {rl.x0:.1f}; original {ol.x0:.1f}")

    # Overprinting inside the rebuild that the original does not have.
    def collisions(flat):
        found = set()
        for p, line in flat:
            for a, b in zip(line.words, line.words[1:]):
                if a.x1 - b.x0 > COLLIDE_TOL and min(a.bottom, b.bottom) > max(a.top, b.top):
                    found.add((key(a.text), key(b.text)))
                    yield p, a, b
    orig_pairs = {(key(a.text), key(b.text)) for _, a, b in collisions(oflat)}
    for p, a, b in collisions(rflat):
        if (key(a.text), key(b.text)) not in orig_pairs:
            add(p + 1, "collision", "defect",
                f"“{a.text}” overprints “{b.text}” by {a.x1 - b.x0:.1f}pt")

    # Page by page: furniture, page starts, line starts, ink.
    o_first = {}
    for i, t in enumerate(ot):
        o_first.setdefault(t.page, i)
    r_first = {}
    for i, t in enumerate(rt):
        r_first.setdefault(t.page, i)
    same_starts = 0
    inks = []
    for p in range(max(len(o_all), len(r_all))):
        op = o_all[p] if p < len(o_all) else None
        rp = r_all[p] if p < len(r_all) else None
        ps = PageScore(p + 1, op.folio if op else "", rp.folio if rp else "", False, 0.0, 0.0)
        if op and rp:
            if op.folio and rp.folio != op.folio:
                ps.findings.append(Finding(p + 1, "folio", "defect", f"folio {rp.folio or 'none'}, original {op.folio}"))
            if key(op.head) != key(rp.head):
                ps.findings.append(Finding(p + 1, "running head", "defect",
                                           f"“{rp.head or 'none'}”, original “{op.head or 'none'}”"))
            elif op.head_x is not None and rp.head_x is not None and abs(op.head_x - rp.head_x) > INDENT_TOL:
                ps.findings.append(Finding(p + 1, "running head", "defect",
                                           f"set at x {rp.head_x:.1f}, original {op.head_x:.1f}"))
            if op.tab != rp.tab:
                ps.findings.append(Finding(p + 1, "margin tab", "defect",
                                           "printed, where the original has none" if rp.tab and not op.tab else
                                           "missing" if op.tab and not rp.tab else "different text"))
            if op.rules != rp.rules:
                ps.findings.append(Finding(p + 1, "rules", "defect", f"{rp.rules} rules drawn, original {op.rules}"))
            oi = o_first.get(p)
            if oi is not None and oi in o2r and r_first.get(p) == o2r[oi]:
                ps.starts_same = True
                same_starts += 1
            elif oi is not None:
                where = rt[o2r[oi]].page + 1 if oi in o2r else None
                ps.findings.append(Finding(p + 1, "page break", "drift",
                                           f"original page starts “{_snippet(ot, oi, oi + 5)}”"
                                           + (f", which the rebuild sets on page {where}" if where else "")))
            hits = by_page_starts.get(p, [])
            ps.line_starts = sum(hits) / len(hits) if hits else 1.0
            try:
                score, overlay = ink_score(ink_mask(Path(rep.original), op.index, scale),
                                           ink_mask(rebuild, rp.index, scale))
            except Exception:  # an unrenderable page scores nothing
                score, overlay = 0.0, None
            ps.ink = round(score, 3)
            inks.append(score)
            has_defect = any(f.grade == "defect" for f in ps.findings) or any(
                f.page == p + 1 and f.grade == "defect" for f in rep.findings)
            if images_dir is not None and overlay is not None and has_defect:
                images_dir.mkdir(parents=True, exist_ok=True)
                stem = re.sub(r"[^\w-]+", "-", rep.name)
                _side_by_side(Path(rep.original), op.index, rebuild, rp.index, overlay, scale).save(
                    images_dir / f"{stem}-p{p + 1:02d}.jpg", quality=70)
        rep.pages.append(ps)
        rep.findings.extend(ps.findings)
    rep.page_starts = round(same_starts / max(len(o_all), 1), 3)
    all_hits = [h for hits in by_page_starts.values() for h in hits]
    rep.line_starts = round(sum(all_hits) / len(all_hits), 3) if all_hits else 1.0
    rep.ink = round(statistics.mean(inks), 3) if inks else 0.0
    rep.findings.sort(key=lambda f: (f.page, f.grade != "defect", f.kind))
    return rep


def _render(pdf_path: Path, index: int, scale: float) -> Image.Image:
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        page = pdf[index]
        return page.render(scale=scale, crop=_trim_crop(page)).to_pil().convert("RGB")
    finally:
        pdf.close()


def _side_by_side(orig: Path, oi: int, rebuild: Path, ri: int, overlay: Image.Image, scale: float) -> Image.Image:
    a, b = _render(orig, oi, scale), _render(rebuild, ri, scale)
    w, h = a.size
    sheet = Image.new("RGB", (3 * w + 24, h), (150, 150, 150))
    sheet.paste(a, (0, 0))
    sheet.paste(b.resize(a.size), (w + 12, 0))
    sheet.paste(overlay.resize(a.size), (2 * w + 24, 0))
    return sheet


# ---------- issue driver ----------

def _front_matter(md: Path) -> dict:
    import yaml
    text = md.read_text(encoding="utf-8")
    # The fence is a line of its own: Pandoc's em dash is "---" too, and an
    # abstract may well contain one.
    parts = re.split(r"^---\s*$", text, maxsplit=2, flags=re.M)
    if len(parts) < 3 or parts[0].strip():
        return {}
    try:
        return yaml.safe_load(parts[1]) or {}
    except Exception:
        return {}


def find_original(article_dir: Path, originals: Path) -> Optional[Path]:
    meta = _front_matter(article_dir / "article.md")
    src = str(meta.get("source-file") or "").strip()
    if not src:
        return None
    hits = [p for p in originals.rglob("*.pdf") if p.name.lower() == src.lower()]
    return hits[0] if hits else None


def _compare_article(job: tuple) -> list:
    article_dir, original, images_dir = job
    reports = []
    pages = drop_covers(read_pdf(original))
    chapter, teacher = split_teacher_resources(pages)
    reports.append(compare(original, article_dir / "article.pdf", article_dir.name,
                           orig_pages=chapter, images_dir=images_dir,
                           held=held_boxes(article_dir, "chapter")))
    tr = article_dir / "teacher-resources.pdf"
    if teacher and tr.exists():
        reports.append(compare(original, tr, article_dir.name + " (teacher resources)",
                               orig_pages=teacher, images_dir=images_dir,
                               held=held_boxes(article_dir, "teacher")))
    return reports


def run_issue(issue_dir: Path, originals: Path, images_dir: Optional[Path] = None,
              only: Optional[str] = None, workers: int = 4) -> list:
    jobs = []
    skipped = []
    for article_dir in sorted((issue_dir / "articles").iterdir()):
        if only and only not in article_dir.name:
            continue
        if not (article_dir / "article.pdf").exists():
            continue
        original = find_original(article_dir, originals)
        if original is None:
            skipped.append(article_dir.name)
            continue
        jobs.append((article_dir, original, images_dir))
    reports = []
    if workers > 1 and len(jobs) > 1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            for rs in pool.map(_compare_article, jobs):
                reports.extend(rs)
    else:
        for job in jobs:
            reports.extend(_compare_article(job))
    for name in skipped:
        print(f"no original found for {name}", file=sys.stderr)
    return reports


def summary(reports: list) -> dict:
    kinds: dict = {}
    for r in reports:
        for f in r.defects:
            kinds[f.kind] = kinds.get(f.kind, 0) + 1
    return {
        "galleys": len(reports),
        "identical": sum(1 for r in reports if r.identical),
        "with_defects": sum(1 for r in reports if r.defects),
        "defects_by_kind": dict(sorted(kinds.items(), key=lambda kv: -kv[1])),
        "mean_ink": round(statistics.mean(r.ink for r in reports), 3) if reports else 0,
        "mean_line_starts": round(statistics.mean(r.line_starts for r in reports), 3) if reports else 0,
        "mean_page_starts": round(statistics.mean(r.page_starts for r in reports), 3) if reports else 0,
    }


def to_json(reports: list) -> dict:
    out = []
    for r in reports:
        d = asdict(r)
        d["identical"] = r.identical
        out.append(d)
    return {"summary": summary(reports), "galleys": out}


def write_report(reports: list, out_dir: Path, title: str = "Visual diff") -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(json.dumps(to_json(reports), indent=1), encoding="utf-8")
    s = summary(reports)
    esc = html.escape
    rows = []
    for r in sorted(reports, key=lambda r: (-len(r.defects), r.ink)):
        status = "identical" if r.identical else ("defects" if r.defects else "drift only")
        rows.append(
            f"<tr class='{status.replace(' ', '-')}'><td><a href='#{esc(r.name)}'>{esc(r.name)}</a></td>"
            f"<td>{status}</td><td>{len(r.defects)}</td><td>{r.pages_orig} / {r.pages_rebuild}</td>"
            f"<td>{r.page_starts:.0%}</td><td>{r.line_starts:.0%}</td><td>{r.ink:.0%}</td></tr>")
    sections = []
    images = out_dir / "images"
    for r in sorted(reports, key=lambda r: r.name):
        items = []
        for f in r.findings:
            if f.grade != "defect":
                continue
            items.append(f"<li><b>p.{f.page} {esc(f.kind)}</b>: {esc(f.detail)}</li>")
        stem = re.sub(r"[^\w-]+", "-", r.name)
        pics = sorted(images.glob(f"{stem}-p*.jpg")) if images.exists() else []
        figs = "".join(f"<figure><img loading='lazy' src='images/{p.name}' alt='Original, rebuild and overlay of {esc(r.name)} {p.stem[-3:]}'>"
                       f"<figcaption>{esc(p.stem[-3:])}: original, rebuild, overlay (red original only, blue rebuild only)</figcaption></figure>"
                       for p in pics[:8])
        drift = sum(1 for f in r.findings if f.grade == "drift")
        sections.append(
            f"<section id='{esc(r.name)}'><h2>{esc(r.name)}</h2>"
            f"<p>{r.pages_orig} original pages, {r.pages_rebuild} rebuilt; page starts {r.page_starts:.0%}, "
            f"line starts {r.line_starts:.0%}, ink {r.ink:.0%}; {drift} page breaks drift.</p>"
            f"<ul>{''.join(items) or '<li>No defects.</li>'}</ul>{figs}</section>")
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{esc(title)}</title>
<style>
body{{font:15px/1.45 system-ui,sans-serif;margin:0 auto;max-width:1200px;padding:16px;background:#fff;color:#111}}
table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #ddd;padding:4px 8px;text-align:left}}
tr.defects td:nth-child(2){{color:#a00}}tr.identical td:nth-child(2){{color:#060}}
figure{{margin:12px 0}}img{{max-width:100%;border:1px solid #ccc}}section{{border-top:2px solid #333;margin-top:24px}}
</style></head><body><h1>{esc(title)}</h1>
<p>{s['galleys']} galleys: {s['identical']} identical, {s['with_defects']} with defects.
Mean page starts {s['mean_page_starts']:.0%}, line starts {s['mean_line_starts']:.0%}, ink {s['mean_ink']:.0%}.</p>
<p>Defects by kind: {esc(', '.join(f'{k} {v}' for k, v in s['defects_by_kind'].items()) or 'none')}</p>
<table><thead><tr><th>Galley</th><th>Status</th><th>Defects</th><th>Pages (orig / rebuilt)</th><th>Page starts</th><th>Line starts</th><th>Ink</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>{''.join(sections)}</body></html>"""
    path = out_dir / "index.html"
    path.write_text(page, encoding="utf-8")
    return path


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("target", type=Path, help="an issue folder, or a rebuilt PDF")
    ap.add_argument("--original", type=Path, help="the original PDF (with a PDF target)")
    ap.add_argument("--originals", type=Path, help="folder of originals (with an issue target)")
    ap.add_argument("--out", type=Path, default=Path("visual-diff"))
    ap.add_argument("--only", help="only articles whose folder name contains this")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--strict", action="store_true", help="exit 1 unless every galley is identical")
    args = ap.parse_args(argv)
    images = args.out / "images"
    if args.target.is_dir():
        if not args.originals:
            ap.error("--originals is required with an issue folder")
        reports = run_issue(args.target, args.originals, images, args.only, args.workers)
    else:
        if not args.original:
            ap.error("--original is required with a PDF target")
        reports = [compare(args.original, args.target, images_dir=images)]
    path = write_report(reports, args.out, f"Visual diff: {args.target.name}")
    s = summary(reports)
    print(json.dumps(s, indent=1))
    print(f"report: {path}")
    if args.strict:
        return 0 if s["identical"] == s["galleys"] else 1
    return 0 if s["with_defects"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
