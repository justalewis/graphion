"""Tests for the VPAT 2.5 WCAG renderer — vpat.py.

Nothing here touches the Graphion database or network; every test
builds an `acr.Report` by hand and passes it to `vpat.render_html` /
`vpat.render_markdown` so the output stays testable against the known
shape of the VPAT 2.5 template without depending on a journal's live
register state.
"""
from __future__ import annotations

from datetime import date

import pytest

import acr
import vpat


def _fake_report(rows=None, journal="Example Journal",
                 articles_counted=10, covered=10, uncovered=0) -> acr.Report:
    """A Report with pre-made rows we can hand to the renderer.

    Shortcuts `acr.report`'s DB-driven path: the tests here are about
    container shape, not about computing levels from standings."""
    content = acr.Content(articles=articles_counted,
                          read=articles_counted,
                          media=0, forms=0, scripts=0)
    return acr.Report(
        journal=journal,
        generated_at="2026-12-23 12:00 UTC",
        content=content,
        rows=list(rows or []),
        covered=covered,
        uncovered=uncovered,
    )


def _row(number: str, name: str, level: str, conf: str,
         remark: str = "", evidence=None) -> acr.Row:
    return acr.Row(
        criterion=acr.Criterion(number=number, name=name, level=level),
        level=conf,
        remark=remark,
        evidence=list(evidence or []),
    )


# ---------- Table building -------------------------------------------

def test_build_tables_splits_by_level():
    report = _fake_report(rows=[
        _row("1.1.1", "Non-text Content", "A", acr.SUPPORTS),
        _row("1.4.3", "Contrast (Minimum)", "AA", acr.PARTIAL),
        _row("4.1.1", "Parsing", "A", acr.SUPPORTS),
    ])
    a, aa = vpat.build_tables(report)
    assert a.level == "A"
    assert aa.level == "AA"
    assert [r.criterion.number for r in a.rows] == ["1.1.1", "4.1.1"]
    assert [r.criterion.number for r in aa.rows] == ["1.4.3"]


def test_build_tables_sort_by_criterion_number_numerically():
    """1.4.10 must sort AFTER 1.4.2, not between 1.4.1 and 1.4.2."""
    report = _fake_report(rows=[
        _row("1.4.10", "Reflow", "AA", acr.NOT_EVALUATED),
        _row("1.4.2", "Audio Control", "A", acr.NOT_APPLICABLE),
        _row("1.4.11", "Non-text Contrast", "AA", acr.NOT_EVALUATED),
        _row("1.4.3", "Contrast (Minimum)", "AA", acr.SUPPORTS),
    ])
    a, aa = vpat.build_tables(report)
    assert [r.criterion.number for r in aa.rows] == ["1.4.3", "1.4.10", "1.4.11"]


def test_table_title_matches_vpat_convention():
    """VPAT 2.5 template titles its WCAG tables 'Table N: Success
    Criteria, Level X.'"""
    a = vpat.VpatTable("A")
    aa = vpat.VpatTable("AA")
    assert a.title == "Table 1: Success Criteria, Level A"
    assert aa.title == "Table 2: Success Criteria, Level AA"


# ---------- Criterion URLs -------------------------------------------

def test_criterion_url_matches_wcag_understanding_pattern():
    c = acr.Criterion("1.4.3", "Contrast (Minimum)", "AA")
    url = vpat.criterion_url(c)
    assert url.startswith("https://www.w3.org/WAI/WCAG21/Understanding/")
    assert url.endswith("contrast-minimum")


def test_criterion_url_handles_punctuation():
    """Names with punctuation (commas, parens) still slug cleanly."""
    c = acr.Criterion("3.3.4",
                      "Error Prevention (Legal, Financial, Data)", "AA")
    url = vpat.criterion_url(c)
    # Each non-alnum run collapses to a single dash; no trailing dashes.
    assert url.endswith("error-prevention-legal-financial-data")


# ---------- HTML rendering -------------------------------------------

def test_render_html_includes_product_info():
    product = vpat.ProductInfo(
        name="Test Journal",
        version="Vol 1, 2024",
        report_date="2026-12-23",
        author_name="Justin Lewis",
        author_organization="Olympic College",
        author_email="jlewis2@olympic.edu",
    )
    report = _fake_report()
    html = vpat.render_html(report, product)
    assert "Test Journal" in html
    assert "Vol 1, 2024" in html
    assert "2026-12-23" in html
    assert "Justin Lewis" in html
    assert "jlewis2@olympic.edu" in html


def test_render_html_includes_both_wcag_tables():
    report = _fake_report(rows=[
        _row("1.1.1", "Non-text Content", "A", acr.SUPPORTS),
        _row("1.4.3", "Contrast (Minimum)", "AA", acr.SUPPORTS),
    ])
    html = vpat.render_html(report, vpat.ProductInfo(name="Thing"))
    assert "Table 1: Success Criteria, Level A" in html
    assert "Table 2: Success Criteria, Level AA" in html


def test_render_html_includes_all_vpat_terms():
    """Every VPAT 2.5 conformance term must appear in the Terms
    section so a reviewer has the glossary at hand."""
    html = vpat.render_html(_fake_report(), vpat.ProductInfo(name="x"))
    for term, _ in vpat.TERMS_DEFINITIONS:
        assert term in html, f"Missing VPAT term: {term}"


def test_render_html_links_title_ii_context():
    """The 'applicable standards' block should name the Title II rule
    so the receiving reviewer knows what regulatory frame this VPAT
    answers to."""
    html = vpat.render_html(_fake_report(), vpat.ProductInfo(name="x"))
    assert "Title II" in html
    assert "WCAG 2.1" in html
    assert "2026-04-24" in html or "24 April 2026" in html


def test_render_html_escapes_untrusted_strings():
    """A journal name containing HTML metacharacters must not break the
    document."""
    product = vpat.ProductInfo(name="<script>alert(1)</script>")
    html = vpat.render_html(_fake_report(), product)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_render_html_row_carries_evidence():
    row = _row("1.1.1", "Non-text Content", "A", acr.SUPPORTS,
               remark="passes for 5/5 articles",
               evidence=["verapdf:verapdf", "pa11y:pa11y"])
    html = vpat.render_html(_fake_report(rows=[row]),
                            vpat.ProductInfo(name="x"))
    assert "passes for 5/5 articles" in html
    assert "verapdf:verapdf" in html
    assert "pa11y:pa11y" in html


def test_render_html_conformance_class_matches_level():
    """A Does Not Support row should carry a 'does-not' CSS class so
    the stylesheet can colour it as a failure."""
    row = _row("1.1.1", "Non-text Content", "A", acr.DOES_NOT)
    html = vpat.render_html(_fake_report(rows=[row]),
                            vpat.ProductInfo(name="x"))
    assert 'class="does-not"' in html


def test_render_html_coverage_line_cites_covered_and_uncovered():
    report = _fake_report(articles_counted=20, covered=18, uncovered=2)
    html = vpat.render_html(report, vpat.ProductInfo(name="x"))
    assert "18 of 20" in html
    assert "2 could not" in html


# ---------- Markdown rendering ---------------------------------------

def test_render_markdown_has_pipe_tables():
    report = _fake_report(rows=[
        _row("1.1.1", "Non-text Content", "A", acr.SUPPORTS),
        _row("1.4.3", "Contrast (Minimum)", "AA", acr.SUPPORTS),
    ])
    md = vpat.render_markdown(report, vpat.ProductInfo(name="x"))
    assert "| Criteria | Conformance Level | Remarks and Explanations |" in md
    assert "|---|---|---|" in md
    assert "1.1.1 Non-text Content" in md
    assert "1.4.3 Contrast (Minimum)" in md


def test_render_markdown_escapes_pipes_in_remarks():
    """A remark that itself contains a pipe character must not wreck
    the table."""
    row = _row("1.1.1", "Non-text Content", "A", acr.SUPPORTS,
               remark="passes |note| holds")
    md = vpat.render_markdown(_fake_report(rows=[row]),
                              vpat.ProductInfo(name="x"))
    assert "passes \\|note\\| holds" in md


def test_render_markdown_resolves_default_date():
    """An empty report_date renders as today's ISO date."""
    md = vpat.render_markdown(_fake_report(), vpat.ProductInfo(name="x"))
    assert date.today().isoformat() in md


# ---------- End-to-end against the real acr.CRITERIA list ------------

def test_round_trip_against_every_criterion_in_acr():
    """Feed one Not Evaluated row per acr.CRITERIA and confirm the full
    WCAG 2.1 A+AA set lands in the rendered HTML — a regression check
    that an added criterion in acr.py reaches the VPAT without a code
    change here."""
    rows = [_row(c.number, c.name, c.level, acr.NOT_EVALUATED)
            for c in acr.CRITERIA]
    html = vpat.render_html(_fake_report(rows=rows),
                            vpat.ProductInfo(name="x"))
    for c in acr.CRITERIA:
        assert c.number in html, f"Missing criterion {c.number} in VPAT HTML"


def test_both_formats_report_same_criterion_count():
    rows = [_row(c.number, c.name, c.level, acr.NOT_EVALUATED)
            for c in acr.CRITERIA]
    report = _fake_report(rows=rows)
    product = vpat.ProductInfo(name="x")
    html = vpat.render_html(report, product)
    md = vpat.render_markdown(report, product)
    for c in acr.CRITERIA:
        assert c.number in html
        assert c.number in md
