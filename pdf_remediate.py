"""Bring a PDF someone else exported up to PDF/UA-1 without re-typesetting it.

Perspectives on Writing (WAC Clearinghouse) publishes every book as a
full-book PDF plus one PDF per chapter, exported from InDesign, and those
files are the version of record: each chapter's DOI resolves to one and
readers cite its page numbers. So the PDF is fixed where it stands. A
rebuild, the Writing Spaces route, would have to reproduce every line break
to keep those citations good, and a file that is already tagged does not
need one.

What InDesign leaves undone is the same in every file it exports, which is
what makes one pass worth writing. Measured on *Radical Frameworks for
Writing Transfer* (2026), 13 files, verapdf 1.30.4, PDF/UA-1:

- the chapter files have no /Lang in the catalog, and every heading, span
  and alt string then has no language either (hundreds of instances, one
  cause);
- DisplayDocTitle is off and the XMP has no dc:title in some files, and
  where a title is present it is the book's, in capitals, on every chapter;
- no link annotation has /Contents, and no page has /Tabs /S;
- Note elements have no /ID;
- headings follow the paragraph-style map, so a chapter file starts at H2
  and a chapter that sets a Heading B before any Heading A skips a level;
- the footnote rule is drawn outside any marked content;
- English text pasted in with a French, Portuguese or Arabic character
  language keeps it, so a screen reader changes voice mid-citation;
- cover figures with nothing in them, and figures carrying InDesign's
  "AI generated content" alt text, which on this book describes a brick
  wall and two women at a laptop on a cover that shows neither.

The rest of the WAC Clearinghouse run (183 tagged books, measured the same
way in December 2026) added what that book did not have: nested lists
beside an item's body instead of in it, header rows repeated on each page
as a second THead, header cells with no scope, empty cells left out of
their rows, link annotations no Link element holds (or held through a copy
of the annotation), whole stories marked up in the page but never linked
into the tree, running heads drawn from one form on many pages, standard
types remapped, and tags with no role map. "Structure repairs" below says
how each is put right.

Every fix here is to markup. No glyph moves and no word changes: the
content streams are rewritten only to correct a language property, to wrap
an untagged rule in an Artifact sequence, or to turn into an artifact what
is furniture by any reading (a figure a person has said is decorative, a
repeated header row that reads the same as the first, a running head drawn
from a shared form, marked content that draws nothing).

What it will not decide is anything that is a person's to decide, and the
line is drawn the way `remediate.py` draws it for course cartridges.
Language is never guessed: the pass reports every run tagged in a language
other than the document's, with its text, and rewrites only the languages
the book's config names as wrong. Alt text is never written from nothing:
a figure is described or made an artifact only where the config says so,
keyed by a digest of its image so one entry covers the front matter file
and the full book alike. A figure with no alt, and one whose alt InDesign
generated, is reported. A tag with no role map is reported until the config
names a type for it. A file with no structure at all is reported and left
alone, because tagging from geometry is ingest's job and not this one's.
Geometry is read in two places only, and both are reported for a person to
check: where an empty cell goes back into a short table row, and where a
story adopted into the tree breaks into paragraphs.

Such a file can still be replaced. A chapter file InDesign exported
untagged is usually the same pages as part of a full-book file it exported
tagged. The config can name that file for one chapter (`cut_from:`, with
`pages:` or without), or for the whole book (`cut_untagged_from:`, which
covers every file with no structure). Without `pages:` the pages are found
by reading: the one run of the book's pages that reads as the chapter does,
page for page, passing over only blank pages the book carries between them.
The cut comes from the book after this pass's repairs, so a contributors
story InDesign left out of the tree is in it. The cut keeps the structure
elements drawn on those pages, trimmed to the parts drawn there, with their
ParentTree entries, IDs, named destinations and page labels, and drops
whatever would point back into the rest of the book. It stands in for the
original only if it reads the same, word for word. On the pilot,
contributors.pdf was exported untagged and is pages 213-215 of the full
book.

PDF/UA-1 is claimed only when verapdf agrees. The claim is part of what
verapdf checks (ISO 14289-1 clause 5), so the file is written with it,
validated, and written again without it if anything fails. A declaration
nobody checked is how six volumes of Writing Spaces came to claim a
standard their bound issues did not meet.

Reading is pdfplumber's (the pipeline's text reader, and MIT); writing is
pikepdf's, because a content stream has to come back out byte for byte
where nothing was changed and qpdf is built for that. PyMuPDF stays out for
the licensing reason `requirements.txt` gives.

    python pdf_remediate.py <pdf or folder> --config book.yaml --out DIR
        [--no-validate] [--report report.json] [--inventory]
"""
from __future__ import annotations

import argparse
import atexit
import collections
import functools
import hashlib
import json
import re
import shutil
import sys
import tempfile
import urllib.parse
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

import pikepdf
from pikepdf import Array, ContentStreamInstruction, Dictionary, Name, Operator

HEADING_LEVEL = {f"/H{i}": i for i in range(1, 7)}

PATH_BUILD = {"m", "l", "c", "v", "y", "h", "re"}
PATH_PAINT = {"S", "s", "f", "F", "f*", "B", "B*", "b", "b*"}
TEXT_SHOW = {"Tj", "TJ", "'", '"'}

# InDesign 2025 and later append this to the alt text it generates, which
# makes it the one machine-written description a pass can tell apart from a
# person's. On the pilot book both such descriptions were wrong.
AI_ALT = re.compile(r"AI[\s-]*generated\s+content\s*$", re.I)

# Bookmarks go three levels deep: chapter, Heading A, Heading B.
BOOKMARK_DEPTH = 3

# A folio is a bare number in the top or bottom margin.
FOLIO_BAND = 54.0


def _roman(n: int) -> str:
    out = ""
    for v, r in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"),
                 (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"),
                 (5, "v"), (4, "iv"), (1, "i")):
        while n >= v:
            out += r
            n -= v
    return out


ROMANS = {_roman(n): n for n in range(1, 400)}


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

@dataclass
class FileMeta:
    """What a file says about itself in its catalog and XMP."""

    title: str
    creators: List[str]
    doi: str = ""
    publisher: str = ""


def load_config(path: Optional[Path]) -> dict:
    if not path:
        return {}
    import yaml

    with open(path, encoding="utf-8") as handle:
        return yaml.safe_load(handle) or {}


def meta_for(config: dict, filename: str) -> FileMeta:
    """The file's own entry, falling back to the book's."""
    book = config.get("book") or {}
    entry = (config.get("files") or {}).get(filename) or {}
    return FileMeta(
        title=str(entry.get("title") or book.get("title") or ""),
        creators=[str(c) for c in (entry.get("creators")
                                   or book.get("creators") or [])],
        doi=str(entry.get("doi") or ""),
        publisher=str(book.get("publisher") or ""),
    )


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------

@dataclass
class Report:
    path: str
    output: str = ""
    skipped: str = ""
    changes: Dict[str, int] = field(default_factory=dict)
    headings: List[str] = field(default_factory=list)
    languages: Dict[str, List[str]] = field(default_factory=dict)
    figures: List[dict] = field(default_factory=list)
    needs_person: List[str] = field(default_factory=list)
    claimed_ua: bool = False
    verapdf: Optional[bool] = None
    verapdf_note: str = ""
    failed_rules: List[dict] = field(default_factory=list)

    def bump(self, key: str, n: int = 1) -> None:
        if n:
            self.changes[key] = self.changes.get(key, 0) + n


# --------------------------------------------------------------------------
# Structure tree
# --------------------------------------------------------------------------

def _is_elem(obj) -> bool:
    return isinstance(obj, Dictionary) and "/S" in obj


def _kids(elem) -> list:
    k = elem.get("/K")
    if k is None:
        return []
    if isinstance(k, Array):
        return list(k)
    return [k]


def _resolve(role: str, rolemap: Dict[str, str]) -> str:
    seen = set()
    while role in rolemap and role not in seen and role not in HEADING_LEVEL:
        seen.add(role)
        role = rolemap[role]
    return role


def _rolemap(tree) -> Dict[str, str]:
    rm = tree.get("/RoleMap")
    if not isinstance(rm, Dictionary):
        return {}
    return {str(k): str(v) for k, v in rm.items()}


def _walk(tree) -> Iterable[Tuple[Dictionary, Optional[Dictionary]]]:
    """Every structure element with its parent, in document order."""
    seen: Set[tuple] = set()
    stack: list = [(child, None) for child in reversed(_kids(tree))]
    while stack:
        elem, parent = stack.pop()
        if not _is_elem(elem):
            continue
        key = elem.objgen
        if key != (0, 0):
            if key in seen:
                continue
            seen.add(key)
        yield elem, parent
        for child in reversed(_kids(elem)):
            stack.append((child, elem))


def _page_index(pdf) -> Dict[tuple, int]:
    return {page.obj.objgen: i for i, page in enumerate(pdf.pages)}


def _mcids(elem, pages: Dict[tuple, int], deep: bool = True,
           inherited=None) -> List[Tuple[int, int]]:
    """The (page index, MCID) pairs an element claims."""
    out = []
    pg = elem.get("/Pg", inherited)
    for kid in _kids(elem):
        # pikepdf hands a PDF integer back as a Python int.
        if isinstance(kid, int) and not isinstance(kid, bool):
            if pg is not None and pg.objgen in pages:
                out.append((pages[pg.objgen], kid))
        elif isinstance(kid, Dictionary):
            kind = kid.get("/Type")
            if kind == Name.MCR:
                kpg = kid.get("/Pg", pg)
                if kpg is not None and kpg.objgen in pages:
                    out.append((pages[kpg.objgen], int(kid.MCID)))
            elif deep and _is_elem(kid):
                out.extend(_mcids(kid, pages, True, pg))
    return out


def _detach(elem, parent, tree) -> None:
    holder = parent if parent is not None else tree
    k = holder.get("/K")
    if isinstance(k, Array):
        keep = [kid for kid in k
                if not (isinstance(kid, Dictionary)
                        and kid.objgen == elem.objgen
                        and elem.objgen != (0, 0))]
        holder.K = Array(keep)
    elif isinstance(k, Dictionary) and k.objgen == elem.objgen:
        holder.K = Array([])


# --------------------------------------------------------------------------
# Text, read with pdfplumber
# --------------------------------------------------------------------------

class PageText:
    """pdfplumber's characters, read only for the pages that are asked for."""

    def __init__(self, path: Path):
        import pdfplumber

        self._pdf = pdfplumber.open(str(path))
        self._chars: Dict[int, list] = {}
        self._band: Dict[int, List[str]] = {}
        self._edges: Dict[int, List[str]] = {}

    def close(self) -> None:
        self._pdf.close()

    def height(self, index: int) -> float:
        return float(self._pdf.pages[index].height)

    def chars(self, index: int) -> list:
        if index not in self._chars:
            # Deduplicated: InDesign draws some text twice in one place (the
            # introduction's folios read "44", "55" without this).
            try:
                page = self._pdf.pages[index]
                self._chars[index] = list(page.dedupe_chars().chars)
            except Exception:
                self._chars[index] = []
        return self._chars[index]

    def edges(self, index: int) -> List[str]:
        """The words of the page's first and last lines, wherever they sit:
        a scan can print its folio below the top margin."""
        if index not in self._edges:
            out = []
            try:
                words = self._pdf.pages[index].dedupe_chars().extract_words()
                if words:
                    top = min(float(w["top"]) for w in words)
                    bottom = max(float(w["bottom"]) for w in words)
                    out = [w["text"] for w in words
                           if float(w["top"]) < top + 2 or float(w["bottom"]) > bottom - 2]
            except Exception:
                pass
            self._edges[index] = out
        return self._edges[index]

    def by_mcid(self, keys: Iterable[Tuple[int, int]]) -> Tuple[str, float]:
        """The text of some marked content, and the top of its first line
        in PDF coordinates."""
        wanted = collections.defaultdict(set)
        for page, mcid in keys:
            wanted[page].add(mcid)
        parts, top = [], None
        for page in sorted(wanted):
            for ch in self.chars(page):
                if ch.get("mcid") in wanted[page]:
                    parts.append(ch.get("text") or "")
                    y = self.height(page) - float(ch["top"])
                    top = y if top is None else max(top, y)
        return " ".join("".join(parts).split()), (top or 0.0)

    def in_rect(self, index: int, rect) -> str:
        x0, y0, x1, y1 = (float(v) for v in rect)
        x0, x1 = min(x0, x1), max(x0, x1)
        y0, y1 = min(y0, y1), max(y0, y1)
        h = self.height(index)
        out = []
        for ch in self.chars(index):
            cx = (float(ch["x0"]) + float(ch["x1"])) / 2
            cy = h - (float(ch["top"]) + float(ch["bottom"])) / 2
            if x0 - 0.5 <= cx <= x1 + 0.5 and y0 - 0.5 <= cy <= y1 + 0.5:
                out.append(ch.get("text") or "")
        return " ".join("".join(out).split())

    def band(self, index: int) -> List[str]:
        """The words in the top and bottom margins, where folios print."""
        if index not in self._band:
            out = []
            try:
                page = self._pdf.pages[index]
                h = float(page.height)
                for w in page.dedupe_chars().extract_words():
                    if (float(w["top"]) < FOLIO_BAND
                            or float(w["bottom"]) > h - FOLIO_BAND):
                        out.append(w["text"])
            except Exception:
                pass
            self._band[index] = out
        return self._band[index]


def _folio(word: str, style: str) -> Optional[int]:
    """The number `word` prints in a label style (/D, /r or /R), if it is
    one: "xiv" is 14 in /r, and nothing in /R or /D."""
    if style == "/D":
        return int(word) if re.fullmatch(r"\d{1,4}", word) else None
    if style == "/r" and word == word.lower() or style == "/R" and word == word.upper():
        return ROMANS.get(word.lower())
    return None


def _label(style: str, n: int) -> str:
    if style == "/D":
        return str(n)
    return _roman(n).upper() if style == "/R" else _roman(n)


def _vote(text: "PageText", pages: Iterable[int], style: str, value_at
          ) -> Tuple[int, int, int, int]:
    """How the folios printed on `pages` differ from `value_at(page)`: the
    commonest difference, the pages that show it, the pages that show a
    folio at all, and those that show no difference. A page's margin can
    hold a chapter's number or a note's as well as its folio, so a page
    shows each difference one of its numbers gives."""
    support: collections.Counter = collections.Counter()
    seen = 0
    for i in pages:
        found = {v - value_at(i) for w in text.band(i)
                 for v in [_folio(w, style)] if v is not None}
        seen += bool(found)
        support.update(found)
    shift, count = support.most_common(1)[0] if support else (0, 0)
    return shift, count, seen, support.get(0, 0)


def _sample(start: int, end: int, most: int = 24) -> List[int]:
    span = end - start
    if span <= most:
        return list(range(start, end))
    return sorted({start + round(k * (span - 1) / (most - 1)) for k in range(most)})


def _unnumbered(start: int, n: int) -> list:
    """Labels for `n` pages that print no number: none, but the PDF's first
    page is called "Cover"."""
    out = []
    if start == 0 and n > 0:
        out.append((0, Dictionary(P=pikepdf.String("Cover"))))
        start, n = 1, n - 1
    if n > 0:
        out.append((start, Dictionary()))
    return out


def _before_page_one(start: int, n: int, before: Optional[Tuple[int, Dictionary]],
                     text: "PageText") -> list:
    """Labels for the `n` pages from `start` found to come before a range's
    page 1: the roman numbers they print, going on from the range before
    them if it is roman and they continue it, after any pages (a cover)
    that come before page i; else none."""
    shift, count, seen, _ = _vote(text, range(start, start + n), "/r",
                                  lambda i: i - start + 1)
    if count < 2 or count < 0.8 * seen:
        return _unnumbered(start, n)
    lead = min(max(0, -shift), n)           # pages before page i
    out = _unnumbered(start, lead)
    at, value = start + lead, 1 + shift + lead
    if at < start + n:
        if (not lead and before is not None and str(before[1].get("/S", "")) == "/r"
                and "/P" not in before[1]
                and int(before[1].get("/St", 1)) + at - before[0] == value):
            return out                      # the roman pages before go on
        out.append((at, Dictionary(S=Name.r, St=value)))
    return out


def _runs(text: "PageText", pages: range) -> List[list]:
    """The runs of pages numbered as printed, in order: [style, value less
    page index, first page with a folio, last page with one, how many].

    A page shows each number in its margins that could be its folio, in
    arabic or roman. A run goes on while its pages show the same number
    less their index; a number shown once in the book (a year, a chapter's
    number) is passed over, and so is a run of one folio, or a run shorter
    than the two it splits when those two go on as one (a numbered list,
    or a scan's text that reads "37" as "3 7"). A scan that leaves out a
    blank page starts a run with the next folio."""
    shown: Dict[int, set] = {}
    support: collections.Counter = collections.Counter()
    for i in pages:
        keys = {(style, v - i) for w in text.band(i) for style in ("/D", "/r")
                for v in [_folio(w, style)] if v is not None and v >= 1}
        if keys:
            shown[i] = keys
            support.update(keys)
    runs: List[list] = []
    for i in sorted(shown):
        keys = {k for k in shown[i] if support[k] >= 2}
        if not keys:
            continue
        if runs and (runs[-1][0], runs[-1][1]) in keys:
            runs[-1][3] = i
            runs[-1][4] += 1
            continue
        style, less = max(keys, key=lambda k: (support[k], k[0] == "/D"))
        runs.append([style, less, i, i, 1])
    runs = [r for r in runs if r[4] >= 2]
    while True:
        joined: List[list] = []
        for run in runs:
            if joined and joined[-1][:2] == run[:2]:
                joined[-1][3] = run[3]
                joined[-1][4] += run[4]
            else:
                joined.append(run)
        runs = joined
        stray = next((k for k in range(1, len(runs) - 1)
                      if runs[k - 1][:2] == runs[k + 1][:2]
                      and runs[k][4] < min(runs[k - 1][4], runs[k + 1][4])), None)
        if stray is None:
            return runs
        del runs[stray]


def labels_from_print(text: "PageText", start: int, end: int) -> Optional[list]:
    """/Nums entries for pages `start` to `end` numbered as they print,
    for a PDF without labels or a range whose labels go wrong in more than
    one place; None if no run of folios is found.

    A run takes the pages without a folio before its first, back to the
    run before it or to its own page 1: a chapter's opening page, or a
    front matter's half-title. Between two runs, a page whose first or last
    line shows one run's number goes with that run. Pages before the first
    run's page 1 have no number (the first of the PDF is called "Cover");
    pages after the last run's last folio go on with it.
    """
    runs = _runs(text, range(start, end))
    if not runs:
        return None
    out: list = []
    for k, (style, less, first, _last, _n) in enumerate(runs):
        lo = start
        if k:
            before = runs[k - 1]
            lo = before[3] + 1
            for g in range(before[3] + 1, first):
                shown = text.edges(g) + text.band(g)
                if any(_folio(w, style) == g + less for w in shown):
                    break
                if any(_folio(w, before[0]) == g + before[1] for w in shown):
                    lo = g + 1
        begin = max(lo, 1 - less)
        if k == 0 and begin > start:
            out.extend(_unnumbered(start, begin - start))
        label = Dictionary(S=Name(style))
        if begin + less != 1:
            label.St = begin + less
        out.append((begin, label))
    return out


def _wrong(text: "PageText", start: int, end: int, style: str, first: int) -> bool:
    """Whether a label range's folios mostly disagree with it."""
    _shift, _count, seen, agree = _vote(text, _sample(start, end), style,
                                        lambda i: first + i - start)
    return seen >= 3 and agree < 0.5 * seen


def labels_by_print(nums, n_pages: int, text: "PageText"
                    ) -> Tuple[Optional[list], Dict[str, int]]:
    """/PageLabels' /Nums with each numbered range that disagrees with the
    folios printed on its pages moved to agree, and what was moved (a
    line for the report: its pages); None when every range agrees.

    A PDF with a page put before the first of the book (Long's cover)
    labels each front-matter page one ahead of the number it prints, so
    "go to page v" opens page iv. A range is moved by the difference most
    of its pages show between label and folio, if at least three show it
    and at most a fifth show none. Pages left before the range's page 1
    take the roman numbers they print, if they print them (a book whose
    arabic numbers ran from its cover), or none. A range whose folios
    mostly disagree with it but by no one difference (a scan that leaves
    out blank pages here and there) is numbered as its pages print.
    """
    ranges = [(int(nums[k]), nums[k + 1]) for k in range(0, len(nums) - 1, 2)]
    out: list = []
    moved: Dict[str, int] = {}
    for j, (start, d) in enumerate(ranges):
        end = ranges[j + 1][0] if j + 1 < len(ranges) else n_pages
        style = str(d.get("/S", ""))
        first = int(d.get("/St", 1))
        if style not in ("/D", "/r", "/R") or "/P" in d or end <= start:
            out.append((start, d))
            continue
        shift, count, seen, agree = _vote(text, _sample(start, end), style,
                                          lambda i: first + i - start)
        span = end - start
        name = f"page labels {_label(style, first)}–{_label(style, first + span - 1)}"
        if shift == 0 or count < 3 or count < 0.8 * seen or agree > 0.2 * seen:
            built = (labels_from_print(text, start, end)
                     if _wrong(text, start, end, style, first) else None)
            if built is None:
                out.append((start, d))
            else:
                out.extend(built)
                moved[f"{name}, most of them not the folios printed on them, "
                      f"set from those folios"] = span
            continue
        new = Dictionary({k: v for k, v in d.items()})
        if first + shift >= 1:
            new.St = first + shift
            out.append((start, new))
        else:
            n = min(1 - (first + shift), end - start)
            out.extend(_before_page_one(start, n, out[-1] if out else None, text))
            if start + n < end:
                new.St = 1
                out.append((start + n, new))
        moved[f"{name}, {abs(shift)} {'ahead of' if shift < 0 else 'behind'} the "
              f"folios printed on them, moved to match"] = span
    if not moved:
        return None, {}
    return [x for pair in out for x in pair], moved


# --------------------------------------------------------------------------
# Content streams
# --------------------------------------------------------------------------

def _digest(stream) -> str:
    """An image's identity across files and re-saves.

    The bytes are read with the general filters undone (Flate, LZW, the
    ASCII encodings) and the image codecs left alone, so a JPEG digests as
    the JPEG it is and a re-save that recompresses a stream changes
    nothing."""
    try:
        data = stream.read_bytes()
    except Exception:
        try:
            data = stream.read_raw_bytes()
        except Exception:
            return ""
    return hashlib.sha1(data).hexdigest()[:12]


def _images_in(xobjects, name: str, depth: int = 0) -> List[str]:
    """Digests of the images a Do paints, looking through forms."""
    if xobjects is None or depth > 3 or name not in xobjects:
        return []
    xobj = xobjects[name]
    if xobj.get("/Subtype") == Name.Image:
        return [_digest(xobj)]
    if xobj.get("/Subtype") == Name.Form:
        res = xobj.get("/Resources")
        inner = res.get("/XObject") if isinstance(res, Dictionary) else None
        out = []
        try:
            for operands, op in pikepdf.parse_content_stream(xobj):
                if str(op) == "Do" and operands:
                    out.extend(_images_in(inner, str(operands[0]), depth + 1))
        except Exception:
            pass
        return out
    return []


@dataclass
class StreamScan:
    painted: Set[int] = field(default_factory=set)
    images: Dict[int, List[str]] = field(default_factory=dict)
    drawn: Dict[int, list] = field(default_factory=dict)

    def digests(self, mcid: int) -> List[str]:
        """The images an MCID paints, or a digest of its drawing if none.
        Worked out only when a figure asks, since every paragraph on the
        page has an entry in `drawn` too."""
        if self.images.get(mcid):
            return self.images[mcid]
        if mcid not in self.painted or mcid not in self.drawn:
            return []
        try:
            data = pikepdf.unparse_content_stream(self.drawn[mcid])
        except Exception:
            return []
        return ["v" + hashlib.sha1(data).hexdigest()[:11]]


def _scan(ops, xobjects) -> StreamScan:
    """Which marked content paints anything, and which images.

    A figure drawn as vector art (a placed PDF logo, say) has no image to
    digest, so the drawing itself is: the operators inside its marked
    content, unparsed and hashed, prefixed `v` so the two kinds cannot be
    confused. The same logo placed the same way digests the same in every
    file InDesign exports it to."""
    scan = StreamScan()
    stack: List[Optional[int]] = []
    drawn: Dict[int, list] = collections.defaultdict(list)
    for item in ops:
        op = str(item.operator)
        operands = item.operands
        if op == "BDC":
            props = operands[1] if len(operands) > 1 else None
            mcid = None
            if isinstance(props, Dictionary) and "/MCID" in props:
                mcid = int(props.MCID)
            stack.append(mcid)
        elif op == "BMC":
            stack.append(None)
        elif op == "EMC":
            if stack:
                stack.pop()
        else:
            current = next((m for m in reversed(stack) if m is not None), None)
            if current is None:
                continue
            drawn[current].append(item)
            if (op in TEXT_SHOW or op in PATH_PAINT or op == "sh"
                    or op == "INLINE IMAGE"):
                scan.painted.add(current)
            elif op == "Do" and operands:
                scan.painted.add(current)
                scan.images.setdefault(current, []).extend(
                    _images_in(xobjects, str(operands[0])))
    scan.drawn = drawn
    return scan


def _rewrite(ops, lang_fix: Dict[str, str], artifact_mcids: Set[int],
             wrap_unmarked: bool, report: Report, page_no: int,
             lang_seen: Dict[str, List[Tuple[int, int]]]) -> Tuple[list, bool]:
    """Correct languages, artifact what was asked, wrap untagged rules."""
    out: list = []
    changed = False
    depth = 0
    path_start: Optional[int] = None
    in_text = False
    unmarked_text = 0
    # Per open sequence: does it tie its content to the tree (an MCID) or
    # mark it furniture (an Artifact)? Text under neither is untagged, even
    # inside a /Span sequence with no MCID.
    covers: List[bool] = []
    for item in ops:
        op = str(item.operator)
        operands = item.operands
        if op == "BDC":
            props = operands[1] if len(operands) > 1 else None
            covers.append(
                (operands and operands[0] == Name.Artifact)
                or (isinstance(props, Dictionary) and "/MCID" in props))
            if isinstance(props, Dictionary):
                lang = props.get("/Lang")
                if lang is not None:
                    value = str(lang)
                    if "/MCID" in props:
                        lang_seen.setdefault(value, []).append(
                            (page_no, int(props.MCID)))
                    if value in lang_fix:
                        props.Lang = pikepdf.String(lang_fix[value])
                        report.bump("language runs corrected")
                        changed = True
                if "/MCID" in props and int(props.MCID) in artifact_mcids:
                    covers[-1] = True
                    item = ContentStreamInstruction(
                        [Name.Artifact], Operator("BMC"))
                    changed = True
                elif isinstance(props, Dictionary):
                    item = ContentStreamInstruction(
                        [operands[0], props], Operator("BDC"))
            depth += 1
            path_start = None
            out.append(item)
            continue
        if op == "BMC":
            covers.append(bool(operands) and operands[0] == Name.Artifact)
            depth += 1
            path_start = None
            out.append(item)
            continue
        if op == "EMC":
            if covers:
                covers.pop()
            depth = max(0, depth - 1)
            path_start = None
            out.append(item)
            continue
        if (wrap_unmarked and depth and op in TEXT_SHOW
                and not any(covers)):
            unmarked_text += 1
        if op == "BT":
            in_text = True
        elif op == "ET":
            in_text = False
        if depth == 0 and wrap_unmarked:
            if op in PATH_BUILD and path_start is None:
                path_start = len(out)
            elif op in PATH_PAINT and path_start is not None:
                out.insert(path_start, ContentStreamInstruction(
                    [Name.Artifact], Operator("BMC")))
                out.append(item)
                out.append(ContentStreamInstruction([], Operator("EMC")))
                path_start = None
                report.bump("untagged rules marked as artifacts")
                changed = True
                continue
            elif op == "n":
                path_start = None
            elif op == "sh":
                out.append(ContentStreamInstruction(
                    [Name.Artifact], Operator("BMC")))
                out.append(item)
                out.append(ContentStreamInstruction([], Operator("EMC")))
                report.bump("untagged rules marked as artifacts")
                changed = True
                continue
            elif op in TEXT_SHOW:
                unmarked_text += 1
        out.append(item)
    if unmarked_text:
        where = f"Page {page_no + 1}" if page_no >= 0 else "A form drawn outside any tag"
        report.needs_person.append(
            f"{where}: {unmarked_text} run(s) of text outside any "
            "tag or artifact. Text is not artifacted without a person "
            "deciding it is furniture.")
    return out, changed


def _fix_properties(resources, lang_fix: Dict[str, str], report: Report,
                    seen: Set[tuple]) -> None:
    """Named property lists (BDC /Tag /MC0) can carry a language too."""
    if not isinstance(resources, Dictionary):
        return
    props = resources.get("/Properties")
    if isinstance(props, Dictionary):
        for _name, plist in props.items():
            if not isinstance(plist, Dictionary):
                continue
            if plist.objgen != (0, 0):
                if plist.objgen in seen:
                    continue
                seen.add(plist.objgen)
            lang = plist.get("/Lang")
            if lang is not None and str(lang) in lang_fix:
                plist.Lang = pikepdf.String(lang_fix[str(lang)])
                report.bump("language runs corrected")


def _fix_forms(pdf, resources, lang_fix, report, seen: Set[tuple],
               lang_seen, depth: int = 0,
               outside: Optional[Set[tuple]] = None) -> None:
    """Language fixes inside form XObjects, and untagged rules wrapped in
    the forms that are only ever drawn outside marked content (`outside`).
    A form drawn inside a tagged sequence is tagged content, whatever its
    own stream looks like on its own, so nothing in one is wrapped."""
    if not isinstance(resources, Dictionary) or depth > 4:
        return
    _fix_properties(resources, lang_fix, report, seen)
    xobjects = resources.get("/XObject")
    if not isinstance(xobjects, Dictionary):
        return
    for _name, xobj in xobjects.items():
        if xobj.get("/Subtype") != Name.Form:
            continue
        if xobj.objgen in seen:
            continue
        seen.add(xobj.objgen)
        try:
            ops = pikepdf.parse_content_stream(xobj)
        except Exception:
            continue
        wrap = depth == 0 and outside is not None and xobj.objgen in outside
        new_ops, changed = _rewrite(ops, lang_fix, set(), wrap, report, -1,
                                    lang_seen)
        if changed:
            xobj.write(pikepdf.unparse_content_stream(new_ops))
        _fix_forms(pdf, xobj.get("/Resources"), lang_fix, report, seen,
                   lang_seen, depth + 1)


# --------------------------------------------------------------------------
# Structure repairs
# --------------------------------------------------------------------------
#
# The pilot book needed none of these. The rest of the WAC Clearinghouse run
# did, measured by running this pass on all 183 tagged books and verapdf on
# what it wrote (December 2026): nested lists as siblings of a list item's
# body, header rows InDesign repeats on each page as a second THead, header
# cells with no scope, empty cells InDesign leaves out of a row, link
# annotations that no Link element holds, whole stories (contributors,
# appendices, reference lists) marked up in the page but never linked into
# the tree, running heads drawn from one form on many pages, standard types
# remapped, and style names with no role map.
#
# Each repair changes who holds a piece of marked content, so each goes
# through the ParentTree object below as well as the tree itself.

# ISO 32000-1 14.8.4. A role map may point a type of its own at one of these,
# and may not point one of these anywhere (PDF/UA-1 7.1).
STANDARD_TYPES = {
    "/Document", "/Part", "/Art", "/Sect", "/Div", "/BlockQuote", "/Caption",
    "/TOC", "/TOCI", "/Index", "/NonStruct", "/Private", "/P", "/H", "/H1",
    "/H2", "/H3", "/H4", "/H5", "/H6", "/L", "/LI", "/Lbl", "/LBody",
    "/Table", "/TR", "/TH", "/TD", "/THead", "/TBody", "/TFoot", "/Span",
    "/Quote", "/Note", "/Reference", "/BibEntry", "/Code", "/Link", "/Annot",
    "/Ruby", "/RB", "/RT", "/RP", "/Warichu", "/WT", "/WP", "/Figure",
    "/Formula", "/Form",
}

# Elements that hold blocks, which is where new blocks can go.
GROUPING = {"/Document", "/Part", "/Art", "/Sect", "/Div", "/NonStruct",
            "/Private", "/BlockQuote"}

# Marked-content tags that can stand as a block when a story is adopted.
BLOCK = {"/P", "/H", "/H1", "/H2", "/H3", "/H4", "/H5", "/H6", "/Figure",
         "/Caption", "/BlockQuote", "/Formula"}

# A justified line runs to the measure. One that stops this far short of the
# longest line in its story ends a paragraph.
SHORT_LINE = 8.0


class ParentTree:
    """The ParentTree, changed through one object and written back once.
    (pikepdf 10 raises IndexError, not KeyError, for a key a number tree
    does not have.)

    It maps each page's StructParents key to the elements holding that
    page's marked content, MCID by MCID, and each annotation's StructParent
    to the element holding it. A repair that moves marked content from one
    element to another is half done until this says so too."""

    def __init__(self, pdf, tree):
        self.pdf = pdf
        self.tree = tree
        if not isinstance(tree.get("/ParentTree"), Dictionary):
            tree.ParentTree = pdf.make_indirect(Dictionary(Nums=Array([])))
        self.nt = pikepdf.NumberTree(tree.ParentTree)
        self.arrays: Dict[int, list] = {}
        self.changed: Set[int] = set()
        keys = [int(k) for k in self.nt.keys()]
        self.next = max([int(tree.get("/ParentTreeNextKey", 0))]
                        + [k + 1 for k in keys])

    def new_key(self) -> int:
        key = self.next
        self.next += 1
        return key

    def _array(self, key: int) -> list:
        if key not in self.arrays:
            try:
                value = self.nt[key]
            except (KeyError, IndexError):
                value = None
            self.arrays[key] = list(value) if isinstance(value, Array) else []
        return self.arrays[key]

    def _page_key(self, page_index: int, create: bool) -> Optional[int]:
        page = self.pdf.pages[page_index].obj
        if "/StructParents" in page:
            return int(page.StructParents)
        if not create:
            return None
        key = self.new_key()
        page.StructParents = key
        self.arrays[key] = []
        self.changed.add(key)
        return key

    def set_mcid(self, page_index: int, mcid: int, elem) -> None:
        key = self._page_key(page_index, True)
        arr = self._array(key)
        while len(arr) <= mcid:
            arr.append(None)
        arr[mcid] = elem
        self.changed.add(key)

    def clear(self, keys: Iterable[Tuple[int, int]]) -> None:
        for page_index, mcid in keys:
            key = self._page_key(page_index, False)
            if key is None:
                continue
            arr = self._array(key)
            if 0 <= mcid < len(arr):
                arr[mcid] = None
                self.changed.add(key)

    def get(self, key: int):
        try:
            return self.nt[key]
        except (KeyError, IndexError):
            return None

    def put(self, key: int, elem) -> None:
        """An annotation's or a form's single entry."""
        self.nt[key] = elem

    def add(self, elem) -> int:
        key = self.new_key()
        self.nt[key] = elem
        return key

    def drop(self, key: int) -> None:
        try:
            del self.nt[key]
        except (KeyError, IndexError):
            pass
        self.arrays.pop(key, None)
        self.changed.discard(key)

    def write(self) -> None:
        for key in sorted(self.changed):
            self.nt[key] = self.pdf.make_indirect(Array(self.arrays[key]))
        self.changed.clear()
        self.tree.ParentTreeNextKey = self.next


def _walk_pg(tree) -> Iterable[Tuple[Dictionary, Optional[Dictionary], object]]:
    """`_walk`, with the page each element's bare MCIDs are drawn on."""
    seen: Set[tuple] = set()
    stack: list = [(child, None, None) for child in reversed(_kids(tree))]
    while stack:
        elem, parent, pg = stack.pop()
        if not _is_elem(elem):
            continue
        key = elem.objgen
        if key != (0, 0):
            if key in seen:
                continue
            seen.add(key)
        pg = elem.get("/Pg", pg)
        yield elem, parent, pg
        for child in reversed(_kids(elem)):
            stack.append((child, elem, pg))


def _kid_key(kid, pg, pages: Dict[tuple, int]) -> Optional[Tuple[int, int]]:
    """(page index, MCID) for a kid that is marked content, else None."""
    if isinstance(kid, int) and not isinstance(kid, bool):
        if pg is not None and pg.objgen in pages:
            return pages[pg.objgen], kid
    elif isinstance(kid, Dictionary) and kid.get("/Type") == Name.MCR:
        if "/Stm" in kid:
            return None
        kpg = kid.get("/Pg", pg)
        if kpg is not None and kpg.objgen in pages:
            return pages[kpg.objgen], int(kid.MCID)
    return None


def _new_elem(pdf, role: str, parent, kids=(), page=None) -> Dictionary:
    elem = pdf.make_indirect(Dictionary(
        Type=Name.StructElem, S=Name(role), P=parent, K=Array(list(kids))))
    if page is not None:
        elem.Pg = page
    return elem


def _append_kid(elem, kid) -> None:
    k = elem.get("/K")
    if k is None:
        elem.K = Array([kid])
    elif isinstance(k, Array):
        k.append(kid)
    else:
        elem.K = Array([k, kid])


def _mcid_kid(pdf, mcid: int, page_index: int, holder_pg):
    """A bare MCID where the holder's page is the page, else an MCR."""
    page = pdf.pages[page_index].obj
    if holder_pg is not None and holder_pg.objgen == page.objgen:
        return mcid
    return Dictionary(Type=Name.MCR, Pg=page, MCID=mcid)


def _move_kid(pdf, kid, pg, to, pages, ptree: ParentTree) -> None:
    """Make `to` the holder of `kid`, which its old holder (whose page for
    bare MCIDs is `pg`) has already let go of."""
    key = _kid_key(kid, pg, pages)
    if key is not None:
        _append_kid(to, _mcid_kid(pdf, key[1], key[0], to.get("/Pg")))
        ptree.set_mcid(key[0], key[1], to)
        return
    if _is_elem(kid):
        kid.P = to
    elif isinstance(kid, Dictionary) and kid.get("/Type") == Name.OBJR:
        obj = kid.get("/Obj")
        if isinstance(obj, Dictionary) and "/StructParent" in obj:
            ptree.put(int(obj.StructParent), to)
    _append_kid(to, kid)


def _attr(elem, key: str):
    a = elem.get("/A")
    for d in (list(a) if isinstance(a, Array) else [a]):
        if isinstance(d, Dictionary) and key in d:
            return d[key]
    return None


def _int_attr(elem, key: str) -> int:
    value = _attr(elem, key)
    try:
        return int(value) if value is not None else 1
    except (TypeError, ValueError):
        return 1


def _set_table_attr(elem, key: str, value) -> None:
    a = elem.get("/A")
    items = list(a) if isinstance(a, Array) else ([a] if a is not None else [])
    for d in items:
        if isinstance(d, Dictionary) and d.get("/O") == Name.Table:
            d[key] = value
            return
    new = Dictionary(O=Name.Table)
    new[key] = value
    if a is None:
        elem.A = new
    elif isinstance(a, Array):
        a.append(new)
    else:
        elem.A = Array([a, new])


def _fix_roles(tree, config: dict, report: Report) -> Dict[str, str]:
    """Undo remapped standard types and add the config's role map.

    InDesign maps a paragraph style's export tag to a standard type and
    never remaps one, but some files map Caption or Formula to P, which
    PDF/UA forbids. The file has said what those elements are, so they
    take the type the map gave them and the entry goes. Older exports carry
    tags named for the XML they came from (Text, Section_Heading) with no
    map at all; what those mean is the config's to say, under `role_map:`."""
    extra = {"/" + str(k).lstrip("/"): "/" + str(v).lstrip("/")
             for k, v in (config.get("role_map") or {}).items()}
    rm = tree.get("/RoleMap")
    if extra and not isinstance(rm, Dictionary):
        rm = Dictionary()
        tree.RoleMap = rm
    if isinstance(rm, Dictionary):
        for key, value in extra.items():
            if key in STANDARD_TYPES:
                continue
            if str(rm.get(key, "")) != value:
                rm[key] = Name(value)
                report.bump("role map entries added from config")
        remapped = {str(k): rm[k] for k in rm.keys() if str(k) in STANDARD_TYPES}
        if remapped:
            for elem, _parent in _walk(tree):
                target = remapped.get(str(elem.S))
                if target is not None and str(target) != str(elem.S):
                    elem.S = Name(str(target))
                    report.bump("elements given the type their role map named")
            for key in remapped:
                del rm[key]
                report.bump("standard types no longer remapped")
    return _rolemap(tree)


def _report_unmapped(tree, rolemap, report: Report) -> None:
    counts = collections.Counter(
        str(e.S) for e, _p in _walk(tree)
        if _resolve(str(e.S), rolemap) not in STANDARD_TYPES)
    for role, n in counts.most_common():
        report.needs_person.append(
            f"Tag {role[1:]} ({n} element(s)) maps to no standard type. "
            "Name one for it under role_map: in the config.")


def _artifact_tags(tree, rolemap, pages, ptree: ParentTree,
                   artifact_mcids, report: Report) -> None:
    """Elements named Artifact. InDesign writes them for empty frames on a
    book's first and last pages; Artifact is not a structure type, and what
    they hold is meant to be furniture, so it becomes that."""
    for elem, parent, pg in list(_walk_pg(tree)):
        if str(elem.S) != "/Artifact" or _resolve("/Artifact", rolemap) in STANDARD_TYPES:
            continue
        keys = _mcids(elem, pages, True, pg)
        _detach(elem, parent, tree)
        ptree.clear(keys)
        for p, m in keys:
            artifact_mcids[p].add(m)
        report.bump("Artifact tags made artifacts")


def _fix_lists(pdf, tree, rolemap, pages, ptree: ParentTree,
               report: Report) -> None:
    """A list item holds a label and a body, and nothing else. InDesign
    puts a nested list beside the body instead of in it."""
    for elem, _parent, pg in list(_walk_pg(tree)):
        if _resolve(str(elem.S), rolemap) != "/LI":
            continue
        kids = _kids(elem)
        roles = [_resolve(str(k.S), rolemap) if _is_elem(k) else None
                 for k in kids]
        if all(r in ("/Lbl", "/LBody") for r in roles):
            continue
        new: list = []
        body = None
        for kid, role in zip(kids, roles):
            if role == "/Lbl":
                new.append(kid)
                body = None
                continue
            if role == "/LBody":
                new.append(kid)
                body = kid
                continue
            if body is None:
                body = _new_elem(pdf, "/LBody", elem, page=pg)
                new.append(body)
            _move_kid(pdf, kid, pg, body, pages, ptree)
        elem.K = Array(new)
        report.bump("list items repaired")


def _table_rows(table, rolemap) -> List[Tuple[Dictionary, str]]:
    rows = []
    for kid in _kids(table):
        if not _is_elem(kid):
            continue
        role = _resolve(str(kid.S), rolemap)
        if role == "/TR":
            rows.append((kid, "/TBody"))
        elif role in ("/THead", "/TBody", "/TFoot"):
            for row in _kids(kid):
                if _is_elem(row) and _resolve(str(row.S), rolemap) == "/TR":
                    rows.append((row, role))
    return rows


def _cells(row, rolemap) -> list:
    return [k for k in _kids(row) if _is_elem(k)
            and _resolve(str(k.S), rolemap) in ("/TH", "/TD")]


def _row_widths(rows_cells: List[list]) -> List[int]:
    """Columns each row fills, counting spans from rows above."""
    taken: Dict[int, Set[int]] = collections.defaultdict(set)
    widths = []
    for r, cells in enumerate(rows_cells):
        col = 0
        for cell in cells:
            while col in taken[r]:
                col += 1
            cs = max(1, _int_attr(cell, "/ColSpan"))
            rs = max(1, _int_attr(cell, "/RowSpan"))
            for rr in range(r, r + rs):
                taken[rr].update(range(col, col + cs))
            col += cs
        widths.append(max(taken[r]) + 1 if taken[r] else 0)
    return widths


def _extent(cell, pg, pages, text: PageText):
    """(page, left, right) of a cell's printed text, or None."""
    keys = _mcids(cell, pages, True, pg)
    if not keys or len({p for p, _m in keys}) != 1:
        return None
    page = keys[0][0]
    wanted = {m for _p, m in keys}
    xs = [(float(ch["x0"]), float(ch["x1"])) for ch in text.chars(page)
          if ch.get("mcid") in wanted and (ch.get("text") or "").strip()]
    if not xs:
        return None
    return page, min(a for a, _b in xs), max(b for _a, b in xs)


def _fix_grid(pdf, table, rows, rolemap, pg_of, pages, text: PageText,
              report: Report) -> bool:
    """Make every row of `table` the same width. True if it already is or
    now is.

    Two causes account for the uneven tables in the run. A cell spanning
    the table counts one more column than any other row has, because a
    column that is empty all the way down was left out; and InDesign leaves
    an empty cell out of its row, so the row is short and every cell after
    the gap reads under the wrong header. The first is trimmed. The second
    is put right from where each cell's text is printed: the columns are
    read off the full rows on the same page, and an empty cell goes in
    wherever a column has no text. A row that cannot be placed that way is
    left for a person."""
    cells_by_row = [_cells(row, rolemap) for row, _s in rows]
    widths = _row_widths(cells_by_row)
    if len(set(widths)) <= 1:
        return True
    if any(_int_attr(c, "/RowSpan") > 1 for cells in cells_by_row for c in cells):
        return False

    plain = {w for w, cells in zip(widths, cells_by_row)
             if all(_int_attr(c, "/ColSpan") <= 1 for c in cells)}
    if len(plain) == 1:
        target = plain.pop()
        for w, cells in zip(widths, cells_by_row):
            if w <= target:
                continue
            wide = max(cells, key=lambda c: _int_attr(c, "/ColSpan"))
            span = _int_attr(wide, "/ColSpan") - (w - target)
            if span >= 1:
                _set_table_attr(wide, "/ColSpan", span)
                report.bump("table column spans trimmed")
        widths = _row_widths(cells_by_row)
        if len(set(widths)) <= 1:
            return True

    full = max(widths)
    extents = {id(c): _extent(c, pg_of.get(c.objgen), pages, text)
               for cells in cells_by_row for c in cells}

    # The columns, read off the rows that fill the table and print in every
    # cell: where one column's text ends and the next one's starts.
    columns: Dict[int, List[float]] = {}
    for page in {e[0] for e in extents.values() if e}:
        lo = [float("inf")] * full
        hi = [float("-inf")] * full
        refs = 0
        for w, cells in zip(widths, cells_by_row):
            if w != full or not all(extents[id(c)] and extents[id(c)][0] == page
                                    for c in cells):
                continue
            refs += 1
            j = 0
            for c in cells:
                k = max(1, _int_attr(c, "/ColSpan"))
                lo[j] = min(lo[j], extents[id(c)][1])
                hi[j + k - 1] = max(hi[j + k - 1], extents[id(c)][2])
                j += k
        bounds = []
        for j in range(1, full):
            if not (hi[j - 1] > float("-inf") and lo[j] < float("inf")
                    and hi[j - 1] < lo[j]):
                break
            bounds.append((hi[j - 1] + lo[j]) / 2)
        if refs and len(bounds) == full - 1:
            columns[page] = bounds

    fixed = True
    for (row, section), cells, w in zip(rows, cells_by_row, widths):
        if w == full:
            continue
        ext = [extents[id(c)] for c in cells]
        known = [e for e in ext if e]
        page = known[0][0] if known else None
        bounds = columns.get(page)
        if bounds is None or any(e and e[0] != page for e in ext):
            fixed = False
            continue

        # A cell goes in the column its text is centred in (a spanning cell,
        # from where its text starts); a blank cell in the first free column
        # after the cell before it.
        def column(x: float) -> int:
            return sum(1 for b in bounds if b <= x)

        slots: list = []
        last = -1
        for c, e in zip(cells, ext):
            k = max(1, _int_attr(c, "/ColSpan"))
            if e is None:
                slots.append(None)
                continue
            start = column(e[1]) if k > 1 else column((e[1] + e[2]) / 2)
            if start <= last or start + k > full:
                break
            slots.append((start, k))
            last = start + k - 1
        else:
            free = 0
            for i, c in enumerate(cells):
                k = max(1, _int_attr(c, "/ColSpan"))
                if slots[i] is None:
                    upper = next((t[0] for t in slots[i + 1:] if t), full)
                    if free + k > upper:
                        break
                    slots[i] = (free, k)
                free = slots[i][0] + slots[i][1]
            else:
                all_th = all(_resolve(str(c.S), rolemap) == "/TH" for c in cells)
                role = "/TH" if section == "/THead" or all_th else "/TD"
                others = [k for k in _kids(row) if not any(
                    isinstance(k, Dictionary) and k.objgen == c.objgen
                    for c in cells)]
                new: list = []
                j = 0
                for (start, k), c in zip(slots, cells):
                    while j < start:
                        new.append(_new_elem(pdf, role, row))
                        report.bump("empty table cells added")
                        j += 1
                    new.append(c)
                    j = start + k
                while j < full:
                    new.append(_new_elem(pdf, role, row))
                    report.bump("empty table cells added")
                    j += 1
                row.K = Array(new + others)
                continue
        fixed = False
    return fixed and len(set(_row_widths(
        [_cells(row, rolemap) for row, _s in rows]))) <= 1


def _prune_headers(table, ids: Set[str], report: Report) -> None:
    """A cell's Headers name header cells by ID. InDesign names one for
    each grid position a header covers, including the positions a merged
    header fills without a cell of its own, so some name nothing. Those
    names go; the ones that resolve stay."""
    for cell, _parent in _walk(table):
        a = cell.get("/A")
        for d in (list(a) if isinstance(a, Array) else [a]):
            if not isinstance(d, Dictionary) or "/Headers" not in d:
                continue
            names = d.Headers
            names = list(names) if isinstance(names, Array) else [names]
            keep = [n for n in names if str(n) in ids]
            if len(keep) != len(names):
                if keep:
                    d.Headers = Array(keep)
                else:
                    del d["/Headers"]
                report.bump("table header references that named nothing removed")


def _fix_tables(pdf, tree, rolemap, pages, ptree: ParentTree,
                text: PageText, artifact_mcids, report: Report) -> None:
    walk = list(_walk_pg(tree))
    pg_of = {e.objgen: pg for e, _p, pg in walk}
    ids = {str(e.ID) for e, _p, _pg in walk if "/ID" in e}
    for table, _parent, pg in walk:
        if _resolve(str(table.S), rolemap) != "/Table":
            continue
        # InDesign repeats header rows at the top of each page a table runs
        # onto, and tags each repeat as a THead of its own. A repeat that
        # reads the same as the first is furniture; one that does not is
        # body.
        heads = [k for k in _kids(table) if _is_elem(k)
                 and _resolve(str(k.S), rolemap) == "/THead"]
        first = (text.by_mcid(_mcids(heads[0], pages, True,
                                     pg_of.get(heads[0].objgen, pg)))[0]
                 if heads else "")
        for extra in heads[1:]:
            keys = _mcids(extra, pages, True, pg_of.get(extra.objgen, pg))
            words = text.by_mcid(keys)[0]
            if words and words == first:
                _detach(extra, table, tree)
                ptree.clear(keys)
                for p, m in keys:
                    artifact_mcids[p].add(m)
                report.bump("repeated table headers made artifacts")
            else:
                extra.S = Name.TBody
                report.bump("extra table headers made body rows")

        rows = _table_rows(table, rolemap)
        for row, section in rows:
            cells = _cells(row, rolemap)
            all_th = all(_resolve(str(c.S), rolemap) == "/TH" for c in cells)
            for c in cells:
                if (_resolve(str(c.S), rolemap) != "/TH"
                        or _attr(c, "/Scope") is not None):
                    continue
                scope = Name.Column if section == "/THead" or all_th else Name.Row
                _set_table_attr(c, "/Scope", scope)
                report.bump("table header scopes set")

        _prune_headers(table, ids, report)
        if not any(_resolve(str(c.S), rolemap) == "/TH"
                   for row, _s in rows for c in _cells(row, rolemap)):
            keys = _mcids(table, pages, True, pg)
            report.needs_person.append(
                f"Table on page {keys[0][0] + 1 if keys else '?'} has no "
                "header cells. Say which row or column heads it (or that "
                "it is layout, not a table).")

        added = report.changes.get("empty table cells added", 0)
        placed = _fix_grid(pdf, table, rows, rolemap, pg_of, pages, text, report)
        added = report.changes.get("empty table cells added", 0) - added
        keys = _mcids(table, pages, True, pg)
        where = keys[0][0] + 1 if keys else "?"
        if not placed:
            widths = _row_widths([_cells(r, rolemap) for r, _s in rows])
            report.needs_person.append(
                f"Table on page {where}: its rows are {sorted(set(widths))} "
                "columns wide and where the missing cells go could not be "
                "read from the page.")
        elif added:
            report.needs_person.append(
                f"Table on page {where}: {added} empty cell(s) put back where "
                "a column printed nothing. Check each row reads under the "
                "right header.")


def _adopt_stories(pdf, tree, rolemap, pages, ptree: ParentTree,
                   page_ops: Dict[int, list], scans, text: PageText,
                   artifact_mcids, report: Report) -> None:
    """Marked content no element holds, linked into the tree.

    InDesign marks every paragraph with its style's export tag, but leaves a
    story out of the structure when it is not in the Articles panel; in
    this run that is most often the contributors list, an appendix or a
    chapter's references. The text is real and the tags are already in the
    page, so each such run becomes a Div after the element that precedes it
    in the content, and its lines become paragraphs where the tags and the
    lines say one ends: a change of tag, a line that stops short of the
    measure, or a gap wider than the leading. Marked content that draws
    nothing becomes an artifact."""
    owners: Set[Tuple[int, int]] = set()
    holder: Dict[Tuple[int, int], Dictionary] = {}
    for elem, _parent, pg in _walk_pg(tree):
        for kid in _kids(elem):
            key = _kid_key(kid, pg, pages)
            if key is not None:
                owners.add(key)
                holder[key] = elem

    runs: List[Tuple[Optional[Dictionary], list]] = []
    anchor = None
    current: Optional[list] = None
    for index in sorted(page_ops):
        for item in page_ops[index]:
            if str(item.operator) != "BDC" or len(item.operands) < 2:
                continue
            props = item.operands[1]
            if not isinstance(props, Dictionary) or "/MCID" not in props:
                continue
            key = (index, int(props.MCID))
            if key in owners:
                anchor = holder[key]
                current = None
                continue
            if key[1] in artifact_mcids.get(index, ()):
                continue
            if current is None:
                current = []
                runs.append((anchor, current))
            current.append((index, key[1], str(item.operands[0])))
    if not runs:
        return

    top = next((k for k in _kids(tree) if _is_elem(k)), None)
    adopted_pages: Set[int] = set()
    for anchor, items in runs:
        painted = [(p, m, tag) for p, m, tag in items
                   if p in scans and m in scans[p].painted]
        for p, m, _tag in items:
            if not (p in scans and m in scans[p].painted):
                artifact_mcids[p].add(m)
                report.bump("empty marked content made artifacts")
        if not painted:
            continue

        # Where the run goes: after the block that precedes it.
        if anchor is not None:
            block = anchor
            while True:
                up = block.get("/P")
                if not _is_elem(up) or _resolve(str(up.S), rolemap) in GROUPING:
                    break
                block = up
            parent = block.get("/P")
            if not _is_elem(parent):
                parent = tree
        else:
            parent, block = (top if top is not None else tree), None

        div = _new_elem(pdf, "/Div", parent)
        kids = _kids(parent)
        at = 0
        if block is not None:
            at = next((i + 1 for i, k in enumerate(kids)
                       if isinstance(k, Dictionary) and k.objgen == block.objgen),
                      len(kids))
        parent.K = Array(kids[:at] + [div] + kids[at:])

        # Lines: where each MCID's printed text starts and ends.
        geo: Dict[Tuple[int, int], Optional[tuple]] = {}
        measure: Dict[int, float] = collections.defaultdict(float)
        left: Dict[int, float] = collections.defaultdict(lambda: float("inf"))
        for p, m, _tag in painted:
            xs = [ch for ch in text.chars(p)
                  if ch.get("mcid") == m and (ch.get("text") or "").strip()]
            if not xs:
                geo[(p, m)] = None
                continue
            g = (float(xs[0]["top"]), float(xs[-1]["top"]),
                 float(xs[0]["x0"]), max(float(c["x1"]) for c in xs),
                 float(xs[0].get("size") or 10))
            geo[(p, m)] = g
            measure[p] = max(measure[p], g[3])
            left[p] = min(left[p], g[2])

        # Which MCIDs begin a line, how far in that line starts, and
        # whether the line before it stopped short (or was a heading).
        begins: Dict[Tuple[int, int], float] = {}
        after_short: Dict[Tuple[int, int], bool] = {}
        last_top, last_page, last_end, last_heading = None, None, 0.0, True
        for p, m, tag in painted:
            g = geo[(p, m)]
            heading = _resolve(tag, rolemap) in HEADING_LEVEL
            if not g:
                continue
            if last_page != p or last_top is None or abs(g[0] - last_top) > 2.0:
                if not heading:
                    begins[(p, m)] = g[2] - left[p]
                    after_short[(p, m)] = last_heading or (
                        last_page is not None
                        and last_end < measure[last_page] - SHORT_LINE)
                last_end = g[3]
            else:
                last_end = max(last_end, g[3])
            last_top, last_page, last_heading = g[1], p, heading

        # A story set with an indent (a first-line indent, or a reference
        # list's hanging one) starts its lines at more than one place, and
        # paragraphs start at the place whose lines most often follow a
        # short line. A story set flush has only the line ends to go by.
        start_at = None
        groups: List[List[Tuple[float, bool]]] = []
        for key, x in sorted(begins.items(), key=lambda kv: kv[1]):
            if groups and x - groups[-1][-1][0] <= 2.0:
                groups[-1].append((x, after_short[key]))
            else:
                groups.append([(x, after_short[key])])
        big = [g for g in groups if len(g) >= 2 and len(g) >= 0.1 * len(begins)]
        if len(big) >= 2 and sum(len(g) for g in big) >= 0.8 * len(begins):
            scored = sorted(((sum(1 for _x, s in g if s) / len(g), g) for g in big),
                            key=lambda t: -t[0])
            if scored[0][0] >= 0.8 and scored[0][0] - scored[1][0] >= 0.15:
                g = scored[0][1]
                start_at = (g[0][0], g[-1][0])

        para = None
        para_role = None
        line_top = None
        line_end = 0.0
        line_page = None
        for p, m, tag in painted:
            role = _resolve(tag, rolemap)
            kind = role if role in BLOCK else "/P"
            g = geo[(p, m)]
            new_para = para is None or kind != para_role
            if (not new_para and (p, m) in begins
                    and kind not in HEADING_LEVEL and kind != "/Figure"):
                if start_at is not None:
                    new_para = start_at[0] - 2 <= begins[(p, m)] <= start_at[1] + 2
                elif line_page is not None and line_end < measure[line_page] - SHORT_LINE:
                    new_para = True
                elif (line_page == p and line_top is not None
                      and g[0] - line_top > 2.2 * g[4]):
                    new_para = True
            if new_para:
                # The page's own tag where it names a block, so the role
                # map reads it as it reads the rest of the book.
                para = _new_elem(pdf, tag if role == kind else kind, div,
                                 page=pdf.pages[p].obj)
                _append_kid(div, para)
                para_role = kind
                report.bump("paragraphs added from untagged stories")
                line_top, line_end = None, 0.0
            _append_kid(para, _mcid_kid(pdf, m, p, para.get("/Pg")))
            ptree.set_mcid(p, m, para)
            if g:
                if (p, m) in begins or line_page != p or line_top is None:
                    line_end = g[3]
                else:
                    line_end = max(line_end, g[3])
                line_top, line_page = g[1], p
            adopted_pages.add(p)
        report.bump("untagged stories added to the structure")
        prose = [(p, m) for p, m, tag in painted
                 if _resolve(tag, rolemap) != "/Figure"]
        if not prose:
            continue
        words = " ".join(text.by_mcid([k])[0] for k in prose[:12])
        first, last = prose[0][0] + 1, prose[-1][0] + 1
        span = f"p.{first}" if first == last else f"pp.{first}-{last}"
        report.needs_person.append(
            f"{span}: text that was in no structure element now is, as "
            f"paragraphs split by indent or where lines end short: "
            f"\"{words[:70]}\". Check the paragraph breaks.")


def _tag_links(pdf, tree, rolemap, pages, ptree: ParentTree,
               text: PageText, report: Report) -> None:
    """Put every link annotation in a Link element (PDF/UA-1 7.18.5).

    Some exports hold the Link elements, each with an object reference to
    an annotation that is a copy of the one on the page; the page's own
    annotation has no StructParent and verapdf counts it untagged. Those
    are pointed back at the page's annotation. A link with no element at all
    gets one: around the marked content its rectangle covers, where that is
    wholly inside it, or holding only the annotation beside the text it sits
    on."""
    on_page: Dict[tuple, int] = {}
    for index, page in enumerate(pdf.pages):
        for annot in page.obj.get("/Annots") or []:
            if isinstance(annot, Dictionary):
                on_page[annot.objgen] = index

    def rect(obj):
        try:
            v = [float(x) for x in obj.Rect]
        except Exception:
            return None
        return (round(min(v[0], v[2])), round(min(v[1], v[3])),
                round(max(v[0], v[2])), round(max(v[1], v[3])))

    # References to copies, keyed by page and rectangle.
    stray: Dict[tuple, list] = collections.defaultdict(list)
    holders: Dict[Tuple[int, int], Dictionary] = {}
    for elem, _parent, pg in _walk_pg(tree):
        for kid in _kids(elem):
            key = _kid_key(kid, pg, pages)
            if key is not None:
                holders[key] = elem
            if not (isinstance(kid, Dictionary) and kid.get("/Type") == Name.OBJR):
                continue
            obj = kid.get("/Obj")
            if not isinstance(obj, Dictionary) or obj.objgen in on_page:
                continue
            if obj.get("/Subtype") != Name.Link:
                continue
            kpg = kid.get("/Pg", obj.get("/P", pg))
            if kpg is None or kpg.objgen not in pages:
                continue
            stray[(pages[kpg.objgen], rect(obj))].append((elem, kid, obj))

    def is_link(elem) -> bool:
        return _is_elem(elem) and _resolve(str(elem.S), rolemap) == "/Link"

    # Which live element references each annotation on a page.
    referenced: Dict[tuple, Dictionary] = {}
    for elem, _parent, _pg in _walk_pg(tree):
        for kid in _kids(elem):
            if (isinstance(kid, Dictionary) and kid.get("/Type") == Name.OBJR
                    and isinstance(kid.get("/Obj"), Dictionary)
                    and kid.Obj.objgen in on_page):
                referenced.setdefault(kid.Obj.objgen, elem)

    for index, page in enumerate(pdf.pages):
        annots = page.obj.get("/Annots")
        if not isinstance(annots, Array):
            continue
        chars = None
        for annot in annots:
            if not isinstance(annot, Dictionary) or annot.get("/Subtype") != Name.Link:
                continue
            # Already referenced by a live element: make the annotation
            # point back at it, and if it is not a Link, wrap the
            # reference in one.
            holder = referenced.get(annot.objgen)
            if holder is not None:
                wrapped = False
                if not is_link(holder):
                    k = holder.get("/K")
                    kids = list(k) if isinstance(k, Array) else ([k] if k is not None else [])
                    for i, kid in enumerate(kids):
                        if (isinstance(kid, Dictionary)
                                and kid.get("/Type") == Name.OBJR
                                and kid.get("/Obj") is not None
                                and kid.Obj.objgen == annot.objgen):
                            link = _new_elem(pdf, "/Link", holder, [kid])
                            kids[i] = link
                            holder.K = Array(kids)
                            holder = link
                            wrapped = True
                            report.bump("links tagged")
                            break
                key = annot.get("/StructParent")
                current = ptree.get(int(key)) if key is not None else None
                if not (_is_elem(current) and current.objgen == holder.objgen):
                    if key is not None:
                        ptree.put(int(key), holder)
                    else:
                        annot.StructParent = ptree.add(holder)
                    if not wrapped:
                        report.bump("link annotations pointed back at their Link")
                continue
            # Pointing at an element that does not reference it, or one the
            # tree no longer holds, is as untagged as pointing nowhere.
            if "/StructParent" in annot:
                del annot["/StructParent"]

            box = rect(annot)
            copies = stray.get((index, box))
            if copies:
                elem, objr, old = copies.pop(0)
                objr.Obj = annot
                key = old.get("/StructParent")
                if key is not None and ptree.get(int(key)) is not None \
                        and ptree.get(int(key)).objgen == elem.objgen:
                    annot.StructParent = int(key)
                else:
                    annot.StructParent = ptree.add(elem)
                report.bump("link tags reconnected to their annotations")
                continue

            # No element: find the text under the rectangle.
            if chars is None:
                chars = text.chars(index)
            x0, y0, x1, y1 = box
            h = text.height(index)
            inside: Dict[int, int] = collections.Counter()
            total: Dict[int, int] = collections.Counter()
            for ch in chars:
                m = ch.get("mcid")
                if m is None or not (ch.get("text") or "").strip():
                    continue
                total[m] += 1
                cx = (float(ch["x0"]) + float(ch["x1"])) / 2
                cy = h - (float(ch["top"]) + float(ch["bottom"])) / 2
                if x0 - 1 <= cx <= x1 + 1 and y0 - 1 <= cy <= y1 + 1:
                    inside[m] += 1
            under = [m for m in sorted(inside) if (index, m) in holders]
            objr = Dictionary(Type=Name.OBJR, Obj=annot, Pg=page.obj)
            linked = next((holders[(index, m)] for m in under
                           if is_link(holders[(index, m)])), None)
            if linked is not None:
                _append_kid(linked, objr)
                annot.StructParent = ptree.add(linked)
                report.bump("links tagged")
                continue
            if under:
                owner = holders[(index, under[0])]
            else:
                # Nothing printed under it: the nearest tagged text.
                best = None
                for ch in chars:
                    m = ch.get("mcid")
                    if m is None or (index, m) not in holders:
                        continue
                    cx = (float(ch["x0"]) + float(ch["x1"])) / 2
                    cy = h - (float(ch["top"]) + float(ch["bottom"])) / 2
                    d = (max(x0 - cx, 0, cx - x1) ** 2
                         + max(y0 - cy, 0, cy - y1) ** 2)
                    if best is None or d < best[0]:
                        best = (d, m)
                if best is None:
                    owner = next((k for k in _kids(tree) if _is_elem(k)), None)
                    under = []
                    if owner is None:
                        continue
                else:
                    owner = holders[(index, best[1])]
                    under = [best[1]]
            owner_pg = _owner_pg(owner)
            k = owner.get("/K")
            kids = list(k) if isinstance(k, Array) else ([k] if k is not None else [])
            whole = {m for m in under if inside.get(m) == total.get(m)
                     and holders.get((index, m)) is owner}
            link = _new_elem(pdf, "/Link", owner, page=page.obj)
            new_kids, placed = [], False
            for kid in kids:
                key = _kid_key(kid, owner_pg, pages)
                if key is not None and key[0] == index and key[1] in whole:
                    _append_kid(link, _mcid_kid(pdf, key[1], index, link.get("/Pg")))
                    ptree.set_mcid(index, key[1], link)
                    holders[(index, key[1])] = link
                    if not placed:
                        new_kids.append(link)
                        placed = True
                    continue
                new_kids.append(kid)
                if (not placed and not whole and key is not None
                        and key[0] == index and under and key[1] == under[0]):
                    new_kids.append(link)
                    placed = True
            if not placed:
                new_kids.append(link)
            _append_kid(link, objr)
            owner.K = Array(new_kids)
            annot.StructParent = ptree.add(link)
            report.bump("links tagged")


def _owner_pg(elem):
    """The page an element's bare MCIDs are on, from it or an ancestor."""
    seen = 0
    while _is_elem(elem) and seen < 64:
        if "/Pg" in elem:
            return elem.Pg
        elem = elem.get("/P")
        seen += 1
    return None


def _form_marks(pdf, tree, pages, ptree: ParentTree, report: Report) -> None:
    """Marked content inside forms that the tree cannot hold as it stands.

    A form drawn more than once can carry no MCIDs (PDF/UA-1 7.20): one
    piece of marked content would be in the tree once and on the page many
    times. InDesign draws running heads that way, and sometimes draws one
    from a form used once whose MCID no element holds. Both are furniture,
    so those marks become pagination artifacts and any element holding
    them lets them go. A form used once whose marks an element holds is
    left as it is."""
    uses: Dict[tuple, int] = collections.Counter()
    forms: Dict[tuple, object] = {}

    def count(resources, ops, depth=0):
        xobjects = (resources.get("/XObject")
                    if isinstance(resources, Dictionary) else None)
        if not isinstance(xobjects, Dictionary) or depth > 4:
            return
        for operands, op in ops:
            if str(op) != "Do" or not operands:
                continue
            xobj = xobjects.get(str(operands[0]))
            if not isinstance(xobj, pikepdf.Stream) or xobj.get("/Subtype") != Name.Form:
                continue
            uses[xobj.objgen] += 1
            if xobj.objgen not in forms:
                forms[xobj.objgen] = xobj
                try:
                    inner = pikepdf.parse_content_stream(xobj)
                except Exception:
                    continue
                count(xobj.get("/Resources"), inner, depth + 1)

    for page in pdf.pages:
        try:
            count(page.obj.get("/Resources"), pikepdf.parse_content_stream(page))
        except Exception:
            continue

    held: Dict[tuple, Set[int]] = collections.defaultdict(set)
    for elem, _parent, _pg in _walk_pg(tree):
        for kid in _kids(elem):
            if (isinstance(kid, Dictionary) and kid.get("/Type") == Name.MCR
                    and kid.get("/Stm") is not None):
                held[kid.Stm.objgen].add(int(kid.MCID))

    marked: Set[tuple] = set()
    for key, xobj in forms.items():
        shared = uses[key] > 1
        try:
            ops = pikepdf.parse_content_stream(xobj)
        except Exception:
            continue
        out, changed, kept = [], False, 0
        for item in ops:
            operands = item.operands
            if (str(item.operator) == "BDC" and len(operands) > 1
                    and isinstance(operands[1], Dictionary)
                    and "/MCID" in operands[1]):
                if shared or int(operands[1].MCID) not in held.get(key, ()):
                    out.append(ContentStreamInstruction(
                        [Name.Artifact, Dictionary(Type=Name.Pagination)],
                        Operator("BDC")))
                    changed = True
                    continue
                kept += 1
            out.append(item)
        if not changed:
            continue
        xobj.write(pikepdf.unparse_content_stream(out))
        if shared:
            marked.add(key)
        if not kept and "/StructParents" in xobj:
            ptree.drop(int(xobj.StructParents))
            del xobj["/StructParents"]
        report.bump("running heads in forms made artifacts")
    if not marked:
        return
    for elem, parent, _pg in list(_walk_pg(tree)):
        kids = _kids(elem)
        keep = [k for k in kids if not (
            isinstance(k, Dictionary) and k.get("/Type") == Name.MCR
            and k.get("/Stm") is not None and k.Stm.objgen in marked)]
        if len(keep) != len(kids):
            elem.K = Array(keep)
            if not keep:
                _detach(elem, parent, tree)


def _name_oc_configs(root, report: Report) -> None:
    """Every optional content configuration has a name (PDF/UA-1 7.10)."""
    oc = root.get("/OCProperties")
    if not isinstance(oc, Dictionary):
        return
    configs = [oc.get("/D")] + list(oc.get("/Configs") or [])
    for n, config in enumerate(configs):
        if isinstance(config, Dictionary) and "/Name" not in config:
            config.Name = pikepdf.String("Layers" if n == 0 else f"Layers {n}")
            report.bump("layer configurations named")


# --------------------------------------------------------------------------
# The pass
# --------------------------------------------------------------------------

def _heading_text_title_case(text: str, meta: FileMeta) -> str:
    """InDesign sets a chapter title in All Caps, so the glyphs are capitals.
    Where they match the file's own title, the title reads better."""
    if text and text.isupper() and meta.title:
        if " ".join(text.split()).lower() == " ".join(meta.title.split()).lower():
            return meta.title
    return text


def _set_metadata(pdf, meta: FileMeta, language: str, claim: bool) -> None:
    with pdf.open_metadata(set_pikepdf_as_editor=False) as xmp:
        if meta.title:
            xmp["dc:title"] = meta.title
        if meta.creators:
            xmp["dc:creator"] = meta.creators
        if language:
            xmp["dc:language"] = [language]
        if meta.doi:
            xmp["dc:identifier"] = f"https://doi.org/{meta.doi}"
        if meta.publisher:
            xmp["dc:publisher"] = [meta.publisher]
        if claim:
            xmp["pdfuaid:part"] = "1"
        elif "pdfuaid:part" in xmp:
            del xmp["pdfuaid:part"]


def remediate(src: Path, dst: Path, config: dict, claim: bool = True) -> Report:
    """Write a fixed copy of `src` to `dst`. `src` is never written."""
    report = Report(path=str(src))
    meta = meta_for(config, src.name)
    language = str(config.get("language") or "")
    lang_fix = {str(k): language for k in (config.get("language_fixes") or [])}
    fig_config = {str(k): v for k, v in (config.get("figures") or {}).items()}

    pdf = pikepdf.open(str(src))
    root = pdf.Root
    tree = root.get("/StructTreeRoot")
    elements = list(_walk(tree)) if tree is not None else []
    substantive = [e for e, _p in elements
                   if str(e.S) not in ("/Document",)]
    if tree is None or not substantive:
        report.skipped = (
            "The file has no structure tree, or one with nothing in it. "
            "Tagging it is a matter of reading the page, which this pass "
            "does not do: re-export it tagged, or cut the same pages from "
            "a tagged full-book file (`cut_untagged_from:`, or `cut_from:` "
            "for this file, in the config).")
        report.needs_person.append(report.skipped)
        pdf.close()
        return report

    text = PageText(src)
    try:
        pages = _page_index(pdf)
        rolemap = _fix_roles(tree, config, report)
        ptree = ParentTree(pdf, tree)
        artifact_mcids: Dict[int, Set[int]] = collections.defaultdict(set)

        # Catalog: language, title shown, tagged.
        if language and str(root.get("/Lang", "")) != language:
            root.Lang = pikepdf.String(language)
            report.bump("document language set")
        vp = root.get("/ViewerPreferences")
        if not isinstance(vp, Dictionary):
            vp = Dictionary()
            root.ViewerPreferences = vp
        if not vp.get("/DisplayDocTitle", False):
            vp.DisplayDocTitle = True
            report.bump("title shown in place of file name")
        mi = root.get("/MarkInfo")
        if not isinstance(mi, Dictionary):
            root.MarkInfo = Dictionary(Marked=True)
        elif not mi.get("/Marked", False):
            mi.Marked = True

        # Content streams, parsed once: what each MCID paints, for the
        # repairs and the figures.
        scans: Dict[int, StreamScan] = {}
        page_ops: Dict[int, list] = {}
        for index, page in enumerate(pdf.pages):
            try:
                ops = pikepdf.parse_content_stream(page)
            except Exception as exc:
                report.needs_person.append(
                    f"Page {index + 1}: content stream unreadable ({exc}).")
                continue
            page_ops[index] = ops
            res = page.obj.get("/Resources")
            xobjects = res.get("/XObject") if isinstance(res, Dictionary) else None
            scans[index] = _scan(ops, xobjects)

        # The structure itself, before anything reads it.
        _artifact_tags(tree, rolemap, pages, ptree, artifact_mcids, report)
        _report_unmapped(tree, rolemap, report)
        _adopt_stories(pdf, tree, rolemap, pages, ptree, page_ops, scans,
                       text, artifact_mcids, report)
        _fix_lists(pdf, tree, rolemap, pages, ptree, report)
        _fix_tables(pdf, tree, rolemap, pages, ptree, text, artifact_mcids,
                    report)
        _form_marks(pdf, tree, pages, ptree, report)
        elements = list(_walk(tree))

        # Structure element languages.
        for elem, _parent in elements:
            lang = elem.get("/Lang")
            if lang is not None and str(lang) in lang_fix:
                elem.Lang = pikepdf.String(lang_fix[str(lang)])
                report.bump("language runs corrected")

        # Note IDs, kept in an IDTree so they resolve.
        used_ids = {str(e.ID) for e, _p in elements if "/ID" in e}
        id_tree = None
        n = 0
        for elem, _parent in elements:
            if _resolve(str(elem.S), rolemap) != "/Note" or "/ID" in elem:
                continue
            n += 1
            ident = f"note-{n}"
            while ident in used_ids:
                n += 1
                ident = f"note-{n}"
            used_ids.add(ident)
            elem.ID = pikepdf.String(ident)
            if id_tree is None:
                if "/IDTree" in tree:
                    id_tree = pikepdf.NameTree(tree.IDTree)
                else:
                    id_tree = pikepdf.NameTree.new(pdf)
                    tree.IDTree = id_tree.obj
            id_tree[ident] = elem
            report.bump("note IDs added")

        # Headings: start at one, never skip. The rule is
        # filters/heading-levels.lua's, so a rebuilt galley and a fixed
        # export of the same chapter come out with the same outline.
        stack: List[int] = []
        headings: List[Tuple[Dictionary, int]] = []
        for elem, _parent in elements:
            level = HEADING_LEVEL.get(_resolve(str(elem.S), rolemap))
            if level is None:
                continue
            while stack and stack[-1] >= level:
                stack.pop()
            stack.append(level)
            depth = len(stack)
            if depth != level:
                label, _top = text.by_mcid(_mcids(elem, pages))
                report.headings.append(
                    f"H{level} -> H{depth}: {label[:80]}")
                elem.S = Name(f"/H{depth}")
                report.bump("heading levels corrected")
            headings.append((elem, depth))

        # Figures.
        removed: List[Tuple[int, int]] = []
        for elem, parent in elements:
            if _resolve(str(elem.S), rolemap) != "/Figure":
                continue
            keys = _mcids(elem, pages)
            page_no = keys[0][0] + 1 if keys else None
            digests = []
            painted = False
            for p, m in keys:
                scan = scans.get(p)
                if scan and m in scan.painted:
                    painted = True
                    digests.extend(scan.digests(m))
            alt = str(elem.Alt) if "/Alt" in elem else ""
            entry = {"page": page_no, "images": sorted(set(digests)),
                     "alt_before": alt, "action": "kept"}
            settings = next((fig_config[d] for d in digests if d in fig_config),
                            None)
            if not painted:
                _detach(elem, parent, tree)
                removed.extend(keys)
                entry["action"] = "removed: draws nothing"
                report.bump("empty figures removed")
            elif settings and settings.get("artifact"):
                _detach(elem, parent, tree)
                removed.extend(keys)
                for p, m in keys:
                    artifact_mcids[p].add(m)
                entry["action"] = "made an artifact (config)"
                report.bump("figures made artifacts")
            elif settings and settings.get("alt"):
                elem.Alt = pikepdf.String(str(settings["alt"]).strip())
                entry["action"] = "alt set (config)"
                report.bump("figure alt text set")
            elif not alt:
                entry["action"] = "needs alt"
                report.needs_person.append(
                    f"Figure on page {page_no} has no alt text "
                    f"(image {', '.join(sorted(set(digests))) or 'vector'}).")
            elif AI_ALT.search(alt):
                entry["action"] = "AI alt, unchecked"
                report.needs_person.append(
                    f"Figure on page {page_no} carries InDesign's "
                    f"AI-generated alt, which nobody has checked: "
                    f"\"{alt.splitlines()[0][:90]}\".")
            report.figures.append(entry)
        ptree.clear(removed)

        # Rewrite the pages that need it.
        lang_seen: Dict[str, List[Tuple[int, int]]] = {}
        for index, ops in page_ops.items():
            new_ops, changed = _rewrite(
                ops, lang_fix, artifact_mcids.get(index, set()), True,
                report, index, lang_seen)
            if changed:
                page = pdf.pages[index]
                page.obj.Contents = pdf.make_stream(
                    pikepdf.unparse_content_stream(new_ops))
        drawn_outside, drawn_inside = set(), set()
        for index, ops in page_ops.items():
            res = pdf.pages[index].obj.get("/Resources")
            xobjects = res.get("/XObject") if isinstance(res, Dictionary) else None
            if not isinstance(xobjects, Dictionary):
                continue
            level = 0
            for item in ops:
                op = str(item.operator)
                if op in ("BDC", "BMC"):
                    level += 1
                elif op == "EMC":
                    level = max(0, level - 1)
                elif op == "Do" and item.operands:
                    xobj = xobjects.get(str(item.operands[0]))
                    if isinstance(xobj, pikepdf.Stream):
                        (drawn_inside if level else drawn_outside).add(xobj.objgen)
        seen_forms: Set[tuple] = set()
        for page in pdf.pages:
            _fix_properties(page.obj.get("/Resources"), lang_fix, report,
                            seen_forms)
            _fix_forms(pdf, page.obj.get("/Resources"), lang_fix, report,
                       seen_forms, lang_seen,
                       outside=drawn_outside - drawn_inside)

        # Every language other than the document's, with what it covers, so
        # a person can say whether it is real.
        for lang, keys in sorted(lang_seen.items()):
            # "en" in an en-US book reads in the same voice; only another
            # language is worth a person's time.
            if lang.split("-")[0].lower() == language.split("-")[0].lower():
                continue
            samples = []
            by_page = collections.defaultdict(list)
            for p, m in keys:
                if p >= 0:
                    by_page[p].append(m)
            for p, ms in sorted(by_page.items())[:6]:
                words, _top = text.by_mcid((p, m) for m in ms)
                samples.append(f"p.{p + 1}: {words[:90]}")
            state = "corrected" if lang in lang_fix else "left as tagged"
            report.languages[f"{lang} ({len(keys)} run(s), {state})"] = samples

        # Links: an element, a description and a tab order.
        _tag_links(pdf, tree, rolemap, pages, ptree, text, report)
        for index, page in enumerate(pdf.pages):
            annots = page.obj.get("/Annots")
            if not isinstance(annots, Array) or not len(annots):
                continue
            if page.obj.get("/Tabs") != Name.S:
                page.obj.Tabs = Name.S
                report.bump("pages given structure tab order")
            for annot in annots:
                if annot.get("/Subtype") != Name.Link or "/Contents" in annot:
                    continue
                label = text.in_rect(index, annot.Rect)
                action = annot.get("/A")
                uri = ""
                if isinstance(action, Dictionary) and "/URI" in action:
                    uri = str(action.URI)
                if not label:
                    label = _address(uri) if uri else "Link within this document"
                elif uri and _looks_like(label, uri):
                    # InDesign makes one link per line, so an address that
                    # wraps is two links reading "janelle.adsit@hum-" and
                    # "boldt.edu". Each is described as the whole address.
                    if _is_fragment(label):
                        label = _address(uri)
                elif uri:
                    label = f"{label} ({_address(uri)})"
                annot.Contents = pikepdf.String(label)
                report.bump("links described")

        _name_oc_configs(root, report)
        ptree.write()

        # Fonts: a CIDSet is optional, and a wrong one is an error.
        for obj in pdf.objects:
            if (isinstance(obj, Dictionary)
                    and obj.get("/Type") == Name.FontDescriptor
                    and "/CIDSet" in obj):
                del obj["/CIDSet"]
                report.bump("CIDSet entries removed")

        # Bookmarks from the corrected outline, where the file has none.
        outlines = root.get("/Outlines")
        has_outline = isinstance(outlines, Dictionary) and "/First" in outlines
        if not has_outline and len(headings) >= 2:
            with pdf.open_outline() as outline:
                parents: List[Tuple[int, object]] = []
                for elem, depth in headings:
                    if depth > BOOKMARK_DEPTH:
                        continue
                    keys = _mcids(elem, pages)
                    if not keys:
                        continue
                    label, top = text.by_mcid(keys)
                    label = _heading_text_title_case(label, meta)
                    if not label:
                        continue
                    item = pikepdf.OutlineItem(label, keys[0][0], "XYZ",
                                               left=0, top=top + 2)
                    while parents and parents[-1][0] >= depth:
                        parents.pop()
                    if parents:
                        parents[-1][1].children.append(item)
                    else:
                        outline.root.append(item)
                    parents.append((depth, item))
                    report.bump("bookmarks added")
            root.PageMode = Name.UseOutlines

        # Page labels from the folios, so page 1 of a chapter is called 19.
        if "/PageLabels" not in root:
            nums = labels_from_print(text, 0, len(pdf.pages))
            if nums is not None:
                root.PageLabels = Dictionary(Nums=Array(
                    [x for pair in nums for x in pair]))
                report.bump("page labels set")
        elif root.PageLabels.get("/Nums") is not None:
            # Labels already there are checked against the folios.
            nums, moved = labels_by_print(root.PageLabels.Nums, len(pdf.pages), text)
            if nums is not None:
                root.PageLabels.Nums = Array(nums)
                for key, n in moved.items():
                    report.bump(key, n)

        # Title, authors, identifier.
        if meta.title:
            pdf.docinfo["/Title"] = pikepdf.String(meta.title)
        if meta.creators:
            pdf.docinfo["/Author"] = pikepdf.String("; ".join(meta.creators))
        _set_metadata(pdf, meta, language, claim)
        report.bump("title and authors written")
        report.claimed_ua = claim

        dst.parent.mkdir(parents=True, exist_ok=True)
        pdf.save(str(dst))
        report.output = str(dst)
    finally:
        text.close()
        pdf.close()
    return report


def _address(uri: str) -> str:
    """A link's target the way a person would say it: an email address
    without mailto:, its query or its percent escapes."""
    if uri.lower().startswith("mailto:"):
        return urllib.parse.unquote(uri[7:].split("?", 1)[0])
    return uri


def _is_fragment(label: str) -> bool:
    """Visible text that is an address or a piece of one, not a word that
    happens to appear in it ("Kairos" for kairos.technorhetoric.net)."""
    label = label.strip()
    return not re.search(r"\s", label) and bool(re.search(r"[./@:\-\d]", label))


def _looks_like(label: str, uri: str) -> bool:
    """Whether the visible text already is the address."""
    squash = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    a, b = squash(label), squash(re.sub(r"^https?://", "", _address(uri)))
    return bool(a) and (a in b or b in a)


def unclaim(path: Path) -> None:
    """Take the PDF/UA identifier back out of a file verapdf failed."""
    with pikepdf.open(str(path), allow_overwriting_input=True) as pdf:
        with pdf.open_metadata(set_pikepdf_as_editor=False) as xmp:
            if "pdfuaid:part" in xmp:
                del xmp["pdfuaid:part"]
        pdf.save(str(path))


def validate(report: Report) -> None:
    """verapdf on the output, through the checker `assess` already trusts.
    The claim survives only a pass."""
    import assess

    path = Path(report.output)
    reading = assess.Assessment(path=path)
    assess._run_verapdf(reading, path)
    report.verapdf = reading.verapdf
    report.verapdf_note = reading.verapdf_note
    report.failed_rules = [
        {"clause": c.clause, "test": c.test_number,
         "instances": c.instances, "description": c.description}
        for c in reading.failed_clauses]
    if reading.verapdf is not True and report.claimed_ua:
        unclaim(path)
        report.claimed_ua = False


# --------------------------------------------------------------------------
# Cutting pages out of a tagged file
# --------------------------------------------------------------------------

def page_spec(spec) -> List[int]:
    """'213-215', '213–215, 217', 213 or [213, 214] as 0-based indexes.
    Pages are counted from the file's first page, not by printed folio."""
    if isinstance(spec, int) and not isinstance(spec, bool):
        parts = [str(spec)]
    elif isinstance(spec, (list, tuple)):
        parts = [str(p) for p in spec]
    else:
        parts = re.split(r"\s*,\s*", str(spec or "").strip())
    out: List[int] = []
    for part in parts:
        if not part:
            continue
        m = re.fullmatch(r"(\d+)\s*(?:[-\u2013]\s*(\d+))?", part.strip())
        if not m:
            raise ValueError(f"not a page or page range: {part!r}")
        first, last = int(m.group(1)), int(m.group(2) or m.group(1))
        if first < 1 or last < first:
            raise ValueError(f"not a page range: {part!r}")
        out.extend(range(first - 1, last))
    if not out:
        raise ValueError("no pages given")
    if out != sorted(set(out)):
        raise ValueError("pages must run forward with no repeats")
    return out


def _spec_text(pages: List[int]) -> str:
    runs, start = [], pages[0]
    for prev, cur in zip(pages, pages[1:] + [None]):
        if cur != prev + 1:
            runs.append(f"{start + 1}" if start == prev
                        else f"{start + 1}\u2013{prev + 1}")
            start = cur
    return ("p. " if len(pages) == 1 else "pp. ") + ", ".join(runs)


def _dest_page(pdf, dest):
    """The page a destination lands on, through a named destination if it
    is one; None for a destination in another file or one that is broken."""
    root = pdf.Root
    if isinstance(dest, (pikepdf.Name, pikepdf.String)):
        key, found = str(dest), None
        names = root.get("/Names")
        if isinstance(names, Dictionary) and "/Dests" in names:
            try:
                found = pikepdf.NameTree(names.Dests)[key.lstrip("/")]
            except KeyError:
                found = None
        if found is None and isinstance(root.get("/Dests"), Dictionary):
            found = root.Dests.get(key if key.startswith("/") else "/" + key)
        dest = found
    if isinstance(dest, Dictionary) and "/D" in dest:
        dest = dest.D
    if isinstance(dest, Array) and len(dest) and isinstance(dest[0], Dictionary):
        return dest[0]
    return None


def _label_ranges(pdf, pages: List[int]) -> Optional[Array]:
    """The /PageLabels /Nums the kept pages had in their old file, so a page
    printed 203 is still called 203."""
    labels = pdf.Root.get("/PageLabels")
    if not isinstance(labels, Dictionary):
        return None
    starts = sorted((int(k), v) for k, v in pikepdf.NumberTree(labels).items())
    nums: list = []
    last = None
    for new_index, old_index in enumerate(pages):
        rule = None
        for key, style in starts:
            if key > old_index:
                break
            rule = (key, style)
        if rule is None:
            continue
        key, style = rule
        number = int(style.get("/St", 1)) + old_index - key
        if last is None or last != (key, number - 1):
            entry = Dictionary({k: v for k, v in style.items() if k != "/St"})
            entry.St = number
            nums.extend([new_index, entry])
        last = (key, number)
    return Array(nums) if nums else None


def _prune(elem, kept: Set[tuple], kept_annots: Set[tuple],
           gone_annots: Set[tuple], inherited=None) -> bool:
    """Keep only the parts of `elem` drawn on kept pages. False when nothing
    of it is left, so the caller drops it."""
    pg = elem.get("/Pg", inherited)
    pg_kept = pg is not None and pg.objgen in kept
    before = _kids(elem)
    after = []
    for kid in before:
        if isinstance(kid, int) and not isinstance(kid, bool):
            if pg_kept:
                after.append(kid)
        elif isinstance(kid, Dictionary):
            kind = kid.get("/Type")
            if kind == Name.MCR:
                kpg = kid.get("/Pg", pg)
                if kpg is not None and kpg.objgen in kept:
                    after.append(kid)
            elif kind == Name.OBJR:
                obj = kid.get("/Obj")
                where = obj.objgen if obj is not None else None
                if where in kept_annots:
                    after.append(kid)
                elif where not in gone_annots:
                    kpg = kid.get("/Pg", pg)
                    if kpg is not None and kpg.objgen in kept:
                        after.append(kid)
            elif _is_elem(kid):
                if _prune(kid, kept, kept_annots, gone_annots, pg):
                    after.append(kid)
    if len(after) != len(before):
        elem.K = Array(after)
    own = elem.get("/Pg")
    if own is not None and own.objgen not in kept:
        del elem["/Pg"]
    return bool(after)


def _struct_parent_keys(pdf) -> Set[int]:
    """The ParentTree keys the remaining pages, their annotations and the
    forms they draw still use."""
    keys: Set[int] = set()
    seen: Set[tuple] = set()

    def forms(resources):
        xobjects = (resources.get("/XObject")
                    if isinstance(resources, Dictionary) else None)
        if not isinstance(xobjects, Dictionary):
            return
        for _name, xobj in xobjects.items():
            if xobj.objgen in seen:
                continue
            seen.add(xobj.objgen)
            if "/StructParents" in xobj:
                keys.add(int(xobj.StructParents))
            if xobj.get("/Subtype") == Name.Form:
                forms(xobj.get("/Resources"))

    for page in pdf.pages:
        obj = page.obj
        if "/StructParents" in obj:
            keys.add(int(obj.StructParents))
        forms(obj.get("/Resources"))
        for annot in obj.get("/Annots") or []:
            if "/StructParent" in annot:
                keys.add(int(annot.StructParent))
    return keys


def cut(src: Path, dst: Path, pages: List[int]) -> List[str]:
    """Write `pages` (0-based, in order) of a tagged file to `dst` as a
    tagged file of their own, and return what a person should know.

    The structure elements drawn on those pages come along, trimmed to the
    parts drawn there; so do their ParentTree entries, IDs, named
    destinations and page labels. Anything that would point back at a page
    left behind is dropped: bookmarks (the pass rebuilds them from the
    headings), and the target of a link into the rest of the book, which is
    reported. The file is then checked for a page it should not carry."""
    notes: List[str] = []
    with pikepdf.open(str(src)) as pdf:
        root = pdf.Root
        total = len(pdf.pages)
        if not pages or pages[-1] >= total:
            raise ValueError(f"{src.name} has {total} pages")
        tree = root.get("/StructTreeRoot")
        if not isinstance(tree, Dictionary):
            raise ValueError(f"{src.name} is not tagged")
        form = root.get("/AcroForm")
        if isinstance(form, Dictionary) and len(form.get("/Fields") or []):
            raise ValueError(f"{src.name} has form fields, which a cut "
                             "does not carry")
        if "/AcroForm" in root:
            del root["/AcroForm"]       # Acrobat leaves one with no fields
        keep = set(pages)
        kept = {pdf.pages[i].obj.objgen for i in pages}
        gone = {pdf.pages[i].obj.objgen for i in range(total) if i not in keep}

        def annots(indexes):
            return {a.objgen for i in indexes
                    for a in (pdf.pages[i].obj.get("/Annots") or [])}

        kept_annots = annots(pages)
        gone_annots = annots(i for i in range(total) if i not in keep)

        # Everything that names a page, read while the old pages exist.
        labels = _label_ranges(pdf, pages)
        for new_index, i in enumerate(pages):
            for annot in pdf.pages[i].obj.get("/Annots") or []:
                action = annot.get("/A")
                if "/Dest" in annot:
                    holder, key, dest = annot, "/Dest", annot.Dest
                elif (isinstance(action, Dictionary)
                      and action.get("/S") == Name.GoTo):
                    holder, key, dest = annot, "/A", action.get("/D")
                else:
                    continue
                target = _dest_page(pdf, dest)
                if target is not None and target.objgen in gone:
                    del holder[key]
                    notes.append(
                        f"p.{new_index + 1}: a link into a page that is not "
                        f"in this file lost its target")
        names = root.get("/Names")
        if isinstance(names, Dictionary) and "/Dests" in names:
            trimmed = pikepdf.NameTree.new(pdf)
            for key, value in pikepdf.NameTree(names.Dests).items():
                target = _dest_page(pdf, value)
                if target is not None and target.objgen in kept:
                    trimmed[key] = value
            names.Dests = trimmed.obj
        if isinstance(root.get("/Dests"), Dictionary):
            for key in list(root.Dests.keys()):
                target = _dest_page(pdf, root.Dests[key])
                if target is None or target.objgen not in kept:
                    del root.Dests[key]
        opening = root.get("/OpenAction")
        if opening is not None:
            target = _dest_page(pdf, opening)
            if target is not None and target.objgen in gone:
                del root["/OpenAction"]
        if "/Threads" in root:
            del root["/Threads"]
            for i in pages:
                if "/B" in pdf.pages[i].obj:
                    del pdf.pages[i].obj["/B"]
            notes.append("article threads were dropped")
        if "/Outlines" in root:
            del root["/Outlines"]
            if root.get("/PageMode") == Name.UseOutlines:
                del root["/PageMode"]
        if labels is not None:
            root.PageLabels = Dictionary(Nums=labels)
        elif "/PageLabels" in root:
            del root["/PageLabels"]

        for i in sorted(set(range(total)) - keep, reverse=True):
            del pdf.pages[i]

        # The structure tree, trimmed to what is drawn on the kept pages.
        top = [kid for kid in _kids(tree)
               if _is_elem(kid)
               and _prune(kid, kept, kept_annots, gone_annots)]
        if not top:
            raise ValueError(f"nothing on {_spec_text(pages)} of {src.name} "
                             "is tagged")
        tree.K = top[0] if len(top) == 1 else Array(top)
        alive = {e.objgen for e, _p in _walk(tree)}

        def living(value):
            return (value if isinstance(value, Dictionary)
                    and value.objgen in alive else None)

        if "/ParentTree" in tree:
            old = pikepdf.NumberTree(tree.ParentTree)
            nums: list = []
            for key in sorted(_struct_parent_keys(pdf)):
                try:
                    value = old[key]
                except KeyError:
                    continue
                if isinstance(value, Array):
                    value = pdf.make_indirect(
                        Array([living(v) for v in value]))
                elif living(value) is None:
                    continue
                nums.extend([key, value])
            tree.ParentTree = pdf.make_indirect(Dictionary(Nums=Array(nums)))
        if "/IDTree" in tree:
            ids = pikepdf.NameTree.new(pdf)
            for key, value in pikepdf.NameTree(tree.IDTree).items():
                if living(value) is not None:
                    ids[key] = value
            tree.IDTree = ids.obj

        # A new document: it keeps none of the old one's identity.
        if "/Title" in pdf.docinfo:
            del pdf.docinfo["/Title"]
        with pdf.open_metadata(set_pikepdf_as_editor=False) as xmp:
            for key in ("dc:title", "dc:identifier"):
                if key in xmp:
                    del xmp[key]
            xmp["xmpMM:DocumentID"] = f"uuid:{uuid.uuid4()}"
            xmp["xmpMM:InstanceID"] = f"uuid:{uuid.uuid4()}"

        dst.parent.mkdir(parents=True, exist_ok=True)
        pdf.save(str(dst))

    with pikepdf.open(str(dst)) as check:
        stray = sum(1 for obj in check.objects
                    if isinstance(obj, Dictionary)
                    and obj.get("/Type") == Name.Page) - len(check.pages)
    if stray:
        dst.unlink()
        raise RuntimeError(f"the cut still carried {stray} page(s) from "
                           f"outside {_spec_text(pages)}")
    return notes


@functools.lru_cache(maxsize=8)
def _page_words_cached(path: str, size: int, mtime: float) -> Tuple[Tuple[str, ...], ...]:
    import pdfplumber

    with pdfplumber.open(path) as doc:
        return tuple(tuple((page.dedupe_chars().extract_text() or "").split())
                     for page in doc.pages)


def _page_words(path: Path) -> Tuple[Tuple[str, ...], ...]:
    """Each page's words, read once per file and run (a full book is
    searched for every chapter cut from it)."""
    st = Path(path).stat()
    return _page_words_cached(str(path), st.st_size, st.st_mtime)


def _words(path: Path) -> List[str]:
    return [w for page in _page_words(path) for w in page]


def find_pages(src: Path, origin: Path) -> List[int]:
    """The pages of `origin` (0-based, in order) that read as `src` does,
    page for page and word for word.

    A chapter file is a run of the full book's pages, sometimes without a
    blank page the book carries between them, so a blank page in the book
    may be passed over and nothing else may. The match has to be the only
    one: a file that reads the same in two places is not found."""
    want = _page_words(src)
    have = _page_words(origin)
    first = next((i for i, w in enumerate(want) if w), None)
    if first is None:
        raise ValueError(f"{src.name} has no text to find")

    def align(k: int) -> Optional[List[int]]:
        j = k - first
        if j < 0 or any(have[j + i] != want[i] for i in range(first)):
            return None
        pages = list(range(j, k + 1))
        j = k + 1
        for i in range(first + 1, len(want)):
            while j < len(have) and have[j] != want[i] and not have[j]:
                j += 1
            if j >= len(have) or have[j] != want[i]:
                return None
            pages.append(j)
            j += 1
        return pages

    found = [m for m in (align(k) for k, w in enumerate(have)
                         if w == want[first]) if m]
    if not found:
        near = max(range(len(have)), key=lambda k: _overlap(have[k], want[first]),
                   default=None)
        hint = ""
        if near is not None and _overlap(have[near], want[first]) > 0.5:
            hint = (f"; its first page reads most like p.{near + 1}"
                    + _where_they_part(want, have, first, near))
        raise ValueError(f"no run of pages in {origin.name} reads as "
                         f"{src.name} does{hint}")
    if len(found) > 1:
        raise ValueError(f"{src.name} reads the same as more than one run "
                         f"of {origin.name} ({', '.join(_spec_text(f) for f in found)})")
    return found[0]


def _where_they_part(want, have, first: int, j: int) -> str:
    """Where a chapter file stops reading as the book does, read on from
    the book page its first page most resembles: usually a correction made
    in one and not the other."""
    for i in range(first, len(want)):
        while j < len(have) and not have[j] and have[j] != want[i]:
            j += 1
        if j >= len(have):
            return f", and the book ends before its p.{i + 1}"
        if have[j] != want[i]:
            return (f", and its p.{i + 1} parts from the book's p.{j + 1} at "
                    + _first_difference(list(want[i]), list(have[j])))
        j += 1
    return ""


def _overlap(a: Tuple[str, ...], b: Tuple[str, ...]) -> float:
    if not a or not b:
        return 0.0
    common = sum((collections.Counter(a) & collections.Counter(b)).values())
    return common / max(len(a), len(b))


def _has_structure(path: Path) -> bool:
    try:
        with pikepdf.open(str(path)) as pdf:
            tree = pdf.Root.get("/StructTreeRoot")
            return tree is not None and any(
                str(e.S) != "/Document" for e, _p in _walk(tree))
    except pikepdf.PdfError:
        return False


def _first_difference(a: List[str], b: List[str]) -> str:
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return (f"word {i + 1}: \u201c{' '.join(a[i:i + 6])}\u201d "
                    f"against \u201c{' '.join(b[i:i + 6])}\u201d")
    return f"one runs {abs(len(a) - len(b))} words longer"


# Tagged files a cut comes from, after this module's repairs, by
# (path, size, mtime): repaired once a run however many files are cut.
_REPAIRED: Dict[Tuple[str, int, float], Tuple[Path, Report]] = {}

# The page a note is about, as notes name it: "Page 3:", "p.3", "pp.3-5",
# "Table on page 3", "Figure on page 3".
_NOTE_PAGES = re.compile(
    r"^(?:(?:Table|Figure) on page |Page |pp?\.)(\d+)(?:-(\d+))?")


def _origin_key(path: Path) -> Tuple[str, int, float]:
    st = path.stat()
    return (str(path.resolve()), st.st_size, st.st_mtime)


def note_repaired(origin: Path, report: Report) -> None:
    """Record the fixed copy of `origin` this run wrote, so cuts come from
    it rather than repairing `origin` again."""
    if report.output:
        _REPAIRED.setdefault(_origin_key(origin), (Path(report.output), report))


def _notes_on(report: Report, pages: List[int], own: List[str]) -> List[str]:
    """The notes a repair of the book left about these pages (0-based),
    less any the cut's own pass made again. A story adopted into the book's
    tree is one: its paragraph breaks still want checking in the chapter."""
    def bare(note: str) -> str:
        return _NOTE_PAGES.sub("", note)

    seen = {bare(n) for n in own}
    wanted = {i + 1 for i in pages}
    out = []
    for note in report.needs_person:
        m = _NOTE_PAGES.match(note)
        if not m or bare(note) in seen:
            continue
        lo = int(m.group(1))
        hi = int(m.group(2) or lo)
        if any(lo <= n <= hi for n in wanted):
            out.append(note)
    return out


def _repaired_origin(origin: Path, config: dict) -> Tuple[Path, Report]:
    """The tagged file to cut from, with this module's structure repairs
    made: a story InDesign marked up but left out of the tree is in it, its
    links are tagged, and so on. A cut from the file as exported would
    carry those faults into every chapter, or find nothing tagged on a
    contributors page whose story was never in the tree."""
    key = _origin_key(origin)
    if key not in _REPAIRED:
        tmp = Path(tempfile.mkdtemp(prefix="pdf_remediate_"))
        atexit.register(shutil.rmtree, tmp, ignore_errors=True)
        report = remediate(origin, tmp / origin.name, config, claim=False)
        if not report.output:
            raise ValueError(f"{origin.name} could not be repaired first: "
                             f"{report.skipped}")
        _REPAIRED[key] = (Path(report.output), report)
    return _REPAIRED[key]


def fix_file(src: Path, dst: Path, config: dict, claim: bool = True) -> Report:
    """`remediate()`, or `remediate()` on the same pages cut from a tagged
    file, where the config says to.

    Per file, `cut_from:` names the tagged file and `pages:` the pages; with
    no `pages:`, they are found by reading (`find_pages`). For a whole book,
    `cut_untagged_from:` names the tagged full-book file, and every file
    with no structure is cut from it, its pages found the same way.

    The cut has to read the same as the file it replaces, word for word,
    because it is about to stand in for a file people have cited."""
    entry = (config.get("files") or {}).get(src.name) or {}
    origin_name = entry.get("cut_from")
    book_wide = config.get("cut_untagged_from")
    if (not origin_name and book_wide and src.name != str(book_wide)
            and not _has_structure(src)):
        origin_name = book_wide
    if not origin_name:
        return remediate(src, dst, config, claim)
    origin = src.parent / str(origin_name)

    def refuse(why: str) -> Report:
        report = Report(path=str(src), skipped=why)
        report.needs_person.append(why)
        return report

    searched = entry.get("pages") is None
    try:
        if searched:
            pages = find_pages(src, origin)
        else:
            pages = page_spec(entry.get("pages"))
    except (OSError, pikepdf.PdfError) as err:
        return refuse(f"Could not read {origin.name}: {err}")
    except ValueError as err:
        return refuse(f"`pages:` for {src.name}: {err}" if not searched
                      else f"Could not find {src.name} in {origin.name}: {err}")
    with tempfile.TemporaryDirectory() as tmp:
        piece = Path(tmp) / src.name
        try:
            repaired, book_report = _repaired_origin(origin, config)
            notes = cut(repaired, piece, pages)
        except (OSError, ValueError, RuntimeError, pikepdf.PdfError) as err:
            return refuse(f"Could not cut {_spec_text(pages)} from "
                          f"{origin.name}: {err}")
        theirs, ours = _words(src), _words(piece)
        if theirs != ours:
            return refuse(
                f"{_spec_text(pages)} of {origin.name} do not read the same "
                f"as {src.name} (first difference at "
                f"{_first_difference(theirs, ours)}). Check `pages:`.")
        report = remediate(piece, dst, config, claim)
    report.path = str(src)
    how = ", found by reading" if searched else ""
    report.changes = {
        f"tagged pages cut from {origin.name} ({_spec_text(pages)}{how})":
            len(pages), **report.changes}
    report.needs_person.extend(notes)
    report.needs_person.extend(
        f"In {origin.name}, which this file was cut from: {note}"
        for note in _notes_on(book_report, pages, report.needs_person))
    return report


# --------------------------------------------------------------------------
# Figure inventory, for writing the config
# --------------------------------------------------------------------------

def inventory(src: Path) -> List[dict]:
    """Every figure in a file with its image digests and current alt, so a
    person can write the `figures:` entries the pass applies."""
    out = []
    with pikepdf.open(str(src)) as pdf:
        tree = pdf.Root.get("/StructTreeRoot")
        if tree is None:
            return out
        pages = _page_index(pdf)
        rolemap = _rolemap(tree)
        scans = {}
        for index, page in enumerate(pdf.pages):
            res = page.obj.get("/Resources")
            xobjects = res.get("/XObject") if isinstance(res, Dictionary) else None
            try:
                scans[index] = _scan(pikepdf.parse_content_stream(page), xobjects)
            except Exception:
                continue
        for elem, _parent in _walk(tree):
            if _resolve(str(elem.S), rolemap) != "/Figure":
                continue
            keys = _mcids(elem, pages)
            digests, painted = [], False
            for p, m in keys:
                if p in scans and m in scans[p].painted:
                    painted = True
                    digests.extend(scans[p].digests(m))
            out.append({
                "file": src.name,
                "page": keys[0][0] + 1 if keys else None,
                "draws": painted,
                "images": sorted(set(digests)),
                "alt": str(elem.Alt) if "/Alt" in elem else "",
            })
    return out


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

def _inputs(path: Path) -> List[Path]:
    if path.is_dir():
        return sorted(p for p in path.glob("*.pdf"))
    return [path]


def _print_report(report: Report) -> None:
    print(f"\n{Path(report.path).name}")
    if report.skipped:
        print(f"  skipped: {report.skipped}")
        return
    for key, value in report.changes.items():
        print(f"  {key}: {value}")
    for line in report.headings:
        print(f"  heading {line}")
    for lang, samples in report.languages.items():
        print(f"  language {lang}")
        for s in samples[:3]:
            print(f"      {s}")
    if report.verapdf is not None:
        verdict = "passes" if report.verapdf else "fails"
        print(f"  verapdf PDF/UA-1: {verdict}"
              f"{'; PDF/UA-1 declared' if report.claimed_ua else ''}")
        for rule in report.failed_rules:
            print(f"    {rule['clause']}-{rule['test']} "
                  f"({rule['instances']}): {rule['description'][:100]}")
    elif report.verapdf_note:
        print(f"  verapdf: {report.verapdf_note}")
    for item in report.needs_person:
        print(f"  NEEDS A PERSON: {item}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Fix exported PDFs to PDF/UA-1 in place. Writes copies; "
                    "never touches the originals.")
    parser.add_argument("path", help="a PDF, or a folder of PDFs")
    parser.add_argument("--config", type=Path,
                        help="the book's YAML: language, titles, figures")
    parser.add_argument("--out", type=Path,
                        help="folder for the fixed copies")
    parser.add_argument("--no-validate", action="store_true",
                        help="skip verapdf; the file then claims nothing")
    parser.add_argument("--report", type=Path, help="write a JSON report")
    parser.add_argument("--inventory", action="store_true",
                        help="list every figure with its image digests "
                             "and alt text, and stop")
    args = parser.parse_args()

    files = _inputs(Path(args.path))
    if args.inventory:
        rows = [row for f in files for row in inventory(f)]
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return 0
    if not args.out:
        parser.error("--out is required")
    config = load_config(args.config)
    # A file others are cut from goes first, so its fixed copy is the one
    # they are cut from.
    origins = {str(config.get("cut_untagged_from") or "")} | {
        str(e.get("cut_from")) for e in (config.get("files") or {}).values()
        if isinstance(e, dict) and e.get("cut_from")}
    files.sort(key=lambda f: f.name not in origins)
    reports = []
    for src in files:
        dst = args.out / src.name
        if dst.resolve() == src.resolve():
            print(f"Refusing to overwrite the original: {src}",
                  file=sys.stderr)
            return 2
        report = fix_file(src, dst, config, claim=not args.no_validate)
        if src.name in origins:
            note_repaired(src, report)
        if report.output and not args.no_validate:
            validate(report)
        _print_report(report)
        reports.append(report)
    if args.report:
        args.report.write_text(
            json.dumps([asdict(r) for r in reports], indent=2,
                       ensure_ascii=False), encoding="utf-8")
    passed = sum(1 for r in reports if r.verapdf)
    print(f"\n{len(reports)} file(s); {passed} pass PDF/UA-1.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
