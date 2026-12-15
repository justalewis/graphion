"""Fit a rebuilt chapter's layout to the printed original it was rebuilt from.

line_lock.py holds a rebuild to the original's line breaks. That puts the
right words on every line, but not every line in the right place: the space
around heads, lists, quotations and figures, the indent of a paragraph after
a list, the style of a head, the insets of a quotation, where a page ends.
The printed series set all of these by hand in InDesign, and they vary from
chapter to chapter, so no one template value can match them all.

`fit()` measures them. It renders the chapter, reads every line and picture
of the rebuild and of the original, and records a correction wherever a
block (a paragraph, head, list item, quotation or caption) or a picture
starts at a different height from the original's, a paragraph at a
different indent, a head in a different style, a quotation at different
insets, a list with its marker and text at different positions, or a page
on a different line. The corrections go into `layout.json` under "fit"; the
next render writes them into the Typst source (line_lock.apply) and the loop
runs again until nothing moves.

Corrections are keyed to the original's words, as the line breaks are, so an
edit to the text costs only the corrections around it. Vertical ones are
measured relative to the line before, so a block that is right is never
moved because the one above it is wrong.

Needs the original PDFs, so it runs offline, like line_lock's `build`:

    python layout_fit.py <issue dir> --originals <dir of original PDFs>
"""
from __future__ import annotations

import argparse
import copy
import difflib
import json
import re
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Optional

import line_lock

# Text block per design: left edge and measure, in points.
TEXT_BLOCK = {"2010": (67.5, 297.0), "2020": (58.5, 315.0)}
# Below these, a measured difference is noise.
V_TOL = 0.25
# More than this is a page that broke elsewhere, not space to take out.
V_MAX = 20.0
# Between neighbours on one page any difference is space, up to this.
V_MAX_NEXT = 60.0
# A head is tracked to the original's width when the two differ by more
# than this; the tracking never goes past TRACK_MAX either way.
TRACK_TOL = 0.5
TRACK_MAX = 0.6
# Two words of one rebuild line overlapping by more than this overprint.
OVERPRINT_TOL = 3.0
X_TOL = 1.0
# A head's width differing by more than this from the original's says its
# small caps are the other way round. Wrongly in small caps a head sets 9 to
# 15% wide; the stand-in faces come within 2% of print's, and the audit
# reports a head 8% off. At 10%, heads 9.3 and 9.7% wide kept small caps
# print does not use (Jiang, Jones).
SC_TOL = 0.06
HYPHENS = line_lock.HYPHENS

# Head styles as the template sets them by default (article.typ,
# `head-styles`), to know when a chapter's own differ.
_HEAD_DEFAULTS = {
    "ws1": [("garamond", 12.0, 400, False, True, "center"),
            ("garamond", 12.0, 400, False, False, "left"),
            ("garamond", 11.0, 400, True, False, "left")],
    "ws2": [("minion", 12.0, 600, False, True, "center"),
            ("minion", 11.0, 600, False, False, "left"),
            ("minion", 11.0, 400, True, False, "left")],
    "ws2020": [("minion", 12.0, 600, False, True, "center"),
               ("minion", 12.0, 600, False, True, "left"),
               ("minion", 11.0, 400, True, False, "left")],
    "ws7": [("garamond", 13.0, 600, False, True, "center"),
            ("garamond", 12.0, 600, False, False, "left"),
            ("garamond", 11.0, 400, True, False, "left")],
}


def _design(article_dir: Path) -> str:
    import yaml
    meta = article_dir.parent.parent / "_issue.yaml"
    try:
        return str((yaml.safe_load(meta.read_text(encoding="utf-8")) or {}).get("design") or "ws5")
    except Exception:
        return "ws5"


def _block(design: str) -> tuple:
    return TEXT_BLOCK["2010" if design in ("ws1", "ws2") else "2020"]


# ---------- reading ----------

def _room_above(bases: list, y: float, line) -> Optional[float]:
    """How far the line on baseline `y` may move up: to 1.1 times its type
    size under the rebuild's nearest baseline above it. None with none."""
    above = [b for b in bases if b < y - 1.0]
    if not above:
        return None
    return round(y - max(above) - 1.1 * max(w.size for w in line.words), 2)


def _ybase(line) -> float:
    """A line's baseline: that of its body-size words, so a raised note
    marker does not count."""
    big = max(w.size for w in line.words)
    return statistics.median(w.base for w in line.words if w.size >= big - 0.3)


def _tokens(pages: list) -> tuple:
    """Body tokens as the layout record makes them, with each token's (page
    index, line) and whether it starts a line."""
    toks, where, first, _splits = line_lock.body_tokens(pages)
    return toks, where, first


def _images(pdf: Path, page_indices: list) -> list:
    """(compared page, top, bottom, x0, x1) of each picture, in reading order."""
    import pdfplumber
    out = []
    with pdfplumber.open(str(pdf)) as doc:
        for p, idx in enumerate(page_indices):
            page = doc.pages[idx]
            for im in sorted(page.images, key=lambda i: (round(i["top"]), i["x0"])):
                if im["x1"] - im["x0"] < 20 or im["bottom"] - im["top"] < 12:
                    continue
                # a picture drawn across the margin tab or in the head is furniture
                if im["top"] < 40:
                    continue
                out.append((p, float(im["top"]), float(im["bottom"]), float(im["x0"]), float(im["x1"])))
    return out


def _font_style(fontname: str) -> tuple:
    """(face, weight, italic) of a PDF font name."""
    f = fontname.split("+")[-1].lower()
    face = "minion" if "minion" in f else "garamond"
    weight = 600 if "semibold" in f else 700 if "bold" in f else 400
    italic = "italic" in f or f.endswith("-it") or "it-" in f or f.endswith("it")
    return face, weight, italic


# ---------- long pages ----------

# The template's frame foot per design (article.typ, `bottom`).
FRAME_BOTTOM = {"ws1": 64.4, "ws2": 59.9}
FRAME_BOTTOM_DEFAULT = 55.65
# A long page's lines lie under the deepest baseline the frame allows by
# up to this: two lines and a little (print pulled some frames 18pt).
LONG_MAX = 30.0


def _deepest_baseline(design: str, typ: str) -> float:
    """The deepest baseline of an 11pt line the template's frame lets onto a
    page: the frame's foot less the line's depth. A chapter set on other
    margins than its volume's says so in its front matter, which the
    template writes into `d`."""
    bottom = FRAME_BOTTOM.get(design, FRAME_BOTTOM_DEFAULT)
    m = re.search(r"#let d = d \+ \([^()]*?\bbottom: ([\d.]+)pt", typ)
    if m:
        bottom = float(m.group(1))
    return 648.0 - bottom - 0.25 * 11.0


def _long_lines(layout: dict, typ: str, o_pages: list, owhere: list, where: dict,
                design: str) -> dict:
    """Pages print set longer than the frame, to keep lines on them.

    InDesign's frames are drawn by hand, and the designer pulled one down
    now and then (a few pages in volume 7's layout) to keep a paragraph's
    last line, or the line before a page that would otherwise open on it,
    where it is. The template has one frame for every page, so those lines
    went over, and every page after started a line late, until a page print
    left short took them back. The lines under the frame's foot, where they
    continue the paragraph of the line above them, are drawn there instead
    (line_lock's `longline`): first token -> their left edge and measure on
    print's page, the first one's baseline under the line above, and the
    last line's last token ("s" and the token's index where the first opens
    on the second half of a broken word, as `page` has it). Body lines only: a caption that hangs below the
    frame is the figure's (`figure`, "over").
    """
    foot = _deepest_baseline(design, typ)
    start_of = {id(owhere[oi][1]): oi for oi in layout["line_starts"]}
    last_of: dict = {}
    for i, (_p, line) in enumerate(owhere):
        last_of[id(line)] = i
    out = {}
    for page in o_pages:
        body = sorted((l for l in page.lines
                       if l.words and not l.note and not getattr(l, "side", False)), key=_ybase)
        under = [l for l in body if _ybase(l) > foot + 0.5]
        above = [l for l in body if _ybase(l) <= foot + 0.5]
        if not under or not above or _ybase(under[-1]) > foot + LONG_MAX:
            continue
        lines = [above[-1]] + under
        if any(l.size < 10.5 for l in lines):
            continue
        if any(not 9.0 <= _ybase(b) - _ybase(a) <= 20.0 for a, b in zip(lines, lines[1:])):
            continue
        oi = start_of.get(id(under[0]))
        key = str(oi)
        if oi is None:
            # the first of them opens on the second half of a word broken at
            # the foot of the frame: they start at the break in that word
            split = last_of.get(id(above[-1]))
            if split is None or str(split) not in (layout.get("splits") or {}):
                continue
            oi, key = split + 1, f"s{split}"
        last = last_of.get(id(under[-1]))
        if last is None or last < oi:
            continue
        # every one of them continues the paragraph: none opens a block
        if any(where.get(start_of[id(l)], ("line",))[0] != "line"
               for l in under if id(l) in start_of):
            continue
        x0 = under[0].x0
        x1 = max(l.x1 for l in lines)
        out[key] = {"x": round(x0, 2), "w": round(x1 - x0, 2),
                        "dy": round(_ybase(under[0]) - _ybase(above[-1]), 2), "last": last}
    return out


# ---------- measuring ----------

def measure(layout: dict, typ: str, o_pages: list, o_pdf: Path, r_pages: list, r_pdf: Path,
            design: str, fit: dict, round_no: int = 1) -> tuple:
    """New corrections from one render, and a short report.

    Returns (fit, report): `fit` with this render's deltas added to the
    standing corrections.
    """
    left, meas = _block(design)
    right = left + meas
    fit = copy.deepcopy(fit)
    for k in ("v", "indent", "image", "pre", "figure"):
        fit.setdefault(k, {})
    fit.setdefault("page", [])
    fit.setdefault("blocked", [])

    otoks, owhere, ostarts = _tokens(o_pages)
    rtoks, rwhere, rstarts = _tokens(r_pages)
    if otoks != layout["tokens"]:
        # the record came from another reading of the original
        return fit, {"error": "original tokens differ from the layout record"}
    sm = difflib.SequenceMatcher(None, otoks, rtoks, autojunk=False)
    o2r: dict = {}
    for b in sm.get_matching_blocks():
        for j in range(b.size):
            o2r[b.a + j] = b.b + j
    where = line_lock.analyze(typ, layout)
    long = _long_lines(layout, typ, o_pages, owhere, where, design)
    if long:
        fit["long"] = long
    else:
        fit.pop("long", None)

    # Events in reading order: original line starts and pictures.
    events = []
    for oi in layout["line_starts"]:
        ri = o2r.get(oi)
        if ri is None:
            continue
        op, oline = owhere[oi]
        rp, rline = rwhere[ri]
        events.append((op, _ybase(oline), "line", oi, oline, rp, rline, rstarts[ri]))
    o_imgs = _images(o_pdf, [p.index for p in o_pages])
    # a held table is a picture in the rebuild: count its region in the
    # original as one too, unless it is one already
    # A region placed beside the text is drawn where print has it, taking
    # no room: space before its mark moves only the text after it.
    placed_o = set()
    for entry in layout.get("held") or []:
        for reg in entry.get("regions") or []:
            x0, t, x1, b = reg["box"]
            if reg.get("placed"):
                placed_o.add((reg["page"], round(t, 1)))
            if not any(im[0] == reg["page"] and abs(im[1] - t) < 2 and abs(im[3] - x0) < 2 for im in o_imgs):
                o_imgs.append((reg["page"], t, b, x0, x1))
    o_imgs.sort(key=lambda im: (im[0], im[1]))
    r_imgs = _images(r_pdf, [p.index for p in r_pages])
    # pictures paired by order, by shape where the counts differ
    shape = lambda im: round((im[4] - im[3]) / max(im[2] - im[1], 1), 1)
    ism = difflib.SequenceMatcher(None, [shape(i) for i in o_imgs], [shape(i) for i in r_imgs], autojunk=False)
    held_r = _held_rebuild_pictures(layout, r_imgs)
    # A picture set inline, not as a figure, is where its paragraph puts it:
    # no `figure-fit` reaches it (line_lock writes none), so a `dx` measured
    # for it came back every round and grew by itself, as `v` did before a
    # page's first line (Complexity of Simplicity's to -266pt).
    inline = line_lock.inline_pictures(typ, layout)
    frame_bottom = 648.0 - (64.4 if design == "ws1" else 59.9 if design == "ws2" else 55.65)
    for b in ism.get_matching_blocks():
        for j in range(b.size):
            oim, rim = o_imgs[b.a + j], r_imgs[b.b + j]
            if (oim[0], round(oim[1], 1)) in placed_o:
                continue
            events.append((oim[0], oim[1], "image", b.b + j, oim, rim[0], rim, True))
            if b.b + j in held_r:
                continue
            if b.b + j in inline:
                fit["figure"].pop(str(b.b + j), None)
                continue
            # where the picture sits across the measure, and how far it and
            # its caption hang below the text frame in the original
            adj = {}
            dx = oim[3] - rim[3]
            prev = fit["figure"].get(str(b.b + j), {})
            if abs(dx) > X_TOL or prev.get("dx"):
                adj["dx"] = round(prev.get("dx", 0.0) + dx, 2)
            bottom = _caption_bottom(o_pages[oim[0]], oim)
            if bottom > frame_bottom + 0.5:
                adj["over"] = round(bottom - frame_bottom, 2)
            # the caption's distance under the picture, which the originals
            # vary from figure to figure (12.8pt to 18pt in volume 1 alone)
            cap = prev.get("cap", 0.0)
            o_gap, r_gap = _caption_gap(o_pages[oim[0]], oim), _caption_gap(r_pages[rim[0]], rim)
            if (o_gap is not None and r_gap is not None and abs(o_gap - r_gap) > V_TOL
                    and abs(cap + o_gap - r_gap) < 20):
                cap = round(cap + o_gap - r_gap, 2)
            if cap:
                adj["cap"] = cap
            if adj:
                fit["figure"][str(b.b + j)] = adj
    events.sort(key=lambda e: (e[0], e[1]))

    report = {"lines": 0, "lines_placed": 0, "blocks_moved": 0, "pages_locked": 0,
              "drift": []}
    # Indents, head styles, quotation insets and list positions do not depend
    # on where the page broke: every block the rebuild starts where the
    # original does is measured.
    for oi in layout["line_starts"]:
        ri = o2r.get(oi)
        hit = where.get(oi)
        if ri is None or hit is None or hit[0] != "block" or not rstarts[ri]:
            continue
        _horizontal(fit, oi, typ, hit[1], owhere[oi][1], rwhere[ri][1], layout, owhere, where,
                    left, right, design, rwhere=rwhere, o2r=o2r)
    # Pages whose first line is the original's: only there do heights compare.
    # A page's first word is the first token printed on it, which is not a
    # line start where the page opens on the second half of a broken word.
    first_on_page = {}
    for i, (p, _line) in enumerate(owhere):
        first_on_page.setdefault(p, i)
    # Strictly: the original's first word is the first matched word on the
    # rebuild's page, so no line carried over from the page before sits
    # above it (a correction measured from the page's top would pull the
    # page's first block up over that line).
    first_matched = {}
    for oi_ in sorted(o2r):
        first_matched.setdefault(rwhere[o2r[oi_]][0], o2r[oi_])
    page_ok = {0}
    for p, oi in first_on_page.items():
        ri = o2r.get(oi)
        if p and ri is not None and rwhere[ri][0] == p and first_matched.get(p) == ri:
            page_ok.add(p)
    # Space is measured between neighbours: an event and the one before it
    # on the same page of both. Against the page's top only where the page
    # starts where the original's does.
    prev_off = None
    prev_pair = None
    prev_fixed = True
    last_line_on = {}      # original page -> (rebuild page, baseline) of its last placed line
    # held tables the template sets at print's distance under their caption
    # (line_lock wrote `capgap`): the space above them is print's already
    capgapped = set()
    for entry in layout.get("held") or []:
        for reg in entry.get("regions") or []:
            x0_, t_, x1_, b_ = reg["box"]
            if reg.get("capgap") is not None and f"foot: {b_:.2f}pt, capgap:" in typ:
                capgapped.add((reg["page"], round(t_, 1)))
    r_bases = {i: sorted(_ybase(l) for l in pg.lines if l.words and not l.note
                         and not getattr(l, "side", False))
               for i, pg in enumerate(r_pages)}

    # Space before a line or picture that opens its page in the rebuild does
    # not move it: Typst ends the page before with that space. Measured there,
    # the offset comes back the same every round, and each round added it to
    # the correction again, so every refit grew it (Backpacks' 92pt before a
    # list item to 210pt, two others to -77pt), with no page start to show.
    def opens_page(rp: int, top: float, picture=None) -> bool:
        if any(b < top - 0.5 for b in r_bases.get(rp, [])):
            return False
        return not any(im[0] == rp and im is not picture and im[2] <= top + 0.5 for im in r_imgs)
    for ev in events:
        op, oy, kind, key, oobj, rp, robj, rstart = ev
        if kind == "line":
            ry = _ybase(robj)
            report["lines"] += 1
        else:
            ry = robj[1]
        pair = (op, rp)
        if pair != prev_pair:
            prev_off, prev_fixed = None, True
            prev_pair = pair
        on_ok_page = rp == op and op in page_ok
        off = ry - oy
        if kind == "line":
            if on_ok_page and abs(off) < 0.5:
                report["lines_placed"] += 1
            hit = where.get(key)
            correctable = (hit is not None and hit[0] == "block" and rstart
                           and not opens_page(rp, ry))
            if correctable and (prev_off is not None or on_ok_page):
                base = prev_off if (prev_off is not None and prev_fixed) else 0.0
                delta = off - base
                limit = V_MAX_NEXT if prev_off is not None else V_MAX
                if delta > 0:
                    # never up over a line the rebuild sets above it that
                    # print has not (an entry the rebuild turns once more)
                    room = _room_above(r_bases.get(rp, []), ry, robj)
                    if room is not None:
                        delta = min(delta, room)
                if V_TOL < abs(delta) <= limit:
                    fit["v"][str(key)] = round(fit["v"].get(str(key), 0.0) - delta, 2)
                    report["blocks_moved"] += 1
            elif prev_off is not None and abs(off - prev_off) > 0.5 and hit is not None:
                report["drift"].append((op + 1, round(off - prev_off, 1), oobj.text[:40]))
            prev_fixed = hit is not None and hit[0] in ("block", "line", "unsafe", "table")
            prev_off = off
            last_line_on[op] = (rp, ry, oy)
        else:
            if prev_off is not None or on_ok_page:
                base = prev_off if (prev_off is not None and prev_fixed) else 0.0
                delta = off - base
                if V_TOL < abs(delta) <= V_MAX and not opens_page(rp, robj[1], robj):
                    fit["image"][str(key)] = round(fit["image"].get(str(key), 0.0) - delta, 2)
                    report["blocks_moved"] += 1
            elif (rp == op + 1 and op in last_line_on and str(key) not in fit["image"]
                  and (op, round(oy, 1)) not in capgapped):
                # Pushed to the next page: it did not fit where the original
                # has it. Close the space above it to the original's, judged
                # from the line before it, which the rebuild has on that page.
                _rp, r_prev, o_prev = last_line_on[op]
                # the last line printed above it, which need not open a line
                # of the record (the second half of a broken word does not)
                above = [_ybase(l) for l in o_pages[op].lines if not l.note and _ybase(l) < oy]
                if above:
                    o_prev = max(above)
                o_gap = oy - o_prev
                r_gap = 2.75 + 13.2       # a baseline's depth and a figure's space above
                if o_gap < r_gap - V_TOL:
                    fit["image"][str(key)] = round(o_gap - r_gap, 2)
                    report["blocks_moved"] += 1
            prev_off, prev_fixed = off, True

    # A block pulled up over the lines above it: drop the pull and never
    # pull it up again. Space measured on a page whose contents shifted can
    # say "up" where there is no room.
    starts_sorted = sorted(k for k, v in where.items() if v[0] == "block")
    r2o = {v: k for k, v in o2r.items()}
    for rp_, page in enumerate(r_pages):
        body = sorted((l for l in page.lines if not l.note), key=_ybase)
        for upper, lower in zip(body, body[1:]):
            if _ybase(lower) - _ybase(upper) >= 6.0:
                continue
            if min(upper.x1, lower.x1) - max(upper.x0, lower.x0) < 5:
                continue
            # the block the lower of the two lines belongs to
            for line in (lower, upper):
                toks_on = [i for i, (pp, ll) in enumerate(rwhere) if pp == rp_ and ll is line]
                oks = [r2o[i] for i in toks_on if i in r2o]
                if not oks:
                    continue
                o_first = min(oks)
                blk = max((k for k in starts_sorted if k <= o_first), default=None)
                if blk is not None and str(blk) not in fit["blocked"]:
                    fit["blocked"].append(str(blk))
                    if fit["v"].get(str(blk), 0) < 0:
                        fit["v"].pop(str(blk))
                    report["blocks_moved"] += 1
        # Two blocks read back as one line overprint each other: pulled
        # up onto the line before, the later one shares its baseline. Every
        # block on the line after the first is kept from being pulled up.
        for line in body:
            if not any(a.x1 - b.x0 > OVERPRINT_TOL and min(a.bottom, b.bottom) > max(a.top, b.top)
                       for a, b in zip(line.words, line.words[1:])):
                continue
            oks = [r2o[i] for i, (pp, ll) in enumerate(rwhere) if pp == rp_ and ll is line and i in r2o]
            blks = sorted({max((k for k in starts_sorted if k <= o), default=None) for o in oks} - {None})
            for blk in blks[1:] or blks:
                if str(blk) not in fit["blocked"]:
                    fit["blocked"].append(str(blk))
                    report["blocks_moved"] += 1
    for key in fit["blocked"]:
        if fit["v"].get(key, 0) < 0:
            fit["v"].pop(key)

    # Page breaks: an original page whose first line the rebuild sets on an
    # earlier page gets a break held before that line.
    # A page that opens with the second half of a word broken at the foot of
    # the page before is held at the break in that word ("s" + its index).
    splits = layout.get("splits", {})
    if round_no >= 1:
        for p, oi in sorted(first_on_page.items()):
            if p == 0:
                continue
            ri = o2r.get(oi)
            if ri is None:
                continue
            key = oi
            if not ostarts[oi] and str(oi - 1) in splits:
                key = f"s{oi - 1}"
            elif not ostarts[oi]:
                continue
            if rwhere[ri][0] < p and key not in fit["page"] and (oi in where or isinstance(key, str)):
                fit["page"].append(key)
                report["pages_locked"] += 1
    # A page starts right when the original's first line opens the same
    # page of the rebuild: matched, on that page, and nothing of the body
    # before it there.
    matched_r = set(o2r.values())
    r_first = {}
    for i, (rp_, _line) in enumerate(rwhere):
        if i in matched_r:
            r_first.setdefault(rp_, i)
    report["page_starts"] = 1 + sum(
        1 for p, oi in first_on_page.items()
        if p and o2r.get(oi) is not None and r_first.get(p) == o2r[oi])
    report["pages"] = len(o_pages)
    report["rebuild_pages"] = len(r_pages)
    return fit, report


def _held_rebuild_pictures(layout: dict, r_imgs: list) -> set:
    """Indices into the rebuild's pictures of the held tables' drawings,
    placed and sized by table_lock, not by the figure rule."""
    n_held = sum(len(e.get("regions") or []) for e in layout.get("held") or [])
    if not n_held:
        return set()
    sizes = {(round(r["box"][2] - r["box"][0]), round(r["box"][3] - r["box"][1]))
             for e in layout.get("held") or [] for r in e.get("regions") or []}
    return {i for i, im in enumerate(r_imgs) if (round(im[4] - im[3]), round(im[2] - im[1])) in sizes}


def _caption_bottom(page, im) -> float:
    """The foot of a picture and the small-type caption lines right under it."""
    bottom = im[2]
    for line in sorted(page.lines, key=lambda l: l.top):
        if line.top < bottom - 1:
            continue
        if line.top - bottom > 16 or line.size > 10.5:
            break
        bottom = max(w.bottom for w in line.words)
        bottom = max(bottom, line.words[0].base + 0.25 * line.size)
    return bottom


def _caption_gap(page, im) -> Optional[float]:
    """From the foot of a picture to the baseline of the small-type caption
    line right under it; None where nothing is."""
    for line in sorted(page.lines, key=lambda l: l.top):
        if line.top < im[2] - 1:
            continue
        if line.top - im[2] > 16 or line.size > 10.5:
            return None
        if line.x1 < im[3] or line.x0 > im[4]:
            continue
        return line.words[0].base - im[2]
    return None


def _opens_page(page, owhere, idx) -> bool:
    """True when the word broken at token `idx` finishes on the first body
    line of `page`: the page opens mid-word."""
    body = [l for l in page.lines if not l.note]
    if not body:
        return False
    first = body[0]
    return bool(first.words) and first.words[0].text[:1].islower() and owhere[idx + 1][1] is not first


_ITEM = re.compile(r"\s*([-+]|\d+\.)\s")


def _horizontal(fit, oi, typ, pos, oline, rline, layout, owhere, where, left, right, design,
                rwhere=None, o2r=None):
    """Indent, head style, quotation insets and list positions for the block
    whose first original line is `oline`."""
    ls = typ.rfind("\n", 0, pos) + 1
    prefix = typ[ls:pos]
    key = str(oi)
    head = re.match(r"\s*(=+)\s", prefix)
    if head:
        level = len(head.group(1))
        words = [w for w in oline.words if w.size >= 9.5]
        if not words:
            return
        face, weight, italic = _font_style(words[0].font)
        size = round(statistics.median(w.size for w in words) * 2) / 2
        mid = (oline.x0 + oline.x1) / 2
        centre = abs(mid - (left + right) / 2) < 3.0 and oline.x0 > left + 4
        dkey = design if design in _HEAD_DEFAULTS else "ws2020"
        dface, dsize, dweight, ditalic, dsc, dalign = _HEAD_DEFAULTS[dkey][min(level, 3) - 1]
        prev = _parse_pre(fit["pre"].get(key, ""))
        sc = prev.get("sc", dsc)
        flipped = prev.get("flipped", False)
        # Small caps set wider than lower case. Whether the original used
        # them shows only in the width, so a head far too wide with them, or
        # far too narrow without, has them the other way round; switched
        # once at most, so the loop settles.
        # The whole head's width, its lines end to end, less the tracking
        # it was set with: a head too wide for the measure turns a line and
        # its first line alone would read as narrow enough.
        track = prev.get("track", 0.0)
        got = _head_widths(oi, layout, owhere, rwhere, o2r, where, size) if rwhere is not None else None
        ow, rw = oline.x1 - oline.x0, rline.x1 - rline.x0
        if got:
            ow, rw = got[0], got[1] - track * got[2]
        # Judged only once the head has been set in the face measured here:
        # in the first round it still has the template's style (an italic
        # level-3 head, narrower), and would flip for that. A head the
        # template already sets in this face, size and weight is judged from
        # the first round: judged in the second, the switch shows only in
        # the third, and a fit that keeps its second round (one that swings
        # round to round) never takes it.
        if prev:
            set_in = prev.get("face") == face and prev.get("italic") == italic
        else:
            set_in = (dface, dsize, dweight, ditalic) == (face, size, weight, italic)
        if (not flipped and ow > 20 and set_in
                and not italic
                and ((sc and rw > ow * (1 + SC_TOL)) or (not sc and rw < ow * (1 - SC_TOL)))):
            sc, flipped = not sc, True
        style = {"level": level, "face": face, "size": size, "weight": weight,
                 "italic": italic, "sc": sc, "flipped": flipped,
                 "align": "center" if centre else "left",
                 "dx": 0.0 if centre else round(oline.x0 - left, 1)}
        # a first line print sets flush to the right edge closed its spaces
        # to fit: justified, the held line may too
        if not centre and oline.x1 >= right - 1.0:
            style["justify"] = True
        # Tracking, so the head sets to the original's width: a stand-in
        # face a percent wider can otherwise turn a full-measure head onto
        # a second line. Measured only once the head has been set in this
        # style, since a change of face or size changes the width.
        prev_code = fit["pre"].get(key, "")
        if re.sub(r", track: -?[\d.]+pt", "", prev_code) != "#head-fit.update(" + _typst_dict(style) + ")":
            track = 0.0
        elif got:
            o_w, r_w, gaps = got
            if abs(o_w - r_w) > TRACK_TOL:
                track = max(-TRACK_MAX, min(TRACK_MAX, track + (o_w - r_w) / gaps))
                # rounded down, so a head the original sets full out
                # never comes out a hair wider than the measure
                track = int(track * 100 - (1 if track < 0 else 0)) / 100
        if track:
            style["track"] = track
        fit["pre"][key] = "#head-fit.update(" + _typst_dict(style) + ")"
        return
    if _ITEM.match(prefix):
        # first item of a list, or of a list nested in an item: marker and
        # text positions, a nested list's measured from the text of the item
        # it hangs from, which is where Typst measures its indent from
        if len(oline.words) < 2:
            return
        depth = len(prefix) - len(prefix.lstrip())
        nested = False
        j = ls - 1
        while j > 0:
            ps = typ.rfind("\n", 0, j) + 1
            prev_line = typ[ps:j]
            if prev_line.strip():
                prev_depth = len(prev_line) - len(prev_line.lstrip())
                # the item above, or its text run on at this list's depth
                # (Pandoc indents a nested list as far as its parent's text)
                if depth > 0 and ((_ITEM.match(prev_line) and prev_depth < depth)
                                  or (not _ITEM.match(prev_line) and prev_depth <= depth)):
                    nested = True
                    break
                if _ITEM.match(prev_line) or prev_line[:1] in " \t":
                    return      # a later item: the list's style is set already
                break
            j = ps - 1
        marker, text_x = oline.words[0], oline.words[1].x0
        base = left
        if nested:
            base = _parent_text_x(layout, owhere, oi, marker.x0, left)
            if base is None:
                return
        elif _in_quote(typ, pos):
            # a list in a quotation: Typst measures its indent from the
            # quotation's inset, the one in force where the list stands
            base = left + _quote_left(fit, oi, design)
        m = round(marker.x0 - base, 1)
        b = round(text_x - base, 1)
        if b - m < 4 or b - m > 60 or abs(m) > 60:
            return
        if prefix.strip().startswith("-"):
            glyph = "[•]"
            font = marker.font.lower()
            if nested and marker.text in _BULLETS:
                glyph = f"[{marker.text}]"
            elif nested and (("wingdings" in font and marker.text == "{")
                             or ("courier" in font and marker.text == "o")):
                glyph = "ring"      # Word's open circle, drawn by the template
            code = (f"#set list(indent: {m}pt, marker: box(width: {round(b - m, 1)}pt, "
                    f"baseline: 0.25em, {glyph}))")
        else:
            # numbered as print numbers it: a., A), i.
            mt = marker.text.lstrip("(")
            style = "1"
            if re.fullmatch(r"[ivx]+[.)]", mt) and mt[0] == "i":
                style = "i"
            elif re.fullmatch(r"[a-z][.)]", mt):
                style = "a"
            elif re.fullmatch(r"[A-Z][.)]", mt):
                style = "A"
            suffix = ")" if mt.endswith(")") else "."
            num = f"[#n{suffix}]" if style == "1" else f'[#numbering("{style}", n){suffix}]'
            code = (f"#set enum(indent: {m}pt, numbering: n => box(width: {round(b - m, 1)}pt, "
                    f"baseline: 0.25em, {num}))")
        fit["pre"][key] = code
        return
    # inside a quotation: its insets, from the lines down to the next block
    qopen = typ.rfind("#quote(block: true)[", 0, pos)
    # The block's own correction, written before it last render, stands
    # between: one recorded when the block was something else (a list item
    # whose "(1)" the source now escapes) would otherwise keep out the
    # insets that replace it.
    between = typ[qopen + len("#quote(block: true)["):ls] if qopen >= 0 else "x"
    if fit["pre"].get(key):
        between = between.replace(fit["pre"][key], "")
    if qopen >= 0 and not between.strip():
        # every printed line down to the next block, those continuing a
        # hyphenated word included (not line starts in the record)
        lines = []
        nxt = min((k for k, v in where.items() if v[0] == "block" and k > oi), default=len(owhere))
        for oj in range(oi, min(nxt, len(owhere))):
            line = owhere[oj][1]
            if any(line is l for l in lines):
                continue
            if oj != oi and line.x0 < left + 5:
                break           # back at the margin: the quotation has ended
            lines.append(line)
        xs0 = sorted(l.x0 for l in lines)
        xs1 = [l.x1 for l in lines[:-1]] or [l.x1 for l in lines]
        qleft = round(xs0[len(xs0) // 2] - left, 1)
        qright = round(right - max(xs1), 1) if len(lines) > 1 else qleft
        # Justified, always: a line print leaves short is held with a ragged
        # break, and a line print fits by tightening its spaces needs them.
        fit["pre"][key] = f"#quote-fit.update((left: {qleft}pt, right: {max(qright, 0)}pt))"
        return
    if prefix.count("[") > prefix.count("]"):
        return          # a caption or cell: no indent of its own
    dx = rline.x0 - oline.x0
    new = fit["indent"].get(key, 0.0) - dx
    # an indent is never more than a quotation's; one that would be has
    # been put in the wrong place, and adding to it would not move the line
    if abs(dx) >= X_TOL and abs(new) < 60:
        fit["indent"][key] = round(new, 2)


def _in_quote(typ: str, pos: int) -> bool:
    """Whether `pos` lies inside a block quotation of the source."""
    opener = "#quote(block: true)["
    q = typ.rfind(opener, 0, pos)
    while q >= 0:
        end = line_lock._match_bracket(typ, q + len(opener) - 1, "[", "]")
        if end > pos:
            return True
        q = typ.rfind(opener, 0, q)
    return False


def _quote_left(fit: dict, oi: int, design: str) -> float:
    """The left inset of the quotations at original line `oi`: the last
    fitted one before it (the template keeps it until the next), else the
    volume's."""
    keys = [int(k) for k, v in fit["pre"].items() if v.startswith("#quote-fit") and int(k) < oi]
    if keys:
        m = re.search(r"left: (-?[\d.]+)pt", fit["pre"][str(max(keys))])
        if m:
            return float(m.group(1))
    return 36.0 if design in ("ws1", "ws2") else 32.4


def _line_tokens(where_list: list, line) -> list:
    return [i for i, (_p, ll) in enumerate(where_list) if ll is line]


def _head_widths(oi, layout, owhere, rwhere, o2r, where, size):
    """(original width, rebuild width as one run, glyph gaps) of the head
    whose first token is `oi`, its lines added end to end; None where the
    rebuild lacks a word of it."""
    later = [k for k, v in where.items() if v[0] == "block" and k > oi]
    end = min(later) if later else len(layout["tokens"])
    o_ids = list(range(oi, end))
    if not o_ids or any(t not in o2r for t in o_ids):
        return None
    r_ids = [o2r[t] for t in o_ids]

    def lines_of(where_list, ids):
        out = []
        for t in ids:
            line = where_list[t][1]
            if not any(line is x for x in out):
                out.append(line)
        return out

    def widths(where_list, ids):
        lines = lines_of(where_list, ids)
        common = {}
        for w in lines[0].words:
            common[w.font] = common.get(w.font, 0) + len(w.text)
        font = max(common, key=common.get)
        total, chars = 0.0, 0
        inside = set(ids)
        for line in lines:
            words = line.words
            # a head line read together with the text beside or below it
            # (an overprint): only the head's own face counts
            if set(_line_tokens(where_list, line)) - inside:
                words = [w for w in words if w.font == font]
            if not words:
                return None
            total += max(w.x1 for w in words) - min(w.x0 for w in words)
            chars += sum(len(w.text) for w in words) + len(words) - 1
        return total, chars, len(lines)

    o = widths(owhere, o_ids)
    r = widths(rwhere, r_ids)
    if not o or not r or o[1] < 4:
        return None
    # a rebuild set on more lines than the original loses a space at each
    # extra turn
    r_w = r[0] + (r[2] - o[2]) * 0.25 * size
    return o[0], r_w, max(o[1] - 1, 1)


# list markers a nested list may print, kept as printed
_BULLETS = ("•", "–", "◦", "▪", "■", "—")
_MARKER = re.compile(r"[•●▪■◦–—o-]|\(?\d+[.)]|\(?[a-zA-Z][.)]|[ivxIVX]+[.)]")


def _parent_text_x(layout, owhere, oi, marker_x, left) -> Optional[float]:
    """Where, in the original, the text of the item a nested list hangs from
    starts: the nearest line above that opens an item further out. None
    where the text above runs back to the margin first."""
    starts = sorted(layout["line_starts"])
    if oi not in starts:
        return None
    i = starts.index(oi)
    for oj in reversed(starts[max(0, i - 40):i]):
        pl = owhere[oj][1]
        if not pl.words:
            continue
        first = pl.words[0]
        is_marker = bool(_MARKER.fullmatch(first.text))
        if first.x0 < marker_x - 2 and is_marker and len(pl.words) >= 2:
            return pl.words[1].x0
        if first.x0 < left + 1 and not is_marker:
            return None
    return None


def _typst_dict(d: dict) -> str:
    parts = []
    for k, v in d.items():
        if isinstance(v, bool):
            parts.append(f"{k}: {'true' if v else 'false'}")
        elif isinstance(v, str):
            parts.append(f'{k}: "{v}"')
        elif k in ("size", "dx", "track"):
            parts.append(f"{k}: {v}pt")
        else:
            parts.append(f"{k}: {v}")
    return "(" + ", ".join(parts) + ")"


def _with_head_styles(fit: dict, latest: dict) -> dict:
    """`fit` with the head styles `latest` measured in place of its own."""
    out = copy.deepcopy(fit)
    heads = {k: v for k, v in (latest.get("pre") or {}).items() if v.startswith("#head-fit.update(")}
    if heads:
        out.setdefault("pre", {}).update(heads)
    return out


def _parse_pre(code: str) -> dict:
    out = {}
    for k, v in re.findall(r"(\w+): (true|false)", code):
        out[k] = v == "true"
    m = re.search(r'face: "(\w+)"', code)
    if m:
        out["face"] = m.group(1)
    m = re.search(r"track: (-?[\d.]+)pt", code)
    if m:
        out["track"] = float(m.group(1))
    return out


# ---------- the loop ----------

def _parts(article_dir: Path, layout: dict) -> list:
    parts = ["chapter"]
    if layout.get("teacher") and (article_dir / "teacher-resources.pdf").exists():
        parts.append("teacher")
    return parts


def fit_article(article_dir: Path, original: Path, rounds: int = 5, log=print) -> dict:
    """Fit both galleys of one chapter; returns a summary per part."""
    import conversion
    import visual_diff as vd

    layout = line_lock.load(article_dir)
    if not layout:
        return {"error": "no layout record"}
    design = _design(article_dir)
    o_all = vd.drop_covers(vd.read_pdf(original))
    o_chapter, o_teacher = vd.split_teacher_resources(o_all)
    summary = {}
    for part in _parts(article_dir, layout):
        rec = layout if part == "chapter" else layout["teacher"]
        o_pages = o_chapter if part == "chapter" else o_teacher
        pdf = article_dir / ("article.pdf" if part == "chapter" else "teacher-resources.pdf")
        typ_path = article_dir / ("article.typ" if part == "chapter" else ".teacher.typ")
        report = {}
        # what the fit came to, kept in the record for the audit to read: a
        # run that dies part-way leaves this, not the last run's success
        rec["fit_report"] = {"error": "the fit did not finish"}
        _save(article_dir, layout)
        # The best render measured: a loop that does not settle ends on a
        # round nobody measured, which can be the worst of them.
        best = None
        settled = False
        for n in range(1, rounds + 1):
            try:
                conversion.render_pdf(article_dir, "writing-spaces", part=part)
            except Exception as exc:
                # a correction the Typst source could not take: drop the last round's
                if n > 1 and "fit_prev" in locals():
                    rec["fit"] = fit_prev
                    _save(article_dir, layout)
                    conversion.render_pdf(article_dir, "writing-spaces", part=part)
                report["error"] = str(exc).splitlines()[0][:200]
                report["error_round"] = n
                break
            r_pages = vd.read_pdf(pdf, drop_over_images=True)
            typ = typ_path.read_text(encoding="utf-8")
            if n == 1:
                # A record from before line_lock stopped writing them: no
                # render reads a figure correction for an inline picture,
                # and the earlier round a tie keeps would keep it forever.
                for k in line_lock.inline_pictures(typ, rec):
                    ((rec.get("fit") or {}).get("figure") or {}).pop(str(k), None)
            fit_prev = copy.deepcopy(rec.get("fit") or {})
            new_fit, report = measure(rec, typ, o_pages, original, r_pages, pdf, design,
                                      fit_prev, round_no=n)
            if "error" in report:
                report["error_round"] = n
                break
            log(f"  {article_dir.name} {part} round {n}: {report['lines_placed']}/{report['lines']} lines placed, "
                f"{report['page_starts']}/{report['pages']} pages start right, "
                f"{report['blocks_moved']} blocks moved, {report['pages_locked']} pages locked")
            # a render that overprinted (its measure blocked a pull) is never kept
            overprinted = len(new_fit.get("blocked", [])) > len(fit_prev.get("blocked", []))
            # A round with corrections is worth one page start over the
            # first, uncorrected render: the indents, insets and head styles
            # it measured do not depend on where a page broke. Not more: a
            # round that loses the opener and every page after it is worse.
            score = (report["page_starts"] + (1 if fit_prev else 0), report["lines_placed"])
            # On a tie the earlier round stands: a refit of a chapter already
            # fitted then leaves its record as it was unless a round does
            # better, rather than ending on whatever a correction that moves
            # nothing has grown to by the last round.
            if not overprinted and (best is None or score > best[0]):
                best = (score, fit_prev, report)
            if new_fit == fit_prev:
                settled = True
                break
            rec["fit"] = new_fit
            _save(article_dir, layout)
        if "error" not in report and best is not None and (not settled or best[1] != rec.get("fit")):
            # Head styles do not depend on where a page broke (above), yet a
            # fit that swings round to round keeps a round from before its
            # last measure, so a style a later round found (small caps print
            # does not use) never reaches the page. Tried on the kept round,
            # and kept if it costs no page start and no line.
            styled = _with_head_styles(best[1], rec.get("fit") or {})
            kept = False
            if styled != best[1]:
                rec["fit"] = styled
                _save(article_dir, layout)
                try:
                    conversion.render_pdf(article_dir, "writing-spaces", part=part)
                    r_pages = vd.read_pdf(pdf, drop_over_images=True)
                    typ = typ_path.read_text(encoding="utf-8")
                    trial_fit, trial = measure(rec, typ, o_pages, original, r_pages, pdf, design,
                                               copy.deepcopy(styled), round_no=rounds + 1)
                    kept = ("error" not in trial
                            and len(trial_fit.get("blocked", [])) <= len(styled.get("blocked", []))
                            and (trial["page_starts"], trial["lines_placed"])
                            >= (best[2]["page_starts"], best[2]["lines_placed"]))
                except Exception:
                    kept = False
                if kept:
                    report = trial
            if not kept:
                rec["fit"] = best[1]
                _save(article_dir, layout)
                conversion.render_pdf(article_dir, "writing-spaces", part=part)
                report = best[2]
            log(f"  {article_dir.name} {part}: kept the best round"
                + (", with the last round's head styles" if kept else "")
                + f", {report['page_starts']}/{report['pages']} pages")
        elif not settled and "error" not in report:
            conversion.render_pdf(article_dir, "writing-spaces", part=part)
        summary[part] = {k: v for k, v in report.items() if k != "drift"}
        rec["fit_report"] = summary[part]
        _save(article_dir, layout)
    return summary


def _save(article_dir: Path, layout: dict) -> None:
    line_lock.layout_path(article_dir).write_text(
        json.dumps(layout, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")


def _job(args: tuple) -> tuple:
    art, original, rounds = args
    lines = []
    try:
        s = fit_article(Path(art), Path(original), rounds, log=lines.append)
    except Exception as exc:  # one chapter's failure is not the issue's
        s = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    return art, s, lines


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="Fit rebuilt chapters to their originals.")
    ap.add_argument("issue", type=Path)
    ap.add_argument("--originals", type=Path, required=True)
    ap.add_argument("--only")
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--workers", type=int, default=1)
    args = ap.parse_args(argv)
    import visual_diff as vd
    jobs = []
    for art in sorted((args.issue / "articles").iterdir()):
        if args.only and not any(o in art.name for o in args.only.split(",")):
            continue
        if not (art / "layout.json").exists():
            continue
        original = vd.find_original(art, args.originals)
        if original is None:
            print(f"no original for {art.name}", file=sys.stderr)
            continue
        jobs.append((str(art), str(original), args.rounds))
    if args.workers > 1:
        with ProcessPoolExecutor(args.workers) as pool:
            results = list(pool.map(_job, jobs))
    else:
        results = [_job(j) for j in jobs]
    for art, s, lines in results:
        for l in lines:
            print(l)
        print(Path(art).name, json.dumps(s))
    return 0


if __name__ == "__main__":
    sys.exit(main())
