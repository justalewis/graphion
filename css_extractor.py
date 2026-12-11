"""Extract a TemplateSpec from an HTML + CSS sample.

Mirrors `idml_extractor.py` in shape — raw extraction, then a mapper
from the raw structure to a TemplateSpec dict. The web dialogue reuses
Phase 1B's staging / review / preview / save flow unchanged; only the
upload step differs.

Input shapes the extractor accepts:
  * A single CSS file                              → parse its text
  * An HTML file with inline <style> blocks        → extract and parse them
  * HTML + separate CSS file(s)                    → parse HTML's <style>
                                                     blocks AND the uploaded
                                                     CSS files, in upload
                                                     order (later rules win)

What it does NOT do:
  * Fetch stylesheets linked from <link href="..."> — only files the user
    actually uploaded are read. A link to an external URL stays a link; the
    extractor logs that it ignored it and moves on.
  * Resolve CSS specificity. Rules are walked in document order and the
    last declaration for a given (selector, property) wins. Specificity
    almost never matters at the level of granularity we extract — we're
    pulling whole-document role defaults, not page-specific overrides.
  * Honor @media queries. Top-level declarations only; print-oriented
    @media print rules would be nice to prefer but add complexity that's
    deferred to a follow-up.

Selector → TemplateSpec role mapping (first match wins, specific first):

    body, article, .article     → body typography (font, size, line-height,
                                   color via spec.colors.ink)
    h1, .h1                     → spec.headings.h1
    h2, .h2                     → spec.headings.h2
    h3, .h3                     → spec.headings.h3
    a, a:link                   → spec.colors.link
    blockquote                  → (not currently mapped; the starter has
                                   hard-coded blockquote treatment)
    .abstract                   → spec.front_matter.abstract_body_size
    @page                       → spec.page.margin + size

CLI:
    python css_extractor.py sample.css [sample.html ...] [-o out.yaml]

Several files in any order work; CSS is pulled from each and
concatenated in argv order.
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ---------- Named-color map (CSS Color Level 3, the common subset) ----------

_NAMED_COLORS: Dict[str, str] = {
    "black": "#000000", "white": "#ffffff",
    "red": "#ff0000", "green": "#008000", "blue": "#0000ff",
    "gray": "#808080", "grey": "#808080",
    "silver": "#c0c0c0", "maroon": "#800000", "olive": "#808000",
    "lime": "#00ff00", "aqua": "#00ffff", "teal": "#008080",
    "navy": "#000080", "fuchsia": "#ff00ff", "purple": "#800080",
    "orange": "#ffa500", "pink": "#ffc0cb",
    # ...the set the extractor actually encounters; expand as needed.
}


# ---------- CSS value conversion ----------

def _parse_color(value: str) -> Optional[str]:
    """Return a lowercase "#rrggbb" hex, or None if we can't parse this.
    Handles #rgb, #rrggbb, rgb(r, g, b) with 0-255 or percentages, and
    named colors. Alpha is dropped (print output is opaque)."""
    if not value:
        return None
    v = value.strip().lower()

    # Named color
    if v in _NAMED_COLORS:
        return _NAMED_COLORS[v]

    # Hex
    if v.startswith("#"):
        hx = v[1:]
        if re.fullmatch(r"[0-9a-f]{3}", hx):
            return "#" + "".join(ch * 2 for ch in hx)
        if re.fullmatch(r"[0-9a-f]{6}", hx):
            return v
        if re.fullmatch(r"[0-9a-f]{8}", hx):
            return "#" + hx[:6]  # drop alpha
        return None

    # rgb() / rgba()
    m = re.fullmatch(r"rgba?\(\s*([^)]+)\)", v)
    if m:
        parts = [p.strip() for p in m.group(1).split(",")]
        if len(parts) >= 3:
            try:
                rgb = []
                for p in parts[:3]:
                    if p.endswith("%"):
                        rgb.append(int(round(float(p[:-1]) * 2.55)))
                    else:
                        rgb.append(int(float(p)))
                r, g, b = [max(0, min(255, c)) for c in rgb]
                return f"#{r:02x}{g:02x}{b:02x}"
            except ValueError:
                return None
    return None


def _parse_length_to_pt(value: str, body_size_pt: float = 10.0) -> Optional[float]:
    """Parse a CSS length and return it as points. Supports pt, px, in, pc,
    em, rem (the last two resolve against `body_size_pt`). Returns None for
    anything else (%, vw, calc(), etc.)."""
    if not value:
        return None
    v = value.strip().lower()
    m = re.fullmatch(r"(-?\d*\.?\d+)\s*([a-z%]*)", v)
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2)
    if unit == "pt" or unit == "":
        return num
    if unit == "px":
        return num * 0.75           # 96 CSS px/in, 72 pt/in → 1px = 0.75pt
    if unit == "in":
        return num * 72
    if unit == "pc":
        return num * 12
    if unit == "em" or unit == "rem":
        return num * body_size_pt
    return None


def _font_stack(value: str) -> List[str]:
    """Split a CSS font-family declaration into a list of family names.
    Strips the generic keywords (serif, sans-serif, etc.) and quotation
    marks. Preserves order."""
    if not value:
        return []
    out: List[str] = []
    for part in value.split(","):
        name = part.strip().strip('"').strip("'").strip()
        if not name:
            continue
        if name.lower() in ("serif", "sans-serif", "monospace",
                            "cursive", "fantasy", "system-ui",
                            "ui-serif", "ui-sans-serif", "ui-monospace"):
            continue
        out.append(name)
    return out


def _parse_font_weight(value: str) -> Optional[int]:
    """CSS font-weight → numeric. Handles numeric literals and the two
    keywords (normal, bold) that actually get used; bolder/lighter are
    context-dependent and treated as unknown."""
    if not value:
        return None
    v = value.strip().lower()
    if v == "normal":
        return 400
    if v == "bold":
        return 700
    try:
        n = int(v)
        if 1 <= n <= 1000:
            return n
    except ValueError:
        pass
    return None


def _parse_font_style(value: str) -> Optional[bool]:
    """Returns True for italic/oblique, False for normal, None otherwise."""
    if not value:
        return None
    v = value.strip().lower()
    if v in ("italic", "oblique"):
        return True
    if v == "normal":
        return False
    return None


def _parse_text_align(value: str) -> Optional[str]:
    """Map CSS text-align to the TemplateSpec alignment vocabulary."""
    if not value:
        return None
    v = value.strip().lower()
    if v in ("left", "start"):
        return "left"
    if v in ("right", "end"):
        return "right"
    if v == "center":
        return "center"
    if v == "justify":
        return "left"          # body `justify:` is a separate spec flag
    return None


def _parse_line_height(value: str, body_size_pt: float) -> Optional[str]:
    """Return the Typst `leading` value (extra space on top of the baseline)
    in the "N.NNem" form the spec uses. Handles unit-less multipliers,
    pt / px absolute values, and em."""
    if not value:
        return None
    v = value.strip().lower()
    # Unit-less: ratio of font-size.
    if re.fullmatch(r"-?\d*\.?\d+", v):
        ratio = float(v)
        extra = max(0.0, ratio - 1.0)
        return f"{extra:.2f}em"
    # With a unit — convert to pt, then em against body_size_pt.
    pt = _parse_length_to_pt(v, body_size_pt=body_size_pt)
    if pt is None or body_size_pt <= 0:
        return None
    extra = max(0.0, pt - body_size_pt) / body_size_pt
    return f"{extra:.2f}em"


# ---------- CSS parsing ----------

@dataclass
class ExtractedCss:
    """Everything the CSS extractor pulls. Separate from the spec so the
    UI layer can show both the raw extraction and the mapped values."""
    rules: Dict[str, Dict[str, str]] = field(default_factory=dict)
    """selector → {property: value} map, walked in document order so a
    later rule's value for the same (selector, property) wins."""
    page: Dict[str, str] = field(default_factory=dict)
    """@page block, as a flat property map."""
    source_count: int = 0
    """How many CSS / HTML files the extractor read, for logging."""


def _collect_rules(css_text: str, into: ExtractedCss) -> None:
    import tinycss2
    try:
        stylesheet = tinycss2.parse_stylesheet(
            css_text, skip_comments=True, skip_whitespace=True,
        )
    except Exception as exc:
        print(f"warning: could not parse CSS: {exc}", file=sys.stderr)
        return

    for rule in stylesheet:
        if rule.type == "qualified-rule":
            selector = tinycss2.serialize(rule.prelude).strip()
            decls_map = into.rules.setdefault(selector, {})
            _absorb_declarations(rule.content, decls_map)
        elif rule.type == "at-rule" and rule.lower_at_keyword == "page":
            if rule.content is None:
                continue
            _absorb_declarations(rule.content, into.page)


def _absorb_declarations(content, target: Dict[str, str]) -> None:
    import tinycss2
    decls = tinycss2.parse_declaration_list(
        content, skip_comments=True, skip_whitespace=True,
    )
    for decl in decls:
        if decl.type != "declaration":
            continue
        value = tinycss2.serialize(decl.value).strip()
        target[decl.lower_name] = value


def _collect_inline_styles(html_text: str, into: ExtractedCss) -> None:
    """Pull every <style>...</style> block out of raw HTML and parse it.
    Uses a tolerant regex rather than a full HTML parser: inline <style>
    content is text, and the surrounding HTML's well-formedness doesn't
    affect what's inside the style blocks."""
    for m in re.finditer(r"<style[^>]*>(.*?)</style>", html_text,
                         flags=re.IGNORECASE | re.DOTALL):
        _collect_rules(m.group(1), into)


def extract_raw(sources: List[Path]) -> ExtractedCss:
    """Read a list of .css and/or .html files, return what we found.
    Sources are read in list order; later rules for the same selector
    override earlier ones."""
    extracted = ExtractedCss()
    for path in sources:
        if not path.exists():
            print(f"warning: source not found: {path}", file=sys.stderr)
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        suffix = path.suffix.lower()
        if suffix == ".css":
            _collect_rules(text, extracted)
        elif suffix in (".html", ".htm"):
            _collect_inline_styles(text, extracted)
        else:
            print(f"warning: ignoring unknown source type {path.suffix}: {path}",
                  file=sys.stderr)
            continue
        extracted.source_count += 1
    return extracted


# ---------- Spec mapping ----------

def _best_rule(raw: ExtractedCss, candidates: List[str]) -> Dict[str, str]:
    """Return the first matching selector's declaration map, or empty."""
    for sel in candidates:
        if sel in raw.rules:
            return raw.rules[sel]
    return {}


def _heading_spec_from_css(decls: Dict[str, str],
                           default_font: str,
                           default_size: str,
                           default_alignment: str,
                           body_size_pt: float) -> Dict[str, Any]:
    """Build a TemplateSpec heading dict from a CSS rule's declarations."""
    size_pt = _parse_length_to_pt(decls.get("font-size", ""), body_size_pt)
    italic = _parse_font_style(decls.get("font-style", ""))
    align = _parse_text_align(decls.get("text-align", ""))
    weight = _parse_font_weight(decls.get("font-weight", ""))
    return {
        "font": default_font,                                       # body/display left to user
        "size": f"{size_pt:g}pt" if size_pt is not None else default_size,
        "weight": weight if weight is not None else 400,
        "italic": bool(italic) if italic is not None else False,
        "alignment": align or default_alignment,
    }


def to_spec(raw: ExtractedCss,
            name: Optional[str] = None,
            starter: str = "classic-scholarly") -> Dict[str, Any]:
    """Map an `ExtractedCss` into a TemplateSpec dict. Thin wrapper that
    drops the confidence dict for callers that don't need it."""
    spec, _ = to_spec_with_confidence(raw, name=name, starter=starter)
    return spec


def to_spec_with_confidence(raw: ExtractedCss,
                            name: Optional[str] = None,
                            starter: str = "classic-scholarly"
                            ) -> tuple[Dict[str, Any], Dict[str, str]]:
    """`to_spec` plus a parallel flat confidence dict (extracted /
    inferred / default) for each field the review UI surfaces."""
    import spec_confidence as sc
    conf: Dict[str, str] = {}

    # Body first — its font-size resolves em-based lengths elsewhere.
    body_decls = _best_rule(raw, ["body", "article", ".article", "main"])
    body_fonts = _font_stack(body_decls.get("font-family", ""))
    body_size_pt_src = _parse_length_to_pt(body_decls.get("font-size", ""), 10.0)
    body_size_pt = body_size_pt_src or 10.0
    body_leading_src = _parse_line_height(body_decls.get("line-height", ""), body_size_pt)
    body_color_hex = _parse_color(body_decls.get("color", ""))

    link_decls = _best_rule(raw, ["a", "a:link", "a:visited"])
    link_color_hex = _parse_color(link_decls.get("color", ""))

    h1_decls = _best_rule(raw, ["h1", ".h1", "article h1"])
    h2_decls = _best_rule(raw, ["h2", ".h2", "article h2"])
    h3_decls = _best_rule(raw, ["h3", ".h3", "article h3"])

    h1_fonts = _font_stack(h1_decls.get("font-family", ""))

    # @page block.
    page_width_src = _page_length(raw.page, "size-width")
    page_height_src = _page_length(raw.page, "size-height")
    margin_top_src = _page_length(raw.page, "margin-top")
    margin_bottom_src = _page_length(raw.page, "margin-bottom")
    margin_left_src = _page_length(raw.page, "margin-left")
    margin_right_src = _page_length(raw.page, "margin-right")

    abstract_decls = _best_rule(raw, [".abstract", ".abstract p", "section.abstract p"])
    abstract_size_pt_src = _parse_length_to_pt(abstract_decls.get("font-size", ""), body_size_pt)

    spec: Dict[str, Any] = {
        "spec_version": 1,
        "name": name or "Imported from HTML/CSS",
        "starter": starter,

        "colors": {
            "ink": sc.mark(conf, "colors.ink", body_color_hex, "#1a1612"),
            "ink_soft": sc.mark(conf, "colors.ink_soft", None, "#4a4137"),
            "rule": sc.mark(conf, "colors.rule", None, "#b6a98c"),
            "link": sc.mark(conf, "colors.link", link_color_hex, "#5a3a1f"),
        },

        "fonts": {
            "body": sc.mark(conf, "fonts.body", body_fonts or None, ["Georgia"]),
            "display": sc.mark(conf, "fonts.display",
                               h1_fonts or None,
                               body_fonts or ["Georgia"],
                               inferred=not h1_fonts and bool(body_fonts)),
            "dropcap": sc.mark(conf, "fonts.dropcap", None,
                               body_fonts or ["Georgia"],
                               inferred=bool(body_fonts)),
        },

        "page": {
            "paper": sc.mark(conf, "page.paper", None, "us-letter"),
            "width": sc.mark(conf, "page.width", page_width_src, "6in"),
            "height": sc.mark(conf, "page.height", page_height_src, "9in"),
            "margin": {
                "top": sc.mark(conf, "page.margin.top", margin_top_src, "0.85in"),
                "bottom": sc.mark(conf, "page.margin.bottom", margin_bottom_src, "0.95in"),
                "left": sc.mark(conf, "page.margin.left", margin_left_src, "0.75in"),
                "right": sc.mark(conf, "page.margin.right", margin_right_src, "0.75in"),
            },
        },

        "body": {
            "size": sc.mark(conf, "body.size",
                            f"{body_size_pt_src:g}pt" if body_size_pt_src else None,
                            "10pt"),
            "leading": sc.mark(conf, "body.leading", body_leading_src, "0.5em"),
            "spacing": sc.mark(conf, "body.spacing", body_leading_src, "0.5em"),
            "first_line_indent": sc.mark(conf, "body.first_line_indent", None, "18pt"),
            "hyphenate": sc.mark(conf, "body.hyphenate", None, False),
        },

        "headings": {
            "h1": _heading_spec_with_conf(h1_decls, "display", "13pt", "center",
                                          body_size_pt, conf, "headings.h1"),
            "h2": _heading_spec_with_conf(h2_decls, "display", "11pt", "center",
                                          body_size_pt, conf, "headings.h2"),
            "h3": _heading_spec_with_conf(h3_decls, "body", "10pt", "left",
                                          body_size_pt, conf, "headings.h3"),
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
            "abstract_body_size": sc.mark(conf, "front_matter.abstract_body_size",
                                          f"{abstract_size_pt_src:g}pt" if abstract_size_pt_src else None,
                                          "9.75pt"),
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
    return spec, conf


def _heading_spec_with_conf(decls: Dict[str, str],
                            default_font: str, default_size: str,
                            default_alignment: str, body_size_pt: float,
                            conf: Dict[str, str], key_prefix: str) -> Dict[str, Any]:
    """Heading builder that records per-field confidence. Each attribute is
    `extracted` iff the CSS declaration was present; `default` otherwise."""
    import spec_confidence as sc

    size_pt = _parse_length_to_pt(decls.get("font-size", ""), body_size_pt)
    italic = _parse_font_style(decls.get("font-style", ""))
    align = _parse_text_align(decls.get("text-align", ""))
    weight = _parse_font_weight(decls.get("font-weight", ""))

    sc.set_label(conf, f"{key_prefix}.font", sc.DEFAULT)   # left to user
    sc.mark(conf, f"{key_prefix}.size",
            f"{size_pt:g}pt" if size_pt is not None else None, default_size)
    sc.mark(conf, f"{key_prefix}.weight", weight, 400)
    sc.mark(conf, f"{key_prefix}.italic",
            italic if italic is not None else None, False)
    sc.mark(conf, f"{key_prefix}.alignment", align, default_alignment)

    return {
        "font": default_font,
        "size": f"{size_pt:g}pt" if size_pt is not None else default_size,
        "weight": weight if weight is not None else 400,
        "italic": bool(italic) if italic is not None else False,
        "alignment": align or default_alignment,
    }


def _page_length(page_map: Dict[str, str], key: str) -> Optional[str]:
    """Pull a length from the @page map and normalise it to an inch string
    with up to three significant digits. Returns None when absent."""
    if not page_map:
        return None
    # size: 8.5in 11in → split into width/height; CSS @page uses 'size'
    if key in ("size-width", "size-height"):
        val = page_map.get("size", "")
        if not val:
            return None
        parts = val.split()
        if len(parts) >= 2:
            pick = parts[0] if key == "size-width" else parts[1]
            pt = _parse_length_to_pt(pick)
            if pt:
                return f"{pt / 72:g}in"
        return None
    v = page_map.get(key)
    if not v:
        return None
    pt = _parse_length_to_pt(v)
    if pt is None:
        return None
    return f"{pt / 72:g}in"


def _front_matter_abstract_size(raw: ExtractedCss, body_size_pt: float) -> str:
    decls = _best_rule(raw, [".abstract", ".abstract p", "section.abstract p"])
    pt = _parse_length_to_pt(decls.get("font-size", ""), body_size_pt)
    return f"{pt:g}pt" if pt else "9.75pt"


def extract_spec(sources: List[Path],
                 name: Optional[str] = None,
                 starter: str = "classic-scholarly") -> Dict[str, Any]:
    raw = extract_raw(sources)
    return to_spec(raw, name=name, starter=starter)


def extract_spec_with_confidence(
    sources: List[Path],
    name: Optional[str] = None,
    starter: str = "classic-scholarly",
) -> tuple[Dict[str, Any], Dict[str, str]]:
    raw = extract_raw(sources)
    return to_spec_with_confidence(raw, name=name, starter=starter)


def _cli(argv: Optional[List[str]] = None) -> int:
    import yaml

    parser = argparse.ArgumentParser(
        description="Extract a TemplateSpec YAML from HTML + CSS files.",
    )
    parser.add_argument("sources", type=Path, nargs="+",
                        help="One or more .css and/or .html files.")
    parser.add_argument("--name", help="Override the spec name.")
    parser.add_argument("--starter", default="classic-scholarly",
                        help="Starter directory name recorded in the spec.")
    parser.add_argument("--output", "-o", type=Path,
                        help="Write the spec YAML to this file (default: stdout).")
    args = parser.parse_args(argv)

    spec = extract_spec(args.sources, name=args.name, starter=args.starter)
    out = yaml.safe_dump(spec, allow_unicode=True, sort_keys=False, default_flow_style=False)
    if args.output:
        args.output.write_text(out, encoding="utf-8")
        print(f"wrote spec to {args.output}", file=sys.stderr)
    else:
        sys.stdout.write(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
