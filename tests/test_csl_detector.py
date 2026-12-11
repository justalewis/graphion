"""Tests for csl_detector.py.

Each test fixture is a Works-Cited block in a known CSL style, pasted
from a real rendering (not synthesised from scratch) so the patterns
face realistic punctuation and spacing. The detector is scored on
whether the top match is the expected style and whether it reaches
the `is_confident` threshold.
"""
from __future__ import annotations

import pytest

import csl_detector as cd


# ---------- Representative sample bibliographies ----------

MLA9_SAMPLE = """
Berger, Dan, Mariame Kaba, and David Stein. "What Abolitionists Do." *Jacobin*, 24 Aug. 2017.

Cholbi, Michael, and Alex Madva. "Black Lives Matter and the Call for Death Penalty Abolition." *Ethics*, vol. 128, no. 3, Apr. 2018, pp. 517–44.

Davis, Angela. *An Autobiography*. International Publishers, 1974.

Lyons, Scott Richard. "Rhetorical Sovereignty: What Do American Indians Want from Writing?" *College Composition and Communication*, vol. 51, no. 3, 2000, pp. 447–68.
"""

APA7_SAMPLE = """
Berger, D., Kaba, M., & Stein, D. (2017). What abolitionists do. Jacobin.

Cholbi, M., & Madva, A. (2018). Black lives matter and the call for death penalty abolition. Ethics, 128(3), 517–544.

Davis, A. (1974). An autobiography. International Publishers.

Lyons, S. R. (2000). Rhetorical sovereignty: What do American Indians want from writing? College Composition and Communication, 51(3), 447–468.
"""

CHICAGO_AD_SAMPLE = """
Berger, Dan, Mariame Kaba, and David Stein. 2017. "What Abolitionists Do." Jacobin, August 24.

Cholbi, Michael, and Alex Madva. 2018. "Black Lives Matter and the Call for Death Penalty Abolition." Ethics 128 (3): 517–544.

Davis, Angela. 1974. An Autobiography. International Publishers.

Lyons, Scott Richard. 2000. "Rhetorical Sovereignty: What Do American Indians Want from Writing?" College Composition and Communication 51 (3): 447–468.
"""

CHICAGO_NB_SAMPLE = """
Berger, Dan, Mariame Kaba, and David Stein. "What Abolitionists Do." Jacobin, August 24, 2017.

Cholbi, Michael, and Alex Madva. "Black Lives Matter and the Call for Death Penalty Abolition." Ethics 128, no. 3 (April 2018): 517–544.

Davis, Angela. An Autobiography. New York: International Publishers, 1974.

Lyons, Scott Richard. "Rhetorical Sovereignty: What Do American Indians Want from Writing?" College Composition and Communication 51, no. 3 (February 2000): 447–468.
"""

IEEE_SAMPLE = """
[1] D. Berger, M. Kaba, and D. Stein, "What abolitionists do," Jacobin, Aug. 24, 2017.

[2] M. Cholbi and A. Madva, "Black lives matter and the call for death penalty abolition," Ethics, vol. 128, no. 3, pp. 517-544, Apr. 2018.

[3] A. Davis, An Autobiography. International Publishers, 1974.

[4] S. R. Lyons, "Rhetorical sovereignty: What do American Indians want from writing?" College Composition and Communication, vol. 51, no. 3, pp. 447-468, 2000.
"""


# ---------- Top match ----------

@pytest.mark.parametrize("sample,expected_key", [
    (MLA9_SAMPLE, "mla-9"),
    (APA7_SAMPLE, "apa-7"),
    (CHICAGO_AD_SAMPLE, "chicago-author-date"),
    (CHICAGO_NB_SAMPLE, "chicago-notes-bibliography"),
    (IEEE_SAMPLE, "ieee"),
])
def test_top_candidate_is_correct(sample, expected_key):
    ranked = cd.detect(sample)
    assert ranked, "detect should always return a list"
    assert ranked[0].style_key == expected_key, (
        f"Expected {expected_key} as top; got {ranked[0].style_key}. "
        f"Ranking: " + ", ".join(f"{m.style_key}={m.score:.2f}" for m in ranked)
    )


@pytest.mark.parametrize("sample,expected_key", [
    (MLA9_SAMPLE, "mla-9"),
    (APA7_SAMPLE, "apa-7"),
    (CHICAGO_AD_SAMPLE, "chicago-author-date"),
    (CHICAGO_NB_SAMPLE, "chicago-notes-bibliography"),
    (IEEE_SAMPLE, "ieee"),
])
def test_top_candidate_is_confident(sample, expected_key):
    best = cd.best(sample)
    assert best is not None, "a realistic sample should always confidently match one style"
    assert best.style_key == expected_key


# ---------- Negative signals separate adjacent styles ----------

def test_mla_doesnt_pass_as_chicago_nb():
    """MLA and Chicago N-B share `no. N` and `"Title."` shapes; MLA's
    `vol. N` and `pp. N` are negative signals for Chicago N-B."""
    ranked = cd.detect(MLA9_SAMPLE)
    by_key = {m.style_key: m for m in ranked}
    assert by_key["mla-9"].score > by_key["chicago-notes-bibliography"].score


def test_chicago_ad_doesnt_pass_as_apa():
    """Chicago author-date and APA both put year in a numeric form; the
    `(YYYY).` vs. `. YYYY.` discrimination should be strong enough."""
    ranked = cd.detect(CHICAGO_AD_SAMPLE)
    by_key = {m.style_key: m for m in ranked}
    assert by_key["chicago-author-date"].score > by_key["apa-7"].score


def test_ieee_dominates_on_bracketed_markers():
    ranked = cd.detect(IEEE_SAMPLE)
    by_key = {m.style_key: m for m in ranked}
    assert by_key["ieee"].score > by_key["mla-9"].score, (
        f"IEEE should outscore MLA despite shared vol./pp. signals; "
        f"got IEEE={by_key['ieee'].score:.2f}, MLA={by_key['mla-9'].score:.2f}"
    )


# ---------- Corner cases ----------

def test_empty_sample_returns_all_candidates_unconfident():
    ranked = cd.detect("")
    assert len(ranked) == len(cd.FINGERPRINTS)
    assert all(not m.is_confident for m in ranked)


def test_best_returns_none_for_unrelated_text():
    """A blob with none of the characteristic patterns should score zero
    everywhere and `best()` should return None rather than a random pick."""
    text = "The quick brown fox jumps over the lazy dog. Lorem ipsum dolor sit amet."
    assert cd.best(text) is None


def test_single_entry_still_scored():
    """A sample with only one reference should still detect the style —
    users might hand-paste one example to test the suggestion."""
    one_mla = (
        'Cholbi, Michael, and Alex Madva. "Black Lives Matter and the Call for '
        'Death Penalty Abolition." *Ethics*, vol. 128, no. 3, Apr. 2018, '
        'pp. 517–44.'
    )
    assert cd.best(one_mla).style_key == "mla-9"


# ---------- Entry splitting ----------

def test_split_entries_blank_separated():
    """Primary strategy: split on blank lines between entries."""
    text = "Foo bar.\n\nBaz quux."
    entries = cd._split_entries(text)
    assert entries == ["Foo bar.", "Baz quux."]


def test_split_entries_fallback_on_author_prefix():
    """Fallback strategy: when a block is single-spaced, split where the
    next line looks like a fresh author-leading reference."""
    text = (
        "Berger, Dan. A book. 2017.\n"
        "Davis, Angela. Another book. 1974."
    )
    entries = cd._split_entries(text)
    assert len(entries) == 2
    assert entries[0].startswith("Berger")
    assert entries[1].startswith("Davis")


def test_split_entries_fallback_on_ieee_marker():
    text = (
        "[1] D. Berger, A book. 2017.\n"
        "[2] A. Davis, Another book. 1974."
    )
    entries = cd._split_entries(text)
    assert len(entries) == 2
    assert entries[0].startswith("[1]")
    assert entries[1].startswith("[2]")
