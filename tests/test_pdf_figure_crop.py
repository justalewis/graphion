"""Tests for the GROBID figure crop path.

Covers three slices:

  1. `_parse_coords` and `_bbox_on_first_page` — pure string parsing, so
     no PDF needed. Verifies the semicolon-separated 5-tuple grammar and
     the multi-region bbox union.

  2. `crop_figure` end-to-end — builds a synthetic single-page PDF with
     pypdfium2 (already a project dep), writes it to disk, calls
     `crop_figure`, confirms the PNG appears with non-zero size and
     roughly the expected pixel dimensions. Malformed coord strings
     return False without raising.

  3. `tei_to_markdown.convert` with an `extract_figures` callback —
     confirms the splice emits `![cap](path){#fig:N}` when the callback
     returns a path, and the legacy italic placeholder when it returns
     None.
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pdf_figure_crop
import tei_to_markdown


# ---------- coord parsing ----------

def test_parse_coords_single_region():
    out = pdf_figure_crop._parse_coords("1,100,200,300,400")
    assert out == [(1, 100.0, 200.0, 300.0, 400.0)]


def test_parse_coords_multi_region():
    out = pdf_figure_crop._parse_coords(
        "1,10,20,30,40;1,50,60,70,80;2,5,5,10,10"
    )
    assert out == [
        (1, 10.0, 20.0, 30.0, 40.0),
        (1, 50.0, 60.0, 70.0, 80.0),
        (2, 5.0, 5.0, 10.0, 10.0),
    ]


def test_parse_coords_skips_malformed_quietly():
    # Trailing semicolon, wrong-arity fragment, a non-numeric value and
    # a zero-width region all drop out; the one well-formed tuple stays.
    out = pdf_figure_crop._parse_coords(
        "1,10,20,30,40;garbage;1,2,3;x,y,z,w,v;1,0,0,0,10;"
    )
    assert out == [(1, 10.0, 20.0, 30.0, 40.0)]


def test_parse_coords_empty_or_none():
    assert pdf_figure_crop._parse_coords("") == []
    assert pdf_figure_crop._parse_coords(None) == []


def test_bbox_union_on_first_page():
    regions = [
        (1, 10.0, 20.0, 30.0, 40.0),  # right 40, bottom 60
        (1, 50.0, 10.0, 20.0, 20.0),  # right 70, bottom 30
    ]
    page, x0, y0, x1, y1 = pdf_figure_crop._bbox_on_first_page(regions)
    assert page == 1
    assert (x0, y0, x1, y1) == (10.0, 10.0, 70.0, 60.0)


def test_bbox_warns_on_cross_page_but_uses_first(caplog):
    regions = [
        (1, 10.0, 20.0, 30.0, 40.0),
        (2, 100.0, 100.0, 50.0, 50.0),
    ]
    import logging
    with caplog.at_level(logging.WARNING, logger="pdf_figure_crop"):
        page, x0, y0, x1, y1 = pdf_figure_crop._bbox_on_first_page(regions)
    assert page == 1
    assert (x0, y0, x1, y1) == (10.0, 20.0, 40.0, 60.0)
    assert any("multiple pages" in r.message for r in caplog.records)


# ---------- synthetic-PDF end-to-end ----------

def _make_pdf(path: Path, width_pt: float = 612, height_pt: float = 792):
    """Write a 1-page blank PDF at `path`. Standard US Letter by default."""
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument.new()
    doc.new_page(width_pt, height_pt)
    with open(path, "wb") as fh:
        doc.save(fh)
    try:
        doc.close()
    except Exception:
        pass


def test_crop_figure_writes_png_with_expected_dimensions(tmp_path):
    pdf = tmp_path / "sample.pdf"
    _make_pdf(pdf)
    out = tmp_path / "assets" / "figure-1.png"

    # 2"-wide × 1.5"-tall figure at (1", 1") — 144pt × 108pt at (72pt, 72pt).
    assert pdf_figure_crop.crop_figure(pdf, "1,72,72,144,108", out, dpi=100)
    assert out.exists() and out.stat().st_size > 0

    from PIL import Image
    with Image.open(out) as img:
        # 100dpi over 144pt × 108pt → 200px × 150px, give or take a pixel.
        assert abs(img.size[0] - 200) <= 2
        assert abs(img.size[1] - 150) <= 2


def test_crop_figure_returns_false_on_malformed_coords(tmp_path):
    pdf = tmp_path / "sample.pdf"
    _make_pdf(pdf)
    out = tmp_path / "assets" / "figure-1.png"
    assert pdf_figure_crop.crop_figure(pdf, "", out) is False
    assert pdf_figure_crop.crop_figure(pdf, "garbage", out) is False
    assert pdf_figure_crop.crop_figure(pdf, "1,0,0,0,0", out) is False
    assert not out.exists()


def test_crop_figure_returns_false_on_out_of_range_page(tmp_path):
    pdf = tmp_path / "sample.pdf"
    _make_pdf(pdf)  # 1 page
    out = tmp_path / "assets" / "figure-1.png"
    assert pdf_figure_crop.crop_figure(pdf, "99,10,10,50,50", out) is False
    assert not out.exists()


def test_crop_figure_clamps_bbox_that_overruns_page(tmp_path):
    pdf = tmp_path / "sample.pdf"
    _make_pdf(pdf, 612, 792)  # 8.5" × 11"
    out = tmp_path / "assets" / "figure-1.png"
    # A bbox that pretends to extend past the right / bottom edges.
    assert pdf_figure_crop.crop_figure(
        pdf, "1,600,780,100,100", out, dpi=72,
    )
    assert out.exists() and out.stat().st_size > 0


# ---------- tei_to_markdown callback integration ----------

TEI_WITH_FIGURE = """<?xml version="1.0"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0">
 <teiHeader>
  <fileDesc>
   <titleStmt><title>Test</title></titleStmt>
   <sourceDesc><biblStruct/></sourceDesc>
  </fileDesc>
 </teiHeader>
 <text>
  <body>
   <div>
    <head n="1">Intro</head>
    <p>Para one.</p>
    <figure coords="1,72,72,144,108">
     <head>Figure 1</head>
     <figDesc>A caption for the figure.</figDesc>
    </figure>
   </div>
  </body>
 </text>
</TEI>
"""


def test_convert_without_callback_uses_placeholder():
    _fm, body = tei_to_markdown.convert(TEI_WITH_FIGURE)
    assert "image not extracted" in body
    assert "A caption for the figure." in body
    assert "![" not in body  # no image splice


def test_convert_with_callback_emits_image_splice():
    calls = []

    def extractor(fig_el, n):
        calls.append((fig_el.get("coords"), n))
        return f"assets/figure-{n}.png"

    _fm, body = tei_to_markdown.convert(TEI_WITH_FIGURE,
                                        extract_figures=extractor)
    assert calls == [("1,72,72,144,108", 1)]
    assert "![A caption for the figure.](assets/figure-1.png){#fig:1}" in body
    assert "image not extracted" not in body


def test_convert_callback_returning_none_falls_back_to_placeholder():
    _fm, body = tei_to_markdown.convert(TEI_WITH_FIGURE,
                                        extract_figures=lambda e, n: None)
    assert "image not extracted" in body
    assert "![" not in body


def test_convert_callback_that_raises_falls_back_to_placeholder():
    def boom(fig_el, n):
        raise RuntimeError("nope")

    _fm, body = tei_to_markdown.convert(TEI_WITH_FIGURE, extract_figures=boom)
    assert "image not extracted" in body
