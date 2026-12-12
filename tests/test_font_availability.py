"""Tests for font_availability.py — the module the review UI uses to
warn when a draft spec's font stack won't resolve on the Fly container."""
from __future__ import annotations

import pytest

import font_availability as fa


# ---------- normalization ----------

def test_normalize_strips_quotes_and_case():
    assert fa._normalize('"Minion Pro"') == "minion pro"
    assert fa._normalize("'EB Garamond'") == "eb garamond"
    assert fa._normalize("  MINION   PRO  ") == "minion pro"


# ---------- suggest_for ----------

def test_suggest_for_known_proprietary_names():
    assert fa.suggest_for("Minion Pro") == "EB Garamond"
    assert fa.suggest_for("Didot") == "GFS Didot"
    assert fa.suggest_for("Times New Roman") == "Liberation Serif"
    assert fa.suggest_for("Helvetica") == "Liberation Sans"


def test_suggest_for_is_case_insensitive():
    assert fa.suggest_for("MINION PRO") == "EB Garamond"
    assert fa.suggest_for("'didot'") == "GFS Didot"


def test_suggest_for_unknown_returns_none():
    assert fa.suggest_for("Some Boutique Font 2026") is None


# ---------- check_stack ----------

def test_check_stack_ok_when_first_resolves():
    report = fa.check_stack("body", ["EB Garamond", "Georgia"])
    assert report.status == "ok"
    assert report.first_match == "EB Garamond"
    assert report.missing_before_match == []
    assert report.unresolved == []
    assert report.suggestion is None


def test_check_stack_fallback_when_later_resolves():
    """A designer's first choice is proprietary; a bundled family sits
    later in the stack. Status is 'fallback' — the galley renders, but
    not as designed."""
    report = fa.check_stack("display", ["Didot", "GFS Didot", "Georgia"])
    assert report.status == "fallback"
    assert report.first_match == "GFS Didot"
    assert report.missing_before_match == ["Didot"]


def test_check_stack_missing_when_nothing_resolves():
    report = fa.check_stack("body", ["Minion Pro", "Baskerville"])
    assert report.status == "missing"
    assert report.first_match is None
    assert report.unresolved == ["Minion Pro", "Baskerville"]
    assert report.suggestion == "EB Garamond"


def test_check_stack_missing_picks_first_known_suggestion():
    """When multiple unresolved names have suggestions, the first-match
    wins so the user sees ONE actionable hint, not a list."""
    report = fa.check_stack("body", ["Minion Pro", "Helvetica"])
    assert report.suggestion == "EB Garamond"


def test_check_stack_missing_unknown_names_still_suggests_role_default():
    """Even for a stack full of names we don't recognize, offer a
    role-appropriate bundled face so the fix path is always obvious."""
    report = fa.check_stack("display", ["Mystery Face 42", "Another Rare"])
    assert report.status == "missing"
    assert report.suggestion == "GFS Didot"


def test_check_stack_ignores_css_generics():
    """A stack that ends in `serif` shouldn't flag the generic — Typst
    treats it as a fallback hint, not a real family."""
    report = fa.check_stack("body", ["EB Garamond", "serif"])
    assert report.status == "ok"
    assert report.first_match == "EB Garamond"


def test_check_stack_generic_only_is_missing_not_crash():
    report = fa.check_stack("body", ["serif"])
    assert report.status == "missing"
    assert report.first_match is None


def test_check_stack_empty_strings_are_skipped():
    report = fa.check_stack("body", ["", "EB Garamond"])
    assert report.first_match == "EB Garamond"


def test_check_stack_custom_bundled_set():
    """Alternate deploy target has a different font set — the caller
    can pass it in and the check reflects that."""
    report = fa.check_stack(
        "body",
        ["Myriad Pro", "Open Sans"],
        bundled={"Open Sans", "Roboto"},
    )
    assert report.status == "fallback"
    assert report.first_match == "Open Sans"
    assert report.missing_before_match == ["Myriad Pro"]


# ---------- check_fonts ----------

def test_check_fonts_walks_every_role():
    spec = {
        "fonts": {
            "body": ["EB Garamond", "Georgia"],
            "display": ["Didot", "GFS Didot"],
            "dropcap": ["Minion Pro"],
        }
    }
    out = fa.check_fonts(spec)
    assert set(out.keys()) == {"body", "display", "dropcap"}
    assert out["body"].status == "ok"
    assert out["display"].status == "fallback"
    assert out["dropcap"].status == "missing"
    assert out["dropcap"].suggestion == "EB Garamond"


def test_check_fonts_empty_fonts_block_returns_empty():
    """When there's no fonts block (or the spec is empty), there are no
    warnings to show — the confidence badges cover the empty case
    separately so the sidebar doesn't double up."""
    assert fa.check_fonts({}) == {}
    assert fa.check_fonts({"fonts": {}}) == {}
    assert fa.check_fonts(None) == {}


def test_check_fonts_single_string_stack_is_lifted_to_list():
    """A spec written by hand might write `body: "EB Garamond"` instead
    of a list. Normalize to one-element list rather than crashing."""
    out = fa.check_fonts({"fonts": {"body": "EB Garamond"}})
    assert out["body"].status == "ok"


def test_check_fonts_bad_stack_type_is_skipped_quietly():
    """A stack that isn't a list or string (a dict, a number) just
    doesn't produce a report — the YAML editor shows a lint error for
    that separately."""
    out = fa.check_fonts({"fonts": {"body": {"nested": "no"}}})
    assert "body" not in out


def test_check_fonts_one_broken_role_doesnt_silence_others():
    out = fa.check_fonts({
        "fonts": {
            "body": {"bad": "shape"},
            "display": ["GFS Didot"],
        }
    })
    assert "display" in out
    assert out["display"].status == "ok"


# ---------- summarize ----------

def test_summarize_counts_by_status():
    reports = {
        "body": fa.check_stack("body", ["EB Garamond"]),
        "display": fa.check_stack("display", ["Didot", "GFS Didot"]),
        "dropcap": fa.check_stack("dropcap", ["Minion Pro"]),
    }
    tally = fa.summarize(reports)
    assert tally == {"ok": 1, "fallback": 1, "missing": 1}


def test_summarize_empty_dict_is_zeros():
    assert fa.summarize({}) == {"ok": 0, "fallback": 0, "missing": 0}


# ---------- lics-matching example should land cleanly ----------

def test_lics_matching_example_has_no_missing_roles():
    """The bundled reference spec that reproduces LiCS should be happy
    on the Fly container — a regression here means an apt package was
    removed from the Dockerfile or the spec gained a proprietary name."""
    from pathlib import Path
    import yaml

    repo = Path(__file__).resolve().parent.parent
    spec = yaml.safe_load(
        (repo / "starter-templates" / "_examples" / "lics-matching.yaml").read_text(
            encoding="utf-8"
        )
    )
    reports = fa.check_fonts(spec)
    missing = [r for r in reports.values() if r.status == "missing"]
    assert not missing, (
        "LiCS reference spec has an unresolvable font stack: "
        + ", ".join(f"{r.role}={r.stack}" for r in missing)
    )
