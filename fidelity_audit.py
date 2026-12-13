"""fidelity_audit: what a reader would see differ between a rebuilt galley and
its printed original, found page by page and ranked by severity.

visual_diff.py measures how closely line and page starts follow the original
and what share of the ink lands in place. Those numbers hold up when line
breaks are held, even on a page that is plainly wrong: a drop cap on the
wrong word, a rule struck through a table row, two heads run together, an
Overview cut to its first line with the rest set as body. This audit looks
for those things directly.

Severity:

* **critical**: content in the wrong place or ink over ink. Text struck
  through by a rule, text printed over a picture, a drop cap missing or on
  the wrong letter, a head merged into another or set as body text, the
  Overview's text set as body, a run of text missing or added.
* **major**: a block in the wrong shape or style, or out of place. A
  reference list without its hanging indents, a head in another weight or
  case, a caption on one line where print has two, a picture placed points
  off, a line stretched far past the original's spacing, no space between a
  table and the text after it, a missing folio, a page count that differs.
* **minor**: everything worth a look that is not wrong on its face.

Run over one issue or the whole corpus:

    python fidelity_audit.py content/journals/writing-spaces/issues/v5-n1-2023 \\
        --originals "C:/Users/Justin/Desktop/writing spaces/writingspaces5" --out OUT
    python fidelity_audit.py --corpus content/journals/writing-spaces/issues \\
        --originals-root "C:/Users/Justin/Desktop/writing spaces" --out OUT

or on one pair of PDFs (``--pair ORIGINAL REBUILD``). Writes report.json
and index.html (worst galleys first; each finding with the two pages'
crops side by side) under OUT.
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
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

import fitz  # PyMuPDF

SEVERITY = ("critical", "major", "minor")
FURNITURE_TOP = 52.0          # running heads sit on baseline 42.5
FURNITURE_BOTTOM = 598.0      # the opening page's folio sits on 603-609
MARGIN_LEFT, MARGIN_RIGHT = 50.0, 382.0   # the margin tab lives outside these
REFERENCE_HEADS = re.compile(r"^(works cited|references|bibliography|works consulted|sources)$")


# ---------- the page model ----------

@dataclass
class Word:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    base: float
    size: float
    font: str
    visible: bool = True
    color: int = 0

    @property
    def family(self) -> str:
        f = re.sub(r"[-,].*$", "", self.font)
        return re.sub(r"(MT|Pro|Std|LT)$", "", f)

    @property
    def bold(self) -> bool:
        f = self.font.lower()
        return any(k in f for k in ("bold", "semibold", "black", "heavy", "demi"))

    @property
    def italic(self) -> bool:
        f = self.font.lower()
        # "MinionPro-It", and "MinionPro-SemiboldIt" too
        return "italic" in f or "oblique" in f or re.search(r"(-|bold|medium|light|black|heavy|demi)it$", f) is not None


@dataclass
class Line:
    words: list
    role: str = "body"

    @property
    def x0(self) -> float:
        return self.words[0].x0

    @property
    def x1(self) -> float:
        return self.words[-1].x1

    @property
    def base(self) -> float:
        return statistics.median(w.base for w in self.words)

    @property
    def top(self) -> float:
        return min(w.top for w in self.words)

    @property
    def bottom(self) -> float:
        return max(w.bottom for w in self.words)

    @property
    def size(self) -> float:
        sizes = Counter()
        for w in self.words:
            sizes[round(w.size, 1)] += len(w.text)
        return sizes.most_common(1)[0][0]

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def visible(self) -> bool:
        return any(w.visible for w in self.words)


@dataclass
class Rule:
    x0: float
    x1: float
    y: float
    width: float


@dataclass
class PageModel:
    index: int
    width: float
    height: float
    lines: list = field(default_factory=list)       # body-zone lines
    furniture: list = field(default_factory=list)   # running heads, folios
    rules: list = field(default_factory=list)       # horizontal rules
    images: list = field(default_factory=list)      # (x0, top, x1, bottom)
    tables: list = field(default_factory=list)      # ruled tables, same
    folio: Optional[str] = None
    tab: str = ""                                   # the margin tab's text
    pictures: list = field(default_factory=list)    # (bbox, pixel width, pixel height)
    verticals: list = field(default_factory=list)   # vertical rules, (x, top, bottom)
    dx: float = 0.0                                 # trim-box offset
    dy: float = 0.0


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    return s.replace("\u2019", "'").replace("\u2018", "'")


def key(text: str) -> str:
    """A word as compared: case and punctuation set aside."""
    return re.sub(r"[^0-9a-z]+", "", _norm(text).lower())


def _trim(page) -> tuple:
    """(dx, dy) of the trim box inside the media box: a printer's file with
    bleed sets its page in from the sheet's edges."""
    try:
        m, t = page.mediabox, page.trimbox
    except Exception:
        return 0.0, 0.0
    dx, dy = t.x0 - m.x0, t.y0 - m.y0
    return (dx, dy) if dx > 0.5 or dy > 0.5 else (0.0, 0.0)


def read_page(doc, index: int) -> PageModel:
    page = doc[index]
    dx, dy = _trim(page)
    pm = PageModel(index, page.rect.width - 2 * dx, page.rect.height - 2 * dy, dx=dx, dy=dy)
    # spans drawn with no ink: the accessible table set over a held drawing
    hidden = [fitz.Rect(s["bbox"]) for s in page.get_texttrace()
              if s.get("opacity", 1) == 0 or s.get("type") == 3]
    chars = []
    raw = page.get_text("rawdict", flags=fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_PRESERVE_LIGATURES)
    for block in raw["blocks"]:
        for line in block.get("lines", []):
            if abs(line["dir"][1]) > 0.1:      # rotated: the margin tab
                pm.tab += "".join(c["c"] for span in line["spans"] for c in span["chars"])
                continue
            for span in line["spans"]:
                span_x = span["chars"][0]["bbox"][0] - dx if span["chars"] else 0.0
                for c in span["chars"]:
                    x0, y0, x1, y1 = c["bbox"]
                    ox, oy = c["origin"]
                    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                    vis = not any(r.contains(fitz.Point(cx, cy)) for r in hidden)
                    chars.append((c["c"], x0 - dx, x1 - dx, y0 - dy, y1 - dy, oy - dy,
                                  span["size"], span["font"], vis, len(chars), span.get("color", 0), span_x))
    # lines: characters on one baseline, split where a wide gap parts them
    rows: list = []
    for c in sorted(chars, key=lambda c: c[5]):
        if rows and abs(rows[-1][-1][5] - c[5]) < 1.2:
            rows[-1].append(c)
        else:
            rows.append([c])
    for row in rows:
        # spans left to right, each in the content's own order: a ligature's
        # second letter has no width and shares its x with the letter after
        # it, so sorting letters by x puts "Th" + "e" out as "Teh"
        row.sort(key=lambda c: (round(c[11], 1), c[9]))
        segs = [[row[0]]]
        for c in row[1:]:
            prev = segs[-1][-1]
            if c[1] - prev[2] > 120:          # a stretched line is still one line
                segs.append([c])
            else:
                segs[-1].append(c)
        for seg in segs:
            words, cur = [], []
            for c in seg:
                if c[0].isspace():
                    if cur:
                        words.append(cur)
                    cur = []
                    continue
                big, small = max(c[6], cur[-1][6]) if cur else 0, min(c[6], cur[-1][6]) if cur else 1
                if cur and (c[1] - cur[-1][2] > 0.22 * c[6] or big / max(small, 0.1) > 1.8):
                    words.append(cur)
                    cur = []
                cur.append(c)
            if cur:
                words.append(cur)
            ws = []
            for wc in words:
                text = "".join(c[0] for c in wc)
                font = Counter(c[7] for c in wc).most_common(1)[0][0].split("+")[-1]
                # a character with no width (a soft hyphen) draws nothing, and
                # sitting on the edge of a hidden span it can fall outside it
                inked = [c for c in wc if c[2] - c[1] > 0.01] or wc
                ws.append(Word(text, wc[0][1], wc[-1][2], min(c[3] for c in wc), max(c[4] for c in wc),
                               statistics.median(c[5] for c in wc), max(c[6] for c in wc), font,
                               any(c[8] for c in inked), Counter(c[10] for c in wc).most_common(1)[0][0]))
            if not ws:
                continue
            ln = Line(ws)
            centre = (ln.x0 + ln.x1) / 2
            if ln.base < FURNITURE_TOP or ln.base > FURNITURE_BOTTOM:
                pm.furniture.append(ln)
            elif centre < MARGIN_LEFT or centre > MARGIN_RIGHT:
                pm.furniture.append(ln)
            else:
                pm.lines.append(ln)
    pm.lines.sort(key=lambda l: (round(l.base), l.x0))
    for ln in pm.furniture:
        for w in ln.words:
            if re.fullmatch(r"\d{1,4}|[ivxlc]{1,7}", w.text):
                pm.folio = w.text
    # rules: horizontal strokes and hairline fills; vertical strokes and
    # stroked rectangles, for boxes (a ruled "Useful tip")
    verticals, frames = [], []
    for d in page.get_drawings():
        width = d.get("width") or 0.0
        if d.get("color") is None and d.get("fill") is None:
            continue
        for item in d["items"]:
            if item[0] == "l":
                p1, p2 = item[1], item[2]
                if abs(p1.y - p2.y) < 0.6 and abs(p2.x - p1.x) >= 8:
                    pm.rules.append(Rule(min(p1.x, p2.x) - dx, max(p1.x, p2.x) - dx, (p1.y + p2.y) / 2 - dy, width))
                elif abs(p1.x - p2.x) < 0.6 and abs(p2.y - p1.y) >= 8:
                    verticals.append(((p1.x + p2.x) / 2 - dx, min(p1.y, p2.y) - dy, max(p1.y, p2.y) - dy))
            elif item[0] == "re":
                r = item[1]
                if r.height <= 1.6 and r.width >= 8:
                    pm.rules.append(Rule(r.x0 - dx, r.x1 - dx, (r.y0 + r.y1) / 2 - dy, max(width, r.height)))
                elif r.width <= 1.6 and r.height >= 8:
                    verticals.append(((r.x0 + r.x1) / 2 - dx, r.y0 - dy, r.y1 - dy))
                elif d.get("fill") is None and r.width >= 100 and r.height >= 12:
                    frames.append((r.x0 - dx, r.y0 - dy, r.x1 - dx, r.y1 - dy))
    pm.rules = _join_rules(pm.rules)
    # underlines stacked down a page (a form's "Initial response:") are not
    # a table's rules
    pm.tables = _ruled_tables([r for r in pm.rules if not _underlines(r, pm.lines)])
    pm.verticals = [v for v in verticals if v[2] - v[1] >= 30]
    for box in frames + _boxes(pm.rules, verticals):
        if not any(_overlap(box, t) > 0.5 for t in pm.tables):
            pm.tables.append(box)
    for info in page.get_image_info():
        x0, y0, x1, y1 = info["bbox"]
        if x1 - x0 >= 20 and y1 - y0 >= 12 and y0 - dy > 45:
            box = (x0 - dx, y0 - dy, x1 - dx, y1 - dy)
            pm.images.append(box)
            pm.pictures.append((box, info.get("width", 0), info.get("height", 0)))
    return pm


_MD_ITEM = re.compile(r"^\s{0,3}(?:[-*+]|\d{1,3}[.)]|[a-zA-Z][.)])\s+")


def _md_blocks(md: str) -> list:
    """(kind, text) of a Markdown body's blocks: "item" for a list item (its
    lines joined), "quote", "figure", "head", "para". The front matter and
    fenced or raw blocks are skipped."""
    md = re.sub(r"\A---\n.*?\n---\n", "", md, flags=re.S)
    md = re.sub(r"```.*?```", "", md, flags=re.S)
    out = []
    for chunk in re.split(r"\n\s*\n", md):
        lines = [l for l in chunk.splitlines() if l.strip()]
        if not lines:
            continue
        cur = None
        for l in lines:
            if _MD_ITEM.match(l):
                if cur:
                    out.append(cur)
                cur = ["item", _MD_ITEM.sub("", l, count=1)]
            elif cur is not None and cur[0] == "item":
                cur[1] += " " + l.strip()
            elif cur is None:
                s0 = l.lstrip()
                kind = ("quote" if s0.startswith(">") else "head" if s0.startswith("#")
                        else "figure" if s0.startswith("![") else "para")
                cur = [kind, l.strip()]
            else:
                cur[1] += " " + l.strip()
        if cur:
            out.append(cur)
    return [tuple(b) for b in out]


def _md_words(text: str) -> list:
    """The words a reader sees in a Markdown block: markup set aside."""
    t = re.sub(r"!\[([^\]]*)\]\([^)]*\)(\{[^}]*\})?", r"\1", text)
    t = re.sub(r"\[\^[^\]]*\]", " ", t)
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"\{[#.][^}]*\}|<[^>]+>", " ", t)
    t = re.sub(r"^[>#\s]+", "", t)
    t = t.replace("\\", "")
    return t.split()


def _join_rules(rules: list) -> list:
    """Rules drawn cell by cell joined into the one rule a reader sees."""
    out: list = []
    for r in sorted(rules, key=lambda r: (round(r.y, 1), r.x0)):
        last = out[-1] if out else None
        if last and abs(last.y - r.y) < 0.6 and r.x0 - last.x1 < 3:
            out[-1] = Rule(last.x0, max(last.x1, r.x1), last.y, max(last.width, r.width))
        else:
            out.append(r)
    return out


def _underlines(rule, lines: list) -> bool:
    """A rule just under a line's baseline, no wider than its words."""
    return any(0 <= rule.y - ln.base < 3.5 and ln.x0 - 2 <= rule.x0 and rule.x1 <= ln.x1 + 2
               for ln in lines)


def _ruled_tables(rules: list) -> list:
    """Tables drawn as rules: three or more horizontal rules of one width,
    stacked less than 90pt apart."""
    out = []
    groups: list = []
    for r in sorted(rules, key=lambda r: r.y):
        if r.x1 - r.x0 < 60:
            continue
        for g in groups:
            last = g[-1]
            if abs(last.x0 - r.x0) < 4 and abs(last.x1 - r.x1) < 4 and 0 < r.y - last.y < 160:
                g.append(r)
                break
        else:
            groups.append([r])
    boxes = [(min(r.x0 for r in g), g[0].y, max(r.x1 for r in g), g[-1].y) for g in groups if len(g) >= 2]
    merged = True
    while merged:
        merged = False
        for a in range(len(boxes)):
            for b in range(a + 1, len(boxes)):
                x, y = boxes[a], boxes[b]
                if x[0] < y[2] and y[0] < x[2] and x[1] - 30 < y[3] and y[1] - 30 < x[3]:
                    boxes[a] = (min(x[0], y[0]), min(x[1], y[1]), max(x[2], y[2]), max(x[3], y[3]))
                    del boxes[b]
                    merged = True
                    break
            if merged:
                break
    for g in groups:
        pass
    return [b for b in boxes if sum(1 for g in groups for r in g if b[1] - 1 <= r.y <= b[3] + 1
                                     and b[0] - 1 <= r.x0 and r.x1 <= b[2] + 1) >= 3]


def _boxes(rules: list, verticals: list) -> list:
    """Boxes drawn as four rules: two horizontal rules of one length, a
    vertical rule at each end spanning them."""
    out = []
    long = [r for r in rules if r.x1 - r.x0 >= 100]
    for i, top in enumerate(long):
        for bot in long[i + 1:]:
            if abs(top.x0 - bot.x0) > 2 or abs(top.x1 - bot.x1) > 2 or not 12 <= bot.y - top.y <= 600:
                continue
            sides = [v for v in verticals if v[1] <= top.y + 2 and v[2] >= bot.y - 2]
            if any(abs(v[0] - top.x0) < 2 for v in sides) and any(abs(v[0] - top.x1) < 2 for v in sides):
                out.append((top.x0, top.y, top.x1, bot.y))
                break
    return out


def _blocks(pm: "PageModel") -> list:
    """Pictures and tables, a table held as a picture counted once, and a
    table drawn as frames stacked edge to edge (a head row's frame on the
    body's) one table."""
    tables = _stacked(list(pm.tables))
    out = list(pm.images)
    for t in tables:
        if not any(_overlap(t, im) > 0.5 for im in pm.images):
            out.append(t)
    # a picture inside a table is one of its cells (the rebuild holds the
    # whole table as one drawing)
    return [b for b in out if not any(c is not b and c in tables and _overlap(b, c) > 0.9
                                      and (c[2] - c[0]) * (c[3] - c[1]) > (b[2] - b[0]) * (b[3] - b[1])
                                      for c in out)]


def _stacked(boxes: list) -> list:
    """Boxes stacked edge to edge, the same width, merged into one."""
    boxes = sorted(boxes, key=lambda b: (b[1], b[0]))
    out = []
    for b in boxes:
        if out:
            a = out[-1]
            w = min(a[2], b[2]) - max(a[0], b[0])
            if (abs(b[1] - a[3]) <= 2.5 and w >= 0.9 * max(a[2] - a[0], b[2] - b[0])):
                out[-1] = (min(a[0], b[0]), a[1], max(a[2], b[2]), max(a[3], b[3]))
                continue
        out.append(tuple(b))
    return out


# ---------- roles ----------

def _is_head(ln: Line, measure_right: float) -> bool:
    if ln.size >= 11.8:
        return True
    words = [w for w in ln.words if w.visible]
    if not words or not all(w.bold for w in words):
        return False
    return ln.x1 < measure_right - 15 and len(ln.text) < 120


def assign_roles(pages: list, opening: bool = True) -> None:
    """Each line's role: title, byline, head, overview, note, caption, body."""
    for p, pm in enumerate(pages):
        body = [l for l in pm.lines if l.size >= 10.5]
        body_bottom = max((l.base for l in body), default=0.0)
        right = max((l.x1 for l in pm.lines), default=373.5)
        for ln in pm.lines:
            if ln.size <= 9.6 and ln.base > body_bottom:
                ln.role = "note"
            elif opening and p == 0 and ln.size >= 15.5:
                ln.role = "title"
            elif _is_head(ln, right):
                ln.role = "head"
            elif ln.size <= 10.4:
                ln.role = "caption"
            else:
                ln.role = "body"
        for blk in _blocks(pm):
            for ln in pm.lines:
                cx, cy = (ln.x0 + ln.x1) / 2, (ln.top + ln.bottom) / 2
                if blk[0] - 2 <= cx <= blk[2] + 2 and blk[1] - 2 <= cy <= blk[3] + 2:
                    ln.role = "table"
            for ln in _caption_lines(pm, blk):
                ln.role = "caption"
        if opening and p == 0:
            # the byline: italic 12pt lines under the title
            for ln in pm.lines:
                if ln.role == "head" and all(w.italic for w in ln.words if w.visible) and ln.base < 260:
                    ln.role = "byline"
            # the Overview: from its head to the rule under it
            # "Overview" by its first letters: an original's small-cap "i"
            # can come out of the PDF as nothing at all ("Overvew")
            ov = next((l for l in pm.lines if l.role == "head" and key(l.text).startswith("overv")
                       and len(key(l.text)) <= 9), None)
            if ov is not None:
                below = [r.y for r in pm.rules if r.y > ov.base and r.x1 - r.x0 >= 60
                         and abs((r.x0 + r.x1) / 2 - pm.width / 2) < 30]
                stop = min(below) if below else None
                for ln in pm.lines:
                    if ln.base <= ov.base or ln.role in ("note", "title"):
                        continue
                    if stop is not None and ln.base > stop:
                        break
                    if stop is None and ln.role == "head":
                        break
                    if ln.role == "body":
                        ln.role = "overview"


def reading_runs(lines: list, verticals=()) -> list:
    """(line, words) runs of a page in reading order. A box set beside the
    text (smaller type right of a text line, past a wide gap, as a callout
    the text wraps round) is read after the page's text, its lines as one
    column, as visual_diff reads it: read level by level, its lines and the
    text's interleave by a point or two of height either way."""
    from visual_diff import side_splits, rule_splits, _italic
    main: list = []
    side: list = []
    for ln in lines:
        # (a margin note the text's size, italic, past a vertical rule)
        cuts = set(side_splits(ln.words)) | set(rule_splits(ln.words, verticals))
        part = [ln.words[0]]
        parts = []
        for i, w in enumerate(ln.words[1:], 1):
            if i in cuts:
                parts.append(part)
                part = []
            part.append(w)
        parts.append(part)
        main.append((ln, parts[0]))
        side.extend((ln, q) for q in parts[1:])

    def size(run):
        return statistics.median(w.size for w in run)

    def span(run):
        return min(w.top for w in run), max(w.bottom for w in run)

    # a ruled-off note's line standing whole past its rule
    for r in list(main):
        t, b = span(r[1])
        mid = (t + b) / 2
        if (verticals and all(_italic(w) for w in r[1])
                and any(x < r[1][0].x0 and r[1][0].x0 - x < 15 and top - 2 <= mid <= bottom + 2
                        for x, top, bottom in verticals)
                and any(o[1][-1].x1 < r[1][0].x0 for o in main if o is not r)):
            main.remove(r)
            side.append(r)
    # a box line not level enough with a text line to share its baseline
    for r in list(main):
        t, b = span(r[1])
        for o in main:
            if o is r or size(o[1]) - size(r[1]) < 1.0 or o[1][-1].x1 + 8.0 >= r[1][0].x0:
                continue
            ot, ob = span(o[1])
            if min(b, ob) > max(t, ot):
                main.remove(r)
                side.append(r)
                break
    # the box's other lines: its size, within its width, close above or below
    if side:
        sz = statistics.median(size(r[1]) for r in side)
        x0 = min(r[1][0].x0 for r in side) - 3
        x1 = max(r[1][-1].x1 for r in side) + 3
        grown = True
        while grown:
            grown = False
            lo = min(span(r[1])[0] for r in side) - 15
            hi = max(span(r[1])[1] for r in side) + 15
            for r in list(main):
                t, b = span(r[1])
                if (abs(size(r[1]) - sz) < 0.6 and r[1][0].x0 >= x0 and r[1][-1].x1 <= x1
                        and lo <= t <= hi):
                    main.remove(r)
                    side.append(r)
                    grown = True
        side.sort(key=lambda r: (round(span(r[1])[0]), r[1][0].x0))
    return main + side


# How far, in words, a run's words are looked for when the other side
# reads them in another order.
REORDER_SPAN = 350


def tokens(pages: list) -> list:
    """(key, page, line, word) of every word a reader sees, in reading
    order, a word broken over a line end joined. Invisible text counts only
    inside a table (the accessible table set over a held drawing of it): a
    long description hidden in print is not on the page."""
    out = []
    for p, pm in enumerate(pages):
        joins = cell_hyphens(pm.lines)
        taken = {id(c) for c in joins.values()}
        for ln, run in reading_runs(pm.lines, pm.verticals):
            for w in run:
                if id(w) in taken:
                    continue
                text = w.text + (joins[id(w)].text if id(w) in joins else "")
                # words joined by a slash are two words, set with spaces
                # round the slash or without
                parts = [k for k in (key(t) for t in text.split("/")) if k]
                if not parts or w.size < 2.5:
                    continue
                if not w.visible and ln.role != "table":
                    continue
                if (out and out[-1][4] and w is run[0] and text[:1].islower()):
                    pk, pp, pl, pw, _ = out[-1]
                    out[-1] = (pk + parts[0], pp, pl, pw, False)
                    parts = parts[1:]
                    if not parts:
                        continue
                for i, k in enumerate(parts):
                    last = i == len(parts) - 1
                    out.append((k, p, ln, w, last and w is run[-1] and text.endswith(("-", "\u00ad"))))
    return [(k, p, ln, w) for k, p, ln, w, _ in out]


def cell_hyphens(lines: list) -> dict:
    """A table cell's word broken over a line end, mid-row: {id(first
    half): second half}. Print's rows are read across the cells, so the
    half that ends a cell's line is not the line's last word; the second
    half starts the cell's next line, under the cell's first word."""
    table = sorted((l for l in lines if getattr(l, "role", "") == "table"), key=lambda l: l.base)
    out = {}
    for i, ln in enumerate(table):
        ws = ln.words
        for j, w in enumerate(ws):
            if not w.text.endswith(("-", "\u00ad")) or len(w.text) < 3 or not w.visible:
                continue        # (unseen text over a held drawing has its own lines)
            if j + 1 < len(ws) and ws[j + 1].x0 - w.x1 < 8:
                continue        # not a cell's last word on this line
            k = j
            while k > 0 and ws[k].x0 - ws[k - 1].x1 < 8:
                k -= 1
            start = ws[k].x0
            below = [l for l in table[i + 1:] if 3 < l.base - ln.base < 16]
            cands = [v for l in below for v in l.words
                     if start - 14 <= v.x0 <= start + 14 and v.text[:1].islower()]
            if cands:
                out[id(w)] = min(cands, key=lambda v: abs(v.x0 - start))
    return out


# ---------- findings ----------

@dataclass
class Finding:
    check: str
    severity: str
    page: int                     # index in the original's galley
    detail: str
    box: Optional[tuple] = None   # (x0, top, x1, bottom) on the original page
    rpage: Optional[int] = None   # index in the rebuild's galley
    rbox: Optional[tuple] = None  # on the rebuild page
    folio: Optional[str] = None
    category: str = ""


CATEGORY = {
    "text": "content", "role": "content", "heads": "content", "drop cap": "content",
    "page count": "layout", "page start": "layout", "page fill": "layout", "line breaks": "layout",
    "indent": "layout", "spacing": "layout", "references": "layout", "lists": "layout",
    "frame": "layout", "collision": "layout", "vertical spacing": "layout", "alignment": "layout",
    "letter fit": "type", "decoration": "type", "contrast": "accessibility",
    "emphasis": "type", "fonts": "type", "glyphs": "type", "color": "type", "size": "type",
    "strike": "pictures and rules", "rules": "pictures and rules", "over picture": "pictures and rules",
    "picture": "pictures and rules", "caption": "pictures and rules", "resolution": "pictures and rules",
    "notes": "notes", "folio": "furniture", "running head": "furniture", "margin tab": "furniture",
    "text layer": "accessibility", "tags": "accessibility", "metadata": "accessibility",
    "visual": "catch-all", "fit": "layout", "long page": "layout", "ingest": "content",
}


class Audit:
    def __init__(self, o_doc, o_idx: list, r_doc, r_idx: list, name: str, opening: bool = True,
                 md: Optional[str] = None):
        self.o_doc, self.r_doc = o_doc, r_doc
        self.o = [read_page(o_doc, i) for i in o_idx]
        self.r = [read_page(r_doc, i) for i in r_idx]
        self.name = name
        assign_roles(self.o, opening)
        assign_roles(self.r, opening)
        self.ot, self.rt = tokens(self.o), tokens(self.r)
        sm = difflib.SequenceMatcher(None, [t[0] for t in self.ot], [t[0] for t in self.rt], autojunk=False)
        self.ops = sm.get_opcodes()
        self.o2r = {}
        for tag, a0, a1, b0, b1 in self.ops:
            if tag == "equal":
                for j in range(a1 - a0):
                    self.o2r[a0 + j] = b0 + j
        self.pair = self._pair_pages()
        self.rpair = {j: i for i, j in self.pair.items()}
        self.r_path = getattr(r_doc, "name", None)
        self.findings: list = []
        self._pix: dict = {}
        self.md = md                   # the Markdown the galley was made from, if known
        self.stats: dict = {}          # galley-level measures, for run-to-run comparison
        self._starts: list = []        # (print page, rebuild page) that open on print's word
        self._pages = 0

    # pages are paired by folio, the number a reader goes by; by order where
    # either has none
    def _pair_pages(self) -> dict:
        rf = {pm.folio: i for i, pm in enumerate(self.r) if pm.folio}
        out = {}
        for i, pm in enumerate(self.o):
            if pm.folio and pm.folio in rf:
                out[i] = rf[pm.folio]
            elif i < len(self.r):
                out[i] = i
        return out

    def add(self, check, severity, page, detail, box=None, rpage=None, rbox=None):
        if any(f.check == check and f.page == page and f.detail == detail for f in self.findings):
            return
        folio = self.o[page].folio if page is not None and page < len(self.o) else None
        self.findings.append(Finding(check, severity, page, detail,
                                     tuple(round(v, 1) for v in box) if box else None,
                                     rpage, tuple(round(v, 1) for v in rbox) if rbox else None, folio,
                                     CATEGORY.get(check, "other")))

    def pix(self, which: str, i: int, dpi: int = 144):
        k = (which, i, dpi)
        if k not in self._pix:
            doc, pages = (self.o_doc, self.o) if which == "o" else (self.r_doc, self.r)
            pm = pages[i]
            page = doc[pm.index]
            clip = fitz.Rect(pm.dx, pm.dy, pm.dx + pm.width, pm.dy + pm.height)
            self._pix[k] = page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY, clip=clip)
        return self._pix[k]

    def run(self) -> list:
        for check in (self.check_page_starts, self.check_long_pages, self.check_drift,
                      self.check_page_fill, self.check_line_breaks,
                      self.check_vertical_spacing, self.check_alignment, self.check_width_calibration,
                      self.check_letter_fit,
                      self.check_indents, self.check_lists, self.check_frame, self.check_collisions,
                      self.check_emphasis, self.check_fonts, self.check_color, self.check_decoration,
                      self.check_sizes,
                      self.check_picture_presence, self.check_picture_content, self.check_resolution,
                      self.check_notes, self.check_running_heads, self.check_tab,
                      self.check_text_layer, self.check_tags, self.check_visual,
                      self.check_pages, self.check_folios, self.check_text, self.check_roles,
                      self.check_heads, self.check_dropcaps, self.check_strikes,
                      self.check_rules_in_text, self.check_extra_rules,
                      self.check_text_over_pictures, self.check_pictures, self.check_captions,
                      self.check_space_after_pictures, self.check_stretched, self.check_references,
                      self.check_ingest):
            try:
                check()
            except Exception as exc:          # a check that fails says so
                self.add(check.__name__, "minor", 0, f"check failed: {exc!r}")
        # a page opens right only if nothing on it prints over anything else:
        # before the room-above cap, some pages "started right" because the
        # text above was set over other text to get there
        hit = {f.rpage for f in self.findings if f.check == "collision"}
        honest = [rp for p, rp in self._starts if rp not in hit]
        self.stats["page_starts"] = [len(honest), self._pages]
        self.stats["page_starts_overprinted"] = len(self._starts) - len(honest)
        return self.findings

    # -- page count and folios --
    def check_pages(self):
        if len(self.o) != len(self.r):
            sev = "major"
            self.add("page count", sev, len(self.o) - 1,
                     f"the original runs {len(self.o)} pages, the rebuild {len(self.r)}")

    def check_folios(self):
        for i, j in self.pair.items():
            of, rf = self.o[i].folio, self.r[j].folio
            if of and not rf:
                self.add("folio", "major", i, f"folio {of} missing", rpage=j)
            elif of and rf and of != rf:
                self.add("folio", "major", i, f"folio {rf}, original {of}", rpage=j)

    # -- runs of text missing or added --
    def check_text(self):
        gone = [(a0, a1) for tag, a0, a1, b0, b1 in self.ops if tag != "equal" and a1 - a0 >= 4]
        came = [(b0, b1) for tag, a0, a1, b0, b1 in self.ops if tag != "equal" and b1 - b0 >= 4]
        moved_a, moved_b = set(), set()
        for a0, a1 in gone:
            ka = [t[0] for t in self.ot[a0:a1]]
            for b0, b1 in came:
                if (b0, b1) in moved_b:
                    continue
                kb = [t[0] for t in self.rt[b0:b1]]
                sm = difflib.SequenceMatcher(None, ka, kb, autojunk=False)
                common = sum(m.size for m in sm.get_matching_blocks())
                if common >= 4 and common >= 0.7 * min(len(ka), len(kb)):
                    moved_a.add((a0, a1))
                    moved_b.add((b0, b1))
                    p, ln = self.ot[a0][1], self.ot[a0][2]
                    rp, rl = self.rt[b0][1], self.rt[b0][2]
                    if rp == self.pair.get(p) and ln.role == "table" and rl.role == "table":
                        break       # a table's cells, read in another order on the same page
                    words = " ".join(ka[:10])
                    self.add("text", "major", p, f"{common} words set elsewhere than print (rebuild page {rp + 1}): "
                             f"“{words} …”", box=_box(ln), rpage=rp, rbox=_box(rl))
                    break
        # Words the other side has nearby, in another order: a table print
        # reads row by row across its cells and the rebuild cell by cell.
        # Not missing, and not added. Nearby is about a page's words either
        # side, so a table a page off print's still counts (the page checks
        # report the page).
        gone_at = [(a, self.ot[a][0]) for tag, a0, a1, b0, b1 in self.ops if tag != "equal"
                   for a in range(a0, a1)]
        came_at = [(b, self.rt[b][0]) for tag, a0, a1, b0, b1 in self.ops if tag != "equal"
                   for b in range(b0, b1)]

        def reordered(keys: list, pool: list, lo: int, hi: int) -> bool:
            near = Counter(k for i, k in pool if lo - REORDER_SPAN <= i <= hi + REORDER_SPAN)
            have = Counter(keys)
            return sum(min(n, near[k]) for k, n in have.items()) >= 0.8 * len(keys)

        for tag, a0, a1, b0, b1 in self.ops:
            if tag == "equal" or (a0, a1) in moved_a or (b0, b1) in moved_b:
                continue
            if a1 - a0 >= 4 and reordered([t[0] for t in self.ot[a0:a1]], came_at, b0, b1):
                continue
            if b1 - b0 >= 4 and reordered([t[0] for t in self.rt[b0:b1]], gone_at, a0, a1):
                continue
            if a1 - a0 >= 4 and (b1 - b0) <= (a1 - a0) // 3:
                p, ln = self.ot[a0][1], self.ot[a0][2]
                words = " ".join(t[0] for t in self.ot[a0:min(a1, a0 + 12)])
                j = self.pair.get(p)
                pictured = j is not None and any(_overlap(_box(ln), b) > 0.3 for b in self.r[j].images)
                if pictured:
                    # there to see, but as a picture: a screen reader needs
                    # its words in the picture's description
                    self.add("text", "major", p, f"{a1 - a0} words print sets as type are in a picture in the "
                             f"rebuild: “{words} …”", box=_box(ln), rpage=j)
                else:
                    self.add("text", "critical", p, f"{a1 - a0} words missing: “{words} …”", box=_box(ln))
            elif b1 - b0 >= 4 and (a1 - a0) <= (b1 - b0) // 3:
                p, ln = self.rt[b0][1], self.rt[b0][2]
                words = " ".join(t[0] for t in self.rt[b0:min(b1, b0 + 12)])
                op = next((self.ot[a][1] for a in range(a0, -1, -1) if a < len(self.ot)), 0)
                self.add("text", "critical", op, f"{b1 - b0} words added: “{words} …”", rpage=p, rbox=_box(ln))

    # -- the same words in another role: an Overview set as body, a head as
    #    text, text as a head --
    def check_roles(self):
        runs = []
        for oi, ri in sorted(self.o2r.items()):
            orole, rrole = self.ot[oi][2].role, self.rt[ri][2].role
            if orole == rrole or {orole, rrole} <= {"body", "caption", "table"} or "table" in (orole, rrole):
                continue
            if runs and runs[-1][0] == (orole, rrole) and oi - runs[-1][2] <= 2:
                runs[-1][2] = oi
                runs[-1][3] += 1
            else:
                runs.append([(orole, rrole), oi, oi, 1])
        names = {"overview": "the Overview's text", "head": "a head", "body": "body text",
                 "note": "a note", "caption": "a caption", "title": "the title", "byline": "the byline"}
        for (orole, rrole), a, b, n in runs:
            if n < 2 and orole != "head":
                continue
            p, ln = self.ot[a][1], self.ot[a][2]
            ri = self.o2r[a]
            words = " ".join(t[0] for t in self.ot[a:min(b + 1, a + 10)])
            sev = "critical" if "head" in (orole, rrole) or "overview" in (orole, rrole) else "major"
            self.add("role", sev, p, f"{names.get(orole, orole)} set as {names.get(rrole, rrole)}: “{words}”",
                     box=_box(ln), rpage=self.rt[ri][1], rbox=_box(self.rt[ri][2]))

    # -- heads: merged, and set in another style --
    def check_heads(self):
        o_heads = [(p, ln) for p, pm in enumerate(self.o) for ln in pm.lines if ln.role == "head"]
        # the rebuild line each original head's words land on
        tok_index = defaultdict(list)
        for i, (k, p, ln, _w) in enumerate(self.ot):
            tok_index[id(ln)].append(i)
        landed = defaultdict(list)
        for p, ln in o_heads:
            idx = tok_index.get(id(ln), [])
            mapped = [i for i in idx if i in self.o2r]
            if mapped:
                first = self.rt[self.o2r[mapped[0]]]
                landed[id(first[2])].append((p, ln, first[2], first[1]))
        # a head the alignment could not place (moved into another head):
        # look for its words inside a rebuild head
        r_heads = [(q, rl) for q, pm in enumerate(self.r) for rl in pm.lines if rl.role == "head"]
        placed = {id(g[1]) for group in landed.values() for g in group}
        r_head_keys = {key(rl.text) for _, rl in r_heads}
        for p, ln in o_heads:
            if id(ln) in placed:
                continue
            k = key(ln.text)
            if len(k) < 4 or k in r_head_keys:
                continue                      # it is a head of its own
            for q, rl in r_heads:
                rk = key(rl.text)
                if k in rk and rk != k:
                    others = [g for g in landed.get(id(rl), []) if key(g[1].text) != k]
                    if others or len(rk) > len(k) + 3:
                        landed[id(rl)].append((p, ln, rl, q))
                        break
        for _, group in landed.items():
            heads = {key(g[1].text) for g in group}
            # one head set on two lines is one head, not two run together
            ordered = sorted(group, key=lambda g: (g[0], g[1].base))
            one_head = all(a[0] == b[0] and 0 < b[1].base - a[1].base < 30
                           for a, b in zip(ordered, ordered[1:]))
            if len(heads) > 1 and not one_head:
                p, ln, rl, rp = group[0]
                self.add("heads", "critical", p, f"heads run together: “{rl.text}” (print sets "
                         + " / ".join(f"“{g[1].text}”" for g in group) + ")", box=_box(ln), rpage=rp, rbox=_box(rl))
                continue
            p, ln, rl, rp = group[0]
            if rl.role != "head":
                continue                      # check_roles reports it
            ow, rw = _visible_width(ln), _visible_width(rl)
            o_bold = all(w.bold for w in ln.words if w.visible)
            r_bold = all(w.bold for w in rl.words if w.visible)
            o_it = all(w.italic for w in ln.words if w.visible)
            r_it = all(w.italic for w in rl.words if w.visible)
            diffs = []
            if ow > 20 and abs(rw - ow) / ow > 0.08 and len(key(ln.text)) == len(key(rl.text)):
                diffs.append(f"{rw:.0f}pt wide, print {ow:.0f}pt (small caps, case or face)")
            if o_it != r_it:
                diffs.append("italic" if r_it else "not italic")
            if abs(rl.size - ln.size) > 0.6 and not (o_bold and r_bold):
                diffs.append(f"{rl.size:g}pt, print {ln.size:g}pt")
            o_mid, r_mid = (ln.x0 + ln.x1) / 2, (rl.x0 + rl.x1) / 2
            o_centred = abs(o_mid - self.o[p].width / 2) < 4 and ln.x0 > 70
            r_centred = abs(r_mid - self.r[rp].width / 2) < 4 and rl.x0 > 70
            if o_centred != r_centred:
                diffs.append("centred" if r_centred else "set left, print centres it")
            if diffs:
                self.add("heads", "major", p, f"“{ln.text}”: " + "; ".join(diffs), box=_box(ln), rpage=rp, rbox=_box(rl))

    # -- drop caps --
    def check_dropcaps(self):
        def caps(pages):
            out = []
            for p, pm in enumerate(pages[:2]):
                for ln in pm.lines:
                    for w in ln.words:
                        if w.size >= 30 and len(w.text) <= 2 and w.visible:
                            out.append((p, w))
            return out
        oc, rc = caps(self.o), caps(self.r)
        if oc and not rc:
            p, w = oc[0]
            self.add("drop cap", "critical", p, f"drop cap “{w.text}” missing", box=_wbox(w))
        elif rc and not oc:
            p, w = rc[0]
            self.add("drop cap", "critical", 0, f"drop cap “{w.text}” where print sets none", rpage=p, rbox=_wbox(w))
        elif oc and rc:
            (op, ow), (rp, rw) = oc[0], rc[0]
            if key(ow.text) != key(rw.text):
                self.add("drop cap", "critical", op, f"drop cap “{rw.text}”, print “{ow.text}” (on another word)",
                         box=_wbox(ow), rpage=rp, rbox=_wbox(rw))
            elif op != rp or abs(ow.base - rw.base) > 3 or abs(ow.x0 - rw.x0) > 3:
                self.add("drop cap", "major", op, f"drop cap “{ow.text}” {rw.base - ow.base:+.1f}pt down, "
                         f"{rw.x0 - ow.x0:+.1f}pt across", box=_wbox(ow), rpage=rp, rbox=_wbox(rw))

    # -- a rule drawn through text --
    def check_strikes(self):
        for j, pm in enumerate(self.r):
            if not pm.rules:
                continue
            pix = self.pix("r", j)
            for rule in pm.rules:
                frac = _strike_fraction(pix, rule)
                if frac < 0.22:
                    continue
                # the original draws one there too (a real strike or underline)
                i = next((i for i, jj in self.pair.items() if jj == j), None)
                if i is not None and any(abs(r.y - rule.y) < 1.5 and min(r.x1, rule.x1) - max(r.x0, rule.x0) > 8
                                         for r in self.o[i].rules):
                    continue
                words = [w for ln in pm.lines for w in ln.words
                         if w.top - 1 < rule.y < w.bottom + 1 and w.x1 > rule.x0 and w.x0 < rule.x1]
                what = " ".join(w.text for w in words[:8]) or "text in a picture"
                self.add("strike", "critical", i if i is not None else 0,
                         f"a rule is drawn through “{what}” ({frac:.0%} of its length over text)",
                         rpage=j, rbox=(rule.x0, rule.y - 4, rule.x1, rule.y + 4))

    # -- a rule with no room for it: drawn across a block of text --
    def check_rules_in_text(self):
        for j, pm in enumerate(self.r):
            body = [ln for ln in pm.lines if ln.visible and ln.role not in ("note", "table")]
            for rule in pm.rules:
                if rule.x1 - rule.x0 < 30:
                    continue
                if any(b[0] - 2 <= rule.x0 and rule.x1 <= b[2] + 2 and b[1] - 2 <= rule.y <= b[3] + 2
                       for b in _blocks(pm)):
                    continue                 # a table's own rule
                over = [ln for ln in body if ln.x0 < rule.x1 and ln.x1 > rule.x0]
                above = max((ln for ln in over if ln.base <= rule.y), key=lambda l: l.base, default=None)
                below = min((ln for ln in over if ln.base > rule.y), key=lambda l: l.base, default=None)
                if not above or not below:
                    continue
                if rule.y - above.base < 3.5 and above.x0 - 2 <= rule.x0 and rule.x1 <= above.x1 + 2:
                    continue                 # an underline, under the line above's words
                i = next((i for i, jj in self.pair.items() if jj == j), None)
                if i is not None and any(abs(r.y - rule.y) < 3 and min(r.x1, rule.x1) - max(r.x0, rule.x0) > 8
                                         for r in self.o[i].rules):
                    continue                 # print draws it there too
                room = below.top - above.base
                if room < 6 and below.base - above.base < 20:
                    i = i if i is not None else 0
                    self.add("strike", "critical", i, f"a rule is drawn across the text between “{above.text[:40]}” "
                             f"and “{below.text[:40]}”", rpage=j, rbox=(rule.x0, rule.y - 6, rule.x1, rule.y + 6))

    def check_extra_rules(self):
        for i, j in self.pair.items():
            o_rules = self.o[i].rules
            o_blocks = _blocks(self.o[i])
            for rule in self.r[j].rules:
                if rule.x1 - rule.x0 < 20:
                    continue
                if any(abs(r.y - rule.y) < 2.5 and min(r.x1, rule.x1) - max(r.x0, rule.x0) > 0.5 * (rule.x1 - rule.x0)
                       for r in o_rules):
                    continue
                # inside a table the original drew: a rule of the rebuild's own
                # over the held drawing
                inside = any(b[0] - 3 <= rule.x0 and rule.x1 <= b[2] + 3 and b[1] - 3 <= rule.y <= b[3] + 3
                             for b in _blocks(self.r[j]) + o_blocks)
                if inside:
                    self.add("rules", "major", i, f"a rule the original does not draw, inside a table "
                             f"({rule.x1 - rule.x0:.0f}pt at y {rule.y:.1f})", rpage=j,
                             rbox=(rule.x0, rule.y - 4, rule.x1, rule.y + 4))

    # -- visible text over a picture --
    def check_text_over_pictures(self):
        for j, pm in enumerate(self.r):
            for img in pm.images:
                hits = [w for ln in pm.lines for w in ln.words if w.visible and _overlap(_wbox(w), img) > 0.3]
                if not hits:
                    continue
                i = next((i for i, jj in self.pair.items() if jj == j), None)
                # labels the original also prints on its picture
                if i is not None:
                    o_keys = {key(w.text) for ln in self.o[i].lines for w in ln.words
                              for im in self.o[i].images if _overlap(_wbox(w), im) > 0.3}
                    hits = [w for w in hits if key(w.text) not in o_keys]
                if len(hits) >= 2:
                    self.add("over picture", "critical", i if i is not None else 0,
                             "text printed over a picture: “" + " ".join(w.text for w in hits[:10]) + "”",
                             rpage=j, rbox=_union([_wbox(w) for w in hits]))

    # -- pictures and held tables placed off --
    def check_pictures(self):
        for i, j in self.pair.items():
            oi, ri = _blocks(self.o[i]), list(_blocks(self.r[j]))
            for o_img in sorted(oi, key=lambda b: b[1]):
                best = min(ri, key=lambda r: abs(r[0] - o_img[0]) + abs(r[1] - o_img[1]) + abs(r[2] - o_img[2]),
                           default=None)
                if best is None or abs(best[1] - o_img[1]) > 150:
                    continue
                ri.remove(best)
                dy, dx = best[1] - o_img[1], best[0] - o_img[0]
                ow, rw = o_img[2] - o_img[0], best[2] - best[0]
                if abs(dx) > 40 or abs(rw - ow) > 0.5 * ow:
                    continue                    # not the same picture
                parts = []
                if abs(dy) > 4 or abs(dx) > 4:
                    parts.append(f"{dy:+.1f}pt down, {dx:+.1f}pt across")
                if abs(rw - ow) / ow > 0.03:
                    parts.append(f"{rw:.0f}pt wide, print {ow:.0f}pt")
                if parts:
                    self.add("picture", "major", i, "picture or table placed off: " + "; ".join(parts),
                             box=o_img, rpage=j, rbox=best)

    # -- captions: their lines, weight, and room from the picture --
    def check_captions(self):
        for i, j in self.pair.items():
            for o_img in _blocks(self.o[i]):
                oc = _caption_lines(self.o[i], o_img)
                if not oc:
                    continue
                rc_img = min(_blocks(self.r[j]), default=None,
                             key=lambda r: abs(r[0] - o_img[0]) + abs(r[1] - o_img[1]))
                if rc_img is None:
                    continue
                rc = _caption_lines(self.r[j], rc_img)
                ok = {key(w.text) for ln in oc for w in ln.words}
                rc = [ln for ln in rc if {key(w.text) for w in ln.words} & ok] or rc
                if not rc:
                    self.add("caption", "major", i, "caption not found by its picture: “" + oc[0].text[:60] + "”",
                             box=_union([_box(l) for l in oc]), rpage=j)
                    continue
                parts = []
                if len(rc) != len(oc):
                    parts.append(f"{len(rc)} line(s), print {len(oc)}")
                o_b = any(all(w.bold for w in l.words) for l in oc)
                r_b = any(all(w.bold for w in l.words if w.visible) for l in rc)
                if o_b != r_b:
                    parts.append("bold line missing" if o_b else "set bold")
                o_gap, r_gap = _gap(oc, o_img), _gap(rc, rc_img)
                if r_gap < 0.5 <= o_gap - 2:
                    parts.append(f"touches or overlaps its picture ({r_gap:.1f}pt; print {o_gap:.1f}pt)")
                if parts:
                    sev = "critical" if r_gap < 0 else "major"
                    self.add("caption", sev, i, f"caption “{oc[0].text[:50]}”: " + "; ".join(parts),
                             box=_union([_box(l) for l in oc]), rpage=j, rbox=_union([_box(l) for l in rc]))

    # -- room between a picture or table and the text after it --
    def check_space_after_pictures(self):
        for i, j in self.pair.items():
            for o_img in _blocks(self.o[i]):
                r_img = min(_blocks(self.r[j]), default=None,
                            key=lambda r: abs(r[0] - o_img[0]) + abs(r[1] - o_img[1]))
                if r_img is None:
                    continue
                o_next = _next_line_below(self.o[i], o_img)
                r_next = _next_line_below(self.r[j], r_img)
                if not o_next or not r_next:
                    continue
                o_gap, r_gap = o_next.top - o_img[3], r_next.top - r_img[3]
                if o_gap >= 5 and r_gap < 2:
                    self.add("spacing", "major", i, f"text runs into the picture or table above it "
                             f"({r_gap:.1f}pt; print {o_gap:.1f}pt): “{r_next.text[:50]}”",
                             box=_box(o_next), rpage=j, rbox=_box(r_next))

    # -- lines stretched past the original's spacing --
    def check_stretched(self):
        o_lines = {}
        for p, pm in enumerate(self.o):
            for ln in pm.lines:
                if ln.role in ("body", "overview") and len(ln.words) >= 3:
                    o_lines.setdefault(tuple(key(w.text) for w in ln.words[:3]), (p, ln))
        for j, pm in enumerate(self.r):
            for ln in pm.lines:
                if ln.role not in ("body", "overview") or len(ln.words) < 3 or not ln.visible:
                    continue
                if any(_overlap(_box(ln), b) > 0.3 for b in _blocks(pm)):
                    continue
                gaps = [b.x0 - a.x1 for a, b in zip(ln.words, ln.words[1:])]
                space = 0.25 * ln.size
                g = max(gaps)
                if g < 2.8 * space:
                    continue
                match = o_lines.get(tuple(key(w.text) for w in ln.words[:3]))
                if match:
                    op, ol = match
                    og = max((b.x0 - a.x1 for a, b in zip(ol.words, ol.words[1:])), default=0)
                    if og > 0.6 * g:
                        continue
                    self.add("spacing", "major", op, f"line stretched: word spaces up to {g:.1f}pt, print "
                             f"{og:.1f}pt: “{ln.text[:60]}”", box=_box(ol), rpage=j, rbox=_box(ln))
                else:
                    i = next((i for i, jj in self.pair.items() if jj == j), 0)
                    self.add("spacing", "major", i, f"line stretched: word spaces up to {g:.1f}pt "
                             f"(the original breaks it elsewhere): “{ln.text[:60]}”", rpage=j, rbox=_box(ln))

    # -- reference lists: hanging indents --
    def check_references(self):
        def sections(pages):
            out = []
            for p, pm in enumerate(pages):
                for ln in pm.lines:
                    if ln.role == "head" and REFERENCE_HEADS.match(_norm(ln.text).lower().strip(" :.")):
                        out.append((p, ln))
            return out
        for p, head in sections(self.o):
            lines = []
            for q in range(p, len(self.o)):
                for ln in self.o[q].lines:
                    if q == p and ln.base <= head.base:
                        continue
                    if ln.role == "head":
                        break
                    if ln.role in ("body", "caption"):
                        lines.append((q, ln))
                else:
                    continue
                break
            if len(lines) < 4:
                continue
            o_shape = _indent_shape([l for _, l in lines])
            # the same lines in the rebuild
            tok_index = defaultdict(list)
            for i, (k, q, ln, _w) in enumerate(self.ot):
                tok_index[id(ln)].append(i)
            r_lines = []
            for _, ln in lines:
                idx = [self.o2r[i] for i in tok_index.get(id(ln), []) if i in self.o2r]
                for ri in idx:
                    rl = self.rt[ri][2]
                    if not any(rl is x for x in r_lines):
                        r_lines.append(rl)
            r_shape = _indent_shape(r_lines)
            if o_shape != r_shape and o_shape == "hanging":
                rp = next((self.rt[self.o2r[i]][1] for i in tok_index.get(id(lines[0][1]), []) if i in self.o2r), None)
                self.add("references", "major", lines[0][0],
                         f"“{head.text}” entries set {r_shape.replace('-', ' ')}, print hangs them",
                         box=_union([_box(l) for _, l in lines[:6]]), rpage=rp,
                         rbox=_union([_box(l) for l in r_lines[:6]]) if r_lines else None)



    def _r_line_of(self):
        """Original line -> (rebuild page, rebuild line), by each line's
        first word."""
        out = {}
        prev = None
        for i, (k, p, ln, w) in enumerate(self.ot):
            if ln is prev:
                continue
            prev = ln
            # the line's first word that is a word (". . ." is not)
            ri = self.o2r.get(i)
            if ri is not None:
                out[id(ln)] = (self.rt[ri][1], self.rt[ri][2])
        return out

    def check_vertical_spacing(self):
        """Space between lines and blocks other than print's: before or after
        a quotation, a head, a list or a paragraph."""
        r_of = self._r_line_of()
        for i, j in self.pair.items():
            lines = [l for l in self.o[i].lines if l.role in ("body", "overview", "head", "caption") and l.size >= 8]
            lines.sort(key=lambda l: l.base)
            blocks = _blocks(self.o[i])
            worst = []
            for a, b in zip(lines, lines[1:]):
                if any(a.base < blk[1] and b.base > blk[3] for blk in blocks):
                    continue                  # a picture between them
                ra, rb = r_of.get(id(a)), r_of.get(id(b))
                if not ra or not rb or ra[0] != j or rb[0] != j or ra[1] is rb[1]:
                    continue
                r_lines = sorted((l for l in self.r[j].lines if l.role in ("body", "overview", "head", "caption")
                                  and l.size >= 8), key=lambda l: l.base)
                ia = next((n for n, l in enumerate(r_lines) if l is ra[1]), None)
                if ia is None or ia + 1 >= len(r_lines) or r_lines[ia + 1] is not rb[1]:
                    continue                  # the rebuild breaks the lines differently
                d = (rb[1].base - ra[1].base) - (b.base - a.base)
                if abs(d) > 2.0:
                    worst.append((d, a, b, ra[1], rb[1]))
            if not worst:
                continue
            d, a, b, rla, rlb = max(worst, key=lambda t: abs(t[0]))
            what = _block_kind(b, a)
            sev = "major" if abs(d) >= 4 else "minor"
            self.add("vertical spacing", sev, i, f"{d:+.1f}pt of space {what} (“{b.text[:40]}”)"
                     + (f"; {len(worst)} places on the page" if len(worst) > 1 else ""),
                     box=_union([_box(a), _box(b)]), rpage=j, rbox=_union([_box(rla), _box(rlb)]))

    def check_alignment(self):
        """A line centred, flush or set right where print sets it otherwise:
        an attribution, a dedication, a centred line of verse."""
        r_of = self._r_line_of()
        for i, pm in enumerate(self.o):
            o_left, o_right = _left_edge(pm), _right_edge(pm)
            for ln in pm.lines:
                if ln.role not in ("body", "overview", "caption") or ln.x1 - ln.x0 > 0.6 * (o_right - o_left):
                    continue
                got = r_of.get(id(ln))
                if not got:
                    continue
                rp, rl = got
                r_left, r_right = _left_edge(self.r[rp]), _right_edge(self.r[rp])
                oa = _align(ln, o_left, o_right)
                ra = _align(rl, r_left, r_right)
                if oa != ra and "other" not in (oa, ra) and rl.x1 - rl.x0 < 0.6 * (r_right - r_left):
                    self.add("alignment", "major", i, f"“{rl.text[:50]}” set {ra}, print sets it {oa}",
                             box=_box(ln), rpage=rp, rbox=_box(rl))

    @staticmethod
    def _style(w) -> str:
        return w.family + (" bold" if w.bold else "") + (" italic" if w.italic else "")

    def calibrate(self) -> dict:
        """Each face's own width against print's: the median ratio of the
        same word's width, rebuild over print, at the same size. A face
        whose metrics differ from print's sets every line wider or narrower
        by the same amount; a line squeezed to fit differs from that. Kept
        on the galley, so a run can say which is which."""
        if hasattr(self, "_calib"):
            return self._calib
        ratios = defaultdict(list)
        for op, ow, rp, rw, ol, rl in self._matched_words(("body", "overview", "caption", "note")):
            if (ow.text == rw.text and len(ow.text) >= 4 and abs(ow.size - rw.size) < 0.2
                    and ow.x1 - ow.x0 > 8 and rw.visible):
                ratios[self._style(ow)].append((rw.x1 - rw.x0) / (ow.x1 - ow.x0))
        self._calib = {k: round(statistics.median(v), 4) for k, v in ratios.items() if len(v) >= 30}
        self.stats["width"] = {k: [self._calib[k], len(ratios[k])] for k in self._calib}
        return self._calib

    def check_width_calibration(self):
        """A face that sets wider or narrower than print's throughout."""
        for style, ratio in self.calibrate().items():
            if abs(ratio - 1) >= 0.015:
                # the same in every galley: a fact about the face, not a
                # fault to count per chapter
                n = self.stats["width"][style][1]
                self.add("fonts", "minor", 0, f"{style} sets {100 * abs(ratio - 1):.1f}% "
                         f"{'wider' if ratio > 1 else 'narrower'} than print's, word for word over {n} words: "
                         "the face's metrics, not the layout")

    def check_letter_fit(self):
        """A line whose letters are set tighter or looser than print's: the
        same words taking less or more room, as when a line is squeezed to
        fit the measure. Measured against the face's own width (calibrate):
        a stand-in face that runs 2% narrow is not a squeezed line."""
        calib = self.calibrate()
        r_of = self._r_line_of()
        for i, pm in enumerate(self.o):
            for ln in pm.lines:
                if ln.role not in ("body", "overview", "caption", "note") or len(ln.words) < 4:
                    continue
                got = r_of.get(id(ln))
                if not got:
                    continue
                rp, rl = got
                if any(w.size >= 30 for w in rl.words + ln.words):
                    continue
                if [key(w.text) for w in ln.words] == [key(w.text) for w in rl.words]:
                    ow = sum(w.x1 - w.x0 for w in ln.words)
                    rw = sum(w.x1 - w.x0 for w in rl.words)
                elif key(ln.text) == key(rl.text):
                    # letters set so tight the word spaces closed up
                    ow, rw = ln.x1 - ln.x0, rl.x1 - rl.x0
                else:
                    continue
                if ow <= 0:
                    continue
                styles = Counter()
                for w in ln.words:
                    styles[self._style(w)] += len(w.text)
                ratio = rw / ow / calib.get(styles.most_common(1)[0][0], 1.0)
                if ratio < 0.96:
                    self.add("letter fit", "major", i, f"letters set {100 * (1 - ratio):.1f}% tighter than print: "
                             f"“{rl.text[:50]}”", box=_box(ln), rpage=rp, rbox=_box(rl))
                elif ratio > 1.03:
                    self.add("letter fit", "minor", i, f"letters set {100 * (ratio - 1):.1f}% looser than print: "
                             f"“{rl.text[:50]}”", box=_box(ln), rpage=rp, rbox=_box(rl))

    # ===================== layout =====================

    def _first_tokens(self, toks: list) -> dict:
        """Index of the first token of each page's text (not its notes)."""
        out = {}
        for i, (k, p, ln, w) in enumerate(toks):
            if ln.role not in ("note",) and p not in out:
                out[p] = i
        return out

    def check_page_starts(self):
        """A page that opens on another word than print's page does."""
        o_first, r_first = self._first_tokens(self.ot), self._first_tokens(self.rt)
        r_starts = set(r_first.values())
        drifting = False
        self._pages = len(o_first)
        if 0 in o_first and 0 in r_first:
            self._starts.append((0, 0))
        for p in sorted(o_first):
            if p == 0:
                continue
            ri = self.o2r.get(o_first[p])
            if ri is None:
                continue
            rp = self.rt[ri][1]
            if ri in r_starts and self.pair.get(p) == rp:
                drifting = False
                self._starts.append((p, rp))
                continue
            want = self.pair.get(p)
            where = (f"on rebuild page {rp + 1}" + (" (not at its top)" if ri not in r_starts else "")
                     + (f", print's page {p + 1} being rebuild page {want + 1}" if want is not None and want != rp else ""))
            ln = self.ot[o_first[p]][2]
            self.add("page start", "minor" if drifting else "major", p,
                     f"print opens this page on “{ln.text[:50]}”; the rebuild sets it {where}",
                     box=_box(ln), rpage=rp, rbox=_box(self.rt[ri][2]))
            drifting = True

    # -- where the rebuild parts from print --
    def _lead(self) -> float:
        """Print's body leading: the commonest gap between body baselines."""
        gaps = Counter()
        for pm in self.o:
            bs = sorted(l.base for l in pm.lines if l.role == "body")
            for a, b in zip(bs, bs[1:]):
                if 9 <= b - a <= 20:
                    gaps[round(b - a, 1)] += 1
        return gaps.most_common(1)[0][0] if gaps else 13.2

    @staticmethod
    def _foot(pm: PageModel) -> Optional[float]:
        bs = [l.base for l in pm.lines if l.role in ("body", "overview")]
        return max(bs) if bs else None

    def check_long_pages(self):
        """A page print set deeper than the rebuild ever sets a line, to keep
        a paragraph's last line or a head with its text. The template keeps
        every page to one depth, so the line goes over and every page after
        it starts late: one cause, reported once, here. Print's own feet
        vary by a line or more (space round heads, a short last page of a
        section), so the depth to beat is the rebuild's deepest, not print's
        commonest."""
        self.long_pages, self.r_cap = {}, None
        lead = self._lead()
        r_feet = sorted(f for f in (self._foot(pm) for pm in self.r) if f is not None)
        if len(r_feet) < 4:
            return
        cap = statistics.median(r_feet[-3:])     # one page the rebuild lengthened does not set it
        self.r_cap = cap
        for p, pm in enumerate(self.o):
            f = self._foot(pm)
            if f is None or f <= cap + 0.3 * lead:
                continue
            self.long_pages[p] = f - cap
            rp = self.pair.get(p)
            rf = self._foot(self.r[rp]) if rp is not None and rp < len(self.r) else None
            if rf is not None and rf >= f - 0.5 * lead:
                continue                     # the rebuild lengthened it too
            ln = max((l for l in pm.lines if l.role in ("body", "overview")), key=lambda l: l.base)
            self.add("long page", "major", p,
                     f"print sets this page's last line {f - cap:.0f}pt below the deepest line the rebuild "
                     f"sets (“{ln.text[:50]}”); the rebuild cannot lengthen a page, so the line goes over",
                     box=_box(ln), rpage=rp)

    def check_drift(self):
        """Where print's lines and the rebuild's part by a line or more, and
        what comes just before. A page that starts wrong is an effect; the
        first line that moves, and the block above it, is the cause. Each
        stretch apart is reported once, at its start."""
        lead = self._lead()
        seen, seq = set(), []
        for oi, (k, p, ln, w) in enumerate(self.ot):
            if id(ln) in seen or ln.role in ("note", "table", "title", "byline"):
                continue
            seen.add(id(ln))
            ri = self.o2r.get(oi)
            if ri is None:
                continue
            seq.append((p, ln, self.rt[ri][1], self.rt[ri][2]))
        long_pages = getattr(self, "long_pages", {})
        episodes, i = [], 0
        together, prev = True, None
        apart_at, apart_n, back_n = None, 0, 0
        for idx, (p, ln, rp, rl) in enumerate(seq):
            want = self.pair.get(p)
            dy = rl.base - ln.base if want == rp else None
            apart = dy is None or abs(dy) >= 0.8 * lead
            if together:
                if apart:
                    if apart_at is None:
                        apart_at = (idx, prev)
                    apart_n += 1
                    if apart_n >= 2:
                        episodes.append(apart_at)
                        together, back_n = False, 0
                else:
                    apart_at, apart_n = None, 0
                    prev = (p, ln)
            else:
                back_n = back_n + 1 if not apart else 0
                if back_n >= 3:
                    together, apart_at, apart_n = True, None, 0
                    prev = (p, ln)
        out = []
        for idx, before in episodes[:8]:
            p, ln, rp, rl = seq[idx]
            want = self.pair.get(p)
            if want != rp:
                how = (f"goes to the rebuild's page {rp + 1}" if want is None else
                       f"sets {'a page later' if rp > want else 'a page early'}")
            else:
                how = f"sets {abs(rl.base - ln.base):.0f}pt {'lower' if rl.base > ln.base else 'higher'}"
            cause = ""
            if before is not None:
                bp, bl = before
                pm = self.o[bp]
                pics = [im for im in pm.images if bp == p and bl.base < im[1] < ln.top]
                if pics:
                    cause = "a picture"
                elif bl.role in ("head", "caption", "overview"):
                    cause = {"head": "a head", "caption": "a caption", "overview": "the Overview"}[bl.role]
                elif bl.x0 > _left_edge(pm) + 12:
                    cause = "an indented block (a quotation or a list)"
                else:
                    cause = "body text"
                after = f"after “{bl.text[:40]}” ({cause}{', p. ' + pm.folio if pm.folio and bp != p else ''})"
            else:
                after = "from the start"
            cap = getattr(self, "r_cap", None)
            if p in long_pages and cap is not None and ln.base > cap:
                after = f"on a page print runs {long_pages[p]:.0f}pt deeper than the rebuild can"
                cause = "a long page"
            elif p - 1 in long_pages and ln is min((l for l in self.o[p].lines if l.role not in ("note",)),
                                                  key=lambda l: l.base, default=None):
                after = f"print's page before runs {long_pages[p - 1]:.0f}pt long"
                cause = "a long page"
            out.append({"page": p, "folio": self.o[p].folio, "line": ln.text[:60], "how": how,
                        "after": after, "cause": cause})
        self.stats["drift"] = out

    def check_page_fill(self):
        """A page the rebuild leaves mostly empty."""
        for i, j in self.pair.items():
            if i == len(self.o) - 1 or j == len(self.r) - 1:
                continue
            o_body = [l for l in self.o[i].lines if l.role in ("body", "overview", "head", "caption")]
            r_body = [l for l in self.r[j].lines if l.role in ("body", "overview", "head", "caption")]
            o_n, r_n = len(o_body), len(r_body)
            o_pics = sum((b[3] - b[1]) for b in _blocks(self.o[i]))
            r_pics = sum((b[3] - b[1]) for b in _blocks(self.r[j]))
            o_ink = o_n * 13.2 + o_pics
            r_ink = r_n * 13.2 + r_pics
            if o_ink > 300 and r_ink < 0.5 * o_ink:
                self.add("page fill", "critical", i, f"page left mostly empty: {r_n} line(s) of text"
                         f"{' and pictures' if r_pics else ''} where print sets {o_n}", rpage=j,
                         rbox=_union([_box(l) for l in r_body]) if r_body else None)

    def check_line_breaks(self):
        """Lines that start on another word than print's, page by page."""
        r_line_starts = set()
        prev = None
        for i, (k, p, ln, w) in enumerate(self.rt):
            if ln is not prev:
                r_line_starts.add(i)
                prev = ln
        o_lines_first = {}
        prev = None
        for i, (k, p, ln, w) in enumerate(self.ot):
            if ln is not prev:
                if ln.role in ("body", "overview") and len(ln.words) >= 3:
                    o_lines_first[i] = (p, ln)
                prev = ln
        per_page = defaultdict(list)
        totals = Counter()
        for i, (p, ln) in o_lines_first.items():
            totals[p] += 1
            ri = self.o2r.get(i)
            if ri is not None and ri not in r_line_starts:
                per_page[p].append(ln)
        for p, lines in per_page.items():
            share = len(lines) / max(totals[p], 1)
            sev = "major" if share > 0.25 and len(lines) >= 3 else "minor"
            self.add("line breaks", sev, p, f"{len(lines)} of {totals[p]} lines break elsewhere than print "
                     f"(first: “{lines[0].text[:50]}”)", box=_box(lines[0]), rpage=self.pair.get(p))

    def check_indents(self):
        """Lines set in or out of where print sets them: first-line indents,
        block quotations, lists, a narrower measure."""
        r_line_starts = {}
        prev = None
        for i, (k, p, ln, w) in enumerate(self.rt):
            if ln is not prev:
                r_line_starts[i] = ln
                prev = ln
        caps = [(p, w) for p, pm in enumerate(self.r[:2]) for ln in pm.lines for w in ln.words if w.size >= 30]
        per_page = defaultdict(list)
        prev = None
        for i, (k, p, ln, w) in enumerate(self.ot):
            if ln is prev:
                continue
            prev = ln
            if ln.role not in ("body", "overview") or w is not ln.words[0]:
                continue
            ri = self.o2r.get(i)
            rl = r_line_starts.get(ri) if ri is not None else None
            if rl is None:
                continue
            rp = self.rt[ri][1]
            if any(cp == rp and 0 <= cw.base - rl.base < 40 for cp, cw in caps):
                continue                        # beside a drop cap
            o_left = _left_edge(self.o[p])
            r_left = _left_edge(self.r[rp])
            d = (rl.x0 - r_left) - (ln.x0 - o_left)
            if abs(d) >= 3:
                per_page[p].append((d, ln, rl, rp))
        for p, items in per_page.items():
            worst = max(items, key=lambda t: abs(t[0]))
            sev = "major" if abs(worst[0]) >= 8 else "minor"
            d, ln, rl, rp = worst
            self.add("indent", sev, p, f"{len(items)} line(s) start at another indent than print, up to "
                     f"{d:+.1f}pt: “{rl.text[:50]}”", box=_box(ln), rpage=rp, rbox=_box(rl))

    def check_lists(self):
        """A list item's marker missing or of another kind."""
        tok_of_word = {}
        for i, (k, p, ln, w) in enumerate(self.ot):
            tok_of_word[id(w)] = i
        for p, pm in enumerate(self.o):
            for ln in pm.lines:
                if len(ln.words) < 2 or ln.role not in ("body", "overview"):
                    continue
                kind = _marker_kind(ln.words[0].text)
                if not kind:
                    continue
                i = tok_of_word.get(id(ln.words[1]))
                ri = self.o2r.get(i) if i is not None else None
                if ri is None:
                    continue
                rl, rp = self.rt[ri][2], self.rt[ri][1]
                idx = next((n for n, w in enumerate(rl.words) if key(w.text) == self.rt[ri][0][:len(key(w.text))]
                            and w is self.rt[ri][3]), None)
                before = rl.words[idx - 1].text if idx else None
                r_kind = _marker_kind(before) if before else None
                if r_kind is None and idx == 0 and abs(rl.words[0].x0 - ln.words[1].x0) < 3:
                    continue                  # set where print sets it: a drawn marker (an open circle)
                if r_kind is None:
                    self.add("lists", "major", p, f"list marker “{ln.words[0].text}” missing before “{ln.words[1].text}”",
                             box=_box(ln), rpage=rp, rbox=_box(rl))
                elif r_kind != kind:
                    self.add("lists", "major", p, f"list marker “{before}”, print “{ln.words[0].text}”",
                             box=_box(ln), rpage=rp, rbox=_box(rl))

    def check_frame(self):
        """Text or pictures out past the text frame or into the margins."""
        r_of = self._r_line_of()
        for op, opm in enumerate(self.o):
            o_right = _right_edge(opm)
            for ol in opm.lines:
                got = r_of.get(id(ol))
                if not got or ol.role not in ("body", "overview", "head", "caption", "note"):
                    continue
                rp, rl = got
                r_right = _right_edge(self.r[rp])
                if rl.visible and rl.x1 > max(r_right, rl.x0) + 4 and rl.x1 > ol.x1 + 4 + (r_right - o_right):
                    self.add("frame", "major", op, f"text runs {rl.x1 - r_right:.1f}pt past the measure: “{rl.text[:50]}”",
                             box=_box(ol), rpage=rp, rbox=_box(rl))
        for j, pm in enumerate(self.r):
            i = self.rpair.get(j, 0)
            o_furn = {key(l.text) for l in self.o[i].furniture} if i < len(self.o) else set()
            for ln in pm.furniture:
                if len(key(ln.text)) > 25 and key(ln.text) not in o_furn and ln.visible and ln.size >= 9.5:
                    self.add("frame", "critical", i, f"text runs into the margin: “{ln.text[:60]}”", rpage=j, rbox=_box(ln))
            for b in pm.images:
                if b[0] < -1 or b[2] > pm.width + 1 or b[3] > pm.height + 1:
                    self.add("frame", "major", i, "picture runs off the page", rpage=j, rbox=b)

    def check_collisions(self):
        """Visible words printed over one another."""
        for j, pm in enumerate(self.r):
            words = [w for ln in pm.lines for w in ln.words if w.visible and w.size < 30]
            words.sort(key=lambda w: w.x0)
            hits = []
            for a_i, a in enumerate(words):
                for b in words[a_i + 1:]:
                    if b.x0 >= a.x1:
                        break
                    ov = _overlap(_wbox(a), _wbox(b))
                    if ov > 0.25 and abs(a.base - b.base) > 0.3 or (ov > 0.25 and a.x1 - b.x0 > 1.5):
                        hits.append((a, b))
            if not hits:
                continue
            i = self.rpair.get(j, 0)
            o_pairs = set()
            if i < len(self.o):
                ow = sorted([w for ln in self.o[i].lines for w in ln.words], key=lambda w: w.x0)
                for a_i, a in enumerate(ow):
                    for b in ow[a_i + 1:]:
                        if b.x0 >= a.x1:
                            break
                        if _overlap(_wbox(a), _wbox(b)) > 0.25:
                            o_pairs.add((key(a.text), key(b.text)))
            hits = [(a, b) for a, b in hits if (key(a.text), key(b.text)) not in o_pairs]
            if hits:
                a, b = hits[0]
                self.add("collision", "critical", i, f"{len(hits)} place(s) where text prints over text: "
                         f"“{a.text}” over “{b.text}”", rpage=j, rbox=_union([_wbox(a), _wbox(b)]))

    # ===================== type =====================

    def _matched_words(self, roles=("body", "overview", "caption", "note")):
        for oi, ri in self.o2r.items():
            ok, op, ol, ow = self.ot[oi]
            rk, rp, rl, rw = self.rt[ri]
            if ol.role in roles and rl.role in roles and rw.visible:
                yield op, ow, rp, rw, ol, rl

    def check_emphasis(self):
        """Words that lose or gain italic or bold."""
        per_page = defaultdict(lambda: {"lost": [], "gained": [], "bold": []})
        for op, ow, rp, rw, ol, rl in self._matched_words():
            if ow.italic and not rw.italic:
                per_page[(op, rp)]["lost"].append(ow.text)
            elif rw.italic and not ow.italic:
                per_page[(op, rp)]["gained"].append(rw.text)
            if ow.bold != rw.bold:
                per_page[(op, rp)]["bold"].append(rw.text)
        for (op, rp), d in per_page.items():
            parts = []
            if d["lost"]:
                parts.append(f"{len(d['lost'])} word(s) lose their italic (“{' '.join(d['lost'][:6])}”)")
            if d["gained"]:
                parts.append(f"{len(d['gained'])} word(s) set in italic print has roman (“{' '.join(d['gained'][:6])}”)")
            if d["bold"]:
                parts.append(f"{len(d['bold'])} word(s) differ in weight (“{' '.join(d['bold'][:6])}”)")
            n = len(d["lost"]) + len(d["gained"]) + len(d["bold"])
            if parts:
                self.add("emphasis", "major" if n >= 2 else "minor", op, "; ".join(parts), rpage=rp)

    def check_fonts(self):
        """Words set in another face than print's, and glyphs a face lacks."""
        pairs = Counter()
        examples = {}
        for op, ow, rp, rw, ol, rl in self._matched_words(("body", "overview", "note", "caption", "head")):
            if ow.family != rw.family:
                pairs[(ow.family, rw.family)] += 1
                examples.setdefault((ow.family, rw.family), (op, rp, rw.text))
        for (of, rf), n in pairs.items():
            if n >= 3:
                op, rp, ex = examples[(of, rf)]
                self.add("fonts", "major", op, f"{n} word(s) set in {rf} where print uses {of} (e.g. “{ex}”)", rpage=rp)
        known = {w.family for pm in self.o for ln in pm.lines + pm.furniture for w in ln.words}
        known |= {"AGaramond", "Minion", "Lora", "GillSansNova", "Inter"}
        strange = Counter()
        where = {}
        for j, pm in enumerate(self.r):
            for ln in pm.lines:
                for w in ln.words:
                    if not w.visible:
                        continue
                    if w.family not in known:
                        strange[w.family] += 1
                        where.setdefault(w.family, (j, w.text))
                    if any(c in w.text for c in "\ufffd\u25a1\u0000"):
                        self.add("glyphs", "critical", self.rpair.get(j, 0), f"a glyph the face does not have: “{w.text}”",
                                 rpage=j, rbox=_wbox(w))
        for fam, n in strange.items():
            j, ex = where[fam]
            self.add("fonts", "major", self.rpair.get(j, 0), f"{n} word(s) set in a fallback face, {fam} (e.g. “{ex}”)", rpage=j)

    def check_color(self):
        """Text in another colour than print's, either way: colour the
        rebuild adds, and colour print has that the rebuild loses (a
        revision's orange deletions and blue insertions set in black read as
        one text). Coloured text too faint to read is an accessibility
        finding whatever print did."""
        per_page, lost = defaultdict(list), defaultdict(list)
        for op, ow, rp, rw, ol, rl in self._matched_words(("body", "overview", "caption", "note", "head")):
            if _dark(ow.color) and not _dark(rw.color):
                per_page[(op, rp)].append(rw)
            elif not _dark(ow.color) and _dark(rw.color):
                lost[(op, rp)].append((ow, rw))
        for (op, rp), ws in per_page.items():
            self.add("color", "major", op, f"{len(ws)} word(s) printed in colour #{ws[0].color:06x} where print is black "
                     f"(“{' '.join(w.text for w in ws[:6])}”)", rpage=rp, rbox=_wbox(ws[0]))
        for (op, rp), pairs in lost.items():
            cols = Counter(f"#{ow.color:06x}" for ow, rw in pairs)
            self.add("color", "major", op, f"{len(pairs)} word(s) black where print sets them in colour "
                     f"({', '.join(c for c, _ in cols.most_common(3))}): “{' '.join(rw.text for ow, rw in pairs[:6])}”",
                     box=_wbox(pairs[0][0]), rpage=rp, rbox=_wbox(pairs[0][1]))
        faint = defaultdict(list)
        for j, pm in enumerate(self.r):
            for ln in pm.lines:
                for w in ln.words:
                    if w.visible and not _dark(w.color) and _contrast(w.color) < (3.0 if w.size >= 18 or (w.bold and w.size >= 14) else 4.5):
                        faint[j].append(w)
        for j, ws in faint.items():
            self.add("contrast", "major", self.rpair.get(j, 0),
                     f"{len(ws)} word(s) in #{ws[0].color:06x}, contrast {_contrast(ws[0].color):.1f}:1 on white, "
                     f"under WCAG's 4.5:1 (“{' '.join(w.text for w in ws[:6])}”)", rpage=j, rbox=_wbox(ws[0]))

    def check_decoration(self):
        """Strike-through and underline print draws that the rebuild loses
        (the rebuild's own extra strikes are check_strikes')."""
        o_dec = [_decorations(pm) for pm in self.o]
        r_dec = [_decorations(pm) for pm in self.r]
        lost = defaultdict(list)
        for op, ow, rp, rw, ol, rl in self._matched_words(("body", "overview", "caption", "note", "head")):
            for kind in o_dec[op].get(id(ow), ()):
                if kind not in r_dec[rp].get(id(rw), ()):
                    lost[(op, rp, kind)].append((ow, rw))
        for (op, rp, kind), pairs in lost.items():
            self.add("decoration", "major", op, f"{len(pairs)} word(s) print sets {'struck through' if kind == 'strike' else 'underlined'} "
                     f"lose it: “{' '.join(rw.text for ow, rw in pairs[:6])}”",
                     box=_wbox(pairs[0][0]), rpage=rp, rbox=_wbox(pairs[0][1]))

    def check_sizes(self):
        """Words set at another size than print's."""
        per_page = defaultdict(list)
        for op, ow, rp, rw, ol, rl in self._matched_words(("body", "overview", "caption", "note")):
            if abs(ow.size - rw.size) > 0.6 and len(ow.text) > 1:
                per_page[(op, rp)].append((ow, rw))
        for (op, rp), ws in per_page.items():
            if len(ws) >= 3:
                ow, rw = ws[0]
                self.add("size", "major", op, f"{len(ws)} word(s) at another size than print, e.g. “{rw.text}” "
                         f"{rw.size:g}pt, print {ow.size:g}pt", rpage=rp, rbox=_wbox(rw))

    # ===================== pictures =====================

    def check_picture_presence(self):
        """Pictures and tables print has that the rebuild lacks, and the reverse."""
        o_total = sum(len(_blocks(pm)) for pm in self.o)
        r_total = sum(len(_blocks(pm)) for pm in self.r)
        if o_total != r_total:
            self.add("picture", "major", 0, f"{r_total} picture(s) and table(s) in the rebuild, print {o_total}")
        for i, j in self.pair.items():
            ob, rb = _blocks(self.o[i]), list(_blocks(self.r[j]))
            for b in ob:
                # (or inside one: a picture in a table the rebuild holds whole)
                near = [r for r in rb if (abs(r[1] - b[1]) < 150 and abs(r[0] - b[0]) < 60)
                        or _overlap(b, r) > 0.9]
                if near:
                    rb.remove(min(near, key=lambda r: abs(r[1] - b[1])))
                else:
                    elsewhere = [q for q, pm in enumerate(self.r) if any(abs((r[2] - r[0]) - (b[2] - b[0])) < 6 and
                                                                     abs((r[3] - r[1]) - (b[3] - b[1])) < 6 for r in _blocks(pm))]
                    sev = "major" if elsewhere else "critical"
                    note = f" (a picture of its size is on rebuild page {elsewhere[0] + 1})" if elsewhere else ""
                    self.add("picture", sev, i, f"picture or table not on this page{note}", box=b, rpage=j)

    def check_picture_content(self):
        """A picture or held table whose content differs from print's: cropped,
        scaled, flipped or another picture."""
        import numpy as np
        for i, j in self.pair.items():
            rb = list(_blocks(self.r[j]))
            for b in _blocks(self.o[i]):
                cand = [r for r in rb if abs(r[1] - b[1]) < 150 and abs(r[0] - b[0]) < 60
                        and abs((r[2] - r[0]) - (b[2] - b[0])) < 0.5 * (b[2] - b[0])]
                if not cand:
                    continue
                r = min(cand, key=lambda r: abs(r[1] - b[1]))
                rb.remove(r)
                a = _render_region(self.o_doc, self.o[i], b)
                c = _render_region(self.r_doc, self.r[j], r)
                if a is None or c is None:
                    continue
                sim = _similarity(a, c, np)
                if sim < 0.82:
                    self.add("picture", "major", i, f"picture or table differs from print's (similarity {sim:.2f}): "
                             "cropped, scaled, or another picture", box=b, rpage=j, rbox=r)

    def check_resolution(self):
        """Pictures embedded at a resolution that prints soft."""
        for j, pm in enumerate(self.r):
            for box, pw, ph in pm.pictures:
                wpt = box[2] - box[0]
                if wpt <= 0 or not pw:
                    continue
                dpi = pw / (wpt / 72.0)
                if dpi < 150:
                    self.add("resolution", "minor" if dpi >= 100 else "major", self.rpair.get(j, 0),
                             f"picture at {dpi:.0f} dpi", rpage=j, rbox=box)

    # ===================== notes =====================

    def check_notes(self):
        """Footnotes on another page than print's, or missing."""
        def entries(pages):
            out = {}
            for p, pm in enumerate(pages):
                for ln in pm.lines:
                    if ln.role == "note" and ln.words and re.fullmatch(r"\d{1,3}\.?|\*", ln.words[0].text):
                        out.setdefault(ln.words[0].text.rstrip("."), p)
            return out
        o_e, r_e = entries(self.o), entries(self.r)
        for n, p in o_e.items():
            if n not in r_e:
                self.add("notes", "major", p, f"note {n} not found in the rebuild's notes", rpage=self.pair.get(p))
            elif self.pair.get(p) != r_e[n]:
                self.add("notes", "major", p, f"note {n} set on rebuild page {r_e[n] + 1}, not with print's page",
                         rpage=r_e[n])

    # ===================== furniture =====================

    def check_running_heads(self):
        for i, j in self.pair.items():
            if i == 0:
                continue
            o_h = [l for l in self.o[i].furniture if l.base < FURNITURE_TOP and not re.fullmatch(r"\d+", l.text.strip())]
            r_h = [l for l in self.r[j].furniture if l.base < FURNITURE_TOP and not re.fullmatch(r"\d+", l.text.strip())]
            ot = key(" ".join(w.text for l in o_h for w in l.words if not re.fullmatch(r"\d+", w.text)))
            rt = key(" ".join(w.text for l in r_h for w in l.words if not re.fullmatch(r"\d+", w.text)))
            if ot and not rt:
                self.add("running head", "major", i, "running head missing", rpage=j)
            elif ot and rt and ot != rt:
                self.add("running head", "major", i, f"running head reads “{' '.join(l.text for l in r_h)}”, "
                         f"print “{' '.join(l.text for l in o_h)}”", rpage=j)
            elif ot and rt:
                ox = min(w.x0 for l in o_h for w in l.words if not re.fullmatch(r"\d+", w.text))
                rx = min(w.x0 for l in r_h for w in l.words if not re.fullmatch(r"\d+", w.text))
                if abs(ox - rx) > 3:
                    self.add("running head", "minor", i, f"running head set {rx - ox:+.1f}pt across", rpage=j)

    def check_tab(self):
        for i, j in self.pair.items():
            ot, rt = key(self.o[i].tab), key(self.r[j].tab)
            if ot and not rt:
                self.add("margin tab", "major", i, "margin tab missing", rpage=j)
            elif ot and rt and sorted(ot) != sorted(rt):
                self.add("margin tab", "major", i, f"margin tab reads “{self.r[j].tab}”, print “{self.o[i].tab}”", rpage=j)

    # ===================== accessibility =====================

    def check_text_layer(self):
        """Words a screen reader or a search gets that print does not have:
        letters out of order, words run together, glyphs mapped to the wrong
        characters."""
        o_words = []
        for pm in self.o:
            o_words += [w[4] for w in self.o_doc[pm.index].get_text("words")]
        o_vocab = {key(t) for t in o_words}
        o_vocab |= {k for k, *_ in self.ot}
        o_vocab |= {key(part) for t in o_words for part in re.split(r"[-\u2010\u2013\u2014/]", t)}
        o_pairs = {key(a) + key(b) for a, b in zip(o_words, o_words[1:])}
        odd, glued = Counter(), Counter()
        where = {}
        for j in range(len(self.r)):
            page = self.r_doc[self.r[j].index]
            prev = ""
            tiny = [fitz.Rect(b["bbox"]) for b in page.get_text("dict")["blocks"] for l in b.get("lines", [])
                    for sp in l["spans"] if sp["size"] < 2.5]
            for w in page.get_text("words"):
                t, k = w[4], key(w[4])
                if tiny and any(r.contains(fitz.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2)) for r in tiny):
                    continue                  # a long description hidden in print
                after_hyphen = prev.endswith(("-", "\u00ad"))
                prev = t
                if (len(k) < 4 or not k.isalpha() or k in o_vocab or t.endswith(("-", "\u00ad")) or after_hyphen
                        or re.search(r"https?:|www\.|\.(org|com|edu|net)|@", t) or len(k) > 24):
                    continue
                # words a dash joins ("for—studying") read as two words, as
                # print's "for— studying" does: not run together
                parts = [key(x) for x in re.split(r"[–—/]", t)]
                if len(parts) > 1 and all(not x or x in o_vocab for x in parts):
                    continue
                if k in o_pairs:
                    glued[k] += 1
                else:
                    odd[k] += 1
                where.setdefault(k, j)
        if glued:
            ex = list(glued)[:8]
            self.add("text layer", "critical" if len(glued) >= 3 else "major", self.rpair.get(where[ex[0]], 0),
                     f"{len(glued)} word(s) run together in the text a screen reader gets: " + ", ".join(ex),
                     rpage=where[ex[0]])
        if len(odd) >= 3:
            ex = list(odd)[:10]
            self.add("text layer", "major", self.rpair.get(where[ex[0]], 0),
                     f"{len(odd)} word(s) in the text layer print does not have: " + ", ".join(ex), rpage=where[ex[0]])
        # markup that reached the page: a Typst call the source did not
        # close, a Pandoc attribute or link the filter did not take
        o_text = "\n".join(self.o_doc[pm.index].get_text() for pm in self.o)
        for j in range(len(self.r)):
            text = self.r_doc[self.r[j].index].get_text()
            for m in _LEAK.finditer(text):
                if m.group(0) in o_text:
                    continue
                ctx = text[max(0, m.start() - 20):m.end() + 20].replace("\n", " ")
                self.add("text layer", "critical", self.rpair.get(j, 0),
                         f"markup leaks into the text a reader sees and hears: “{ctx.strip()}”", rpage=j)
                break

    def check_tags(self):
        """The rebuild's tagged structure: headings, figures, tables, lists,
        language and title."""
        if not self.r_path:
            return
        try:
            import pikepdf
        except ImportError:
            return
        try:
            pdf = pikepdf.open(self.r_path)
        except Exception as exc:
            self.add("tags", "major", 0, f"could not read the tags: {exc!r}")
            return
        root = pdf.Root
        if not str(root.get("/Lang", "")).strip():
            self.add("metadata", "major", 0, "no document language")
        title = str(pdf.docinfo.get("/Title", "")).strip()
        if not title:
            self.add("metadata", "major", 0, "no document title")
        vp = root.get("/ViewerPreferences")
        if vp is None or not bool(vp.get("/DisplayDocTitle", False)):
            self.add("metadata", "minor", 0, "the viewer shows the file name, not the title")
        if "/StructTreeRoot" not in root:
            self.add("tags", "critical", 0, "the PDF is not tagged")
            return
        counts = Counter()
        figures, tables = [], []

        def walk(node, depth=0):
            if depth > 200:
                return
            if isinstance(node, pikepdf.Array):
                for k in node:
                    walk(k, depth + 1)
                return
            if not isinstance(node, pikepdf.Dictionary):
                return
            st = node.get("/S")
            if st is not None:
                name = str(st)
                counts[name] += 1
                if name == "/Figure":
                    figures.append(node)
                elif name == "/Table":
                    tables.append(node)
            k = node.get("/K")
            if k is not None:
                walk(k, depth + 1)
        walk(root.StructTreeRoot.get("/K"))
        heads = [n for n in counts if re.fullmatch(r"/H\d", n)]
        n_h = sum(counts[h] for h in heads)
        # the structure a reader navigates by, counted for run-to-run parity:
        # a fidelity fix should never change it by accident
        self.stats["structure"] = {
            "H": n_h, **{h[1:]: counts[h] for h in heads}, "L": counts["/L"], "LI": counts["/LI"],
            "Table": counts["/Table"], "Figure": counts["/Figure"], "Caption": counts["/Caption"],
            "Note": counts["/Note"] + counts["/FENote"], "BlockQuote": counts["/BlockQuote"]}
        visual = 0
        for pm in self.r:
            prev = None
            for l in pm.lines:
                if (l.role in ("head", "title") and not key(l.text).startswith("overv")
                        and not (prev is not None and prev.role == l.role and l.base - prev.base < 30)):
                    visual += 1
                prev = l
        if visual and n_h < visual - 1:
            self.add("tags", "major", 0, f"{n_h} heading tag(s) for {visual} heads on the page")
        o_styles = {(round(l.size), all(w.bold for w in l.words), all(w.italic for w in l.words))
                    for pm in self.o for l in pm.lines if l.role == "head"}
        if len(o_styles) >= 2 and len(heads) == 1 and n_h > 2:
            self.add("tags", "major", 0, f"every head tagged {heads[0][1:]}, though print sets {len(o_styles)} "
                     "kinds of head: the outline a screen reader gives is flat")
        levels = sorted(int(h[2:]) for h in heads)
        if levels and any(b - a > 1 for a, b in zip(levels, levels[1:])):
            self.add("tags", "minor", 0, "heading levels skip: " + ", ".join(f"H{l}" for l in levels))
        bad_alt = []
        for f in figures:
            alt = str(f.get("/Alt", "")).strip()
            if len(alt) < 10 or re.fullmatch(r"(image|figure|picture|graphic|photo)\s*\d*|.*\.(png|jpe?g|gif|tiff?)", alt, re.I):
                bad_alt.append(alt or "(none)")
        if bad_alt:
            self.add("tags", "critical", 0, f"{len(bad_alt)} figure(s) without a real description: "
                     + ", ".join(f"“{a[:30]}”" for a in bad_alt[:5]))

        def has(node, name, depth=0):
            if depth > 60:
                return False
            if isinstance(node, pikepdf.Array):
                return any(has(k, name, depth + 1) for k in node)
            if not isinstance(node, pikepdf.Dictionary):
                return False
            if str(node.get("/S", "")) == name:
                return True
            k = node.get("/K")
            return has(k, name, depth + 1) if k is not None else False
        no_th = sum(1 for t in tables if not has(t.get("/K"), "/TH"))
        if no_th:
            self.add("tags", "major", 0, f"{no_th} table(s) with no header cells tagged")
        o_items = sum(1 for pm in self.o for ln in pm.lines if ln.words and _marker_kind(ln.words[0].text))
        if o_items >= 2 and counts["/LI"] == 0:
            self.add("tags", "major", 0, f"print has {o_items} list items; none is tagged as one")
        o_notes = sum(1 for pm in self.o for ln in pm.lines if ln.role == "note" and ln.words
                      and re.fullmatch(r"\d{1,3}\.?", ln.words[0].text))
        if o_notes and counts["/Note"] + counts["/FENote"] == 0:
            self.add("tags", "minor", 0, f"print has {o_notes} note(s); none is tagged as a note")
        links = 0
        for page in pdf.pages:
            for a in page.get("/Annots", []) or []:
                if str(a.get("/Subtype", "")) == "/Link":
                    links += 1
        if links and counts["/Link"] < links:
            self.add("tags", "minor", 0, f"{links} link(s) on the page, {counts['/Link']} tagged")

    # ===================== the Markdown against print =====================

    def _find_keys(self, keys: list, start: int = 0) -> Optional[int]:
        """Index in print's tokens where `keys` begin, at or after `start`."""
        ok = [t[0] for t in self.ot]
        n = min(4, len(keys))
        if not n:
            return None
        for i in range(start, len(ok) - n + 1):
            if ok[i:i + n] == keys[:n]:
                return i
        return None

    def check_ingest(self):
        """What the Markdown says against what print shows, where a rule
        made from the text alone has gone wrong before:

        - a list item that runs past where print ends it: print sets a line
          of it out at the paragraph indent or the margin, as a paragraph's
          first line (the item swallowed it at ingest);
        - a paragraph that ends mid-sentence and goes on in a quotation: a
          hung paragraph (a dialogue turn, a transcript) read as a paragraph
          and a quotation;
        - one caption that holds two figures' labels, where print sets two.
        """
        if not self.md:
            return
        blocks = _md_blocks(self.md)
        lead = self._lead()
        at = 0
        hung_items = []
        for kind, text in blocks:
            keys = [k for k in (key(w) for w in _md_words(text)) if k]
            if kind != "item" or len(keys) < 6:
                continue
            i = self._find_keys(keys, at)
            if i is None:
                continue
            at = i + 1
            # the item's first word starts its print line, after a marker
            # if any: its opening words found mid-line are another
            # sentence's ("What have you learned" asked twice in a list)
            ln0, w0 = self.ot[i][2], self.ot[i][3]
            lead_words = [w for w in ln0.words if w.x1 <= w0.x0 + 0.1]
            if any(not _marker_kind(w.text) for w in lead_words):
                continue
            span = self.ot[i:i + len(keys)]
            lines = []
            for k, p, ln, w in span:
                if not lines or lines[-1][1] is not ln:
                    lines.append((p, ln))
            first_p, first = lines[0]
            words = first.words
            # the item's text indent: its first word after the marker
            text_x = words[1].x0 if len(words) > 1 and _marker_kind(words[0].text) else first.x0
            # a line out from the item's text is a paragraph's when it sits
            # at the paragraph indent, or at the margin after lines the item
            # hung; a list that runs its lines back to the margin is not one
            hung = False
            for n, (p, ln) in enumerate(lines[1:], 1):
                if ln.role not in ("body",) or _marker_kind(ln.words[0].text):
                    break                    # another item: not this check's
                left = _left_edge(self.o[p])
                if abs(ln.x0 - text_x) <= 2:
                    hung = True
                    continue
                if not (ln.x0 < text_x - 2 and (ln.x0 - left > 5 or hung)):
                    continue
                # shaped as a paragraph's first line: it opens a sentence,
                # after one that ended or above lines set further out
                prev = lines[n - 1][1]
                nxt = next((l for l in self.o[p].lines if l.base > ln.base + 1 and l.role == "body"), None)
                ended = re.search(r"[.?!:;)\]”\"’']$", prev.text)
                # the line below sits further out as a paragraph's body, not
                # as the list's next item (print runs "b."'s wrap back under
                # its letter, and "2." follows further out)
                body_out = (nxt is not None and nxt.x0 <= ln.x0 - 8
                            and not _marker_kind(nxt.words[0].text))
                if re.match(r"[A-Z“\"‘'(0-9]", ln.text) and (ended or body_out):
                    hung_items.append((p, ln, text, text_x))
                break
        for p, ln, text, text_x in hung_items[:6]:
            self.add("ingest", "major", p,
                     f"print ends the list item “{text[:40]}” before “{ln.text[:40]}”, which it sets "
                     f"{text_x - ln.x0:.0f}pt out from the item's text, as a paragraph; the Markdown keeps it in the item",
                     box=_box(ln))
        for (k1, t1), (k2, t2) in zip(blocks, blocks[1:]):
            if (k1 == "para" and k2 == "quote" and not re.search(r"[.?!:;)\]”\"’'*_—-]\s*$", t1)
                    and re.match(r"[a-z]", t2.lstrip("> *_“\"'"))):
                # a quotation set into a sentence ("as Handa puts it, > ...")
                # has print's space round it; a hung paragraph's lines follow
                # its first line at the text's own leading
                i = self._find_keys([k for k in (key(w) for w in _md_words(t2)) if k])
                if i is None or i == 0:
                    continue
                (_, page, q, _), (_, pp, before, _) = self.ot[i], self.ot[i - 1]
                if pp != page or q is before or q.base - before.base > 1.15 * lead:
                    continue
                self.add("ingest", "major", page,
                         f"a paragraph that ends mid-sentence (“…{t1[-40:]}”) goes on in a quotation "
                         f"(“{t2[:40]}…”): a hung paragraph, a dialogue turn or a transcript's, read as two blocks")
        # a caption's label: "Fig. 1." or "Figs. 2–6:" and a capital after
        # it, not a reference in running text ("see fig. 1")
        label = re.compile(r"\b(?:Fig(?:ure)?s?|Table)\.?\s+(\d+(?:[-–]+\d+)?)[.:]\s+(?=[A-Z“\"])")
        for kind, text in blocks:
            if kind not in ("para", "figure"):
                continue
            found = list(label.finditer(text))
            if len({m.group(1) for m in found}) < 2:
                continue
            first = found[0]
            second = next(m for m in found if m.group(1) != first.group(1))
            i = self._find_keys([k for k in (key(w) for w in _md_words(text[second.start():])) if k])
            j = self._find_keys([k for k in (key(w) for w in _md_words(text[first.start():])) if k])
            if i is None or j is None:
                continue
            (_, p2, l2, _), (_, p1, l1, _) = self.ot[i], self.ot[j]
            # print starts the second label on a line of its own, apart from the first
            if self.ot[i][3] is l2.words[0] and (p2 != p1 or l2.base - l1.base > 1.6 * lead):
                self.add("ingest", "major", p2,
                         f"one caption in the Markdown holds two: print sets “{l2.text[:40]}” apart from "
                         f"“{l1.text[:40]}”", box=_box(l2))

    # ===================== catch-all =====================

    def check_visual(self):
        """Places where the two pages' ink differs that no other check named:
        compared tile by tile on pages that start where print's do."""
        import numpy as np
        flagged_pages = {f.page for f in self.findings if f.check == "page start"}
        for i, j in self.pair.items():
            if i in flagged_pages:
                continue
            a = _ink(self.o_doc, self.o[i], np)
            b = _ink(self.r_doc, self.r[j], np)
            if a is None or b is None:
                continue
            h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
            a, b = a[:h, :w], b[:h, :w]
            da, db = _dilate(a, np), _dilate(b, np)
            miss = (a & ~db) | (b & ~da)
            tile = 24
            regions = []
            for y in range(0, h - tile + 1, tile):
                for x in range(0, w - tile + 1, tile):
                    m = miss[y:y + tile, x:x + tile].sum()
                    ink = max(a[y:y + tile, x:x + tile].sum(), b[y:y + tile, x:x + tile].sum(), 30)
                    if m > 60 and m / ink > 0.45:
                        regions.append((x, y, x + tile, y + tile, int(m)))
            if not regions:
                continue
            merged = _merge_tiles(regions)
            known = [f.box or f.rbox for f in self.findings if f.page == i and (f.box or f.rbox)]
            known += _blocks(self.o[i]) + _blocks(self.r[j])
            for (x0, y0, x1, y1, m) in sorted(merged, key=lambda r: -r[4])[:3]:
                box = (x0, y0, x1, y1)
                if any(_overlap(box, k) > 0.2 or _overlap(k, box) > 0.2 for k in known):
                    continue
                if (x1 - x0) * (y1 - y0) < 24 * 48 or m < 300:
                    continue
                self.add("visual", "major", i, f"the pages' ink differs here ({m} px) and no other check names it",
                         box=box, rpage=j, rbox=box)


# ---------- helpers ----------

def _right_edge(pm: PageModel) -> float:
    """The measure's right edge: the widest edge three or more lines share
    (a block quotation's justified lines share a narrower one, and on a page
    of quotation they outnumber the body's)."""
    xs = Counter(round(l.x1) for l in pm.lines if l.role in ("body", "overview"))
    common = [x for x, n in xs.items() if n >= 3]
    return max(common) if common else (max(xs) if xs else 373.5)


def _align(ln: Line, left: float, right: float) -> str:
    mid = (ln.x0 + ln.x1) / 2
    if abs(mid - (left + right) / 2) < 3 and ln.x0 > left + 8 and ln.x1 < right - 8:
        return "centred"
    if abs(ln.x1 - right) < 2 and ln.x0 > left + 30:
        return "flush right"
    if abs(ln.x0 - left) < 2:
        return "flush left"
    return "other"


def _block_kind(b: Line, a: Line) -> str:
    if b.role == "head":
        return "before a head"
    if a.role == "head":
        return "after a head"
    if b.words and b.words[0].italic and not a.words[0].italic:
        return "before an italic block (a quotation?)"
    if a.words and a.words[0].italic and not b.words[0].italic:
        return "after an italic block (a quotation?)"
    if b.x0 - a.x0 > 15:
        return "before an indented block (a quotation or list?)"
    if a.x0 - b.x0 > 15:
        return "after an indented block (a quotation or list?)"
    return "between lines"


def _left_edge(pm: PageModel) -> float:
    xs = Counter(round(l.x0) for l in pm.lines if l.role in ("body", "overview"))
    return min(xs, key=lambda x: (-xs[x], x)) if xs else 58.5


_BULLET = re.compile(r"^[•●○◦▪■□–—\-\uf0b7\uf0a7\uf0d8{o]$")


def _marker_kind(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    t = text.strip()
    if _BULLET.match(t):
        return "bullet"
    if re.fullmatch(r"\(?\d{1,2}[.)]", t):
        return "number"
    if re.fullmatch(r"\(?[ivx]{1,4}[.)]", t):
        return "roman"
    if re.fullmatch(r"\(?[a-zA-Z][.)]", t):
        return "letter"
    return None


def _dark(color: int) -> bool:
    r, g, b = (color >> 16) & 255, (color >> 8) & 255, color & 255
    return max(r, g, b) < 90


_LEAK = re.compile(r"#(?:lockbreak|[a-z][a-z-]*\()|lockbreak|\]\(|\{[#.][a-z]|\[\^|<!--|```|\\[a-z]+\{")


def _contrast(color: int, ground: int = 0xFFFFFF) -> float:
    """WCAG contrast ratio of a text colour on a ground."""
    def lum(c):
        out = []
        for v in ((c >> 16) & 255, (c >> 8) & 255, c & 255):
            v /= 255
            out.append(v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4)
        return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]
    a, b = sorted((lum(color), lum(ground)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def _decorations(pm: PageModel) -> dict:
    """id(word) -> {"strike", "underline"} for the words a rule runs
    through or under."""
    out: dict = {}
    for rule in pm.rules:
        for ln in pm.lines:
            if not (ln.top - 1 <= rule.y <= ln.base + 4):
                continue
            for w in ln.words:
                if min(w.x1, rule.x1) - max(w.x0, rule.x0) < 0.6 * (w.x1 - w.x0):
                    continue
                h = w.bottom - w.top
                if w.top + 0.3 * h < rule.y < w.bottom - 0.2 * h and rule.y < w.base - 0.5:
                    out.setdefault(id(w), set()).add("strike")
                elif w.base - 0.5 <= rule.y <= w.base + 3.5:
                    out.setdefault(id(w), set()).add("underline")
    return out


def _render_region(doc, pm: PageModel, box: tuple):
    try:
        page = doc[pm.index]
        clip = fitz.Rect(box[0] + pm.dx, box[1] + pm.dy, box[2] + pm.dx, box[3] + pm.dy)
        if clip.width < 4 or clip.height < 4:
            return None
        pix = page.get_pixmap(dpi=48, colorspace=fitz.csGRAY, clip=clip)
        from PIL import Image
        return Image.frombytes("L", (pix.width, pix.height), pix.samples)
    except Exception:
        return None


def _similarity(a, b, np) -> float:
    """1 minus the mean difference of two greyscale renders brought to one size."""
    b = b.resize(a.size)
    x = np.asarray(a, dtype=float) / 255.0
    y = np.asarray(b, dtype=float) / 255.0
    return 1.0 - float(np.abs(x - y).mean()) * 3.0


def _ink(doc, pm: PageModel, np):
    try:
        page = doc[pm.index]
        clip = fitz.Rect(pm.dx, pm.dy, pm.dx + pm.width, pm.dy + pm.height)
        pix = page.get_pixmap(dpi=72, colorspace=fitz.csGRAY, clip=clip)
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
        return arr < 160
    except Exception:
        return None


def _dilate(a, np):
    out = a.copy()
    out[1:, :] |= a[:-1, :]
    out[:-1, :] |= a[1:, :]
    out[:, 1:] |= a[:, :-1]
    out[:, :-1] |= a[:, 1:]
    return out


def _merge_tiles(tiles: list) -> list:
    """Adjacent flagged tiles joined into regions (x0, y0, x1, y1, pixels)."""
    regions = []
    for t in tiles:
        for r in regions:
            if t[0] <= r[2] and t[2] >= r[0] and t[1] <= r[3] and t[3] >= r[1]:
                r[0], r[1], r[2], r[3] = min(r[0], t[0]), min(r[1], t[1]), max(r[2], t[2]), max(r[3], t[3])
                r[4] += t[4]
                break
        else:
            regions.append(list(t))
    return [tuple(r) for r in regions]


def _box(ln: Line) -> tuple:
    return (ln.x0, ln.top, ln.x1, ln.bottom)


def _wbox(w: Word) -> tuple:
    return (w.x0, w.top, w.x1, w.bottom)


def _union(boxes: list) -> Optional[tuple]:
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _overlap(a: tuple, b: tuple) -> float:
    """Share of box `a` inside box `b`."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    area = max((a[2] - a[0]) * (a[3] - a[1]), 1e-6)
    return w * h / area


def _visible_width(ln: Line) -> float:
    ws = [w for w in ln.words if w.visible]
    return (ws[-1].x1 - ws[0].x0) if ws else 0.0


def _strike_fraction(pix, rule: Rule) -> float:
    """Share of a rule's length with ink just above and just below it: a rule
    through a line of type has glyphs on both sides; one between lines has
    white on both."""
    s = pix.width / 432.0 if pix.width else 2.0
    w, h = pix.width, pix.height
    samples = pix.samples
    y = rule.y * s
    above = (int(y - 2.2 * s), int(y - 0.8 * s))
    below = (int(y + 0.8 * s), int(y + 2.2 * s))
    x0, x1 = max(0, int(rule.x0 * s)), min(w - 1, int(rule.x1 * s))
    if x1 - x0 < 4 or above[0] < 0 or below[1] >= h:
        return 0.0
    hits = 0
    for x in range(x0, x1 + 1):
        a = any(samples[yy * w + x] < 150 for yy in range(above[0], above[1] + 1))
        b = any(samples[yy * w + x] < 150 for yy in range(below[0], below[1] + 1))
        hits += a and b
    return hits / (x1 - x0 + 1)


def _caption_lines(pm: PageModel, img: tuple) -> list:
    """The caption lines next to a picture: the block of lines directly above
    or below it that opens with "Figure", "Table" or "Fig."."""
    near = [ln for ln in pm.lines if ln.visible and ln.role != "note"
            and ln.x0 < img[2] and ln.x1 > img[0] and not _overlap(_box(ln), img) > 0.5]
    above = sorted([ln for ln in near if ln.bottom <= img[1] + 3 and img[1] - ln.bottom < 40], key=lambda l: -l.base)
    below = sorted([ln for ln in near if ln.top >= img[3] - 3 and ln.top - img[3] < 30], key=lambda l: l.base)
    for side in (above, below):
        block = []
        for ln in side:
            if block and abs(ln.base - block[-1].base) > 22:
                break
            block.append(ln)
        block.sort(key=lambda l: l.base)
        if block and re.match(r"(figure|fig\.|table|image)\b", _norm(block[0].text).lower()):
            return block
    return []


def _gap(lines: list, img: tuple) -> float:
    top, bottom = min(l.top for l in lines), max(l.bottom for l in lines)
    return img[1] - bottom if bottom <= img[1] + 3 else top - img[3]


def _next_line_below(pm: PageModel, img: tuple) -> Optional[Line]:
    below = [ln for ln in pm.lines if ln.visible and ln.top > img[3] - 2 and ln.role != "note"
             and not re.match(r"(figure|fig\.|table|source)\b", _norm(ln.text).lower())
             and ln.x0 < img[2] and ln.x1 > img[0]]
    return min(below, key=lambda l: l.top, default=None)


def _indent_shape(lines: list) -> str:
    """How a run of entries is set: "hanging" (first lines out, turns in),
    "first-line" (first lines in) or "flush"."""
    if len(lines) < 3:
        return "unknown"
    xs = [round(l.x0) for l in lines]
    left = min(xs)
    inset = [x - left for x in xs]
    deep = sum(1 for d in inset if d >= 8)
    flush = sum(1 for d in inset if d < 3)
    if deep == 0:
        return "flush"
    # the first line opens an entry: at the edge in a hanging list, set in
    # where entries take a first-line indent (counting lines cannot tell
    # them apart when every entry runs two lines)
    return "hanging" if inset[0] < 3 else "first-line"


# ---------- galleys, issues, corpus ----------

def galley_pages(path: Path) -> tuple:
    """(chapter page indices, teacher page indices) of an original."""
    sys.path.insert(0, str(Path(__file__).parent))
    import visual_diff as vd
    pages = vd.drop_covers(vd.read_pdf(path))
    ch, te = vd.split_teacher_resources(pages)
    return [p.index for p in ch], [p.index for p in te]


def audit_pair(original: Path, rebuild: Path, name: str, o_idx: Optional[list] = None,
               r_idx: Optional[list] = None, opening: bool = True, md: Optional[str] = None) -> dict:
    o_doc, r_doc = fitz.open(str(original)), fitz.open(str(rebuild))
    o_idx = o_idx if o_idx is not None else list(range(len(o_doc)))
    r_idx = r_idx if r_idx is not None else list(range(len(r_doc)))
    a = Audit(o_doc, o_idx, r_doc, r_idx, name, opening, md)
    findings = a.run()
    sev = Counter(f.severity for f in findings)
    return {"name": name, "original": str(original), "rebuild": str(rebuild),
            "o_pages": o_idx, "r_pages": r_idx,
            "critical": sev["critical"], "major": sev["major"], "minor": sev["minor"],
            **a.stats, "findings": [asdict(f) for f in findings]}


def fit_record(article: Path, part: str = "chapter") -> Optional[dict]:
    """What layout_fit came to for one galley: layout.json's fit_report."""
    p = article / "layout.json"
    if not p.exists():
        return None
    try:
        rec = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return {"error": "layout.json does not parse"}
    if part == "teacher":
        rec = rec.get("teacher") or {}
    return rec.get("fit_report")


def note_fit(g: dict, fit: Optional[dict]) -> None:
    """Put the fitter's result on the galley; a fit that stopped on an error
    is critical. The fitter keeps the last render that compiled, so a
    correction Typst could not take otherwise passes without a word: the
    galley just loses its page starts."""
    if not fit:
        return
    g["fit"] = {k: fit[k] for k in ("lines", "lines_placed", "page_starts", "pages") if k in fit}
    if "error" in fit:
        g["fit"]["error"] = fit["error"]
        rnd = f" in round {fit['error_round']}" if fit.get("error_round") else ""
        g["findings"].insert(0, asdict(Finding(
            "fit", "critical", 0, f"the fitter stopped{rnd}: {fit['error']}; the galley is the last "
            "render that compiled, without the corrections after it", category="layout")))
        g["critical"] = g.get("critical", 0) + 1


def audit_article(article: Path, originals: Path) -> list:
    sys.path.insert(0, str(Path(__file__).parent))
    import visual_diff as vd
    original = vd.find_original(article, originals)
    if original is None or not (article / "article.pdf").exists():
        return []
    ch, te = galley_pages(original)
    src = article / ".chapter.md" if (article / ".chapter.md").exists() else article / "article.md"
    md = src.read_text(encoding="utf-8") if src.exists() else None
    out = [audit_pair(original, article / "article.pdf", article.name, ch, None, md=md)]
    note_fit(out[-1], fit_record(article, "chapter"))
    tr = article / "teacher-resources.pdf"
    if te and tr.exists():
        out.append(audit_pair(original, tr, article.name + " (teacher resources)", te, None, opening=False))
        note_fit(out[-1], fit_record(article, "teacher"))
    return out


def _audit_article_job(args):
    article, originals = args
    try:
        return audit_article(Path(article), Path(originals))
    except Exception as exc:
        return [{"name": Path(article).name, "error": repr(exc), "critical": 0, "major": 0, "minor": 0,
                 "findings": []}]


def audit_issue(issue: Path, originals: Path, only: Optional[str] = None, workers: int = 4) -> list:
    arts = [a for a in sorted((issue / "articles").iterdir()) if (a / "article.md").exists()
            and (not only or any(o in a.name for o in only.split(",")))]
    jobs = [(str(a), str(originals)) for a in arts]
    results = []
    if workers > 1 and len(jobs) > 1:
        with ProcessPoolExecutor(workers) as ex:
            for r in ex.map(_audit_article_job, jobs):
                results.extend(r)
    else:
        for j in jobs:
            results.extend(_audit_article_job(j))
    return results


# ---------- run to run ----------

def _gkey(g: dict) -> tuple:
    return (g.get("volume"), g["name"])


def _starts(g: dict) -> Optional[int]:
    ps = g.get("page_starts")
    return ps[0] if isinstance(ps, list) else None


def compare_reports(prev: list, now: list) -> dict:
    """Per-galley changes between two audit runs: critical and major
    findings, page starts (the audit's own count, and the fitter's), lines
    the fitter placed. A galley that gains a critical finding, loses two or
    more page starts, or whose fit newly stops on an error is flagged: one
    of those is what a bad ingest edit or a template change that does not
    compile looks like, and finding them by hand cost whole runs."""
    # by volume and name where both runs know the volume (a corpus run);
    # by name where one audited a single issue
    if all(g.get("volume") is not None for g in prev + now):
        key = _gkey
    else:
        key = lambda g: (None, g["name"])
    before = {key(g): g for g in prev}
    rows, flagged = [], []
    for g in now:
        b = before.get(key(g))
        if b is None:
            continue
        row = {"name": g["name"], "volume": g.get("volume"),
               "critical": [b.get("critical", 0), g.get("critical", 0)],
               "major": [b.get("major", 0), g.get("major", 0)]}
        sb, sn = _starts(b), _starts(g)
        if sb is not None and sn is not None:
            row["page_starts"] = [sb, sn]
        fb, fn = b.get("fit") or {}, g.get("fit") or {}
        for k in ("page_starts", "lines_placed"):
            if k in fb and k in fn:
                row["fit_" + k] = [fb[k], fn[k]]
        sb_, sn_ = b.get("structure"), g.get("structure")
        if sb_ is not None and sn_ is not None and sb_ != sn_:
            row["structure"] = {t: [sb_.get(t, 0), sn_.get(t, 0)] for t in sorted(set(sb_) | set(sn_))
                                if sb_.get(t, 0) != sn_.get(t, 0)}
        why = []
        if row["critical"][1] > row["critical"][0]:
            why.append(f"critical {row['critical'][0]} → {row['critical'][1]}")
        for k, label in (("page_starts", "page starts"), ("fit_page_starts", "page starts the fitter counts")):
            if k in row and row[k][0] - row[k][1] >= 2:
                why.append(f"{label} {row[k][0]} → {row[k][1]}")
                break
        if "error" in fn and "error" not in fb:
            why.append("the fit now stops on an error")
        if row.get("structure"):
            why.append("tags change: " + ", ".join(f"{t} {a} → {c}" for t, (a, c) in row["structure"].items()))
        row["flags"] = why
        rows.append(row)
        if why:
            flagged.append(row)
    tot = lambda gs, f: sum((f(g) or 0) for g in gs)
    common = [g for g in now if key(g) in before]
    prev_common = [before[key(g)] for g in common]
    totals = {"critical": [tot(prev_common, lambda g: g.get("critical")), tot(common, lambda g: g.get("critical"))],
              "major": [tot(prev_common, lambda g: g.get("major")), tot(common, lambda g: g.get("major"))]}
    if all(_starts(g) is not None for g in common + prev_common):
        totals["page_starts"] = [tot(prev_common, _starts), tot(common, _starts)]
    return {"galleys": len(common), "totals": totals, "flagged": flagged, "rows": rows,
            "new": [g["name"] for g in now if key(g) not in before],
            "gone": [g["name"] for g in prev if key(g) not in {key(x) for x in now}]}


def compare_html(cmp: dict) -> str:
    if not cmp:
        return ""
    t = cmp["totals"]
    head = "; ".join(f"{k.replace('_', ' ')} {a} → {b}" for k, (a, b) in t.items())
    rows = "".join(
        f"<tr><td>{html.escape(r['name'])}</td><td>{'v' + str(r['volume']) if r.get('volume') else ''}</td>"
        f"<td>{html.escape('; '.join(r['flags']))}</td></tr>" for r in cmp["flagged"])
    better = sorted((r for r in cmp["rows"] if not r["flags"] and (
        r["critical"][1] < r["critical"][0] or
        ("page_starts" in r and r["page_starts"][1] > r["page_starts"][0]))), key=lambda r: r["name"])
    return (f"<h2>Since the last run</h2><p>{cmp['galleys']} galleys in both runs: {html.escape(head)}. "
            f"{len(cmp['flagged'])} flagged, {len(better)} better.</p>"
            + (f"<table><tr><th>Galley</th><th>Volume</th><th>What changed</th></tr>{rows}</table>" if rows else ""))


# ---------- the report ----------

def _crop_png(pdf: str, index: int, box: Optional[tuple], dest: Path, colour, pages_dx=0.0) -> Optional[str]:
    try:
        doc = fitz.open(pdf)
        page = doc[index]
        dx, dy = _trim(page)
        if box:
            pad = 30
            clip = fitz.Rect(box[0] + dx - pad, box[1] + dy - pad, box[2] + dx + pad, box[3] + dy + pad) & page.rect
        else:
            clip = page.rect
        pix = page.get_pixmap(dpi=110, clip=clip)
        from PIL import Image, ImageDraw
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        if box:
            s = 110 / 72
            d = ImageDraw.Draw(img)
            d.rectangle([(box[0] + dx - clip.x0) * s - 2, (box[1] + dy - clip.y0) * s - 2,
                         (box[2] + dx - clip.x0) * s + 2, (box[3] + dy - clip.y0) * s + 2], outline=colour, width=2)
        dest.parent.mkdir(parents=True, exist_ok=True)
        img.save(dest)
        return dest.name
    except Exception:
        return None


def write_report(results: list, out: Path, crops: int = 40, cmp: Optional[dict] = None) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    if cmp:
        (out / "compare.json").write_text(json.dumps(cmp, indent=1), encoding="utf-8")
    fit_errors = [g for g in results if (g.get("fit") or {}).get("error")]
    rank = {"critical": 0, "major": 1, "minor": 2}
    galleys = sorted(results, key=lambda g: (-g.get("critical", 0), -g.get("major", 0), g["name"]))
    by_check = Counter((f["severity"], f["check"]) for g in results for f in g.get("findings", []))
    rows, sections = [], []
    for gi, g in enumerate(galleys):
        anchor = f"g{gi}"
        rows.append(f"<tr><td><a href='#{anchor}'>{html.escape(g['name'])}</a></td>"
                    f"<td class=c>{g.get('critical', 0)}</td><td class=m>{g.get('major', 0)}</td>"
                    f"<td>{g.get('minor', 0)}</td></tr>")
        items = []
        fs = sorted(g.get("findings", []), key=lambda f: (rank[f["severity"]], f["page"] or 0))
        for k, f in enumerate(fs):
            pics = ""
            if k < crops and f["severity"] != "minor" and "original" in g:
                o_idx = g["o_pages"][f["page"]] if f["page"] is not None and f["page"] < len(g["o_pages"]) else None
                r_idx = g["r_pages"][f["rpage"]] if f.get("rpage") is not None and f["rpage"] < len(g["r_pages"]) else None
                base = re.sub(r"[^a-z0-9]+", "-", g["name"].lower())
                o_png = _crop_png(g["original"], o_idx, f.get("box") or f.get("rbox"), out / "crops" /
                                  f"{base}-{k}-o.png", (220, 0, 0)) if o_idx is not None else None
                r_png = _crop_png(g["rebuild"], r_idx, f.get("rbox") or f.get("box"), out / "crops" /
                                  f"{base}-{k}-r.png", (0, 90, 220)) if r_idx is not None else None
                if o_png or r_png:
                    pics = ("<div class=pics>"
                            + (f"<figure><img src='crops/{o_png}' alt='original'><figcaption>original</figcaption></figure>" if o_png else "")
                            + (f"<figure><img src='crops/{r_png}' alt='rebuild'><figcaption>rebuild</figcaption></figure>" if r_png else "")
                            + "</div>")
            folio = f" (p. {f['folio']})" if f.get("folio") else ""
            items.append(f"<li class={f['severity']}><b>{f['severity']}</b> · {html.escape(f['check'])}"
                         f"{html.escape(folio)}: {html.escape(f['detail'])}{pics}</li>")
        err = f"<p class=c>audit failed: {html.escape(g['error'])}</p>" if g.get("error") else ""
        if g.get("drift"):
            err += "<p>Where the rebuild parts from print:</p><ol>" + "".join(
                f"<li>p. {html.escape(d.get('folio') or str(d['page'] + 1))}: “{html.escape(d['line'])}” "
                f"{html.escape(d['how'])}, {html.escape(d['after'])}</li>" for d in g["drift"]) + "</ol>"
        if g.get("page_starts"):
            a, b = g["page_starts"]
            err += f"<p>{a} of {b} pages open on print's word" + (
                f" ({g['page_starts_overprinted']} more do, but print over other text to get there)"
                if g.get("page_starts_overprinted") else "") + ".</p>"
        sections.append(f"<section id={anchor}><h2>{html.escape(g['name'])}</h2>{err}<ul>{''.join(items) or '<li>nothing found</li>'}</ul></section>")
    summary = "".join(f"<tr><td>{s}</td><td>{html.escape(c)}</td><td>{n}</td></tr>"
                      for (s, c), n in sorted(by_check.items(), key=lambda x: (rank[x[0][0]], -x[1])))
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Fidelity audit</title>
<style>
body{{font:15px/1.45 system-ui,sans-serif;max-width:1200px;margin:0 auto;padding:16px;color:#111;background:#fff}}
table{{border-collapse:collapse}}td,th{{border-bottom:1px solid #ddd;padding:4px 8px;text-align:left}}
.c,li.critical b{{color:#b00020}}.m,li.major b{{color:#a35a00}}li{{margin:6px 0}}
.pics{{display:flex;gap:12px;flex-wrap:wrap;margin:6px 0 12px}}figure{{margin:0}}img{{max-width:520px;border:1px solid #ccc}}
figcaption{{font-size:12px;color:#555}}
</style></head><body><h1>Fidelity audit</h1>
<p>{len(results)} galleys; {sum(g.get('critical', 0) for g in results)} critical,
{sum(g.get('major', 0) for g in results)} major findings. Crops: red box on the original, blue on the rebuild.</p>
{('<p class=c>The fit stopped on an error in ' + str(len(fit_errors)) + ' galley(s): '
   + html.escape(', '.join(g['name'] for g in fit_errors)) + '.</p>') if fit_errors else ''}
{compare_html(cmp)}
<h2>By check</h2><table><tr><th>Severity</th><th>Check</th><th>Findings</th></tr>{summary}</table>
<h2>Galleys, worst first</h2><table><tr><th>Galley</th><th>Critical</th><th>Major</th><th>Minor</th></tr>{''.join(rows)}</table>
{''.join(sections)}</body></html>"""
    (out / "index.html").write_text(page, encoding="utf-8")
    return out / "index.html"


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="Audit rebuilt galleys against their printed originals.")
    ap.add_argument("issue", nargs="?", type=Path)
    ap.add_argument("--originals", type=Path)
    ap.add_argument("--corpus", type=Path, help="issues folder: audit every issue in it")
    ap.add_argument("--originals-root", type=Path, help="with --corpus: holds writingspacesN folders")
    ap.add_argument("--pair", nargs=2, type=Path, metavar=("ORIGINAL", "REBUILD"))
    ap.add_argument("--only")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--compare", type=Path, metavar="REPORT_JSON",
                    help="an earlier run's report.json: list what changed galley by galley")
    args = ap.parse_args(argv)
    results = []
    if args.pair:
        results.append(audit_pair(args.pair[0], args.pair[1], args.pair[1].stem))
    elif args.corpus:
        for issue in sorted(args.corpus.iterdir()):
            m = re.match(r"v(\d+)-", issue.name)
            if not m or not (issue / "articles").is_dir():
                continue
            if args.only and not any(o == f"v{m.group(1)}" for o in args.only.split(",")):
                continue
            originals = args.originals_root / f"writingspaces{m.group(1)}"
            got = audit_issue(issue, originals, None, args.workers)
            for g in got:
                g["volume"] = int(m.group(1))
            results.extend(got)
            print(f"{issue.name}: {len(got)} galleys, {sum(g['critical'] for g in got)} critical, "
                  f"{sum(g['major'] for g in got)} major", flush=True)
    else:
        results = audit_issue(args.issue, args.originals, args.only, args.workers)
    cmp = None
    if args.compare:
        cmp = compare_reports(json.loads(args.compare.read_text(encoding="utf-8")), results)
        print("since the last run: " + "; ".join(f"{k.replace('_', ' ')} {a} -> {b}"
                                                   for k, (a, b) in cmp["totals"].items()))
        for r in cmp["flagged"]:
            print(f"  FLAG {r['name']}: {'; '.join(r['flags'])}")
    for g in results:
        if (g.get("fit") or {}).get("error"):
            print(f"  FIT ERROR {g['name']}: {g['fit']['error']}")
    report = write_report(results, args.out, cmp=cmp)
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
