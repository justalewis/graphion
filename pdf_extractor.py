"""Extract a TemplateSpec from a published galley PDF.

Deliberately the lowest-fidelity entry path in Tier 2: a PDF carries
only placed ink, so semantic structure has to be inferred from
character-level geometry. What this extractor can determine reliably:

  * Page size (from the page's media box)
  * Fonts actually used on the page (deduplicated, subset tags stripped)
  * Font sizes histogrammed across every rendered character — the modal
    size is body, the next-largest clusters with nontrivial frequency
    are candidate heading levels
  * Body-text ink (most common fill color on characters at body size)
  * Which bundled CSL most resembles the last ~20% of the extracted
    text, assuming that section is the Works Cited

What is NOT extracted (and left at classic-scholarly defaults):

  * Line-height / leading (would need line-position clustering)
  * First-line indent (indent markers are too easily confused with
    display indentation of blockquotes, equations, references)
  * Alignment (centered title lines mix with justified body in a
    histogram of text starts)
  * Margins (the extractor records approximate values based on the
    bounding box of text, but these are rough — gutter and bleed
    conflate with typographic margin)

The emitted TemplateSpec should be treated as a draft the editor will
substantially revise in the review UI; it's the starting shape that
makes revision cheaper than writing a spec from scratch, not a drop-in
replacement for the IDML or HTML/CSS paths.

CLI:
    python pdf_extractor.py path/to/galley.pdf [-o spec.yaml]
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


MIN_HEADING_CHAR_COUNT = 10
"""A font-size cluster has to contain at least this many chars across the
whole document to be considered a candidate heading. Below this threshold
the cluster is treated as incidental (a dropped cap, an isolated symbol,
a stray footnote marker) rather than a structural heading level."""

BODY_SIZE_RATIO_FLOOR = 1.05
"""A candidate heading cluster has to be at least this many × the body
size to count as a heading. Clusters within a few percent of body size
are usually footnotes or captions, not headings."""


@dataclass
class _Cluster:
    """A font-size bucket."""
    size: float
    char_count: int
    fonts: Counter = field(default_factory=Counter)
    colors: Counter = field(default_factory=Counter)


@dataclass
class ExtractedPdf:
    """Raw extraction from a PDF — kept separate from the spec mapping
    so the UI can show both the inference and the underlying evidence."""
    page_width_pt: Optional[float] = None
    page_height_pt: Optional[float] = None
    margin_top_pt: Optional[float] = None
    margin_bottom_pt: Optional[float] = None
    margin_left_pt: Optional[float] = None
    margin_right_pt: Optional[float] = None
    fonts: List[str] = field(default_factory=list)
    clusters: List[_Cluster] = field(default_factory=list)
    """Font-size clusters, sorted by size ascending. The clustering is at
    0.5pt resolution — finer than that produces one cluster per glyph in
    anything with real kerning."""
    body_size: Optional[float] = None
    body_font: Optional[str] = None
    body_color_hex: Optional[str] = None
    heading_sizes: List[float] = field(default_factory=list)
    """H1, H2, H3 candidate sizes, in that order, picked from the
    clusters that pass the size + char-count thresholds. May have fewer
    than three entries if the document doesn't have that much variation."""
    page_count: int = 0
    full_text_tail: str = ""
    """Last ~20% of the extracted text, fed to the CSL detector as a
    best-effort Works-Cited sample."""


def _strip_subset_prefix(font_name: str) -> str:
    """PDF embeds subsetted fonts as `AAAAAA+FontName`; strip that prefix
    so downstream comparisons see the real family name. Pass-through for
    fonts without a subset tag."""
    m = re.match(r"^[A-Z]{6}\+(.+)$", font_name or "")
    return m.group(1) if m else (font_name or "")


def _color_to_hex(color) -> Optional[str]:
    """pdfplumber's non_stroking_color can be None, a (k,) grayscale
    tuple, a (r, g, b) tuple, or a (c, m, y, k) tuple. Values are in
    [0, 1]. Return a lowercase hex or None."""
    if color is None:
        return None
    if isinstance(color, (int, float)):
        color = (color,)
    try:
        parts = [float(c) for c in color]
    except (TypeError, ValueError):
        return None
    if len(parts) == 1:
        g = int(round(255 * max(0.0, min(1.0, parts[0]))))
        return f"#{g:02x}{g:02x}{g:02x}"
    if len(parts) == 3:
        r, g, b = (int(round(255 * max(0.0, min(1.0, p)))) for p in parts)
        return f"#{r:02x}{g:02x}{b:02x}"
    if len(parts) == 4:
        c, m, y, k = parts
        r = int(round(255 * (1 - c) * (1 - k)))
        g = int(round(255 * (1 - m) * (1 - k)))
        b = int(round(255 * (1 - y) * (1 - k)))
        return f"#{r:02x}{g:02x}{b:02x}"
    return None


def _ingest_chars(chars: list, by_size: Dict[float, _Cluster]) -> None:
    """Fold a page's chars into the size-keyed cluster map."""
    for ch in chars:
        size = ch.get("size")
        if not size:
            continue
        key = round(float(size) * 2) / 2.0   # 0.5pt resolution
        cluster = by_size.setdefault(key, _Cluster(size=key, char_count=0))
        cluster.char_count += 1
        fontname = _strip_subset_prefix(ch.get("fontname") or "")
        if fontname:
            cluster.fonts[fontname] += 1
        color_hex = _color_to_hex(ch.get("non_stroking_color"))
        if color_hex:
            cluster.colors[color_hex] += 1


def _assign_heading_sizes(clusters: List[_Cluster], body_size: float) -> List[float]:
    """From the ranked cluster list, pick up to three sizes larger than
    body that each cross the character-count floor and the body-size
    ratio floor. Returns H1, H2, H3 in that order (largest first)."""
    candidates = [
        c for c in clusters
        if c.char_count >= MIN_HEADING_CHAR_COUNT
        and c.size >= body_size * BODY_SIZE_RATIO_FLOOR
    ]
    candidates.sort(key=lambda c: c.size, reverse=True)
    return [c.size for c in candidates[:3]]


def extract_raw(pdf_path: Path) -> ExtractedPdf:
    """Open the PDF, walk its chars, return the raw extraction. Raises
    ValueError for a non-PDF or an unreadable file; everything else is
    best-effort, with missing fields left as None."""
    import pdfplumber

    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        raise ValueError(f"PDF not found: {pdf_path}")

    extracted = ExtractedPdf()
    by_size: Dict[float, _Cluster] = {}
    font_names: set = set()
    text_chunks: List[str] = []

    try:
        with pdfplumber.open(pdf_path) as pdf:
            extracted.page_count = len(pdf.pages)
            if pdf.pages:
                first = pdf.pages[0]
                extracted.page_width_pt = float(first.width)
                extracted.page_height_pt = float(first.height)

            left_vals: List[float] = []
            right_vals: List[float] = []
            top_vals: List[float] = []
            bottom_vals: List[float] = []

            for page in pdf.pages:
                chars = page.chars or []
                _ingest_chars(chars, by_size)
                for ch in chars:
                    name = _strip_subset_prefix(ch.get("fontname") or "")
                    if name:
                        font_names.add(name)
                if chars:
                    left_vals.append(min(c.get("x0", 0) for c in chars))
                    right_vals.append(max(c.get("x1", 0) for c in chars))
                    top_vals.append(min(c.get("top", 0) for c in chars))
                    bottom_vals.append(max(c.get("bottom", 0) for c in chars))
                try:
                    page_text = page.extract_text() or ""
                except Exception:
                    page_text = ""
                if page_text:
                    text_chunks.append(page_text)

            if left_vals:
                extracted.margin_left_pt = sum(left_vals) / len(left_vals)
                extracted.margin_top_pt = sum(top_vals) / len(top_vals)
            if right_vals and extracted.page_width_pt:
                extracted.margin_right_pt = extracted.page_width_pt - (sum(right_vals) / len(right_vals))
            if bottom_vals and extracted.page_height_pt:
                extracted.margin_bottom_pt = extracted.page_height_pt - (sum(bottom_vals) / len(bottom_vals))
    except Exception as exc:
        raise ValueError(f"Could not open {pdf_path} as a PDF: {exc}") from exc

    extracted.fonts = sorted(font_names)
    extracted.clusters = sorted(by_size.values(), key=lambda c: c.size)

    if extracted.clusters:
        body_cluster = max(extracted.clusters, key=lambda c: c.char_count)
        extracted.body_size = body_cluster.size
        if body_cluster.fonts:
            extracted.body_font = body_cluster.fonts.most_common(1)[0][0]
        if body_cluster.colors:
            extracted.body_color_hex = body_cluster.colors.most_common(1)[0][0]
        extracted.heading_sizes = _assign_heading_sizes(
            extracted.clusters, extracted.body_size)

    if text_chunks:
        full_text = "\n\n".join(text_chunks)
        # Last ~20% of the text is almost always Works Cited on a scholarly
        # article. Grab a minimum of 2000 chars so very long articles don't
        # have the sample diluted by the final body section.
        tail_start = min(len(full_text) - 2000, int(len(full_text) * 0.80))
        tail_start = max(0, tail_start)
        extracted.full_text_tail = full_text[tail_start:]

    return extracted


# ---------- Spec mapping ----------

def _pt_to_in(pts: Optional[float]) -> Optional[str]:
    if pts is None:
        return None
    return f"{pts / 72.0:.3g}in"


def _pt_as_pt(pts: Optional[float]) -> Optional[str]:
    if pts is None:
        return None
    return f"{pts:g}pt"


def _font_list(primary: Optional[str], *extras: str) -> List[str]:
    out: List[str] = []
    seen = set()
    for f in [primary, *extras]:
        if not f or f in seen:
            continue
        seen.add(f)
        out.append(f)
    return out


def to_spec(extracted: ExtractedPdf,
            name: Optional[str] = None,
            starter: str = "classic-scholarly",
            detect_csl: bool = True) -> Dict[str, Any]:
    """Map raw PDF extraction to a TemplateSpec dict. Thin wrapper over
    `to_spec_with_confidence` that drops the confidence dict."""
    spec, _ = to_spec_with_confidence(extracted, name=name, starter=starter,
                                      detect_csl=detect_csl)
    return spec


def to_spec_with_confidence(extracted: ExtractedPdf,
                            name: Optional[str] = None,
                            starter: str = "classic-scholarly",
                            detect_csl: bool = True
                            ) -> tuple[Dict[str, Any], Dict[str, str]]:
    """`to_spec` plus a per-field confidence dict for the review UI.

    PDF extraction's confidence surface is coarser than the other paths:
    page geometry is `extracted`; body size / font / color and the
    inferred heading sizes are `inferred` (derived from clustering, not
    read); everything else is `default` because PDF doesn't carry the
    information reliably."""
    import spec_confidence as sc
    conf: Dict[str, str] = {}

    body_size_pt = extracted.body_size or 10.0
    body_font = extracted.body_font or (extracted.fonts[0] if extracted.fonts else None)
    heading_sizes = extracted.heading_sizes or []
    h1_size = heading_sizes[0] if len(heading_sizes) > 0 else 13.0
    h2_size = heading_sizes[1] if len(heading_sizes) > 1 else 11.0
    h3_size = heading_sizes[2] if len(heading_sizes) > 2 else body_size_pt

    spec: Dict[str, Any] = {
        "spec_version": 1,
        "name": name or "Imported from PDF",
        "starter": starter,

        "colors": {
            "ink": sc.mark(conf, "colors.ink", extracted.body_color_hex, "#1a1612",
                           inferred=True),
            "ink_soft": sc.mark(conf, "colors.ink_soft", None, "#4a4137"),
            "rule": sc.mark(conf, "colors.rule", None, "#b6a98c"),
            "link": sc.mark(conf, "colors.link", None, "#5a3a1f"),
        },

        "fonts": {
            "body": sc.mark(conf, "fonts.body",
                            [body_font] if body_font else None,
                            _font_list(body_font, "Georgia"),
                            inferred=True),
            "display": sc.mark(conf, "fonts.display",
                               [body_font] if body_font else None,
                               _font_list(body_font, "Georgia"),
                               inferred=True),
            "dropcap": sc.mark(conf, "fonts.dropcap",
                               [body_font] if body_font else None,
                               _font_list(body_font, "Georgia"),
                               inferred=True),
        },

        "page": {
            "paper": sc.mark(conf, "page.paper", None, "us-letter"),
            "width": sc.mark(conf, "page.width",
                             _pt_to_in(extracted.page_width_pt), "6in"),
            "height": sc.mark(conf, "page.height",
                              _pt_to_in(extracted.page_height_pt), "9in"),
            "margin": {
                "top": sc.mark(conf, "page.margin.top",
                               _pt_to_in(extracted.margin_top_pt), "0.85in",
                               inferred=True),
                "bottom": sc.mark(conf, "page.margin.bottom",
                                  _pt_to_in(extracted.margin_bottom_pt), "0.95in",
                                  inferred=True),
                "left": sc.mark(conf, "page.margin.left",
                                _pt_to_in(extracted.margin_left_pt), "0.75in",
                                inferred=True),
                "right": sc.mark(conf, "page.margin.right",
                                 _pt_to_in(extracted.margin_right_pt), "0.75in",
                                 inferred=True),
            },
        },

        "body": {
            "size": sc.mark(conf, "body.size",
                            _pt_as_pt(extracted.body_size),
                            "10pt",
                            inferred=True),
            "leading": sc.mark(conf, "body.leading", None, "0.5em"),
            "spacing": sc.mark(conf, "body.spacing", None, "0.5em"),
            "first_line_indent": sc.mark(conf, "body.first_line_indent", None, "18pt"),
            "hyphenate": sc.mark(conf, "body.hyphenate", None, False),
        },

        "headings": {
            "h1": _heading_pdf(conf, "headings.h1",
                               heading_sizes[0] if len(heading_sizes) > 0 else None,
                               "display", _pt_as_pt(h1_size) or "13pt",
                               False, "center"),
            "h2": _heading_pdf(conf, "headings.h2",
                               heading_sizes[1] if len(heading_sizes) > 1 else None,
                               "display", _pt_as_pt(h2_size) or "11pt",
                               True, "center"),
            "h3": _heading_pdf(conf, "headings.h3",
                               heading_sizes[2] if len(heading_sizes) > 2 else None,
                               "body", _pt_as_pt(h3_size) or "10pt",
                               True, "left", color="ink_soft"),
        },

        "title_page": {
            "top_space": sc.mark(conf, "title_page.top_space", None, "0.4in"),
            "title_size": sc.mark(conf, "title_page.title_size", None, "15pt"),
            "subtitle_size": sc.mark(conf, "title_page.subtitle_size", None, "12pt"),
            "author_size": sc.mark(conf, "title_page.author_size", None, "10pt"),
        },

        "drop_cap": {
            "height": sc.mark(conf, "drop_cap.height", None, 2),
            "gap": sc.mark(conf, "drop_cap.gap", None, "3pt"),
            "weight": sc.mark(conf, "drop_cap.weight", None, 500),
        },

        "front_matter": {
            "keywords_label": sc.mark(conf, "front_matter.keywords_label", None, "Keywords"),
            "abstract_label": sc.mark(conf, "front_matter.abstract_label", None, "Abstract"),
            "label_size": sc.mark(conf, "front_matter.label_size", None, "8.5pt"),
            "label_tracking": sc.mark(conf, "front_matter.label_tracking", None, "0.2em"),
            "abstract_body_size": sc.mark(conf, "front_matter.abstract_body_size", None, "9.75pt"),
        },

        "scene_break": {
            "character": sc.mark(conf, "scene_break.character", None, "*"),
            "size": sc.mark(conf, "scene_break.size", None, "11pt"),
        },

        "running": {
            "header_size": sc.mark(conf, "running.header_size", None, "8pt"),
            "footer_size": sc.mark(conf, "running.footer_size", None, "8pt"),
        },
    }

    if detect_csl and extracted.full_text_tail:
        try:
            import csl_detector
            best = csl_detector.best(extracted.full_text_tail)
            if best:
                spec["citation_style"] = best.style_key
                sc.set_label(conf, "citation_style", sc.INFERRED)
        except Exception:
            pass

    return spec, conf


def _heading_pdf(conf: Dict[str, str], key_prefix: str,
                 extracted_size: Optional[float],
                 font: str, size_str: str,
                 italic: bool, alignment: str,
                 color: Optional[str] = None) -> Dict[str, Any]:
    """Heading spec builder for the PDF path. `extracted_size` is the
    inferred heading size from clustering — if present, the size field
    is marked `inferred`; the other heading attributes stay `default`
    because PDF doesn't carry alignment / italic / weight reliably."""
    import spec_confidence as sc

    sc.set_label(conf, f"{key_prefix}.font", sc.DEFAULT)
    sc.mark(conf, f"{key_prefix}.size",
            _pt_as_pt(extracted_size) if extracted_size else None,
            size_str, inferred=True)
    sc.set_label(conf, f"{key_prefix}.weight", sc.DEFAULT)
    sc.set_label(conf, f"{key_prefix}.italic", sc.DEFAULT)
    sc.set_label(conf, f"{key_prefix}.alignment", sc.DEFAULT)
    out = {"font": font, "size": size_str, "weight": 400,
           "italic": italic, "alignment": alignment}
    if color:
        out["color"] = color
        sc.set_label(conf, f"{key_prefix}.color", sc.DEFAULT)
    return out


def extract_spec(pdf_path: Path,
                 name: Optional[str] = None,
                 starter: str = "classic-scholarly",
                 detect_csl: bool = True) -> Dict[str, Any]:
    raw = extract_raw(pdf_path)
    return to_spec(raw, name=name, starter=starter, detect_csl=detect_csl)


def extract_spec_with_confidence(
    pdf_path: Path,
    name: Optional[str] = None,
    starter: str = "classic-scholarly",
    detect_csl: bool = True,
) -> tuple[Dict[str, Any], Dict[str, str]]:
    raw = extract_raw(pdf_path)
    return to_spec_with_confidence(raw, name=name, starter=starter,
                                   detect_csl=detect_csl)


def _cli(argv: Optional[List[str]] = None) -> int:
    import yaml

    parser = argparse.ArgumentParser(
        description="Extract a TemplateSpec YAML from a published galley PDF.",
    )
    parser.add_argument("pdf", type=Path, help="Path to the .pdf file.")
    parser.add_argument("--name", help="Override the spec name.")
    parser.add_argument("--starter", default="classic-scholarly",
                        help="Starter directory recorded in the spec.")
    parser.add_argument("--output", "-o", type=Path,
                        help="Write the spec YAML to this file (default: stdout).")
    parser.add_argument("--no-csl", action="store_true",
                        help="Skip Works-Cited CSL detection on the tail text.")
    args = parser.parse_args(argv)

    try:
        spec = extract_spec(args.pdf, name=args.name, starter=args.starter,
                            detect_csl=not args.no_csl)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    out = yaml.safe_dump(spec, allow_unicode=True, sort_keys=False, default_flow_style=False)
    if args.output:
        args.output.write_text(out, encoding="utf-8")
        print(f"wrote spec to {args.output}", file=sys.stderr)
    else:
        sys.stdout.write(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
