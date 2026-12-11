"""Tests for idml_extractor.py.

Rather than keep a binary .idml fixture on disk, each test builds a
synthetic IDML on the fly — a ZIP containing just the XML parts the
extractor reads. That keeps the suite hermetic and lets tests target
specific style shapes without the overhead of a real InDesign file.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

import idml_extractor as ix


IDML_NS = "http://ns.adobe.com/AdobeInDesign/4.0/"


def _idml_wrap(root_tag: str, inner_xml: str) -> bytes:
    """Wrap XML in the IDML root envelope with the default namespace set."""
    return (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<{root_tag} xmlns="{IDML_NS}">'
        f'{inner_xml}'
        f'</{root_tag}>'
    ).encode("utf-8")


def _build_idml(tmp_path: Path, members: dict[str, bytes]) -> Path:
    """Write a synthetic IDML (a ZIP) containing the given members and
    return its path."""
    path = tmp_path / "synthetic.idml"
    with zipfile.ZipFile(path, "w") as z:
        for name, content in members.items():
            z.writestr(name, content)
    return path


# ---------- Heuristic mapping ----------

@pytest.mark.parametrize("name,role", [
    ("$ID/NormalParagraphStyle", "body"),
    ("BodyText", "body"),
    ("Body Text", "body"),
    ("Normal", "body"),
    ("ChapterTitle", "h1"),
    ("Chapter Title Nested", "h1"),
    ("SubHead", "h1"),
    ("Heading 1", "h1"),
    ("Subsection Heading", "h2"),
    ("Heading 2", "h2"),
    ("Heading 3", "h3"),
    ("SubHead 3", "h3"),
    ("CaptionText", None),            # unknown — no match
    ("", None),
])
def test_role_mapping(name, role):
    assert ix._role_for_style_name(name) == role


# ---------- Color conversion ----------

def test_cmyk_black_is_dark():
    assert ix._colorvalue_to_hex("CMYK", "0 0 0 100") == "#000000"


def test_cmyk_pure_cyan():
    # 100% cyan on white substrate ≈ (0, 255, 255)
    hex_ = ix._colorvalue_to_hex("CMYK", "100 0 0 0")
    assert hex_ == "#00ffff"


def test_rgb_literal():
    assert ix._colorvalue_to_hex("RGB", "26 22 18") == "#1a1612"


def test_lab_falls_back_to_none():
    # LAB is not handled; the extractor should skip it rather than guess.
    assert ix._colorvalue_to_hex("LAB", "50 10 10") is None


# ---------- Style parsing (inline attributes) ----------

def test_paragraph_style_inline_attrs(tmp_path):
    idml = _build_idml(tmp_path, {
        "Resources/Styles.xml": _idml_wrap(
            "RootParagraphStyleGroup",
            '<ParagraphStyle Name="BodyText" PointSize="10" Leading="15"'
            ' FirstLineIndent="18" Justification="FullyJustified"'
            ' AppliedFont="Minion Pro" FontStyle="Regular"'
            ' FillColor="Color/Black"/>'
            '<ParagraphStyle Name="SubHead" PointSize="13"'
            ' Justification="CenterAlign"'
            ' AppliedFont="Didot" FontStyle="Regular"/>'
        ),
    })
    raw = ix.extract_raw(idml)

    assert len(raw.paragraph_styles) == 2
    body = next(s for s in raw.paragraph_styles if s.role == "body")
    assert body.name == "BodyText"
    assert body.size_pt == 10.0
    assert body.leading_pt == 15.0
    assert body.first_line_indent_pt == 18.0
    assert body.alignment == "left"   # justified → left, with justify flag elsewhere
    assert body.font_family == "Minion Pro"

    h1 = next(s for s in raw.paragraph_styles if s.role == "h1")
    assert h1.name == "SubHead"
    assert h1.size_pt == 13.0
    assert h1.alignment == "center"
    assert h1.font_family == "Didot"


# ---------- Style parsing (nested Properties) ----------

def test_paragraph_style_properties_element(tmp_path):
    """InDesign stores typed values (AppliedFont, FillColor) under a
    <Properties> child when they carry a type attribute."""
    idml = _build_idml(tmp_path, {
        "Resources/Styles.xml": _idml_wrap(
            "RootParagraphStyleGroup",
            '<ParagraphStyle Name="BodyText" PointSize="10">'
            '  <Properties>'
            '    <AppliedFont type="string">Minion Pro</AppliedFont>'
            '  </Properties>'
            '</ParagraphStyle>'
        ),
    })
    raw = ix.extract_raw(idml)
    assert raw.paragraph_styles[0].font_family == "Minion Pro"


# ---------- Page geometry ----------

def test_page_geometry_from_preferences(tmp_path):
    idml = _build_idml(tmp_path, {
        "Resources/Preferences.xml": _idml_wrap(
            "Preferences",
            '<DocumentPreference PageWidth="432" PageHeight="648"/>'
            '<MarginPreference Top="61.2" Bottom="68.4" Left="54" Right="54"/>'
        ),
    })
    raw = ix.extract_raw(idml)
    # 432pt / 72 = 6in, 648pt / 72 = 9in
    assert raw.page_width_pt == 432.0
    assert raw.page_height_pt == 648.0
    assert raw.margin_top_pt == 61.2

    spec = ix.to_spec(raw, name="Test")
    assert spec["page"]["width"] == "6in"
    assert spec["page"]["height"] == "9in"
    assert spec["page"]["margin"]["top"] == "0.85in"


# ---------- Full pipeline ----------

def test_full_extraction_produces_valid_spec(tmp_path):
    idml = _build_idml(tmp_path, {
        "Resources/Styles.xml": _idml_wrap(
            "RootParagraphStyleGroup",
            '<ParagraphStyle Name="BodyText" PointSize="10" Leading="15"'
            ' FirstLineIndent="18" AppliedFont="EB Garamond"/>'
            '<ParagraphStyle Name="SubHead" PointSize="13"'
            ' Justification="CenterAlign" AppliedFont="Didot"/>'
            '<ParagraphStyle Name="Heading 2" PointSize="11"'
            ' Justification="CenterAlign" AppliedFont="Didot" FontStyle="Italic"/>'
        ),
        "Resources/Preferences.xml": _idml_wrap(
            "Preferences",
            '<DocumentPreference PageWidth="432" PageHeight="648"/>'
            '<MarginPreference Top="61.2" Bottom="68.4" Left="54" Right="54"/>'
        ),
        "Resources/Graphic.xml": _idml_wrap(
            "Graphic",
            '<Color Self="Color/Black" Name="Black" Space="CMYK" ColorValue="0 0 0 100"/>'
            '<Color Self="Color/Tan" Name="Tan" Space="RGB" ColorValue="200 180 140"/>'
        ),
        "Resources/Fonts.xml": _idml_wrap(
            "Fonts",
            '<FontFamily Name="EB Garamond"/>'
            '<FontFamily Name="Didot"/>'
        ),
    })
    spec = ix.extract_spec(idml, name="LiCS-ish")

    # Metadata
    assert spec["spec_version"] == 1
    assert spec["name"] == "LiCS-ish"
    assert spec["starter"] == "classic-scholarly"

    # Fonts picked from body + h1 styles
    assert "EB Garamond" in spec["fonts"]["body"]
    assert "Didot" in spec["fonts"]["display"]

    # Page geometry converted to inches
    assert spec["page"]["width"] == "6in"
    assert spec["page"]["height"] == "9in"

    # Body typography from BodyText
    assert spec["body"]["size"] == "10pt"
    # 10pt body on 15pt leading = 5pt extra = 0.5em
    assert spec["body"]["leading"] == "0.50em"
    assert spec["body"]["first_line_indent"] == "18pt"

    # Headings mapped by role
    assert spec["headings"]["h1"]["size"] == "13pt"
    assert spec["headings"]["h1"]["alignment"] == "center"
    assert spec["headings"]["h2"]["italic"] is True
    assert spec["headings"]["h2"]["size"] == "11pt"

    # Darkest swatch (Black) picked as ink
    assert spec["colors"]["ink"] == "#000000"


def test_corrupt_zip_raises(tmp_path):
    bad = tmp_path / "not-an-idml.idml"
    bad.write_text("not a zip", encoding="utf-8")
    with pytest.raises(ValueError, match="Not a ZIP"):
        ix.extract_raw(bad)


def test_empty_idml_returns_empty_fields(tmp_path):
    """A ZIP with none of the parts we read should still return cleanly
    with every field at its default — not crash or raise."""
    idml = _build_idml(tmp_path, {})
    raw = ix.extract_raw(idml)
    assert raw.paragraph_styles == []
    assert raw.colors == {}
    assert raw.fonts == []
    assert raw.page_width_pt is None

    # to_spec should fill in sensible defaults rather than Nones.
    spec = ix.to_spec(raw)
    assert spec["page"]["width"] == "6in"
    assert spec["body"]["size"] == "10pt"
