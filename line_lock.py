"""Hold a rebuilt chapter to the line breaks of the PDF it was rebuilt from.

A re-typeset chapter breaks its lines wherever its own line breaker decides,
so even in a face matched to the original's width the rebuild drifts a word
or two a paragraph and its pages end in different places. Citations to page
numbers then point at the wrong text, and an editor paging through the two
side by side sees two different books.

This module records where every line of the original breaks and, at render
time, writes the same breaks into the Typst source as justified line breaks.
Each line of the rebuild then carries exactly the words of the printed line,
hyphenated where the printed line was hyphenated. With the volume's measured
leading and lines per page, the pages break where the printed pages broke.

The record (`layout.json`, beside `article.md`) is built once from the
original with `build()` and committed with the content, so a render does not
need the original. It holds the original's comparison tokens (see
`visual_diff.key`), which of them begin a line, and where a word was split
by a hyphen at a line end. `apply()` aligns those tokens with the words of
the generated Typst (difflib, as `visual_diff` does) and inserts a break
before each aligned line start. Where the two texts disagree nothing is
inserted, so an edit to the text costs the breaks around it and no more.

Only body text is locked. Footnotes are skipped on both sides, as are code,
strings and comments in the Typst source; a break is never written inside a
string or a code expression, and never at a paragraph or list boundary,
where the paragraph itself already breaks.
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import statistics
import sys
from pathlib import Path
from typing import Optional

LOCK_MARKER = "// GRAPHION-LOCK-START"
# A template that defines `lockbreak` justifies the held line only where its
# paragraph is justified; otherwise every held line is justified. The
# semicolon ends the expression, so a "(" after it is text, not arguments.
BREAK = "#lockbreak;"
FALLBACK_BREAK = "#linebreak(justify: true);"
# After a line print leaves short (a paragraph's or list item's end the
# rebuild runs on into the next): a break that does not justify the line.
RAGGED_BREAK = "#linebreak();"
HYPHENS = ("-", chr(0x2010), chr(0xAD))


# ---------- the record ----------

def build(original: Path) -> dict:
    """The original's body tokens, line starts and line-end splits, for the
    chapter and, under "teacher", for its printed Teacher Resources."""
    import visual_diff as vd

    pages = vd.drop_covers(vd.read_pdf(original))
    chapter, teacher = vd.split_teacher_resources(pages)
    rec = _record(chapter)
    rec["source"] = original.name
    tab = _verso_tab(original, [pg.index for pg in chapter])
    if tab is not None:
        rec.setdefault("opener", {})["verso-at"] = tab
    cont = _continuation(chapter)
    if cont:
        rec["continuation"] = cont
    if teacher:
        rec["teacher"] = _record(teacher, teacher=True)
    return rec


def _continuation(pages: list) -> Optional[dict]:
    """The text block the pages after the opening one are set in, where it
    is not the opening page's: the contributors' pages in volumes 3, 4, 5
    and 7 open on the volume's 315pt measure and run on in the 2010 one, 297pt
    at x 67.5 with the first baseline at 75.5. (left, right margin, first
    baseline); None for a chapter set on one block throughout."""
    import collections

    def block(ps):
        lines = [l for p in ps for l in p.lines if not l.note and l.words]
        if len(lines) < 10:
            return None
        x0 = collections.Counter(round(l.x0, 1) for l in lines).most_common(1)[0][0]
        x1 = collections.Counter(round(l.x1, 1) for l in lines).most_common(1)[0][0]
        firsts = [p.lines[0].words[0].base for p in ps if p.lines and p.lines[0].words]
        return x0, x1, statistics.median(firsts) if firsts else None
    if len(pages) < 2:
        return None
    first, rest = block(pages[:1]), block(pages[1:])
    if not first or not rest or rest[2] is None:
        return None
    if abs(rest[0] - first[0]) > 4 and abs(rest[1] - first[1]) > 4:
        return {"left": rest[0], "right": round(432.0 - rest[1], 1), "first": round(rest[2], 1)}
    return None


def _verso_tab(original: Path, indices: list) -> Optional[float]:
    """Where the original's verso running heads set the names, measured from
    the folio's left edge: a tab stop the series moves from chapter to
    chapter (18pt, 27.5pt and 29.9pt in volume 7 alone). None where no
    verso carries one."""
    import pdfplumber

    at = []
    with pdfplumber.open(str(original)) as pdf:
        for i in indices[1:]:
            page = pdf.pages[i]
            small = [w for w in page.extract_words(extra_attrs=["size"]) if w["size"] < 10 and w["top"] < 80]
            if not small:
                continue
            top = min(w["top"] for w in small)
            band = [w for w in small if w["top"] < top + 3]
            folio = [w for w in band if re.fullmatch(r"\d+", w["text"]) and w["x0"] < page.width / 2]
            names = [w for w in band if not re.fullmatch(r"\d+", w["text"])]
            if folio and names and min(w["x0"] for w in names) > folio[0]["x1"]:
                at.append(min(w["x0"] for w in names) - folio[0]["x0"])
    return round(statistics.median(at), 1) if at else None


_OPENERS_TEXT = "\"'(" + chr(0x201C) + chr(0x2018) + chr(0xBF) + chr(0xA1)


def body_tokens(pages: list, leads: Optional[dict] = None, caps: Optional[list] = None) -> tuple:
    """The body text of `pages` as comparison tokens.

    Returns (tokens, where, first, splits): `where[i]` is (page index, line)
    of token i, `first[i]` whether it opens its line, and `splits` maps a
    token the typesetter broke at a line end to the length of its first
    half. Footnotes are skipped. A drop cap is joined to the rest of its
    word, which then opens the line beside it.
    """
    import visual_diff as vd

    tokens: list = []
    where: list = []
    first_of_line: list = []
    splits: dict = {}
    leads.clear() if leads is not None else None
    pending = None   # (token index, key so far) of a word broken by a hyphen
    cap = ""
    for p, page in enumerate(pages):
        for line in page.lines:
            if line.note:
                continue
            if (len(line.words) == 1 and line.words[0].size >= vd.DROPCAP_MIN_SIZE
                    and len(line.words[0].text) <= 2):
                cap = vd.key(line.words[0].text)
                continue
            first = True
            lead = ""
            for w in line.words:
                pieces = vd._pieces(w.text)
                if first and leads is not None:
                    # punctuation printed before the line's first word
                    head = w.text if not pieces else w.text[:w.text.lower().find(pieces[0][0])]
                    lead += head + (" " if not pieces else "")
                for k in pieces:
                    if cap:
                        k, cap = cap + k, ""
                        if caps is not None:
                            caps.append(len(tokens))
                    if pending is not None and first and continues(pending[2], w.text):
                        idx, head, _raw = pending
                        tokens[idx] = head + k
                        splits[idx] = len(head)
                        pending = None
                        first = False
                        continue
                    pending = None
                    if first and leads is not None and lead.strip(" " + _OPENERS_TEXT):
                        leads[len(tokens)] = lead
                    tokens.append(k)
                    where.append((p, line))
                    first_of_line.append(first)
                    first = False
            last = line.words[-1].text if line.words else ""
            if tokens and last.endswith(HYPHENS) and len(vd.key(last)) > 1:
                pending = (len(tokens) - 1, tokens[-1], last)
            else:
                pending = None
    return tokens, where, first_of_line, splits


def continues(head: str, text: str) -> bool:
    """Whether `text`, starting a line, finishes the word broken at the line
    end before it (`head`, the token so far): it starts in lower case, or
    the word is set in capitals (COMMU-/NICATE)."""
    if text[:1].islower():
        return True
    letters = [c for c in head if c.isalpha()]
    return len(letters) >= 3 and text[:2].isupper() and all(c.isupper() for c in letters)


def _note_record(pages: list) -> dict:
    """The original's footnotes as tokens, line starts and splits, in the
    order they print, page by page."""
    import visual_diff as vd

    tokens: list = []
    starts: list = []
    splits: dict = {}
    ragged: list = []
    rights = _right_edges(pages)
    pending = None
    for p, page in enumerate(pages):
        prev = None
        for line in page.lines:
            if not line.note:
                continue
            # a note line after one print leaves short: its break is plain
            if prev is not None and prev.words and prev.x1 < rights.get(p, 0) - 12:
                ragged.append(len(tokens))
            prev = line
            first = True
            for w in line.words:
                for k in vd._pieces(w.text):
                    if pending is not None and first and continues(pending[2], w.text):
                        idx, head, _raw = pending
                        tokens[idx] = head + k
                        splits[idx] = len(head)
                        pending = None
                        first = False
                        continue
                    pending = None
                    if first:
                        starts.append(len(tokens))
                    tokens.append(k)
                    first = False
            last = line.words[-1].text if line.words else ""
            if tokens and last.endswith(HYPHENS) and len(vd.key(last)) > 1:
                pending = (len(tokens) - 1, tokens[-1], last)
            else:
                pending = None
    return {"tokens": tokens, "line_starts": starts, "ragged": ragged,
            "splits": {str(k): v for k, v in splits.items()}}


def vd_key(text: str) -> str:
    import visual_diff as vd
    return vd.key(text)


def _has_dropcap(pages: list) -> bool:
    """True when the original opens with a drop cap on its first two pages.
    One after a long opening (an Overview and a picture) is found where the
    body's tokens are read (`caps`)."""
    import visual_diff as vd
    return any(len(l.words) == 1 and l.words[0].size >= vd.DROPCAP_MIN_SIZE
               for page in pages[:2] for l in page.lines)


def _opener(pages: list, teacher: bool = False) -> dict:
    """The original's opener: the title's first baseline and the gap from its
    last line to the byline's (a chapter), or the Teacher Resources title's
    baseline."""
    if not pages:
        return {}
    lines = sorted(pages[0].lines, key=lambda l: l.top)
    title = []
    for l in lines:
        if teacher:
            break
        words = [w for w in l.words if w.size >= 16.5 and not re.fullmatch(r"\d+", w.text)]
        if words and len(l.words) <= 30 and max(w.size for w in l.words) < 30:
            title.append(max(w.base for w in words))
        elif title:
            break
    out = {}
    if title:
        out["title"] = round(title[0], 2)
        after = [l for l in lines if l.top > title[-1] - 2]
        by = next((l for l in after if abs(l.size - 12) < 0.4 and l.words[0].italic), None)
        if by is not None:
            out["byline-gap"] = round(by.words[0].base - title[-1], 2)
            ov = next((l for l in lines if l.top > by.top and l.size >= 11.5
                       and vd_key(l.text).startswith("overv")), None)
            if ov is not None:
                out["overview-gap"] = round(ov.words[0].base - by.words[0].base, 2)
        else:
            # back matter (contributors, editors, acknowledgments) prints
            # its title alone
            out["byline"] = False
        # The text's first baseline under the rule closing the Overview,
        # which chapters vary (Seeley 22.4pt, the volume 26.9pt).
        gap = _after_rule(pages[0])
        if gap is not None:
            out["after-rule"] = gap
        # The opening page's one note (the licence) where the original set
        # it: a few chapters put it higher or lower than their volume does.
        notes = [l for l in pages[0].lines if l.note and l.words]
        entries = [l for l in notes if re.fullmatch(r"\d+\.?|\*", l.words[0].text)]
        if len(entries) == 1:
            out["note-last"] = round(max(l.words[0].base for l in notes), 2)
        return out
    if teacher:
        # the first line of the page, below the running head: the title
        head = next((l for l in lines if l.size >= 11.5), None)
        if head is not None:
            out["teacher-title"] = round(head.words[0].base, 2)
    return out


def _after_rule(page) -> Optional[float]:
    """How far under the rule closing the Overview print sets the text's
    first baseline: a short rule with 11pt lines over and under it."""
    body = [l for l in page.lines if l.words and abs(l.size - 11) < 0.4 and not l.note]
    for y in sorted(getattr(page, "seps", []) or []):
        above = [l for l in body if max(w.base for w in l.words) < y - 5]
        below = [l for l in body if l.top > y]
        if above and below:
            first = min(below, key=lambda l: l.top)
            base = max(w.base for w in first.words if w.size < 20)
            if 15 <= base - y <= 35:
                return round(base - y, 2)
    return None


def apply_opener(typ: str, layout: dict) -> str:
    """Write the chapter's measured opener into the template's `opener-fit`,
    and unwrap the drop cap where the original sets none."""
    op = layout.get("opener") or {}
    if op and "#let opener-fit = (:)" in typ:
        vals = ", ".join(f'"{k}": {str(v).lower()}' if isinstance(v, bool) else f'"{k}": {v:.2f}pt'
                         for k, v in sorted(op.items()))
        typ = typ.replace("#let opener-fit = (:)", f"#let opener-fit = ({vals},)", 1)
    if layout.get("dropcap") is False:
        typ = _unwrap_initial(typ)
    elif layout.get("dropcap_at") is not None:
        typ = _move_initial(typ, layout)
    typ = _apply_continuation(typ, layout)
    return typ


def _apply_continuation(typ: str, layout: dict) -> str:
    """Set the pages after the opening one on the text block the original
    sets them on (`continuation` in the record), switching where its second
    page begins. A page setting there breaks the page itself, so it goes
    only where that page opens a block: inside a paragraph it would cut it."""
    cont = layout.get("continuation")
    starts = layout.get("page_starts") or []
    if not cont or len(starts) < 2 or LOCK_MARKER not in typ:
        return typ
    hit = analyze(typ, layout).get(starts[1])
    if not hit or hit[0] != "block":
        return typ
    pos, mode = _block_slot(typ, hit[1])
    if mode != "line":
        return typ
    top = cont["first"] - 0.75 * 11
    code = (f"#set page(margin: (top: {top:.2f}pt, bottom: d.bottom, left: {cont['left']:.2f}pt, "
            f"right: {cont['right']:.2f}pt), header-ascent: d.head-ascent + {top:.2f}pt - d.top)\n")
    return typ[:pos] + code + typ[pos:]


def _unwrap_initial(typ: str) -> str:
    """`typ` with its drop-cap paragraph set as a plain one."""
    at = typ.find("#dropcap[")
    if at < 0:
        return typ
    end = _match_bracket(typ, at + len("#dropcap"), "[", "]")
    inner = typ[at + len("#dropcap["):end - 1]
    rest = typ[end:]
    # the body indent the filter gave the paragraph after it
    rest = re.sub(r"^(\s*\n\s*\n)#h\(14\.4pt\)", r"\1", rest, count=1)
    return typ[:at] + inner + rest


def _move_initial(typ: str, layout: dict) -> str:
    """Put the drop cap on the paragraph the original sets it on, where the
    filter gave it to another (an opening paragraph the original sets plain,
    such as the abstract printed as the chapter's first words)."""
    start = typ.find(LOCK_MARKER)
    if start < 0:
        return typ
    if "#dropcap[" not in typ:
        return _place_initial(typ, layout, start)
    toks, o2r = _align(typ, layout, start + len(LOCK_MARKER))
    ri = o2r.get(layout["dropcap_at"])
    at = typ.find("#dropcap[")
    if ri is None or at < 0:
        return typ
    pos = toks[ri][0]
    end = _match_bracket(typ, at + len("#dropcap"), "[", "]")
    if at < pos < end:
        return typ                      # the filter chose the same paragraph
    # The original caps the Overview itself (volume 5's Vetter and Moroz):
    # the initial goes on the Overview's text, which the template sets
    # before the body as a content block of its own.
    ab = typ.rfind(OVERVIEW_OPEN, start, pos)
    if ab >= 0 and pos < at:
        cs = ab + len(OVERVIEW_OPEN)
        ce = _match_bracket(typ, cs - 1, "[", "]") - 1
        if cs <= pos < ce and not typ[cs:pos].strip():
            moved = typ[:pos] + "#dropcap[" + typ[pos:ce] + "]" + typ[ce:]
            return _unwrap_initial_at(moved, at + len("#dropcap[") + 1)
    # the paragraph holding the original's capped word: back up line by
    # line to the first that is text (not a head, label, code or blank)
    para = typ.rfind("\n", 0, pos) + 1
    while para > 0:
        prev = typ.rfind("\n", 0, para - 1) + 1
        line = typ[prev:para - 1]
        if not line.strip() or line.lstrip()[:1] in "=<#-+/>]":
            break
        para = prev
    if para < end or not re.fullmatch(r"(#h\([^)]*\)\s*)*", typ[para:pos].strip()):
        return typ                      # not a plain paragraph's first word
    para_end = typ.find("\n\n", pos)
    para_end = len(typ) if para_end < 0 else para_end
    nxt = typ[para_end:]
    # the paragraph after it now follows a block, so takes the indent itself
    m = re.match(r"(\s*\n\s*\n)(?=[^\s=+\-#<>\[])", nxt)
    if m:
        nxt = m.group(1) + "#h(14.4pt)" + nxt[m.end():]
    moved = typ[:para] + "#dropcap[" + typ[pos:para_end] + "]" + nxt
    return _unwrap_initial_at(moved, at)


def _place_initial(typ: str, layout: dict, start: int) -> str:
    """Set the drop cap on the paragraph the original sets it on where the
    filter set none: the filter caps only the first paragraph, and only if
    it opens on a letter, so a chapter whose first words print in bold
    ("**Scenario 1:**", Lanius and Weber) gets no cap to move."""
    toks, o2r = _align(typ, layout, start + len(LOCK_MARKER))
    ri = o2r.get(layout["dropcap_at"])
    if ri is None:
        return typ
    pos = toks[ri][0]
    if not typ[pos:pos + 1].isalnum():
        return typ
    para = typ.rfind("\n", 0, pos) + 1
    while para > 0:
        prev = typ.rfind("\n", 0, para - 1) + 1
        line = typ[prev:para - 1]
        if not line.strip() or line.lstrip()[:1] in "=<#-+/>]":
            break
        para = prev
    if not re.fullmatch(r"(#h\([^)]*\)\s*)*", typ[para:pos].strip()):
        return typ                      # not a plain paragraph's first word
    para_end = typ.find("\n\n", pos)
    para_end = len(typ) if para_end < 0 else para_end
    nxt = typ[para_end:]
    m = re.match(r"(\s*\n\s*\n)(?=[^\s=+\-#<>\[])", nxt)
    if m:
        nxt = m.group(1) + "#h(14.4pt)" + nxt[m.end():]
    return typ[:para] + "#dropcap[" + typ[pos:para_end] + "]" + nxt


def _unwrap_initial_at(typ: str, at: int) -> str:
    """`_unwrap_initial` for the drop cap that starts at `at`."""
    end = _match_bracket(typ, at + len("#dropcap"), "[", "]")
    inner = typ[at + len("#dropcap["):end - 1]
    rest = re.sub(r"^(\s*\n\s*\n)#h\(14\.4pt\)", r"\1", typ[end:], count=1)
    return typ[:at] + inner + rest


def _right_edges(pages: list) -> dict:
    """Each page's measure: the widest right edge three body lines share
    (not a box's lines, set beside the text)."""
    import collections
    out = {}
    for p, page in enumerate(pages):
        xs = collections.Counter(round(l.x1) for l in page.lines
                                 if not l.note and l.words and not getattr(l, "side", False))
        common = [x for x, n in xs.items() if n >= 3]
        out[p] = max(common) if common else (max(xs) if xs else 0)
    return out


def _ragged_starts(pages: list, where: list, starts: list) -> list:
    """Line starts that follow a line print leaves short: the end of a
    paragraph or list item, which the rebuild may run on into the next (a
    sub-list run into its item's text, a lost paragraph break). The break
    held there must not justify the line before it, or that line is spread
    across the measure. A block print sets narrower than the measure (an
    epigraph, a quotation inset both sides) has its own edge: a line that
    reaches it is full."""
    rights = _right_edges(pages)
    edges = {p: _block_edges(page) for p, page in enumerate(pages)}
    out = []
    for i in starts:
        if i == 0 or i >= len(where):
            continue
        p, line = where[i - 1]
        if line is where[i][1] or not line.words:
            continue
        if line.x1 >= rights.get(p, 0) - 12:
            continue
        if any(x0 - 1 <= line.x0 <= x0 + 20 and line.x1 >= edge - 12 for edge, x0 in edges[p]):
            continue
        out.append(i)
    return out


def _block_edges(page) -> list:
    """(right edge, left edge) of each run of a page's lines that share a
    right edge, two lines or more: the text's measure, and the narrower one
    of an epigraph or a quotation inset both sides."""
    import collections
    groups = collections.defaultdict(list)
    for l in page.lines:
        if l.words and not l.note and not getattr(l, "side", False):
            groups[round(l.x1)].append(l)
    return [(statistics.median(l.x1 for l in ls), min(l.x0 for l in ls))
            for ls in groups.values() if len(ls) >= 2]


def _narrow_starts(pages: list, where: list, starts: list, splits: dict) -> tuple:
    """Line starts after a full line of the column print narrows beside a
    box (a callout set in the text): {start: points the line ends short of
    the measure}; and the same for words broken at the end of such a line
    ({token: points}). The break there justifies the line to the column's
    edge, as print does, not across the measure and under the box."""
    import collections
    rights = _right_edges(pages)
    common = collections.Counter(rights.values()).most_common(1)
    usual = common[0][0] if common else 0
    full: dict = {}
    for p, page in enumerate(pages):
        for box in _side_boxes(page):
            _narrow_box(page, box, rights.get(p, 0), usual, full)
    out = {}
    for i in starts:
        if i == 0 or i >= len(where):
            continue
        line = where[i - 1][1]
        if line is not where[i][1] and id(line) in full:
            out[i] = full[id(line)]
    broken = {i: full[id(where[i][1])] for i in splits if i < len(where) and id(where[i][1]) in full}
    return out, broken


def _side_boxes(page) -> list:
    """The page's boxes set beside the text, each as its lines: the side
    lines, parted where one ends well above the next."""
    side = sorted((l for l in page.lines if getattr(l, "side", False)), key=lambda l: l.top)
    boxes: list = []
    for l in side:
        if boxes and l.top - max(w.bottom for w in boxes[-1][-1].words) <= 12:
            boxes[-1].append(l)
        else:
            boxes.append([l])
    return boxes


def _narrow_box(page, side: list, measure: float, usual: float, full: dict) -> None:
    """Mark in `full` the text lines print justifies to the column beside one
    box: {id(line): points short of the measure}. The box's frame stands a
    little above and below its type, so lines level with it count too."""
    import collections
    top = min(l.top for l in side) - 13
    bottom = max(max(w.bottom for w in l.words) for l in side) + 13
    x0 = min(l.x0 for l in side)
    beside = [l for l in page.lines if l.words and not l.note and not getattr(l, "side", False)
              and l.x1 < x0 - 6 and top <= l.top <= bottom]
    if len(beside) < 2:
        return
    edges = collections.Counter(round(l.x1) for l in beside).most_common(1)
    edge = edges[0][0] if edges[0][1] >= 2 else max(l.x1 for l in beside)
    if measure < edge + 12:
        measure = usual
    if measure < edge + 12:
        return
    # the measure's own edge, not its rounding
    at = [l.x1 for l in page.lines if l.words and not l.note and round(l.x1) == measure]
    if at:
        measure = statistics.median(at)
    for l in beside:
        if abs(l.x1 - edge) <= 2:
            full[id(l)] = round(measure - l.x1, 2)


def _record(pages: list, refs: Optional[list] = None, teacher: bool = False) -> dict:
    """The record of `pages`. With `refs`, also appends (token index, page
    index, line) for each line start, for layout_fit to measure."""
    import visual_diff as vd

    leads: dict = {}
    caps: list = []
    tokens, where, first_of_line, splits = body_tokens(pages, leads, caps)
    starts = [i for i, f in enumerate(first_of_line) if f]
    narrow, narrow_splits = _narrow_starts(pages, where, starts, splits)
    ragged = [i for i in _ragged_starts(pages, where, starts) if i not in narrow]
    if refs is not None:
        refs.extend((i, where[i][0], where[i][1]) for i in starts)
    page_starts: list = []
    for i, (p, _line) in enumerate(where):
        while len(page_starts) <= p:
            page_starts.append(i)
    while len(page_starts) < len(pages):
        page_starts.append(len(tokens))
    rec_notes = _note_record(pages)
    return {"notes": rec_notes, "leads": {str(k): v for k, v in leads.items()},
            "dropcap": bool(caps) or _has_dropcap(pages), "dropcap_at": caps[0] if caps else None,
            "opener": _opener(pages, teacher),
            "tokens": tokens, "line_starts": starts, "ragged": ragged,
            "narrow": {str(k): v for k, v in narrow.items()},
            "narrow_splits": {str(k): v for k, v in narrow_splits.items()},
            "splits": {str(k): v for k, v in splits.items()},
            "page_starts": page_starts,
            "title_lines": _title_lines(pages, 13.5 if teacher else 16.5)}


def _title_lines(pages: list, min_size: float = 16.5) -> list:
    """The printed title's lines: the display type on the opening page above
    the byline, less a chapter number opening the first of them."""
    if not pages:
        return []
    out = []
    for line in pages[0].lines:
        if min_size <= line.size < 30:
            words = [w.text for w in line.words if w.size >= min_size]
            if not out and words and re.fullmatch(r"\d+", words[0]):
                words = words[1:]
            if words:
                out.append(" ".join(words))
        elif out:
            break
    return out


def apply_title(typ: str, layout: dict) -> tuple:
    """Break the title where the printed title breaks."""
    lines = layout.get("title_lines") or []
    m = re.search(r"#let title-content = \[", typ)
    if len(lines) < 2 or not m:
        return typ, 0
    close = _match_bracket(typ, m.end() - 1, "[", "]")
    found: list = []
    _markup(typ, m.end(), close - 1, found)
    keys = [(s, k) for s, e, text in found for k in _keys(text)]
    inserts = {}
    pos = 0
    count = 0
    for prev, line in zip(lines, lines[1:]):
        # where the line begins, counted through the lines before it; a
        # search for its first words finds an earlier "to be" in "Last to
        # Be Written, First / to Be Read"
        count += len(_keys(prev))
        full = _keys(line)
        if not full:
            continue
        starts = [count] if [k for _, k in keys[count:count + len(full)]] == full else []
        starts += [j for j in range(pos, len(keys) - len(full) + 1)
                   if [k for _, k in keys[j:j + len(full)]] == full]
        if not starts:
            continue
        j = starts[0]
        at = keys[j][0]
        while typ[at - 1] in OPENERS:
            at -= 1
        inserts[at] = "#linebreak();"
        pos = j + 1
    if not inserts:
        return typ, 0
    out, last = [], 0
    for at in sorted(inserts):
        out += [typ[last:at], inserts[at]]
        last = at
    out.append(typ[last:])
    return "".join(out), len(inserts)


# ---------- reading the Typst source ----------

def _match_bracket(src: str, i: int, open_: str, close: str) -> int:
    """Index just past the bracket closing the one at src[i]."""
    depth = 0
    n = len(src)
    while i < n:
        c = src[i]
        if c == "\\":
            i += 2
            continue
        if c == '"' and open_ != "[":
            i = _skip_string(src, i)
            continue
        if c == "[" and open_ != "[" and depth > 0:
            # a content block inside code: its text may hold any bracket
            i = _match_bracket(src, i, "[", "]")
            continue
        if c == open_:
            depth += 1
        elif c == close:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def _skip_string(src: str, i: int) -> int:
    i += 1
    while i < len(src) and src[i] != '"':
        i += 2 if src[i] == "\\" else 1
    return i + 1


WORD = re.compile(r"[^\W_]+")


def words(src: str, start: int = 0) -> list:
    """(start, end, text) of the words of the markup text in src[start:].

    Markup text only: code arguments, strings, comments, labels, math and
    footnote bodies are skipped, and only content blocks inside code are
    read, so every returned position is one where markup can be inserted.
    """
    out: list = []
    _markup(src, start, len(src), out)
    return out


def note_words(src: str, start: int = 0) -> list:
    """(start, end, text) of the words in the footnote bodies of `src`."""
    out: list = []
    for m in re.finditer(r"#footnote\b", src[start:]):
        i = start + m.end()
        while i < len(src) and src[i] == "(":
            i = _match_bracket(src, i, "(", ")")
        if i < len(src) and src[i] == "[":
            close = _match_bracket(src, i, "[", "]")
            _markup(src, i + 1, close - 1, out)
    return out


def _markup(src: str, i: int, end: int, out: list) -> None:
    while i < end:
        c = src[i]
        if c == "\\":                       # escaped character: literal text
            if i + 1 < end and WORD.match(src[i + 1]):
                out.append((i + 1, i + 2, src[i + 1]))
            i += 2
            continue
        if src.startswith("//", i):
            nl = src.find("\n", i)
            i = end if nl < 0 else nl
            continue
        if src.startswith("/*", i):
            close = src.find("*/", i)
            i = end if close < 0 else close + 2
            continue
        if c == "$":
            close = src.find("$", i + 1)
            i = end if close < 0 else close + 1
            continue
        if c == "`":
            m = re.match(r"`+", src[i:])
            fence = m.group(0)
            close = src.find(fence, i + len(fence))
            i = end if close < 0 else close + len(fence)
            continue
        if c == "<" and re.match(r"<[\w:.-]+>", src[i:]):
            i += len(re.match(r"<[\w:.-]+>", src[i:]).group(0))
            continue
        if c == "#":
            i = _code(src, i + 1, end, out)
            continue
        m = WORD.match(src, i)
        if m and m.end() <= end:
            out.append((m.start(), m.end(), m.group(0)))
            i = m.end()
            continue
        i += 1


def _code(src: str, i: int, end: int, out: list) -> int:
    """Skip one embedded expression, reading only its content blocks."""
    if i < end and src[i] == "{":
        close = _match_bracket(src, i, "{", "}")
        _blocks_in(src, i + 1, close - 1, out)
        return close
    if i < end and src[i] == "(":
        close = _match_bracket(src, i, "(", ")")
        _blocks_in(src, i + 1, close - 1, out)
        return close
    m = re.match(r"[A-Za-z_][\w.-]*", src[i:end])
    if not m:
        return i
    name = m.group(0).rstrip(".-")
    if name in KEYWORDS:
        return _statement(src, i + len(name), end, out)
    i += len(name)
    skip_body = name in ("footnote", "raw", "box", "image", "metadata", "label", "ref", "cite")
    while i < end and src[i] in "([":
        if src[i] == "(":
            close = _match_bracket(src, i, "(", ")")
            if not skip_body:
                _blocks_in(src, i + 1, close - 1, out)
            i = close
        else:
            close = _match_bracket(src, i, "[", "]")
            if not skip_body:
                _markup(src, i + 1, close - 1, out)
            i = close
    return i


KEYWORDS = frozenset({"set", "show", "let", "import", "include", "if", "else",
                      "for", "while", "return", "context"})


def _statement(src: str, i: int, end: int, out: list) -> int:
    """Skip a `#set`, `#if ... { }` and the like: to the end of its line,
    or past the braces it opens. Content blocks inside are not read: in
    this template they hold furniture, never the chapter's text."""
    depth = 0
    while i < end:
        c = src[i]
        if c == '"':
            i = _skip_string(src, i)
            continue
        if c == "[":
            i = _match_bracket(src, i, "[", "]")
            continue
        if c in "{(":
            depth += 1
        elif c in "})":
            depth -= 1
        elif c == "\n" and depth <= 0:
            # `} else {` continues the statement on the next line
            if not re.match(r"\s*else\b", src[i + 1:i + 20]):
                return i
        i += 1
    return end


def _blocks_in(src: str, i: int, end: int, out: list) -> None:
    """Inside code: read the content blocks, skip everything else."""
    while i < end:
        c = src[i]
        if c == '"':
            i = _skip_string(src, i)
            continue
        if src.startswith("//", i):
            nl = src.find("\n", i)
            i = end if nl < 0 else nl
            continue
        if c == "[":
            close = _match_bracket(src, i, "[", "]")
            _markup(src, i + 1, close - 1, out)
            i = close
            continue
        m = re.match(r"(footnote|raw|box|image|metadata)\s*[\[(]", src[i:end])
        if m and (i == 0 or not re.match(r"[\w.]", src[i - 1])):
            # a footnote called from code: skip its arguments and body
            j = i + len(m.group(1))
            while j < end and src[j] in " \t":
                j += 1
            while j < end and src[j] in "([":
                j = _match_bracket(src, j, src[j], ")" if src[j] == "(" else "]")
            i = j
            continue
        i += 1


# ---------- applying the record ----------

def _keys(text: str) -> list:
    import visual_diff as vd
    return vd._pieces(text)


OPENERS = "\"'(" + chr(0x201C) + chr(0x2018) + chr(0xBF) + chr(0xA1)

# Between two words, these mean the second opens a block of its own: a label
# closing a heading line, a table cell or call argument, a content block
# opened at the start of a line; or the end of a block written as a call with
# its body in parentheses ("#tip-box([...])"), which Pandoc follows with no
# blank line.
_BLOCK_START = re.compile(r"\n\s*<[\w:.-]+>|\]\s*,|\n\s*\[|^\s*\[\s*$"
                          r"|\n\s*#(block|quote|epigraph|figure|align|pad|caption-para|held-table|tip-box)\b"
                          r"|\]\)[ \t]*\n")


def _spans(typ: str, opener: str, start: int) -> list:
    """(start, end) of every call to `opener` after `start`."""
    out = []
    i = typ.find(opener, start)
    while i >= 0:
        close = _match_bracket(typ, i + len(opener) - 1, "(", ")")
        out.append((i, close))
        i = typ.find(opener, close)
    return out


# Blocks held to the print's drawing (table_lock.py): tables, and the boxed
# tips some chapters print in a face the rebuild does not carry.
HELD_OPENERS = ("#table(", "#tip-box(")


def held_spans(typ: str, start: int) -> list:
    """(start, end) of every held block after `start`, in source order."""
    return sorted(sp for op in HELD_OPENERS for sp in _spans(typ, op, start))


def _inside(pos: int, spans: list) -> bool:
    return any(a <= pos < b for a, b in spans)

# A blank line, or a list item, head or term opening a line. Only after a
# newline: the text between two words never begins a line itself, and read
# from its start an inline dash ("word -- word") passed for a list item.
_BOUNDARY = re.compile(r"\n[ \t]*\n|\n[ \t]*([-+=]+|\d+\.|/)[ \t]")


def _align(typ: str, layout: dict, start: int) -> tuple:
    """The Typst words as comparison tokens, and original token -> Typst token."""
    found = words(typ, start)
    toks: list = []
    for s, e, text in found:
        pieces = _keys(text)
        pos = s
        for k in pieces:
            # locate this piece inside the word for a split position
            at = text.lower().find(k, pos - s)
            ps = s + max(at, 0)
            toks.append((ps, ps + len(k), k))
            pos = ps + len(k)
    otoks = layout["tokens"]
    rtoks = [k for _, _, k in toks]
    sm = difflib.SequenceMatcher(None, otoks, rtoks, autojunk=False)
    o2r: dict = {}
    for block in sm.get_matching_blocks():
        for k in range(block.size):
            o2r[block.a + k] = block.b + k
    _align_moved(otoks, rtoks, o2r)
    return toks, o2r


# A run this long found again elsewhere is the same text, not a coincidence.
MOVED_MIN = 6


def _align_moved(otoks: list, rtoks: list, o2r: dict) -> None:
    """Runs the first alignment left out because print and the source hold
    them in another order (a box print sets beside the text, read after the
    page, sits mid-page in the source): each unmatched stretch of the record
    is matched against the source's unmatched words."""
    used = set(o2r.values())
    free = [i for i in range(len(rtoks)) if i not in used]
    if not free:
        return
    ftoks = [rtoks[i] for i in free]
    oi = 0
    while oi < len(otoks):
        if oi in o2r:
            oi += 1
            continue
        end = oi
        while end < len(otoks) and end not in o2r:
            end += 1
        if end - oi >= MOVED_MIN:
            sm = difflib.SequenceMatcher(None, otoks[oi:end], ftoks, autojunk=False)
            for b in sm.get_matching_blocks():
                # Only a stretch that is contiguous in the source as well.
                k = 0
                while k < b.size:
                    run = 1
                    while (k + run < b.size
                           and free[b.b + k + run] == free[b.b + k + run - 1] + 1):
                        run += 1
                    if run >= MOVED_MIN:
                        for j in range(k, k + run):
                            if free[b.b + j] not in used:
                                o2r[oi + b.a + j] = free[b.b + j]
                                used.add(free[b.b + j])
                    k += run
        oi = end


def _back_over(typ: str, pos: int, lead: str, floor: int) -> int:
    """`pos` moved back over `lead`'s characters (spaces aside) where the
    Typst source has them just before it; unchanged where it does not. A
    dash print sets may be Typst's `---` or `--` in the source."""
    at = _back_over_chars(typ, pos, lead, floor)
    if at == pos and ("—" in lead or "–" in lead):
        at = _back_over_chars(typ, pos, lead.replace("—", "---").replace("–", "--"), floor)
    return at


def _back_over_chars(typ: str, pos: int, lead: str, floor: int) -> int:
    want = [c for c in lead if not c.isspace() and c not in OPENERS]
    if not want:
        return pos
    i = pos
    while want and i > floor:
        c = typ[i - 1]
        if c.isspace() or c in OPENERS:
            i -= 1
            continue
        if c != want[-1]:
            return pos
        want.pop()
        i -= 1
    if want:
        return pos
    while i < pos and typ[i].isspace():
        i += 1
    return i


def analyze(typ: str, layout: dict) -> dict:
    """Where each of the original's line starts falls in `typ`.

    original token index -> (kind, position): "line" where a held break goes
    (position is where to write it), "block" where the Typst source already
    starts a paragraph, head, list item, cell or other block there (position
    is the block's first word), "table" inside a table's cells, and "unsafe"
    where the word before does not match and nothing may be written.
    """
    start = typ.find(LOCK_MARKER)
    if start < 0:
        return {}
    toks, o2r = _align(typ, layout, start + len(LOCK_MARKER))
    tables = held_spans(typ, start)
    out: dict = {}
    otoks = layout["tokens"]
    for oi in layout["line_starts"]:
        ri = o2r.get(oi)
        if ri is None and re.fullmatch(r"\d+|[a-z]", otoks[oi]) and o2r.get(oi + 1):
            # a numbered list item: the number is the template's, not the
            # source's, so the item starts at its first word
            nxt = o2r[oi + 1]
            between = typ[toks[nxt - 1][1]:toks[nxt][0]]
            if _BOUNDARY.search(between) or _BLOCK_START.search(between):
                out[oi] = ("block", toks[nxt][0])
            continue
        if ri is None:
            continue
        if ri == 0:
            out[oi] = ("block", toks[0][0])
            continue
        between = typ[toks[ri - 1][1]:toks[ri][0]]
        pos = toks[ri][0]
        if _inside(pos, tables):
            out[oi] = ("table", pos)
        elif _BOUNDARY.search(between) or _BLOCK_START.search(between) or _after_head(typ, toks[ri - 1][0], between):
            out[oi] = ("block", pos)
        elif o2r.get(oi - 1) != ri - 1:
            out[oi] = ("unsafe", pos)   # the token before differs
        else:
            # An opening quotation mark or bracket belongs to the new line,
            # and so does punctuation the original printed before the line's
            # first word (". . . Immanence").
            while pos > toks[ri - 1][1] and typ[pos - 1] in OPENERS:
                pos -= 1
            lead = (layout.get("leads") or {}).get(str(oi), "")
            pos = _back_over(typ, pos, lead, toks[ri - 1][1])
            # never between an escape and the character it escapes ("\[")
            while pos > 0 and typ[pos - 1] == "\\":
                pos -= 1
            out[oi] = ("line", pos)
    return out


def _after_head(typ: str, prev: int, between: str) -> bool:
    """True when the word before sits on a head's line and a line ends
    between: a head is one line, so the next word opens a new block."""
    ls = typ.rfind("\n", 0, prev) + 1
    return "\n" in between and re.match(r"[ \t]*=+[ \t]", typ[ls:prev]) is not None


def apply(typ: str, layout: dict) -> tuple:
    """`typ` with the original's line breaks, and any fitted corrections
    (`layout["fit"]`, see layout_fit.py), written in; and a count of breaks."""
    start = typ.find(LOCK_MARKER)
    if start < 0:
        return typ, 0
    brk = BREAK if "#let lockbreak" in typ else FALLBACK_BREAK
    where = analyze(typ, layout)
    toks, o2r = _align(typ, layout, start + len(LOCK_MARKER))
    splits = {int(k): v for k, v in layout.get("splits", {}).items()}
    inserts: dict = {}
    split_at: dict = {}
    ragged = set(layout.get("ragged") or [])
    # A line print justifies to a column narrowed beside a box: a fixed space
    # at its end the width the column falls short, then a justified break.
    narrow = {int(k): f"#h({v:.2f}pt)" for k, v in (layout.get("narrow") or {}).items()}
    narrow_splits = {int(k): f"#h({v:.2f}pt)" for k, v in (layout.get("narrow_splits") or {}).items()}
    for oi, (kind, pos) in where.items():
        if kind == "line":
            inserts[pos] = narrow[oi] + brk if oi in narrow else RAGGED_BREAK if oi in ragged else brk
    # A held table's text is set unseen over print's drawing of it: print's
    # hyphens there would only reach the text a screen reader gets.
    unseen = [(a, b) for a, b, _ in _held_wraps(typ, start, layout.get("held"))]
    for oi, cut in splits.items():
        ri = o2r.get(oi)
        if ri is None:
            continue
        s, e, k = toks[ri]
        if _inside(s, unseen):
            continue
        word = typ[s:e]
        if 0 < cut < len(word) and word[:cut].lower() == k[:cut]:
            inserts[s + cut] = "-" + narrow_splits.get(oi, "") + brk
            split_at.setdefault(oi, set()).add(s + cut)
    _note_breaks(typ, layout.get("notes") or {}, start, brk, inserts)
    held = len(inserts)
    _mark_initial(typ, inserts, start, brk)
    _hold_tables(typ, start, layout.get("held"), inserts)
    _fit_inserts(typ, layout.get("fit") or {}, where, inserts, start, brk, layout.get("held"),
                 split_at)
    _long_lines(typ, layout, where, inserts, toks, o2r, brk)
    if not inserts:
        return typ, 0
    if held:
        # Every break is the original's, its hyphens included: Typst may not
        # hyphenate a held line to break it sooner.
        eol = typ.find("\n", start) + 1
        inserts[eol] = "#set text(hyphenate: false)\n" + inserts.get(eol, "")
    out = []
    last = 0
    for pos in sorted(inserts):
        out.append(typ[last:pos])
        out.append(inserts[pos])
        last = pos
    out.append(typ[last:])
    return "".join(out), held


DROPCAP_SPLIT = "#dropcap-split;"
# A cap whose paragraph is shorter than it, a list next: the list's first
# items run beside the cap, so it takes no room.
DROPCAP_FLOAT = "#dropcap-float;"
_LIST_NEXT = re.compile(r"\s*(?:[-+]|\d+\.)\s")
_FOOTNOTE_OPEN = re.compile(r"#footnote(?:\([^()]*\))?\[")


def _note_breaks(typ: str, rec: dict, start: int, brk: str, inserts: dict) -> None:
    """The footnotes' held line breaks, as for the body."""
    if not rec.get("tokens"):
        return
    toks: list = []
    for s0, e, text in note_words(typ, start):
        pos = s0
        for k in _keys(text):
            at = text.lower().find(k, pos - s0)
            ps = s0 + max(at, 0)
            toks.append((ps, ps + len(k), k))
            pos = ps + len(k)
    sm = difflib.SequenceMatcher(None, rec["tokens"], [k for _, _, k in toks], autojunk=False)
    o2r: dict = {}
    for b in sm.get_matching_blocks():
        for k in range(b.size):
            o2r[b.a + k] = b.b + k
    for oi in rec["line_starts"]:
        ri = o2r.get(oi)
        if ri is None or ri == 0 or o2r.get(oi - 1) != ri - 1:
            continue
        between = typ[toks[ri - 1][1]:toks[ri][0]]
        if "]" in between or _BOUNDARY.search(between):
            continue        # the next note, or a new paragraph of one
        pos = toks[ri][0]
        while pos > toks[ri - 1][1] and typ[pos - 1] in OPENERS:
            pos -= 1
        inserts[pos] = RAGGED_BREAK if oi in set(rec.get("ragged") or []) else brk
    for oi, cut in ((int(k), v) for k, v in rec.get("splits", {}).items()):
        ri = o2r.get(oi)
        if ri is None:
            continue
        s0, e, k = toks[ri]
        word = typ[s0:e]
        if 0 < cut < len(word) and word[:cut].lower() == k[:cut]:
            inserts[s0 + cut] = "-" + brk


def _mark_initial(typ: str, inserts: dict, start: int, brk: str) -> None:
    """Where a drop-cap paragraph's third held line ends, mark the end of the
    lines the template sets beside the initial."""
    if "#let dropcap-split" not in typ:
        return
    at = typ.find("#dropcap[", start)
    if at < 0:
        return
    end = _match_bracket(typ, at + len("#dropcap"), "[", "]")
    # a footnote's held lines are not the paragraph's (a starred one is
    # written #footnote(numbering: "*")[...])
    notes = []
    for m in _FOOTNOTE_OPEN.finditer(typ, at, end):
        if notes and m.start() < notes[-1][1]:
            continue
        j = _match_bracket(typ, m.end() - 1, "[", "]")
        notes.append((m.start(), j))
    breaks = sorted(p for p, v in inserts.items() if at < p < end and v in (brk, "-" + brk, RAGGED_BREAK)
                    and not any(a <= p < b for a, b in notes))
    if len(breaks) >= 3:
        p = breaks[2]
        mark = DROPCAP_SPLIT
        # The template splits the paragraph's top level only: a split inside
        # an italic, bold, underlined or coloured run closes the run before
        # it and opens it after.
        for m in reversed(list(_INLINE_OPEN.finditer(typ, at + len("#dropcap["), p))):
            if _match_bracket(typ, m.end() - 1, "[", "]") > p:
                mark = "]" + DROPCAP_SPLIT + m.group(0)
                break
        inserts[p] = inserts[p].replace(brk, mark).replace(RAGGED_BREAK, mark)
    elif len(breaks) < 2 and _LIST_NEXT.match(typ, end):
        # inside the paragraph, before its closing bracket
        inserts[end - 1] = inserts.get(end - 1, "") + DROPCAP_FLOAT


# ---------- fitted corrections ----------

# A page break held from the original in the middle of a paragraph: the
# template justifies the line before it and sets the next line flush.
PAGE_BREAK = "#pagelock;"
PAGE_BREAK_RAGGED = "#pagelock-ragged;"


def _pt(x: float) -> str:
    return f"{x:.2f}pt"


# A line print sets below the frame's foot, on a page whose frame the
# designer pulled down (layout_fit's `long`): written into the line above,
# after its last word, and drawn under it by the template's `longline`. The
# weak space takes the word space before it away.
LONG_OPEN = "#h(0pt, weak: true)#longline({x}, {w}, dy: {dy}, justify: {j})["
# The long line ends its paragraph: the line above is then the rebuild's
# last, which print justifies.
LONG_LAST = "#linebreak(justify: true);"


def _bracket_depth(text: str) -> Optional[int]:
    """Net depth of the content brackets in Typst markup, escapes aside;
    None where it closes one it did not open."""
    depth, i = 0, 0
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth < 0:
                return None
        i += 1
    return depth


def _long_lines(typ: str, layout: dict, where: dict, inserts: dict, toks: list, o2r: dict,
                brk: str) -> None:
    """Write each long page's lines under the frame's foot (`fit["long"]`:
    the first line's first token, and under "last" the last line's last)
    after the last word of the line above them, as a `longline`. Only lines
    that continue the paragraph of the line above, and whose source is whole
    markup by itself (no emphasis opened above them or closed below, no
    note): the rest break as they did."""
    long = (layout.get("fit") or {}).get("long") or {}
    if not long or "#let longline" not in typ:
        return
    splits = {int(k): v for k, v in (layout.get("splits") or {}).items()}
    n = len(layout["tokens"])
    breaks = (brk, RAGGED_BREAK, PAGE_BREAK, PAGE_BREAK_RAGGED)
    for key, spec in sorted(long.items(), key=lambda kv: int(kv[0].lstrip("s"))):
        last = int(spec["last"])
        if key.startswith("s"):
            # the first line opens on the second half of a broken word: the
            # box opens at the break, after the hyphen
            split = int(key[1:])
            rs = o2r.get(split)
            if rs is None or split not in splits:
                continue
            p0 = toks[rs][0] + splits[split]
            if inserts.get(p0) != "-" + brk:
                continue
            oi, opened = split, "-"
        else:
            oi = int(key)
            hit = where.get(oi)
            if not hit or hit[0] != "line" or inserts.get(hit[1]) not in (brk, RAGGED_BREAK):
                continue
            p0, opened = hit[1], ""
        above_ragged = inserts[p0] == RAGGED_BREAK
        ri = o2r.get(last)
        if ri is None or o2r.get(oi) is None or ri < o2r[oi]:
            continue
        s, e, _k = toks[ri]
        tail = None          # (position, new insert) of the break after the line
        justify = False
        if last in splits and inserts.get(s + splits[last], "").startswith("-"):
            # a word broken at the line's end: its hyphen goes in the box,
            # and the break after it, justified, ends the line above
            if above_ragged:
                continue
            p1 = s + splits[last]
            close = "-]" + inserts[p1][1:]
            justify = True
        else:
            p1 = e
            while p1 < len(typ):
                c = typ[p1]
                if c == "\\" and p1 + 1 < len(typ) and not typ[p1 + 1].isspace():
                    p1 += 2
                elif c == "]" and (_bracket_depth(typ[p0:p1]) or 0) > 0:
                    p1 += 1
                elif c not in " \t\r\n#[]\\":
                    p1 += 1
                else:
                    break
            close = "]" + inserts.get(p1, "")
            after = where.get(last + 1) if last + 1 < n else ("block", None)
            # a blank line after it ends the paragraph, whatever comes next
            # (a held table's text is no line start of its own)
            if ((after is None or after[0] not in ("line", "block"))
                    and re.match(r"[ \t]*\n[ \t]*\n", typ[p1:])):
                after = ("block", None)
            if after is None or after[0] not in ("line", "block"):
                continue
            if after[0] == "line":
                b = inserts.get(after[1])
                if b not in breaks:
                    continue
                justify = b in (brk, PAGE_BREAK)
                page = b in (PAGE_BREAK, PAGE_BREAK_RAGGED)
                tail = (after[1], (PAGE_BREAK_RAGGED if page else RAGGED_BREAK) if above_ragged
                        else (PAGE_BREAK if page else brk))
            elif not above_ragged:
                close += LONG_LAST
            if tail is not None and tail[0] == p1:
                close, tail = "]" + tail[1], None
        body = typ[p0:p1]
        # two lines under the foot are one box, broken where print breaks them
        inner = (brk, RAGGED_BREAK, "-" + brk)
        if (_bracket_depth(body) != 0 or "\n\n" in body or "#footnote" in body
                or any(p0 < q < p1 and inserts[q] not in inner for q in inserts)):
            continue
        j = "true" if justify else "false"
        inserts[p0] = opened + LONG_OPEN.format(x=_pt(spec["x"]), w=_pt(spec["w"]),
                                                dy=_pt(spec.get("dy", 13.2)), j=j)
        inserts[p1] = close
        if tail is not None:
            inserts[tail[0]] = tail[1]


_ITEM = re.compile(r"\s*(?:[-+]|\d+\.)\s")
_STATEMENT = re.compile(r"\s*#(?:set|show|let|import|include)\b")


def _block_slot(typ: str, pos: int) -> tuple:
    """Where code that must come before the block starting at `pos` goes:
    (position, "line" | "inline" | "end"). "line" puts it on a line of its
    own at the block's indentation, "inline" at the start of the content
    block the word opens, "end" at the end of the list item before."""
    ls = typ.rfind("\n", 0, pos) + 1
    prefix = typ[ls:pos]
    if re.match(r"\s*#dropcap\[", prefix):
        return ls, "line"
    # a drop cap opening a content block (the Overview's): before the cap,
    # where spacing moves the block; inside it the cap would lose its letter
    m = re.search(r"#dropcap\[\s*$", prefix)
    if m and prefix.count("[") > prefix.count("]"):
        return ls + m.start(), "inline"
    # An escaped bracket ("\[Teens]") is text, and markup over the block's
    # first words (#strong[Activity:]) is not a container: code goes before
    # them on the block's line, not inside them.
    bare = re.sub(r"\\.", "  ", prefix)
    bare = _INLINE_OPEN.sub(lambda m: " " * len(m.group(0)), bare)
    if bare.count("[") > bare.count("]") and not _ITEM.match(prefix):
        return ls + bare.rfind("[") + 1, "inline"
    if _ITEM.match(prefix):
        # A later item of a list: the space goes after the item before it,
        # or the list would be cut in two.
        j = ls - 1
        while j > 0:
            ps = typ.rfind("\n", 0, j) + 1
            line = typ[ps:j]
            if line.strip():
                # an item's own lines, its continuation indented, even one
                # opening with markup (#emph[...], a URL's #box(...))
                # (not a set rule or binding: code there must end its line)
                if (_ITEM.match(line) or line[:1] in " \t") and not _STATEMENT.match(line):
                    return j, "end"
                break       # code, or a block's end: not text to append to
            j = ps - 1
        return ls, "line"
    return ls, "line"


QUOTE_OPEN = "#quote(block: true)["
# How the Writing Spaces template opens the Overview's text.
OVERVIEW_OPEN = "text(size: 11pt, ["


def _page_break(typ: str, pos: int, mode: str) -> str:
    """The held page break for a block: the weak one between top-level
    blocks, which falls away at the top of a page; the plain one inside a
    list item or content block, at whose end weak spacing is dropped, so the
    page would not break at all. (Templates without `hardbreak` get the
    weak one everywhere.)"""
    if "#let hardbreak" not in typ:
        return "#blockbreak"
    ls = typ.rfind("\n", 0, pos) + 1
    line_end = typ.find("\n", pos)
    line = typ[ls:line_end if line_end >= 0 else len(typ)]
    indented = line[:1] in " \t"
    return "#hardbreak" if mode != "line" or indented else "#blockbreak"
# A run in colour, as the journal filter writes it: #text(fill: rgb("#1155cc"))[
# or #text(fill: cmyk(81%, 52%, 0%, 0%))[.
_FILL = r"#text\(fill: [^\[\]\n]*?\)\["
# What a paragraph may open with ahead of its first word: an indent and
# the start of an emphasis.
_MARKUP_ONLY = re.compile(r"\s*(#h\([^)]*\))?\s*((#(emph|strong|smallcaps|underline|strike)\[|"
                          + _FILL + r")\s*)*")


_EMPHASIS_OPEN = re.compile(r"#(?:strong|emph|smallcaps|underline|strike)\[|" + _FILL)
# Inline markup that opens a content block over words, not a container.
_INLINE_OPEN = re.compile(r"#(?:strong|emph|smallcaps|underline|strike|super|sub|highlight)\[|"
                          + _FILL)


def _container_start(typ: str, pos: int) -> Optional[int]:
    """The line start of the head, list or quotation whose first word is at
    `pos`, where a style for it must be set; None for anything else."""
    ls = typ.rfind("\n", 0, pos) + 1
    prefix = typ[ls:pos]
    if re.match(r"\s*=+\s", prefix):
        return ls
    if _ITEM.match(prefix):
        return ls
    q = typ.rfind(QUOTE_OPEN, 0, pos)
    # the quotation's first word may open in emphasis ("#strong[Quote 1]:"),
    # or after an opening bracket, escaped where Pandoc would read a list
    # (Nora-Wrench's "\(1) autism": the word is the 1)
    lead = _EMPHASIS_OPEN.sub("", typ[q + len(QUOTE_OPEN):pos]) if q >= 0 else ""
    if q >= 0 and not lead.strip(" \t\n\"'([\\" + chr(0x201C) + chr(0x2018)):
        qs = typ.rfind("\n", 0, q) + 1
        if not typ[qs:q].strip():
            return qs
    return None


def _top_level_paragraph(typ: str, pos: int) -> bool:
    """True when `pos` is in a paragraph of the body itself, not inside a
    list item, quotation, figure, cell or other container, where a column
    break is not allowed."""
    para = typ.rfind("\n\n", 0, pos)
    para = 0 if para < 0 else para + 2
    head = typ[para:pos]
    if re.match(r"\s*(?:[-+=]|\d+\.|/)\s|[ \t]", head):
        return False
    stripped = head.lstrip()
    if stripped.startswith("#") and not stripped.startswith(("#h(", "#lockbreak", "#v(")):
        return False
    return head.count("[") <= head.count("]")


def _fit_inserts(typ: str, fit: dict, where: dict, inserts: dict, start: int, brk: str,
                 held: Optional[list] = None, split_at: Optional[dict] = None) -> None:
    """Add `fit`'s corrections to `inserts` (position -> text to insert)."""
    split_at = split_at or {}

    def put(pos: int, text: str, mode: str) -> None:
        if mode == "line":
            indent = re.match(r"[ \t]*", typ[pos:]).group(0)
            pos += len(indent)
            inserts[pos] = text + "\n" + indent + inserts.get(pos, "")
        elif mode == "end":
            inserts[pos] = inserts.get(pos, "") + " " + text
        else:
            while pos > 0 and typ[pos - 1] == "\\":
                pos -= 1
            inserts[pos] = text + " " + inserts.get(pos, "")

    for key, dy in (fit.get("v") or {}).items():
        hit = where.get(int(key))
        if not hit or hit[0] != "block" or abs(dy) < 0.05:
            continue
        pos, mode = _block_slot(typ, hit[1])
        put(pos, f"#v({_pt(dy)})", mode)
    for key, dx in (fit.get("indent") or {}).items():
        hit = where.get(int(key))
        if not hit or hit[0] != "block" or abs(dx) < 0.05:
            continue
        pos, mode = _block_slot(typ, hit[1])
        if mode != "line" or _ITEM.match(typ[pos:pos + 8]):
            continue
        # before all the line printed ahead of its first word: an opening
        # quote, or a dash written as markup (an epigraph's "---Name")
        p = hit[1]
        ls = typ.rfind("\n", 0, p) + 1
        while p > ls and (typ[p - 1] in OPENERS or typ[p - 1] in "-\u2013\u2014"):
            p -= 1
        # never between an escape and the character it escapes: Pandoc
        # writes a paragraph that opens "6. In this case" as "\6. In", and
        # "\#h(...)" prints the call as text
        while p > ls and typ[p - 1] == "\\":
            p -= 1
        inserts[p] = inserts.get(p, "") + f"#h({_pt(dx)})"
    for key in fit.get("page") or []:
        if isinstance(key, str) and key.startswith("s"):
            # the page opens mid-word: break at the word's held hyphen
            for pos, text in list(inserts.items()):
                if text == "-" + brk and pos in split_at.get(int(key[1:]), ()):
                    inserts[pos] = "-" + PAGE_BREAK
            continue
        hit = where.get(int(key))
        if not hit or "#let pagelock" not in typ:
            continue
        kind, p = hit
        if kind == "line" and inserts.get(p) == brk:
            inserts[p] = PAGE_BREAK
        elif kind == "line" and inserts.get(p) == RAGGED_BREAK:
            inserts[p] = PAGE_BREAK_RAGGED
        elif kind == "block":
            # a quotation's first line breaks before the quotation, not
            # inside it, where page-tall spacing strands its footnotes
            q = _container_start(typ, p)
            if q is not None and typ[q:q + 40].lstrip().startswith(QUOTE_OPEN):
                put(q, _page_break(typ, q, "line"), "line")
                continue
            # a caption's first line breaks before the caption: inside it,
            # page-tall spacing made its block a page tall, and left a
            # blank page (Southergill's Table 2, v7)
            cs = typ.rfind("\n", 0, p) + 1
            if re.fullmatch(r"\s*#caption-para\[\s*", typ[cs:p]):
                put(cs, _page_break(typ, cs, "line"), "line")
                continue
            # a paragraph opening on markup alone (an indent, an emphasis):
            # the break goes before all of it, or the indent sets a line of
            # its own at the top of the page and the text goes to the next
            ls = typ.rfind("\n", 0, p) + 1
            if typ[ls:p].strip() and _MARKUP_ONLY.fullmatch(typ[ls:p]):
                put(ls, _page_break(typ, ls, "line"), "line")
                continue
            pos, mode = _block_slot(typ, p)
            code = _page_break(typ, pos, mode)
            put(pos, code + ";" if mode == "inline" else code, mode)
    for key, code in (fit.get("pre") or {}).items():
        hit = where.get(int(key))
        if not hit or hit[0] != "block":
            continue
        at = _container_start(typ, hit[1])
        if at is not None:
            put(at, code, "line")
    for k, (ls, region, inline) in enumerate(_picture_anchors(typ, start, held)):
        if ls is None:
            continue
        # Only the figure rule reads `figure-fit`. Written before an inline
        # picture it did nothing there, and waited for the next figure.
        adj = (fit.get("figure") or {}).get(str(k))
        if adj and region is None and not inline and "#let figure-fit" in typ:
            parts = ", ".join(f"{name}: {_pt(val)}" for name, val in sorted(adj.items()))
            put(ls, f"#figure-fit.update(({parts},))", "line")
        dy = (fit.get("image") or {}).get(str(k))
        if dy is None or abs(dy) < 0.05:
            continue
        put(ls, f"#v({_pt(dy)})", "line")


def _held_wraps(typ: str, start: int, held: list) -> list:
    """(start, end, regions) of each table to hold: the whole figure the
    table sits in, or the table where it sits in none."""
    out = []
    spans = held_spans(typ, start)
    for entry in held or []:
        k = entry.get("k", -1)
        regions = entry.get("regions") or []
        if not regions or k < 0 or k >= len(spans):
            continue
        a, b = spans[k]
        fig = typ.rfind("#figure(", start, a)
        if fig >= 0:
            fb = _match_bracket(typ, fig + len("#figure"), "(", ")")
            if fb > b and not typ[fig:a].count("#table("):
                a, b = fig, fb
        out.append((a, b, regions))
    return out


def _picture_anchors(typ: str, start: int, held: list) -> list:
    """Every picture of the body in page order, as (line start where space
    before it goes, held region or None, whether it is set inline): the
    images the Markdown places and each region of a held table, the order
    the rendered PDF draws them. An inline picture is a `#box(image(...))`
    in a paragraph of its own, not a `#figure`, so the template's figure
    rule never reaches it."""
    wraps = _held_wraps(typ, start, held)
    items = []
    for m in re.finditer(r"\bimage\(\"", typ[start:]):
        at = start + m.start()
        if any(a <= at < b for a, b, _ in wraps):
            continue
        call = max(typ.rfind("#figure(", 0, at), typ.rfind("#box(", 0, at))
        ls = None
        inline = False
        if call >= 0 and at - call <= 400:
            inline = typ.startswith("#box(", call)
            ls = typ.rfind("\n", 0, call) + 1
            if typ[ls:call].strip():
                ls = None
        items.append((at, ls, None, inline))
    for a, b, regions in wraps:
        ls = typ.rfind("\n", 0, a) + 1
        items.append((a, ls if not typ[ls:a].strip() else None, regions[0], False))
        for r in regions[1:]:
            items.append((a + 1, None, r, False))
    items.sort(key=lambda x: x[0])
    return [(ls, r, inline) for _, ls, r, inline in items]


def inline_pictures(typ: str, layout: dict) -> set:
    """The pictures, counted as `_picture_anchors` and the rendered PDF count
    them, set inline: no `figure-fit` reaches them (see `_fit_inserts`)."""
    start = typ.find(LOCK_MARKER)
    if start < 0:
        return set()
    return {k for k, (_, _, inline) in enumerate(_picture_anchors(typ, start, layout.get("held")))
            if inline}


def _follows_caption(typ: str, pos: int) -> bool:
    """Whether the block at `pos` comes straight after a caption paragraph."""
    at = typ.rfind("#caption-para[", 0, pos)
    if at < 0:
        return False
    end = _match_bracket(typ, at + len("#caption-para"), "[", "]")
    return end <= pos and not typ[end:pos].strip()


def _hold_tables(typ: str, start: int, held: list, inserts: dict) -> None:
    """Wrap each held table in the template's `held-table`."""
    if "#let held-table" not in typ:
        return
    for a, b, regions in _held_wraps(typ, start, held):
        parts = []
        after_caption = _follows_caption(typ, a)
        for i, r in enumerate(regions):
            x0, t, x1, bot = r["box"]
            placed = f", placed: true, top: {t:.2f}pt" if r.get("placed") else ""
            gap = (f", capgap: {r['capgap']:.2f}pt"
                   if i == 0 and after_caption and r.get("capgap") is not None and not r.get("placed") else "")
            parts.append(f'(src: "{r["src"]}", x: {x0:.2f}pt, w: {x1 - x0:.2f}pt, h: {bot - t:.2f}pt, '
                         f'foot: {bot:.2f}pt{placed}{gap})')
        # A tip box stands clear of the text as print sets it: its rule 9.4pt
        # under the baseline above, the next baseline 18.6pt under its foot.
        # Weak, so none of it is set at the top or foot of a page.
        tip = typ.startswith("#tip-box([", a) and not any(r.get("placed") for r in regions)
        before, after = ("#v(6.6pt, weak: true)", "#v(8.2pt, weak: true)") if tip else ("", "")
        inserts[a] = before + f"#held-table(({', '.join(parts)},))[" + inserts.get(a, "")
        inserts[b] = inserts.get(b, "") + "]" + after


def layout_path(article_dir: Path) -> Path:
    return article_dir / "layout.json"


def load(article_dir: Path) -> Optional[dict]:
    p = layout_path(article_dir)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="Record an issue's original line breaks.")
    ap.add_argument("issue", type=Path)
    ap.add_argument("--originals", type=Path, required=True)
    ap.add_argument("--only")
    args = ap.parse_args(argv)
    import visual_diff as vd
    n = 0
    for art in sorted((args.issue / "articles").iterdir()):
        if args.only and args.only not in art.name:
            continue
        if not (art / "article.md").exists():
            continue
        original = vd.find_original(art, args.originals)
        if original is None:
            print(f"no original for {art.name}", file=sys.stderr)
            continue
        rec = build(original)
        layout_path(art).write_text(json.dumps(rec, separators=(",", ":")), encoding="utf-8")
        n += 1
        print(f"{art.name}: {len(rec['tokens'])} tokens, {len(rec['line_starts'])} lines, "
              f"{len(rec['splits'])} hyphenated, {len(rec['page_starts'])} pages")
    print(f"{n} layouts written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
