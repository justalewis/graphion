"""Tests for css_extractor.py.

Synthetic CSS / HTML fragments are built on the fly so each test targets
a specific parse path without the overhead of a full stylesheet fixture.
"""
from __future__ import annotations

from pathlib import Path

import pytest

import css_extractor as cx


# ---------- Color parsing ----------

@pytest.mark.parametrize("src,expected", [
    ("#1a1612", "#1a1612"),
    ("#FFF", "#ffffff"),
    ("#f0f0f0ff", "#f0f0f0"),         # alpha dropped
    ("rgb(26, 22, 18)", "#1a1612"),
    ("rgb(100%, 0%, 0%)", "#ff0000"),
    ("rgba(0, 0, 0, 0.5)", "#000000"),
    ("black", "#000000"),
    ("white", "#ffffff"),
    ("WHITE", "#ffffff"),
    ("", None),
    ("not-a-color", None),
    ("rgb(bad, values, here)", None),
])
def test_parse_color(src, expected):
    assert cx._parse_color(src) == expected


# ---------- Length parsing ----------

@pytest.mark.parametrize("src,body,expected", [
    ("10pt", 10, 10.0),
    ("0pt", 10, 0.0),
    ("14px", 10, pytest.approx(10.5)),     # 14 * 0.75
    ("1in", 10, 72.0),
    ("2em", 10, 20.0),
    ("1.5em", 12, 18.0),
    ("1rem", 10, 10.0),
    ("50%", 10, None),                      # percentages not resolved
    ("", 10, None),
    ("calc(10pt + 2pt)", 10, None),
])
def test_parse_length(src, body, expected):
    actual = cx._parse_length_to_pt(src, body)
    if expected is None:
        assert actual is None
    else:
        assert actual == expected


# ---------- font-family parsing ----------

def test_font_stack_strips_generics_and_quotes():
    out = cx._font_stack('"EB Garamond", Georgia, serif')
    assert out == ["EB Garamond", "Georgia"]


def test_font_stack_single_italic_quotes():
    assert cx._font_stack("'Didot', serif") == ["Didot"]


def test_font_stack_empty_or_generic_only():
    assert cx._font_stack("sans-serif, serif") == []
    assert cx._font_stack("") == []


# ---------- font-weight / font-style ----------

@pytest.mark.parametrize("src,expected", [
    ("normal", 400), ("bold", 700),
    ("300", 300), ("600", 600),
    ("bolder", None), ("", None),
])
def test_font_weight(src, expected):
    assert cx._parse_font_weight(src) == expected


@pytest.mark.parametrize("src,expected", [
    ("italic", True), ("oblique", True),
    ("normal", False),
    ("", None), ("weird", None),
])
def test_font_style(src, expected):
    assert cx._parse_font_style(src) == expected


# ---------- text-align ----------

@pytest.mark.parametrize("src,expected", [
    ("left", "left"), ("start", "left"),
    ("right", "right"), ("end", "right"),
    ("center", "center"),
    ("justify", "left"),
    ("", None), ("inherit", None),
])
def test_text_align(src, expected):
    assert cx._parse_text_align(src) == expected


# ---------- line-height ----------

def test_line_height_unitless():
    # Body = 10pt, line-height 1.5 → extra = 0.5em
    assert cx._parse_line_height("1.5", 10.0) == "0.50em"


def test_line_height_absolute():
    # Body = 10pt, line-height 15pt → extra = 5pt / 10pt = 0.5em
    assert cx._parse_line_height("15pt", 10.0) == "0.50em"


def test_line_height_rounds_down_to_zero():
    assert cx._parse_line_height("1", 10.0) == "0.00em"
    assert cx._parse_line_height("0.9", 10.0) == "0.00em"   # clamped


# ---------- Full extraction ----------

def _write(tmp_path: Path, name: str, content: str) -> Path:
    p = tmp_path / name
    p.write_text(content, encoding="utf-8")
    return p


def test_extraction_pulls_body_and_headings(tmp_path):
    css = _write(tmp_path, "sample.css", """
    body {
        font-family: "EB Garamond", Georgia, serif;
        font-size: 10pt;
        line-height: 1.5;
        color: #1a1612;
    }
    h1 {
        font-family: "Didot", serif;
        font-size: 13pt;
        text-align: center;
        font-weight: normal;
    }
    h2 {
        font-size: 11pt;
        font-style: italic;
        text-align: center;
    }
    a { color: #5a3a1f; }
    """)

    spec = cx.extract_spec([css], name="CSS Test")
    assert spec["name"] == "CSS Test"
    assert spec["colors"]["ink"] == "#1a1612"
    assert spec["colors"]["link"] == "#5a3a1f"
    assert "EB Garamond" in spec["fonts"]["body"]
    assert "Georgia" in spec["fonts"]["body"]
    assert "serif" not in " ".join(spec["fonts"]["body"])   # generics stripped
    assert "Didot" in spec["fonts"]["display"]
    assert spec["body"]["size"] == "10pt"
    assert spec["body"]["leading"] == "0.50em"
    assert spec["headings"]["h1"]["size"] == "13pt"
    assert spec["headings"]["h1"]["alignment"] == "center"
    assert spec["headings"]["h2"]["italic"] is True


def test_extraction_from_inline_html_style(tmp_path):
    html = _write(tmp_path, "sample.html", """
    <!doctype html>
    <html>
      <head>
        <style>
          body { font-family: "EB Garamond"; font-size: 10pt; color: #1a1612; }
          h1 { font-size: 13pt; }
        </style>
      </head>
      <body><h1>Hello</h1></body>
    </html>
    """)
    spec = cx.extract_spec([html])
    assert "EB Garamond" in spec["fonts"]["body"]
    assert spec["headings"]["h1"]["size"] == "13pt"


def test_multiple_sources_merge_in_order(tmp_path):
    base = _write(tmp_path, "a.css", "body { font-size: 10pt; color: #000000; }")
    override = _write(tmp_path, "b.css", "body { color: #333333; }")
    spec = cx.extract_spec([base, override])
    # Later source wins for the overridden property; earlier for untouched.
    assert spec["body"]["size"] == "10pt"
    assert spec["colors"]["ink"] == "#333333"


def test_at_page_margins(tmp_path):
    css = _write(tmp_path, "print.css", """
    @page {
        size: 6in 9in;
        margin-top: 0.85in;
        margin-bottom: 0.95in;
        margin-left: 0.75in;
        margin-right: 0.75in;
    }
    body { font-size: 10pt; }
    """)
    spec = cx.extract_spec([css])
    assert spec["page"]["width"] == "6in"
    assert spec["page"]["height"] == "9in"
    assert spec["page"]["margin"]["top"] == "0.85in"
    assert spec["page"]["margin"]["left"] == "0.75in"


def test_empty_sources_returns_defaults(tmp_path):
    css = _write(tmp_path, "empty.css", "")
    spec = cx.extract_spec([css])
    # Falls back to classic-scholarly defaults rather than crashing.
    assert spec["body"]["size"] == "10pt"
    assert spec["page"]["width"] == "6in"
    assert spec["fonts"]["body"] == ["Georgia"]
    assert spec["colors"]["ink"] == "#1a1612"


def test_missing_file_is_warned_not_fatal(tmp_path, capsys):
    css = _write(tmp_path, "real.css", "body { font-size: 10pt; }")
    spec = cx.extract_spec([tmp_path / "missing.css", css])
    err = capsys.readouterr().err
    assert "not found" in err
    assert spec["body"]["size"] == "10pt"


def test_abstract_rule_mapped(tmp_path):
    css = _write(tmp_path, "s.css", """
    body { font-size: 10pt; }
    .abstract { font-size: 9pt; }
    """)
    spec = cx.extract_spec([css])
    assert spec["front_matter"]["abstract_body_size"] == "9pt"
