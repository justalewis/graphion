"""Hold a rebuilt chapter's tables to the drawing the printed original made.

The series' tables were drawn in InDesign, and some were pasted in as
screenshots, in faces and rules a re-typeset table cannot match: Gill Sans,
Calibri and Inter at sizes and weights the rebuild does not carry, cell
fills, rules of every weight. A rebuilt table that only resembles the
original moves every line after it.

So each table keeps two layers. What the reader sees is the original's own
drawing of the table, cropped from the printed PDF at 600 dpi and marked as
an artifact. What a screen reader, search and copy get is the chapter's real
table from its Markdown, set invisibly over the drawing: the same cells,
tagged as a table with its header row. Accessibility comes from the source,
appearance from the print; neither is given up.

`build()` finds each table's region in the original: from the printed words
of its cells when the original sets the table as text, or as the picture
between the paragraphs around it when the original pasted in a picture. It
writes the crop under `assets/held/` and records the region in
`layout.json` under "held". At render time `line_lock.apply` wraps each
table in the template's `held-table`, which sizes the drawing to the region.

    python table_lock.py <issue dir> --originals <dir of original PDFs>
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from pathlib import Path
from typing import Optional

import line_lock

DPI = 600
# A region reaches this far beyond the words of its cells for the table's
# own rules and fills.
REACH = 8.0


def _all_words(pages: list) -> list:
    """(page index, line, token) for every printed word, notes included:
    a small-type table at the foot of a page reads as notes."""
    import visual_diff as vd
    out = []
    for p, page in enumerate(pages):
        for line in sorted(page.lines, key=lambda l: (round(l.top), l.x0)):
            for w in line.words:
                for k in vd._pieces(w.text):
                    out.append((p, line, w, k))
    return out


def _table_tokens(typ: str, a: int, b: int) -> list:
    found: list = []
    line_lock._code(typ, a + 1, b, found)
    return [k for _, _, t in found for k in line_lock._keys(t)]


def _graphics(pdf_page) -> list:
    """Rules, boxes and fills drawn on a page, as (x0, top, x1, bottom)."""
    out = []
    for obj in list(pdf_page.rects) + list(pdf_page.lines) + list(pdf_page.curves):
        out.append((float(obj["x0"]), float(obj["top"]), float(obj["x1"]), float(obj["bottom"])))
    return out


def _grow(box: tuple, shapes: list, limit: tuple) -> tuple:
    """`box` grown to take in the drawn shapes touching it, inside `limit`."""
    x0, t, x1, b = box
    changed = True
    while changed:
        changed = False
        for sx0, st, sx1, sb in shapes:
            if sx1 < x0 - REACH or sx0 > x1 + REACH or sb < t - REACH or st > b + REACH:
                continue
            # a page-wide frame or the margin tab's rule is not the table's
            if sb - st > 500 or sx0 < limit[0] - 2 or sx1 > limit[2] + 2:
                continue
            nx0, nt, nx1, nb = min(x0, sx0), min(t, st), max(x1, sx1), max(b, sb)
            if (nx0, nt, nx1, nb) != (x0, t, x1, b):
                x0, t, x1, b = nx0, nt, nx1, nb
                changed = True
    return (max(x0, limit[0]), max(t, limit[1]), min(x1, limit[2]), min(b, limit[3]))


def _inside_rules(ws: list, shapes: list, limit: tuple) -> list:
    """The matched words of a ruled table less those clear of its rules: a
    line of the paragraph after it (or before) whose common words match the
    table's. Only a few: a table drawn with a head rule alone has most of
    its words below its last rule, and keeps them."""
    x0, x1 = min(w.x0 for w in ws), max(w.x1 for w in ws)
    # rules drawn whole or cell by cell, inside the words' width
    rules = [sh for sh in shapes if sh[3] - sh[1] < 2 and sh[2] - sh[0] >= 20
             and sh[0] >= x0 - 12 and sh[2] <= x1 + 12 and sh[0] >= limit[0] - 2 and sh[2] <= limit[2] + 2]
    if len(rules) < 2:
        return ws
    top, bottom = min(sh[1] for sh in rules), max(sh[3] for sh in rules)
    keep = [w for w in ws if w.bottom > top - 2 and w.top < bottom + 2]
    if keep and len(ws) - len(keep) <= 0.1 * len(ws):
        return keep
    return ws


def _images_on(pdf_page) -> list:
    return [(float(i["x0"]), float(i["top"]), float(i["x1"]), float(i["bottom"])) for i in pdf_page.images
            if i["x1"] - i["x0"] > 20 and i["bottom"] - i["top"] > 12]


def _picture_between(pdf, o_pages: list, body: list, before: list, after: list, lo_page: int):
    """The largest picture between the text before a table and the text after
    it in the original: (compared page, pdf page index, box), or None."""
    if before:
        p, line = body[before[-1]]
        y_from = max(w.bottom for w in line.words)
    else:
        p, y_from = lo_page, 0.0
    for q in range(p, min(p + 2, len(o_pages))):
        page = pdf.pages[o_pages[q].index]
        y_to = float(page.height)
        if after and body[after[0]][0] == q:
            y_to = body[after[0]][1].top
        elif after and body[after[0]][0] < q:
            break
        cands = [im for im in _images_on(page)
                 if im[1] >= (y_from if q == p else 0) - 2 and im[3] <= y_to + 2]
        if cands:
            im = max(cands, key=lambda c: (c[2] - c[0]) * (c[3] - c[1]))
            return (q, o_pages[q].index, tuple(round(v, 2) for v in im))
    return None


def find_regions(typ: str, layout: dict, o_pages: list, o_pdf: Path) -> list:
    """For each table in `typ`: a list of (compared page, pdf page index, box)."""
    import pdfplumber

    start = typ.find(line_lock.LOCK_MARKER)
    spans = line_lock.held_spans(typ, max(start, 0))
    if not spans:
        return []
    allw = _all_words(o_pages)
    keys = [k for _, _, _, k in allw]
    toks, o2r = line_lock._align(typ, layout, start + len(line_lock.LOCK_MARKER))
    r2o = {v: k for k, v in o2r.items()}
    body = line_lock.body_tokens(o_pages)[1]
    out = []
    misplaced = []
    used = []
    # Which table each printed page has been given to, and on how many of
    # its words: a table run on over several pages repeats its heads and
    # common words, so the next table's text also matches there. A place on
    # a page goes to the table with the most words there, never to two.
    owner: dict = {}
    with pdfplumber.open(str(o_pdf)) as pdf:
        for a, b in spans:
            want = _table_tokens(typ, a, b)
            # where the text around the table sits in the original
            before = [r2o[i] for i, t in enumerate(toks) if t[1] <= a and i in r2o]
            after = [r2o[i] for i, t in enumerate(toks) if t[0] >= b and i in r2o]
            lo_page = body[before[-1]][0] if before else 0
            hi_page = body[after[0]][0] if after else len(o_pages) - 1
            window = [i for i, (p, _, _, _) in enumerate(allw) if lo_page <= p <= hi_page]
            regions = []
            picture = _picture_between(pdf, o_pages, body, before, after, lo_page)
            if picture in used:
                picture = None      # another table's picture already
            hits = []
            for scope in (window, list(range(len(allw)))):
                if not want or not scope:
                    continue
                sub = [keys[i] for i in scope]
                sm = difflib.SequenceMatcher(None, sub, want, autojunk=False)
                hits = [scope[blk.a + j] for blk in sm.get_matching_blocks() for j in range(blk.size)]
                if len(hits) >= max(3, 0.5 * len(want)):
                    if scope is not window:
                        if picture:
                            hits = []
                            break
                        misplaced.append((len(out), sorted({allw[i][0] + 1 for i in hits})))
                    break
                # a picture where the table belongs wins over a poor text match
                if picture and scope is window:
                    hits = []
                    break
            # A picture inside the region the words cover is one of the
            # table's cells (a sample set as an image), not the table.
            if picture and len(hits) >= max(3, 0.5 * len(want)):
                on = [allw[i][2] for i in hits if allw[i][0] == picture[0]]
                if on:
                    tx0, tt = min(w.x0 for w in on), min(w.top for w in on)
                    tx1, tb = max(w.x1 for w in on), max(w.bottom for w in on)
                    px0, pt, px1, pb = picture[2]
                    if tx0 - 4 <= px0 and px1 <= tx1 + 4 and tt - 4 <= pt and pb <= tb + 4:
                        picture = None
            # Set as text: the region its printed words and rules cover.
            if len(hits) >= max(3, 0.5 * len(want)) and not (picture and len(hits) < 0.8 * len(want)):
                by_page: dict = {}
                beside = set()
                for i in hits:
                    p, line, w, _ = allw[i]
                    by_page.setdefault(p, []).append(w)
                    if getattr(line, "side", False):
                        beside.add(id(w))
                # the main run of pages: drop stray matches elsewhere
                for p, ws in sorted(by_page.items()):
                    if len(ws) < max(2, 0.05 * len(hits)):
                        continue
                    page = pdf.pages[o_pages[p].index]
                    limit = (40.0, 50.0, float(page.width) - 40.0, float(page.height) - 40.0)
                    shapes = _graphics(page) + _images_on(page)
                    # A drawn box holding most of the words (a callout) holds
                    # them all: a common word matched in the text beside it is
                    # not the callout's.
                    inside = lambda w, sh: sh[0] - 1 <= (w.x0 + w.x1) / 2 <= sh[2] + 1 and sh[1] - 1 <= (w.top + w.bottom) / 2 <= sh[3] + 1
                    for sh in shapes:
                        if sh[3] - sh[1] < 500 and sh[0] >= limit[0] - 2 and sh[2] <= limit[2] + 2:
                            held_in = [w for w in ws if inside(w, sh)]
                            if len(held_in) >= 0.8 * len(ws) and len(held_in) < len(ws):
                                ws = held_in
                                break
                    # A note set beside the text: most of its words are in
                    # the lines read beside it; its words that also occur in
                    # the text (a head it repeats) are the text's.
                    side_ws = [w for w in ws if id(w) in beside]
                    if len(side_ws) >= 0.6 * len(ws) and len(side_ws) < len(ws):
                        ws = side_ws
                    ws = _inside_rules(ws, shapes, limit)
                    box = (min(w.x0 for w in ws), min(w.top for w in ws),
                           max(w.x1 for w in ws), max(w.bottom for w in ws))
                    box = _grow(box, shapes, limit)
                    # Blocks compete for a page only where their regions
                    # overlap: several callouts share a page, each its own.
                    rivals = [(k0, n0, b0) for k0, n0, b0 in owner.get(p, []) if _overlaps(box, b0)]
                    if any(n0 >= len(ws) for _, n0, _ in rivals):
                        continue
                    for k0, _, b0 in rivals:
                        out[k0] = [r for r in out[k0] if r[0] != p]
                    owner[p] = [o for o in owner.get(p, []) if o not in rivals] + [(len(out), len(ws), box)]
                    regions.append((p, o_pages[p].index, tuple(round(v, 2) for v in box)))
            elif picture:
                regions.append(picture)
                used.append(picture)
            out.append(regions)
    for k, pages_ in misplaced:
        print(f"    table {k + 1} is printed on page {pages_} of the original, away from where the"
              f" Markdown places it")
    return out


def crop(o_pdf: Path, pdf_index: int, box: tuple, dest: Path) -> None:
    """The original's drawing of `box` on page `pdf_index`, as a PNG."""
    import pypdfium2 as pdfium
    from PIL import Image

    doc = pdfium.PdfDocument(str(o_pdf))
    page = doc[pdf_index]
    w, h = page.get_size()
    x0, t, x1, b = box
    bm = page.render(scale=DPI / 72, crop=(x0, h - b, w - x1, t), may_draw_forms=True)
    im = bm.to_pil().convert("RGB")
    # keep colour only where the drawing has some
    small = im.resize((max(1, im.width // 8), max(1, im.height // 8)))
    sat = max(max(px) - min(px) for px in small.getdata())
    if sat < 24:
        im = im.convert("L")
    else:
        im = im.quantize(colors=64, method=Image.Quantize.MEDIANCUT)
    dest.parent.mkdir(parents=True, exist_ok=True)
    im.save(dest, optimize=True)
    doc.close()


def _overlaps(a: tuple, b: tuple) -> bool:
    """True when two boxes share more than a third of the smaller one."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return False
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return w * h > small / 3


def _beside_text(page, box: tuple) -> bool:
    """True when print sets text beside the region, at the same height: a
    callout the text wraps round, which the rebuild places where print has
    it rather than setting it in the flow between paragraphs."""
    x0, top, x1, bottom = box
    # word by word: a line beside the callout and the callout's own line at
    # nearly the same height read as one line
    for line in page.lines:
        if line.note:
            continue
        for w in line.words:
            overlap = min(w.bottom, bottom) - max(w.top, top)
            if overlap > 0.5 * (w.bottom - w.top) and (w.x1 < x0 - 2 or w.x0 > x1 + 2):
                return True
    return False


CAPTION_START = re.compile(r"(Table|Fig\.?|Figure)\s*\d", re.I)


def caption_gap(page, box: tuple) -> Optional[float]:
    """How far under its caption's last baseline print starts the table in
    `box`: a caption line (10pt, "Table N" or "Figure N") ending at most
    25pt above the region, over it."""
    above = [l for l in page.lines if l.words and 9.4 <= l.words[0].size <= 10.6
             and box[1] - 25 <= max(w.base for w in l.words) <= box[1]
             and l.x0 < box[2] and l.x1 > box[0]]
    if not above:
        return None
    last = max(above, key=lambda l: l.top)
    # the caption is the run of lines over the region ending with `last`
    first = min((l for l in page.lines if l.words and 9.4 <= l.words[0].size <= 10.6
                 and last.top - 40 <= l.top <= last.top and l.x0 < box[2] and l.x1 > box[0]),
                key=lambda l: l.top, default=last)
    text = " ".join(w.text for w in first.words)
    if not CAPTION_START.match(text):
        return None
    return round(box[1] - max(w.base for w in last.words), 2)


def build(article_dir: Path, original: Path, log=print) -> int:
    """Find, crop and record every table of both galleys of a chapter."""
    import visual_diff as vd

    layout = line_lock.load(article_dir)
    if not layout:
        return 0
    o_all = vd.drop_covers(vd.read_pdf(original))
    o_chapter, o_teacher = vd.split_teacher_resources(o_all)
    n = 0
    for part, rec, o_pages, typ_name in (("chapter", layout, o_chapter, "article.typ"),
                                         ("teacher", layout.get("teacher"), o_teacher, ".teacher.typ")):
        typ_path = article_dir / typ_name
        if not rec or not o_pages or not typ_path.exists():
            continue
        typ = typ_path.read_text(encoding="utf-8")
        held = []
        for k, regions in enumerate(find_regions(typ, rec, o_pages, original)):
            entry = {"k": k, "regions": []}
            for j, (p, idx, box) in enumerate(regions):
                rel = f"assets/held/{part}-table-{k + 1}{'' if j == 0 else '-' + str(j + 1)}.png"
                crop(original, idx, box, article_dir / rel)
                region = {"page": p, "box": list(box), "src": rel}
                if _beside_text(o_pages[p], box):
                    region["placed"] = True
                gap = caption_gap(o_pages[p], box)
                if gap is not None:
                    region["capgap"] = gap
                entry["regions"].append(region)
            held.append(entry)
            if regions:
                n += 1
                log(f"  {article_dir.name} {part} table {k + 1}: "
                    + ", ".join(f"page {p + 1} {box[2] - box[0]:.0f}x{box[3] - box[1]:.0f}pt" for p, _, box in regions))
            else:
                log(f"  {article_dir.name} {part} table {k + 1}: not found in the original")
        rec["held"] = held
    line_lock.layout_path(article_dir).write_text(
        json.dumps(layout, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    return n


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="Hold rebuilt tables to the original's drawing.")
    ap.add_argument("issue", type=Path)
    ap.add_argument("--originals", type=Path, required=True)
    ap.add_argument("--only")
    args = ap.parse_args(argv)
    import visual_diff as vd
    total = 0
    for art in sorted((args.issue / "articles").iterdir()):
        if args.only and not any(o in art.name for o in args.only.split(",")):
            continue
        if not (art / "layout.json").exists():
            continue
        original = vd.find_original(art, args.originals)
        if original is None:
            continue
        total += build(art, original)
    print(f"{total} tables held")
    return 0


if __name__ == "__main__":
    sys.exit(main())
