"""Shared helpers for emitting per-field confidence alongside a
TemplateSpec.

Each extractor (idml, css, pdf) builds a spec dict AND a parallel flat
dict of confidence labels, keyed by dotted path:

    conf = {
        "colors.ink":       "extracted",
        "colors.ink_soft":  "default",
        "fonts.body":       "extracted",
        "fonts.display":    "inferred",
        "page.width":       "extracted",
        ...
    }

Labels:
  * "extracted" — the extractor read a direct value from the source
    (an IDML attribute, a CSS declaration, a PDF measurement).
  * "inferred"  — the extractor derived the value from source evidence
    but not by direct read (darkest-swatch as ink, h1 font reused as
    display font, heading sizes derived from clustering).
  * "default"   — nothing in the source; the classic-scholarly default
    was kept.

The review UI groups these by top-level section and shows a badge per
field so the editor knows which values to scrutinise first. On save,
the confidence dict is discarded — it exists only to guide the review.
"""
from __future__ import annotations

from typing import Any, Dict, Optional


EXTRACTED = "extracted"
INFERRED = "inferred"
DEFAULT = "default"

LABEL_ORDER = (EXTRACTED, INFERRED, DEFAULT)


def mark(conf: Dict[str, str], key: str,
         extracted_value: Any,
         default_value: Any,
         *,
         inferred: bool = False) -> Any:
    """Pick between `extracted_value` and `default_value`, and record which
    one won in `conf[key]`.

    Pass `inferred=True` when the extracted value is derived from the
    source rather than read directly (e.g., the darkest swatch picked
    as ink; the h1 font reused as the display font). That gives the
    review UI a middle "look at this one" signal distinct from
    "untouched default."
    """
    if extracted_value is None or extracted_value == "" or extracted_value == []:
        conf[key] = DEFAULT
        return default_value
    conf[key] = INFERRED if inferred else EXTRACTED
    return extracted_value


def set_label(conf: Dict[str, str], key: str, label: str) -> None:
    """Explicit override when `mark()` doesn't fit — e.g., when a value
    came from a spec-mapping fallback chain that isn't easily expressed
    as (extracted_value, default_value)."""
    if label not in (EXTRACTED, INFERRED, DEFAULT):
        raise ValueError(f"Unknown confidence label {label!r}")
    conf[key] = label


def grouped(conf: Dict[str, str]) -> Dict[str, Dict[str, str]]:
    """Group a flat confidence dict by its first dotted segment.

    Returns a dict of section → {field: label}. Section ordering comes
    from first-seen insertion order of the input, which matches the
    order the extractor filled the spec and so is a reasonable order to
    show in the sidebar.
    """
    out: Dict[str, Dict[str, str]] = {}
    for key, label in conf.items():
        head, _, tail = key.partition(".")
        section = head
        field = tail or key
        out.setdefault(section, {})[field] = label
    return out


def summarize(conf: Dict[str, str]) -> Dict[str, int]:
    """Return a tally of how many fields fell into each label. Used for
    the sidebar's "N extracted, M defaulted" header line."""
    tally = {EXTRACTED: 0, INFERRED: 0, DEFAULT: 0}
    for label in conf.values():
        if label in tally:
            tally[label] += 1
    return tally
