"""Tests for spec_confidence.py — the shared helpers each extractor uses
to emit per-field confidence alongside a TemplateSpec."""
from __future__ import annotations

import pytest

import spec_confidence as sc


def test_mark_records_extracted_when_value_present():
    conf = {}
    value = sc.mark(conf, "body.size", "10pt", "11pt")
    assert value == "10pt"
    assert conf["body.size"] == sc.EXTRACTED


def test_mark_records_default_when_value_missing():
    conf = {}
    for empty in (None, "", []):
        value = sc.mark(conf, "body.size", empty, "11pt")
        assert value == "11pt"
        assert conf["body.size"] == sc.DEFAULT


def test_mark_records_inferred_when_flag_set():
    conf = {}
    value = sc.mark(conf, "fonts.display", ["Didot"], ["Georgia"], inferred=True)
    assert value == ["Didot"]
    assert conf["fonts.display"] == sc.INFERRED


def test_mark_inferred_flag_ignored_when_value_missing():
    """Even with inferred=True, an empty value should land as DEFAULT —
    the inferred flag only applies when the extraction HAD evidence to
    derive from."""
    conf = {}
    sc.mark(conf, "fonts.display", None, ["Georgia"], inferred=True)
    assert conf["fonts.display"] == sc.DEFAULT


def test_set_label_overrides_existing():
    conf = {"headings.h1.font": sc.EXTRACTED}
    sc.set_label(conf, "headings.h1.font", sc.DEFAULT)
    assert conf["headings.h1.font"] == sc.DEFAULT


def test_set_label_rejects_unknown():
    with pytest.raises(ValueError):
        sc.set_label({}, "key", "not-a-real-label")


def test_grouped_splits_on_first_dot():
    conf = {
        "colors.ink": sc.EXTRACTED,
        "colors.link": sc.DEFAULT,
        "fonts.body": sc.EXTRACTED,
        "page.margin.top": sc.EXTRACTED,
    }
    out = sc.grouped(conf)
    assert out["colors"] == {"ink": sc.EXTRACTED, "link": sc.DEFAULT}
    assert out["fonts"] == {"body": sc.EXTRACTED}
    # `page.margin.top` → section "page", field "margin.top" (nested paths
    # keep their tail intact so the UI can show the full sub-structure).
    assert out["page"] == {"margin.top": sc.EXTRACTED}


def test_grouped_preserves_insertion_order():
    """Sections appear in the sidebar in the order the extractor filled
    them, which matches the spec's section order and so the order a
    reviewer expects to see."""
    conf = {}
    conf["page.width"] = sc.EXTRACTED
    conf["colors.ink"] = sc.EXTRACTED
    conf["body.size"] = sc.EXTRACTED
    out = sc.grouped(conf)
    assert list(out.keys()) == ["page", "colors", "body"]


def test_summarize_tallies_each_label():
    conf = {
        "a": sc.EXTRACTED, "b": sc.EXTRACTED, "c": sc.EXTRACTED,
        "d": sc.INFERRED,
        "e": sc.DEFAULT, "f": sc.DEFAULT,
    }
    tally = sc.summarize(conf)
    assert tally == {sc.EXTRACTED: 3, sc.INFERRED: 1, sc.DEFAULT: 2}


def test_summarize_empty_dict_is_all_zeros():
    assert sc.summarize({}) == {sc.EXTRACTED: 0, sc.INFERRED: 0, sc.DEFAULT: 0}


# ---------- Extractor → confidence contract ----------

def test_idml_extractor_returns_confidence_for_known_fields():
    """Guard-rail: the IDML extractor's `to_spec_with_confidence` should
    at least label every top-level section it populates."""
    import idml_extractor as ix

    raw = ix.ExtractedIdml()
    spec, conf = ix.to_spec_with_confidence(raw)

    # Every section the spec has should have at least one field in conf.
    for section in ("colors", "fonts", "page", "body", "headings",
                    "title_page", "drop_cap", "front_matter",
                    "scene_break", "running"):
        assert any(k.startswith(section + ".") for k in conf), (
            f"IDML extractor emitted no confidence entries for {section!r}"
        )


def test_css_extractor_returns_confidence_for_known_fields():
    import css_extractor as cx

    raw = cx.ExtractedCss()
    spec, conf = cx.to_spec_with_confidence(raw)

    for section in ("colors", "fonts", "page", "body", "headings",
                    "title_page", "drop_cap", "front_matter",
                    "scene_break", "running"):
        assert any(k.startswith(section + ".") for k in conf), (
            f"CSS extractor emitted no confidence entries for {section!r}"
        )


def test_pdf_extractor_returns_confidence_for_known_fields():
    import pdf_extractor as px

    raw = px.ExtractedPdf()
    spec, conf = px.to_spec_with_confidence(raw, detect_csl=False)

    for section in ("colors", "fonts", "page", "body", "headings",
                    "title_page", "drop_cap", "front_matter",
                    "scene_break", "running"):
        assert any(k.startswith(section + ".") for k in conf), (
            f"PDF extractor emitted no confidence entries for {section!r}"
        )
