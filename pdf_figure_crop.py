"""Crop a figure region out of a PDF page, using the `coords` GROBID stamps
on `<figure>` elements when called with `teiCoordinates=figure`.

GROBID coord syntax is one or more semicolon-separated 5-tuples:

    "page,x,y,w,h;page,x,y,w,h;..."

where `page` is 1-indexed and x/y/w/h are PDF points (72 pt = 1 inch).
Origin is the TOP-LEFT of the page; y increases DOWNWARD — same as a
rasterized image, so no vertical flip is needed on conversion. (Most of
the PDF spec puts the origin at the bottom-left; GROBID normalizes to
top-left in its TEI output, which is what makes this crop implementation
one-liner-ish rather than a coordinate-system essay.)

A figure can carry more than one region (caption + image set apart, or
a multi-panel figure whose panels GROBID picked out separately). We take
the bounding box over all regions on the same page. If a figure spans
multiple pages we warn and use the first page's bbox — the downstream
Markdown can only point at one asset.

`crop_figure` swallows every exception and returns False, because the
caller is "nice-to-have figure images" rather than "a broken figure
fails the whole ingest."
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Optional, Tuple


logger = logging.getLogger(__name__)


# Points-per-inch in PDF / PostScript coordinate space.
PT_PER_INCH = 72.0


def _parse_coords(coords: str) -> List[Tuple[int, float, float, float, float]]:
    """Split a GROBID `coords` string into (page, x, y, w, h) tuples.

    Returns the list of well-formed tuples; malformed regions are skipped
    quietly. Returns `[]` if nothing parses.
    """
    out: List[Tuple[int, float, float, float, float]] = []
    for region in (coords or "").split(";"):
        region = region.strip()
        if not region:
            continue
        parts = region.split(",")
        if len(parts) != 5:
            continue
        try:
            page = int(parts[0])
            x, y, w, h = (float(parts[1]), float(parts[2]),
                          float(parts[3]), float(parts[4]))
        except (TypeError, ValueError):
            continue
        if page < 1 or w <= 0 or h <= 0:
            continue
        out.append((page, x, y, w, h))
    return out


def _bbox_on_first_page(
    regions: List[Tuple[int, float, float, float, float]],
) -> Optional[Tuple[int, float, float, float, float]]:
    """Return (page, x0, y0, x1, y1) for the union of all regions on the
    FIRST page named in `regions`. Logs a warning if the figure spans more
    than one page — we only emit one PNG so we pick the first page.
    """
    if not regions:
        return None
    first_page = regions[0][0]
    pages = {r[0] for r in regions}
    if len(pages) > 1:
        logger.warning(
            "figure spans multiple pages (%s); using first page %d only",
            sorted(pages), first_page,
        )
    same_page = [r for r in regions if r[0] == first_page]
    x0 = min(r[1] for r in same_page)
    y0 = min(r[2] for r in same_page)
    x1 = max(r[1] + r[3] for r in same_page)
    y1 = max(r[2] + r[4] for r in same_page)
    return first_page, x0, y0, x1, y1


def crop_figure(
    pdf_path: Path,
    coords: str,
    out_path: Path,
    dpi: int = 200,
) -> bool:
    """Rasterize the PDF page named in `coords` at `dpi`, crop to the
    figure's bounding box, write to `out_path` as PNG.

    Returns True on success, False on any failure. Caller uses the return
    value to decide whether to splice an image reference into the Markdown
    or fall back to a caption-only placeholder.

    `dpi` defaults to 200, which is the sweet spot for a web-rendered
    article image: readable on a Retina screen, small enough to keep the
    asset directory under control. Bump to 300 for a print galley.
    """
    try:
        import pypdfium2 as pdfium
    except ImportError:
        logger.warning("pypdfium2 not available; cannot crop figure")
        return False

    try:
        regions = _parse_coords(coords)
        if not regions:
            return False
        bbox = _bbox_on_first_page(regions)
        if bbox is None:
            return False
        page_number, x0, y0, x1, y1 = bbox

        out_path.parent.mkdir(parents=True, exist_ok=True)

        doc = pdfium.PdfDocument(str(pdf_path))
        try:
            if page_number < 1 or page_number > len(doc):
                logger.warning(
                    "figure page %d out of range (1..%d)",
                    page_number, len(doc),
                )
                return False

            page = doc[page_number - 1]
            scale = dpi / PT_PER_INCH
            image = page.render(scale=scale).to_pil()
            img_w, img_h = image.size

            # Points → pixels. Clamp to the page so a bbox that spills just
            # over the edge (GROBID occasionally overshoots by a fraction
            # of a point at the margin) doesn't error in Pillow.
            left = max(0, int(round(x0 * scale)))
            top = max(0, int(round(y0 * scale)))
            right = min(img_w, int(round(x1 * scale)))
            bottom = min(img_h, int(round(y1 * scale)))

            if right <= left or bottom <= top:
                logger.warning(
                    "figure bbox degenerate after clamping "
                    "(%d,%d,%d,%d) on %dx%d image",
                    left, top, right, bottom, img_w, img_h,
                )
                return False

            cropped = image.crop((left, top, right, bottom))
            cropped.save(str(out_path), format="PNG")
            return out_path.exists() and out_path.stat().st_size > 0
        finally:
            # pypdfium2 PdfDocument has a `.close()` on some builds and not
            # others, and relying on GC is fine. Belt-and-braces: try to
            # drop it explicitly, swallow if the API moved.
            try:
                doc.close()
            except Exception:
                pass
    except Exception as exc:
        logger.warning("crop_figure failed: %s", exc)
        return False


__all__ = ["crop_figure"]
