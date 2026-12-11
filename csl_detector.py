"""Detect which bundled CSL a Works-Cited sample was rendered with.

Given a block of plain-text references (the Works Cited section of an
article you have in hand), score each bundled CSL against a set of
distinctive regex patterns and return a ranked list with confidence.
The top candidate is a suggestion; the user confirms it in the review
UI. If no candidate scores above the `CONFIDENT_THRESHOLD`, the caller
falls back to the manual dropdown.

Why patterns, not full round-trip rendering: we'd have to parse the
sample entries into CSL JSON, render each candidate CSL against them
with pandoc/citeproc, and diff the output. That gets high-fidelity
answers at the cost of a Pandoc invocation per candidate per detection
— and we don't have the parsed reference data anyway, only the text
the user pasted. Patterns catch the shape without needing either, and
MLA / APA / Chicago / IEEE produce reference lines with distinctive
enough punctuation that the patterns are hard to confuse.

Fingerprints are curated per CSL rather than auto-derived because
each one has a different "most characteristic" shape. MLA leans on
`vol. N, no. N, pp. X-Y`; APA leans on `(Year).` and condensed
`V(N)`; Chicago author-date leads with the year as a sentence; Chicago
notes-bibliography puts place/publisher before the year; IEEE numbers
every entry.

CLI:
    python csl_detector.py < sample-works-cited.txt
    python csl_detector.py sample.txt
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


CONFIDENT_THRESHOLD = 0.35
"""Normalised score (0..1) above which we treat a detection as reliable
enough to pre-fill the dropdown. Below this, the UI should show "no
confident match — pick one" and leave the field blank. Tuned to leave
room for a mediocre sample (abbreviated venues, missing years) while
keeping generic text from false-matching anything."""


@dataclass
class StyleFingerprint:
    style_key: str
    display_name: str
    positive: List[str]
    """Regexes whose matches add to the score."""
    negative: List[str]
    """Regexes that are near-impossible for a correct rendering of this
    style; matches subtract from the score. Used to separate CSLs that
    otherwise share positive signals (MLA's `no. N` and Chicago's
    `no. N` both exist; the year treatment differs)."""


FINGERPRINTS: List[StyleFingerprint] = [
    StyleFingerprint(
        style_key="mla-9",
        display_name="MLA 9",
        positive=[
            r"\bvol\.\s*\d+",            # "vol. 128"
            r"\bno\.\s*\d+",             # "no. 3"
            r"\bpp\.\s*\d+",             # "pp. 517"
            r"\d+\s+[A-Z][a-z]+\.?\s+[12]\d{3}",   # "24 Aug. 2017"
            r'"\s*[A-Z][^"]{3,}"',       # Title in straight-quote punctuation
            r"“[A-Z][^”]{3,}”",     # Title in curly quotes
        ],
        negative=[
            r"\([12]\d{3}\)\.",          # APA "(2018)."
            r"\d+\(\d+\)",               # APA/Chicago "128(3)" no space
            r"^\s*\[\d+\]",              # IEEE bracketed numbers
        ],
    ),
    StyleFingerprint(
        style_key="apa-7",
        display_name="APA 7",
        positive=[
            r"\([12]\d{3}[a-z]?\)\.",    # "(2018)." or "(2018a)."
            r"\b[A-Z]\.(,|\s[&A])",      # "D.," or "D. &" — initials + continuation
            r"\d+\(\d+\),\s*\d+",        # "128(3), 517"
            r"&\s+[A-Z][a-z]+",          # "& Stein"  (ampersand before last author)
        ],
        negative=[
            r"\bvol\.\s*\d+",
            r"\bpp\.\s*\d+",
            r"^\s*\[\d+\]",
        ],
    ),
    StyleFingerprint(
        style_key="chicago-author-date",
        display_name="Chicago 17 (author-date)",
        positive=[
            r"\.\s+[12]\d{3}\.\s+[\"A-Z“]",   # "...Stein. 2017. \"..." — year as sentence
            r"\d+\s+\(\d+\):\s*\d+",     # "128 (3): 517"
            r",\s+and\s+[A-Z][a-z]+\.",  # Oxford-comma + period-after-authors
        ],
        negative=[
            r"\([12]\d{3}\)\.",
            r"\bvol\.\s*\d+",
            r"\bpp\.\s*\d+",
            r"^\s*\[\d+\]",
            r"\d+\(\d+\),\s*\d+",        # APA condensed form
        ],
    ),
    StyleFingerprint(
        style_key="chicago-notes-bibliography",
        display_name="Chicago 17 (notes-bibliography)",
        positive=[
            # "City: Publisher, 2019." — distinctive to NB bibliographies
            r"[A-Z][a-zA-Z]+:\s+[A-Z][a-zA-Z &]+,\s*[12]\d{3}\.",
            # "128, no. 3 (April 2018):" — month-year in parens with a colon
            r"\bno\.\s*\d+\s*\(\w+\s+[12]\d{3}\):",
        ],
        negative=[
            r"\([12]\d{3}\)\.",
            r"\bvol\.\s*\d+",
            r"\bpp\.\s*\d+",
            r"^\s*\[\d+\]",
            r"\d+\(\d+\),\s*\d+",
        ],
    ),
    StyleFingerprint(
        style_key="ieee",
        display_name="IEEE",
        positive=[
            r"^\s*\[\d+\]",              # "[1]" leading every entry
            r"[A-Z]\.\s+[A-Z][a-z]+,",   # "D. Berger," initials-first
            r"\bvol\.\s*\d+",
            r"\bpp\.\s*\d+",
        ],
        negative=[
            r"\([12]\d{3}\)\.",
            # MLA vs IEEE: both have vol./pp., but MLA does NOT bracket IDs.
            # The [N] pattern above outweighs vol/pp from MLA; no extra negatives
            # beyond APA's parenthesized year are needed.
        ],
    ),
]


@dataclass
class CslMatch:
    """One candidate's score against a sample."""
    style_key: str
    display_name: str
    score: float                     # normalised 0..1
    raw_score: int                   # signed (positives - 2 * negatives)
    hits: Dict[str, int] = field(default_factory=dict)
    """pattern → occurrences, kept for the "why did it match?" surfaces."""

    @property
    def is_confident(self) -> bool:
        return self.score >= CONFIDENT_THRESHOLD


def _split_entries(sample: str) -> List[str]:
    """Split a Works Cited block into individual entries.

    Prefers blank-line separation; falls back to line-level splits when the
    block is single-spaced. Each entry is returned with surrounding
    whitespace trimmed; empty lines are dropped."""
    blocks = re.split(r"\n\s*\n", sample.strip())
    if len(blocks) >= 2:
        return [b.strip() for b in blocks if b.strip()]
    # Single-spaced: split on bare newlines where the next line starts with
    # what looks like an author (Uppercase word followed by comma) or an
    # IEEE "[N]" marker.
    lines = [ln.strip() for ln in sample.splitlines() if ln.strip()]
    entries: List[str] = []
    buf: List[str] = []
    for ln in lines:
        if buf and (re.match(r"[A-Z][a-zA-Z\-'’]+,", ln)
                    or re.match(r"\[\d+\]", ln)):
            entries.append(" ".join(buf))
            buf = [ln]
        else:
            buf.append(ln)
    if buf:
        entries.append(" ".join(buf))
    return entries


def _score_candidate(entries: List[str], fp: StyleFingerprint) -> CslMatch:
    hits: Dict[str, int] = {}
    positive_hits = 0
    negative_hits = 0
    for pattern in fp.positive:
        count = 0
        rx = re.compile(pattern, flags=re.MULTILINE)
        for entry in entries:
            count += len(rx.findall(entry))
        if count:
            hits[pattern] = count
            positive_hits += count
    for pattern in fp.negative:
        count = 0
        rx = re.compile(pattern, flags=re.MULTILINE)
        for entry in entries:
            count += len(rx.findall(entry))
        if count:
            hits["(neg) " + pattern] = count
            negative_hits += count
    raw = positive_hits - 2 * negative_hits
    return CslMatch(
        style_key=fp.style_key,
        display_name=fp.display_name,
        score=0.0,                 # populated after cross-candidate normalise
        raw_score=raw,
        hits=hits,
    )


def _normalise(matches: List[CslMatch], n_entries: int) -> None:
    """Normalise raw scores to 0..1 in-place.

    The score for each candidate is `raw / (positives_in_fingerprint * n_entries)`,
    which puts it in roughly [-2, +1]. Clamp to [0, 1] after; any candidate
    with raw_score <= 0 reads as "not this one.\""""
    for m in matches:
        max_possible = n_entries * max(1,
            len(next(fp.positive for fp in FINGERPRINTS if fp.style_key == m.style_key)))
        if max_possible <= 0:
            m.score = 0.0
            continue
        m.score = max(0.0, min(1.0, m.raw_score / max_possible))


def detect(sample_text: str) -> List[CslMatch]:
    """Rank the bundled CSLs against the sample, best-first.

    Empty or very short samples return the full candidate list with
    score=0.0, so a caller that always picks the top result still gets
    a predictable value; use `CslMatch.is_confident` to gate suggestions.
    """
    entries = _split_entries(sample_text or "")
    if not entries:
        return [
            CslMatch(style_key=fp.style_key, display_name=fp.display_name,
                     score=0.0, raw_score=0, hits={})
            for fp in FINGERPRINTS
        ]
    matches = [_score_candidate(entries, fp) for fp in FINGERPRINTS]
    _normalise(matches, n_entries=len(entries))
    matches.sort(key=lambda m: (m.score, m.raw_score), reverse=True)
    return matches


def best(sample_text: str) -> Optional[CslMatch]:
    """Convenience: top candidate if confident, else None."""
    ranked = detect(sample_text)
    if ranked and ranked[0].is_confident:
        return ranked[0]
    return None


def _cli(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Detect which bundled CSL style a Works-Cited sample was rendered with.",
    )
    parser.add_argument("source", type=Path, nargs="?",
                        help="Text file with the sample; reads stdin if omitted.")
    parser.add_argument("--json", action="store_true",
                        help="Emit JSON instead of a human-readable table.")
    args = parser.parse_args(argv)

    if args.source:
        text = args.source.read_text(encoding="utf-8", errors="replace")
    else:
        text = sys.stdin.read()

    ranked = detect(text)

    if args.json:
        import json
        print(json.dumps([
            {"style_key": m.style_key, "display_name": m.display_name,
             "score": round(m.score, 3), "raw_score": m.raw_score,
             "is_confident": m.is_confident, "hits": m.hits}
            for m in ranked
        ], indent=2))
        return 0

    for m in ranked:
        marker = "★" if m.is_confident else " "
        print(f"{marker} {m.score:>4.2f}  {m.display_name:<40} "
              f"(raw={m.raw_score}, {sum(m.hits.values())} total hits)")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
