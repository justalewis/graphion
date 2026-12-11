"""Tests for pdf_extractor.py.

Scopes to the helpers + mapping logic rather than full pdfplumber
end-to-end — a hand-rolled sample PDF would either need a bundled
binary fixture (noisy diff) or a reportlab dependency we don't want to
add. The helpers are pure: fed the shape of dicts pdfplumber produces,
they should cluster, color-convert, and map to a spec correctly.
"""
from __future__ import annotations

import pytest

import pdf_extractor as px


# ---------- Subset-prefix stripping ----------

@pytest.mark.parametrize("src,expected", [
    ("ABCDEF+MyFont", "MyFont"),
    ("MLKJIH+EB Garamond", "EB Garamond"),
    ("Georgia", "Georgia"),
    ("", ""),
    (None, ""),
    ("ABCDE+NotPrefix", "ABCDE+NotPrefix"),      # 5 letters, not a real prefix
    ("ABCDEFG+TooLong", "ABCDEFG+TooLong"),      # 7 letters, not a real prefix
])
def test_strip_subset_prefix(src, expected):
    assert px._strip_subset_prefix(src) == expected


# ---------- Color conversion ----------

def test_color_grayscale_mid():
    assert px._color_to_hex((0.5,)) == "#808080"


def test_color_grayscale_scalar_shortcut():
    # pdfplumber occasionally returns a bare float instead of a 1-tuple.
    assert px._color_to_hex(0.0) == "#000000"


def test_color_rgb_black():
    assert px._color_to_hex((0.0, 0.0, 0.0)) == "#000000"


def test_color_rgb_red():
    assert px._color_to_hex((1.0, 0.0, 0.0)) == "#ff0000"


def test_color_cmyk_black():
    assert px._color_to_hex((0, 0, 0, 1)) == "#000000"


def test_color_cmyk_cyan():
    assert px._color_to_hex((1, 0, 0, 0)) == "#00ffff"


def test_color_none():
    assert px._color_to_hex(None) is None


def test_color_bad_tuple():
    assert px._color_to_hex(("x", "y")) is None


# ---------- Char ingestion + clustering ----------

def _char(size: float, font: str = "ABCDEF+Body",
          color=(0, 0, 0), text: str = "x") -> dict:
    return {
        "size": size,
        "fontname": font,
        "non_stroking_color": color,
        "text": text,
        "x0": 0, "x1": 1, "top": 0, "bottom": 1,
    }


def test_ingest_groups_by_rounded_size():
    chars = [_char(10.0)] * 100 + [_char(10.3)] * 50
    by_size: dict = {}
    px._ingest_chars(chars, by_size)
    # 10.0 rounds to 10.0; 10.3 rounds to 10.5 (nearest 0.5).
    assert set(by_size.keys()) == {10.0, 10.5}
    assert by_size[10.0].char_count == 100
    assert by_size[10.5].char_count == 50


def test_ingest_counts_fonts_and_colors():
    chars = [
        _char(10.0, "ABCDEF+Body", (0, 0, 0)),
        _char(10.0, "ABCDEF+Body", (0, 0, 0)),
        _char(10.0, "GHIJKL+Italic", (0, 0, 0)),
    ]
    by_size: dict = {}
    px._ingest_chars(chars, by_size)
    cluster = by_size[10.0]
    assert cluster.fonts["Body"] == 2
    assert cluster.fonts["Italic"] == 1
    assert cluster.colors["#000000"] == 3


def test_ingest_skips_chars_without_size():
    chars = [_char(10.0), {"size": None, "text": "?"}, _char(10.0)]
    by_size: dict = {}
    px._ingest_chars(chars, by_size)
    assert by_size[10.0].char_count == 2


# ---------- Heading assignment ----------

def test_heading_sizes_picks_three_largest_above_floor():
    # Body is 10pt; headings should be 13, 11, 10.5 — but 10.5 is below
    # the body-ratio floor (1.05 * 10 = 10.5, so the floor is inclusive).
    clusters = [
        px._Cluster(size=10.0, char_count=5000),  # body
        px._Cluster(size=10.5, char_count=200),   # at the floor, kept
        px._Cluster(size=11.0, char_count=200),
        px._Cluster(size=13.0, char_count=100),
    ]
    headings = px._assign_heading_sizes(clusters, body_size=10.0)
    assert headings == [13.0, 11.0, 10.5]


def test_heading_sizes_drops_small_clusters_as_noise():
    clusters = [
        px._Cluster(size=10.0, char_count=5000),
        px._Cluster(size=24.0, char_count=3),      # too few chars — dropcap?
        px._Cluster(size=16.0, char_count=200),    # real heading
    ]
    headings = px._assign_heading_sizes(clusters, body_size=10.0)
    assert headings == [16.0]


def test_heading_sizes_caps_at_three():
    clusters = [px._Cluster(size=10.0, char_count=5000)] + [
        px._Cluster(size=sz, char_count=200)
        for sz in (11.0, 12.0, 13.0, 14.0, 15.0)
    ]
    headings = px._assign_heading_sizes(clusters, body_size=10.0)
    assert len(headings) == 3
    assert headings == [15.0, 14.0, 13.0]   # largest three


# ---------- Spec mapping ----------

def _mock_extracted(body_size=10.0, body_font="EB Garamond",
                    body_color="#1a1612",
                    heading_sizes=(13.0, 11.0, 10.5),
                    page_wh=(432.0, 648.0),
                    fonts=("EB Garamond", "Didot")) -> px.ExtractedPdf:
    e = px.ExtractedPdf()
    e.body_size = body_size
    e.body_font = body_font
    e.body_color_hex = body_color
    e.heading_sizes = list(heading_sizes)
    e.page_width_pt = page_wh[0]
    e.page_height_pt = page_wh[1]
    e.fonts = list(fonts)
    return e


def test_to_spec_maps_core_fields():
    spec = px.to_spec(_mock_extracted(), name="Test", detect_csl=False)
    assert spec["name"] == "Test"
    assert spec["body"]["size"] == "10pt"
    assert spec["headings"]["h1"]["size"] == "13pt"
    assert spec["headings"]["h2"]["size"] == "11pt"
    assert spec["headings"]["h3"]["size"] == "10.5pt"
    assert spec["page"]["width"] == "6in"
    assert spec["page"]["height"] == "9in"
    assert spec["colors"]["ink"] == "#1a1612"
    assert "EB Garamond" in spec["fonts"]["body"]


def test_to_spec_falls_back_to_defaults_when_extraction_empty():
    spec = px.to_spec(px.ExtractedPdf(), detect_csl=False)
    assert spec["body"]["size"] == "10pt"
    assert spec["page"]["width"] == "6in"
    assert spec["headings"]["h1"]["size"] == "13pt"
    assert spec["fonts"]["body"] == ["Georgia"]
    assert spec["colors"]["ink"] == "#1a1612"


def test_to_spec_populates_fewer_headings_cleanly():
    e = _mock_extracted(heading_sizes=(13.0,))
    spec = px.to_spec(e, detect_csl=False)
    assert spec["headings"]["h1"]["size"] == "13pt"
    # h2/h3 fall back to the classic-scholarly defaults.
    assert spec["headings"]["h2"]["size"] == "11pt"


def test_to_spec_detects_csl_from_tail(monkeypatch):
    e = _mock_extracted()
    # Reuse the same MLA sample the csl_detector's own tests use, so the
    # cross-module contract is explicit: whatever the detector calls
    # confident, to_spec should propagate as `citation_style`.
    from tests.test_csl_detector import MLA9_SAMPLE
    e.full_text_tail = MLA9_SAMPLE
    spec = px.to_spec(e, detect_csl=True)
    assert spec.get("citation_style") == "mla-9"


def test_to_spec_omits_csl_when_tail_unconfident():
    e = _mock_extracted()
    e.full_text_tail = "The quick brown fox. Lorem ipsum dolor sit amet."
    spec = px.to_spec(e, detect_csl=True)
    assert "citation_style" not in spec


def test_to_spec_respects_detect_csl_false():
    e = _mock_extracted()
    e.full_text_tail = (
        'Davis, A. (1974). An autobiography. International Publishers.'
    )
    spec = px.to_spec(e, detect_csl=False)
    assert "citation_style" not in spec
