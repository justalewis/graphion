"""Extract a TemplateSpec from an InDesign IDML package.

An IDML file is a ZIP of XML. The parts this extractor cares about are:

    Resources/Styles.xml       — paragraph + character style definitions
    Resources/Preferences.xml  — document-wide preferences (page size,
                                 default margins)
    Resources/Graphic.xml      — color swatches
    Resources/Fonts.xml        — font family list
    designmap.xml              — top-level with the actual DocumentPreference
                                 attributes on the root element

The extraction walks those files, maps the InDesign idiom to the
TemplateSpec idiom (role-based, not name-based), and returns a dict
suitable to `yaml.safe_dump` as a TemplateSpec YAML. The dict has the
same shape as starter-templates/_examples/lics-matching.yaml with
`None` where a value could not be determined — the caller is expected
to let a human fill in the gaps (either via the Phase 1 web dialogue or
by hand-editing the generated YAML before running template_generator).

Namespaces: IDML main files use the namespace
`http://ns.adobe.com/AdobeInDesign/4.0/` as the default namespace, so
element and attribute access is straightforward (no prefix). The
package manifest at `designmap.xml` uses a different packaging
namespace, but attributes on its root element (PageWidth, PageHeight)
are in no namespace and read directly. Attributes inside styles can
arrive on child `<Properties>` elements (nested typed values like
`<AppliedFont type="string">Minion Pro</AppliedFont>`) or inline on the
style element — both forms are handled here.

Design decisions:

  * **Role, not name.** InDesign's style names ("BodyText", "SubHead",
    "Heading 2") map by heuristic to Graphion's heading roles (h1 / h2 /
    h3 / body). The patterns are substring matches against a lowercased
    name; first match wins. If nothing matches, the role is left blank
    and the user fills it in.

  * **Best effort, not completeness.** The extractor never fails on a
    missing field — anything it can't determine becomes `None` or a
    default, and the caller decides what to do. Failing a `None` into
    the Generator will trip StrictUndefined and fail loudly; that is
    the design — a draft spec with holes is incomplete and should be
    filled in before rendering.

  * **No font substitution here.** "Minion Pro" (commercial) stays
    "Minion Pro" in the extracted spec. The eventual UI layer flags
    missing-on-Graphion-container fonts and suggests analogs; keeping
    that out of the extractor keeps extraction pure.

CLI:
    python idml_extractor.py path/to/sample.idml

Emits the extracted spec as YAML on stdout; add `--output file.yaml`
to write to a file instead.
"""
from __future__ import annotations

import argparse
import re
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional


# Main IDML XML namespace (idPkg differs; handled only on designmap.xml)
IDML_NS = "http://ns.adobe.com/AdobeInDesign/4.0/"
IDML_PKG_NS = "http://ns.adobe.com/AdobeInDesign/idml/1.0/packaging"


# ---------- Heading-role heuristics ----------

# Ordered list of (role, pattern) pairs. Patterns are substring tests,
# case-insensitive, run against the paragraph style's Name attribute
# (and its trailing segment after any `$ID/` prefix). First match wins.
#
# Order matters: a more-specific pattern MUST come before any less-specific
# one that could also match the same input, regardless of role. "subsection
# heading" is listed above "section head" because "section head" is a
# substring of "subsection heading"; "subhead 3" is above bare "subhead"
# for the same reason.
_HEADING_PATTERNS: List[tuple[str, str]] = [
    # Most specific h1 names
    ("h1", "chaptertitle"),
    ("h1", "chapter title"),

    # h2 names before shared-substring h1 names
    ("h2", "subsection heading"),
    ("h2", "subsection"),
    ("h2", "sectionhead2"),

    # h3 before h2/h1 bare "subhead"
    ("h3", "heading 3"),
    ("h3", "subhead 3"),
    ("h3", "subhead3"),

    # h2 numbered variants before h1 bare
    ("h2", "heading 2"),
    ("h2", "subhead 2"),

    # h1 names
    ("h1", "subhead 1"),
    ("h1", "subhead"),         # bare SubHead → H1 (LiCS convention)
    ("h1", "section head"),
    ("h1", "sectionhead"),
    ("h1", "heading 1"),

    # Single-letter shorthands last — a style called just "h1" should only
    # win if no spelled-out pattern matched.
    ("h3", "h3"),
    ("h2", "h2"),
    ("h1", "h1"),

    # Body / default styles
    ("body", "bodytext"),
    ("body", "body text"),
    ("body", "normalparagraphstyle"),
    ("body", "normal"),
    ("body", "default"),
    ("body", "body"),
]


def _role_for_style_name(name: str) -> Optional[str]:
    """Map an InDesign paragraph style name to a role (h1, h2, h3, body).
    Returns None when nothing matches."""
    if not name:
        return None
    # Strip the "$ID/" or similar namespace prefixes InDesign uses for its
    # built-in styles: "$ID/NormalParagraphStyle" → "NormalParagraphStyle"
    cleaned = name.split("/", 1)[-1].lower()
    for role, pattern in _HEADING_PATTERNS:
        if pattern in cleaned:
            return role
    return None


# ---------- IDML parsing ----------

def _qname(tag: str) -> str:
    return f"{{{IDML_NS}}}{tag}"


@dataclass
class ParagraphStyle:
    """What we extract from one <ParagraphStyle> element. Every field is
    optional because InDesign's model lets styles inherit from parents; a
    style can omit most attributes and still render correctly in InDesign."""
    name: str
    role: Optional[str] = None
    font_family: Optional[str] = None
    font_style: Optional[str] = None            # "Italic", "Bold", etc.
    size_pt: Optional[float] = None
    leading_pt: Optional[float] = None
    first_line_indent_pt: Optional[float] = None
    space_before_pt: Optional[float] = None
    space_after_pt: Optional[float] = None
    alignment: Optional[str] = None             # left / center / right / justify
    fill_color: Optional[str] = None            # InDesign color reference


@dataclass
class ExtractedIdml:
    """Everything the extractor pulls out of an IDML before mapping to spec.
    Separate from the spec dict so later phases (confidence badges, user
    overrides) have the raw material to show alongside the final values."""
    document_name: Optional[str] = None
    page_width_pt: Optional[float] = None
    page_height_pt: Optional[float] = None
    margin_top_pt: Optional[float] = None
    margin_bottom_pt: Optional[float] = None
    margin_left_pt: Optional[float] = None
    margin_right_pt: Optional[float] = None
    fonts: List[str] = field(default_factory=list)
    colors: Dict[str, str] = field(default_factory=dict)  # name → hex "#rrggbb"
    paragraph_styles: List[ParagraphStyle] = field(default_factory=list)


def _attr(el, name: str, default: Any = None) -> Any:
    """Attribute access that handles both inline attributes and nested
    <Properties> values. InDesign stores typed properties (AppliedFont,
    FillColor) as child elements when they need a type attribute, or as
    plain string attributes otherwise."""
    if el is None:
        return default
    v = el.get(name)
    if v is not None:
        return v
    # Look inside <Properties>
    from lxml import etree
    props = el.find(_qname("Properties"))
    if props is not None:
        child = props.find(_qname(name))
        if child is not None and child.text:
            return child.text
    return default


def _float_attr(el, name: str) -> Optional[float]:
    v = _attr(el, name)
    if v is None:
        return None
    try:
        return float(v)
    except (ValueError, TypeError):
        return None


def _justification_to_alignment(idml_val: Optional[str]) -> Optional[str]:
    """Map InDesign's Justification enum to Graphion's alignment strings.
    Everything justified / full-aligned becomes "center" or "left" depending
    on which flavour — the Generator's templates have their own `justify:`
    flag separately on body text."""
    if not idml_val:
        return None
    v = idml_val.lower()
    if "center" in v:
        return "center"
    if "right" in v:
        return "right"
    if "fully" in v or "justified" in v or "fulljustified" in v:
        return "left"   # Content is left-aligned-and-justified; the
                        # Generator treats justified as a body-wide flag.
    return "left"


def _colorvalue_to_hex(space: str, color_value: str) -> Optional[str]:
    """Turn an IDML ColorValue string into a "#rrggbb" hex.

    `space` is one of "CMYK", "RGB", "LAB". `color_value` is
    space-separated numbers. We handle CMYK (converting approximately)
    and RGB (straight-through). LAB and anything else returns None."""
    if not color_value:
        return None
    try:
        parts = [float(p) for p in color_value.strip().split()]
    except ValueError:
        return None
    space = (space or "").upper()
    if space == "RGB" and len(parts) == 3:
        r, g, b = (int(round(max(0, min(255, p)))) for p in parts)
        return f"#{r:02x}{g:02x}{b:02x}"
    if space == "CMYK" and len(parts) == 4:
        c, m, y, k = (p / 100.0 for p in parts)
        r = int(round(255 * (1 - c) * (1 - k)))
        g = int(round(255 * (1 - m) * (1 - k)))
        b = int(round(255 * (1 - y) * (1 - k)))
        return f"#{r:02x}{g:02x}{b:02x}"
    return None


def _parse_styles_xml(text: bytes, extracted: ExtractedIdml) -> None:
    from lxml import etree
    root = etree.fromstring(text)
    # Styles.xml wraps style groups; paragraph styles are
    # <ParagraphStyle> elements, possibly nested under
    # <RootParagraphStyleGroup>/<ParagraphStyleGroup>.
    for ps in root.iter(_qname("ParagraphStyle")):
        name = ps.get("Name") or ps.get("Self") or ""
        role = _role_for_style_name(name)
        style = ParagraphStyle(
            name=name,
            role=role,
            font_family=_attr(ps, "AppliedFont"),
            font_style=_attr(ps, "FontStyle"),
            size_pt=_float_attr(ps, "PointSize"),
            leading_pt=_float_attr(ps, "Leading"),
            first_line_indent_pt=_float_attr(ps, "FirstLineIndent"),
            space_before_pt=_float_attr(ps, "SpaceBefore"),
            space_after_pt=_float_attr(ps, "SpaceAfter"),
            alignment=_justification_to_alignment(_attr(ps, "Justification")),
            fill_color=_attr(ps, "FillColor"),
        )
        extracted.paragraph_styles.append(style)


def _parse_graphic_xml(text: bytes, extracted: ExtractedIdml) -> None:
    from lxml import etree
    root = etree.fromstring(text)
    for c in root.iter(_qname("Color")):
        name = c.get("Name") or c.get("Self") or ""
        space = c.get("Space") or ""
        color_value = c.get("ColorValue") or ""
        hex_val = _colorvalue_to_hex(space, color_value)
        if name and hex_val:
            extracted.colors[name] = hex_val


def _parse_fonts_xml(text: bytes, extracted: ExtractedIdml) -> None:
    from lxml import etree
    root = etree.fromstring(text)
    for f in root.iter(_qname("FontFamily")):
        name = f.get("Name") or ""
        if name and name not in extracted.fonts:
            extracted.fonts.append(name)


def _parse_preferences_xml(text: bytes, extracted: ExtractedIdml) -> None:
    from lxml import etree
    root = etree.fromstring(text)
    doc_pref = next(iter(root.iter(_qname("DocumentPreference"))), None)
    if doc_pref is not None:
        extracted.page_width_pt = _float_attr(doc_pref, "PageWidth") or extracted.page_width_pt
        extracted.page_height_pt = _float_attr(doc_pref, "PageHeight") or extracted.page_height_pt
    mp = next(iter(root.iter(_qname("MarginPreference"))), None)
    if mp is not None:
        extracted.margin_top_pt = _float_attr(mp, "Top") or extracted.margin_top_pt
        extracted.margin_bottom_pt = _float_attr(mp, "Bottom") or extracted.margin_bottom_pt
        extracted.margin_left_pt = _float_attr(mp, "Left") or extracted.margin_left_pt
        extracted.margin_right_pt = _float_attr(mp, "Right") or extracted.margin_right_pt


def _parse_designmap_xml(text: bytes, extracted: ExtractedIdml) -> None:
    """The root <Document> element on designmap.xml carries the
    document-wide PageWidth / PageHeight as attributes in no namespace.
    These override any DocumentPreference values that disagree."""
    from lxml import etree
    root = etree.fromstring(text)
    # Document name — sometimes exposed as DocumentPreferences on root
    name = root.get("Name") or root.get("DocumentID")
    if name:
        extracted.document_name = name
    pw = root.get("PageWidth")
    ph = root.get("PageHeight")
    if pw:
        try: extracted.page_width_pt = float(pw)
        except ValueError: pass
    if ph:
        try: extracted.page_height_pt = float(ph)
        except ValueError: pass


def extract_raw(idml_path: Path) -> ExtractedIdml:
    """Open an IDML and pull out every field we know how to read. Returns
    an `ExtractedIdml` dataclass. Raises `ValueError` on a corrupt or
    non-IDML zip; everything else is best-effort and returns partial data."""
    idml_path = Path(idml_path)
    if not zipfile.is_zipfile(idml_path):
        raise ValueError(f"Not a ZIP (and so not an IDML): {idml_path}")

    extracted = ExtractedIdml()

    with zipfile.ZipFile(idml_path) as z:
        names = set(z.namelist())
        # Order matters a little: designmap.xml's document-wide page size
        # should win over the Preferences.xml values if they disagree, so
        # read Preferences first, then overwrite with designmap values.
        for member, parser in (
            ("Resources/Fonts.xml", _parse_fonts_xml),
            ("Resources/Graphic.xml", _parse_graphic_xml),
            ("Resources/Preferences.xml", _parse_preferences_xml),
            ("Resources/Styles.xml", _parse_styles_xml),
            ("designmap.xml", _parse_designmap_xml),
        ):
            if member in names:
                try:
                    parser(z.read(member), extracted)
                except Exception as exc:
                    # Keep going; individual parse failures should not kill
                    # the whole extraction.
                    print(f"warning: failed to parse {member}: {exc}",
                          file=sys.stderr)

    return extracted


# ---------- Mapping to TemplateSpec ----------

def _pt_to_in(pts: Optional[float]) -> Optional[str]:
    if pts is None:
        return None
    return f"{pts / 72.0:.3g}in"


def _pt_as_pt(pts: Optional[float]) -> Optional[str]:
    if pts is None:
        return None
    return f"{pts:g}pt"


def _font_list(primary: Optional[str], *extras: str) -> List[str]:
    """Build a font stack starting with `primary` (if truthy), deduped."""
    out: List[str] = []
    seen = set()
    for f in [primary, *extras]:
        if not f:
            continue
        if f in seen:
            continue
        seen.add(f)
        out.append(f)
    return out


def _pick_style(styles: List[ParagraphStyle], role: str) -> Optional[ParagraphStyle]:
    """Return the first paragraph style matching the given role, or None."""
    for s in styles:
        if s.role == role:
            return s
    return None


def _heading_spec(style: Optional[ParagraphStyle],
                  default_font: str = "display",
                  default_size: str = "13pt",
                  default_alignment: str = "center") -> Dict[str, Any]:
    """Shape a heading spec for h1/h2/h3. Uses the style's values where
    present, falling back to the defaults otherwise."""
    if style is None:
        return {
            "font": default_font,
            "size": default_size,
            "weight": 400,
            "italic": False,
            "alignment": default_alignment,
        }
    italic = bool(style.font_style and "italic" in style.font_style.lower())
    return {
        "font": default_font,       # body / display — left for user
        "size": _pt_as_pt(style.size_pt) or default_size,
        "weight": 700 if (style.font_style and "bold" in style.font_style.lower()) else 400,
        "italic": italic,
        "alignment": style.alignment or default_alignment,
    }


def to_spec(extracted: ExtractedIdml,
            name: Optional[str] = None,
            starter: str = "classic-scholarly") -> Dict[str, Any]:
    """Turn an `ExtractedIdml` into a TemplateSpec dict (confidence
    dropped). Thin wrapper over `to_spec_with_confidence` kept for
    callers that don't care about the confidence dict."""
    spec, _ = to_spec_with_confidence(extracted, name=name, starter=starter)
    return spec


def to_spec_with_confidence(extracted: ExtractedIdml,
                            name: Optional[str] = None,
                            starter: str = "classic-scholarly"
                            ) -> tuple[Dict[str, Any], Dict[str, str]]:
    """`to_spec` plus a parallel flat dict of per-field confidence labels
    (extracted / inferred / default) that the review UI uses to guide
    the editor to what actually changed."""
    import spec_confidence as sc
    conf: Dict[str, str] = {}

    body_style = _pick_style(extracted.paragraph_styles, "body")
    h1_style = _pick_style(extracted.paragraph_styles, "h1")
    h2_style = _pick_style(extracted.paragraph_styles, "h2")
    h3_style = _pick_style(extracted.paragraph_styles, "h3")

    body_font = (body_style.font_family if body_style else None) \
        or (extracted.fonts[0] if extracted.fonts else None)
    display_font = (h1_style.font_family if h1_style else None) or body_font

    spec: Dict[str, Any] = {
        "spec_version": 1,
        "name": name or extracted.document_name or "Imported journal",
        "starter": starter,

        "colors": {
            # Palette: darkest swatch is a good guess for body ink; the
            # rest have no reliable extraction and stay defaulted.
            "ink": sc.mark(conf, "colors.ink",
                           _darkest_or(extracted.colors, None), "#1a1612",
                           inferred=True),
            "ink_soft": sc.mark(conf, "colors.ink_soft", None, "#4a4137"),
            "rule": sc.mark(conf, "colors.rule", None, "#b6a98c"),
            "link": sc.mark(conf, "colors.link", None, "#5a3a1f"),
        },

        "fonts": {
            "body": sc.mark(conf, "fonts.body",
                            _font_list(body_font) if body_font else None,
                            _font_list(body_font, "Georgia") if body_font else ["Georgia"]),
            "display": sc.mark(conf, "fonts.display",
                               _font_list(h1_style.font_family) if h1_style and h1_style.font_family else None,
                               _font_list(display_font, body_font, "Georgia"),
                               inferred=not (h1_style and h1_style.font_family)),
            "dropcap": sc.mark(conf, "fonts.dropcap", None,
                               _font_list(body_font, "Georgia"),
                               inferred=bool(body_font)),
        },

        "page": {
            "paper": sc.mark(conf, "page.paper", None, "us-letter"),
            "width": sc.mark(conf, "page.width",
                             _pt_to_in(extracted.page_width_pt), "6in"),
            "height": sc.mark(conf, "page.height",
                              _pt_to_in(extracted.page_height_pt), "9in"),
            "margin": {
                "top": sc.mark(conf, "page.margin.top",
                               _pt_to_in(extracted.margin_top_pt), "0.85in"),
                "bottom": sc.mark(conf, "page.margin.bottom",
                                  _pt_to_in(extracted.margin_bottom_pt), "0.95in"),
                "left": sc.mark(conf, "page.margin.left",
                                _pt_to_in(extracted.margin_left_pt), "0.75in"),
                "right": sc.mark(conf, "page.margin.right",
                                 _pt_to_in(extracted.margin_right_pt), "0.75in"),
            },
        },

        "body": {
            "size": sc.mark(conf, "body.size",
                            _pt_as_pt(body_style.size_pt) if body_style else None,
                            "10pt"),
            "leading": sc.mark(conf, "body.leading",
                               _leading_em(body_style) if body_style and body_style.leading_pt and body_style.size_pt else None,
                               "0.5em"),
            "spacing": sc.mark(conf, "body.spacing",
                               _leading_em(body_style) if body_style and body_style.leading_pt and body_style.size_pt else None,
                               "0.5em"),
            "first_line_indent": sc.mark(conf, "body.first_line_indent",
                                         _pt_as_pt(body_style.first_line_indent_pt) if body_style else None,
                                         "18pt"),
            "hyphenate": sc.mark(conf, "body.hyphenate", None, False),
        },

        "headings": {
            "h1": _heading_spec_with_conf(h1_style, "display", "13pt", "center",
                                          conf, "headings.h1"),
            "h2": _heading_spec_with_conf(h2_style, "display", "11pt", "center",
                                          conf, "headings.h2"),
            "h3": _heading_spec_with_conf(h3_style, "body", "10pt", "left",
                                          conf, "headings.h3"),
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

    # Add a color field under h3 only if the style actually specified
    # a fill color — the starter template already has an "ink_soft"
    # default baked into the else branch.
    if h3_style and h3_style.fill_color:
        spec["headings"]["h3"]["color"] = "ink_soft"
        sc.set_label(conf, "headings.h3.color", sc.INFERRED)

    return spec, conf


def _heading_spec_with_conf(style: Optional[ParagraphStyle],
                            default_font: str,
                            default_size: str,
                            default_alignment: str,
                            conf: Dict[str, str],
                            key_prefix: str) -> Dict[str, Any]:
    """Heading spec builder that also records per-field confidence.

    If `style` is None, every sub-field is a `default`. Otherwise each
    sub-field is `extracted` when the IDML had a direct value, `default`
    when it didn't (even on a present style, some attributes default up
    the style inheritance chain)."""
    import spec_confidence as sc

    if style is None:
        for sub in ("font", "size", "weight", "italic", "alignment"):
            sc.set_label(conf, f"{key_prefix}.{sub}", sc.DEFAULT)
        return {
            "font": default_font, "size": default_size,
            "weight": 400, "italic": False, "alignment": default_alignment,
        }

    italic = bool(style.font_style and "italic" in style.font_style.lower())
    weight = 700 if (style.font_style and "bold" in style.font_style.lower()) else 400
    size = _pt_as_pt(style.size_pt) or default_size

    sc.set_label(conf, f"{key_prefix}.font", sc.DEFAULT)   # left to user
    sc.mark(conf, f"{key_prefix}.size",
            _pt_as_pt(style.size_pt), default_size)
    sc.mark(conf, f"{key_prefix}.weight",
            weight if style.font_style else None, 400)
    sc.mark(conf, f"{key_prefix}.italic",
            italic if style.font_style else None, False)
    sc.mark(conf, f"{key_prefix}.alignment",
            style.alignment, default_alignment)

    return {
        "font": default_font, "size": size, "weight": weight,
        "italic": italic, "alignment": style.alignment or default_alignment,
    }


def _leading_em(style: Optional[ParagraphStyle]) -> str:
    """Convert InDesign's absolute point leading to the em-based leading
    Typst uses. Leading in InDesign is baseline-to-baseline absolute; Typst's
    `leading` is EXTRA space between lines on top of the baseline, so we
    subtract the body size and divide by body size to get ems."""
    if style is None or style.leading_pt is None or style.size_pt is None:
        return "0.5em"
    extra = style.leading_pt - style.size_pt
    if extra <= 0:
        return "0em"
    ratio = extra / style.size_pt
    return f"{ratio:.2f}em"


def _darkest_or(colors: Dict[str, str], fallback: Optional[str]) -> Optional[str]:
    """Pick the darkest (lowest luma) color in the swatch map; if the map
    is empty, return the fallback (may be None, which the caller uses to
    signal "no evidence, caller supplies the default"). A heuristic for
    body ink — the user verifies in the dialogue."""
    if not colors:
        return fallback
    def luma(hx: str) -> float:
        try:
            r, g, b = int(hx[1:3], 16), int(hx[3:5], 16), int(hx[5:7], 16)
            return 0.2126 * r + 0.7152 * g + 0.0722 * b
        except Exception:
            return 999
    darkest = min(colors.values(), key=luma)
    return darkest


def extract_spec(idml_path: Path, name: Optional[str] = None,
                 starter: str = "classic-scholarly") -> Dict[str, Any]:
    """One-shot: open an IDML, read it, map it to a spec. Convenience
    wrapper for callers that don't need the raw extraction."""
    raw = extract_raw(idml_path)
    return to_spec(raw, name=name, starter=starter)


def extract_spec_with_confidence(
    idml_path: Path, name: Optional[str] = None,
    starter: str = "classic-scholarly",
) -> tuple[Dict[str, Any], Dict[str, str]]:
    """One-shot variant that also returns the per-field confidence dict."""
    raw = extract_raw(idml_path)
    return to_spec_with_confidence(raw, name=name, starter=starter)


def _cli(argv: Optional[List[str]] = None) -> int:
    import yaml

    parser = argparse.ArgumentParser(
        description="Extract a TemplateSpec YAML from an InDesign IDML package.",
    )
    parser.add_argument("idml", type=Path, help="Path to the .idml file.")
    parser.add_argument("--name", help="Override the spec name (default: document name from IDML).")
    parser.add_argument("--starter", default="classic-scholarly",
                        help="Starter directory name to record in the spec (default: classic-scholarly).")
    parser.add_argument("--output", "-o", type=Path,
                        help="Write the spec YAML to this file (default: stdout).")
    args = parser.parse_args(argv)

    try:
        spec = extract_spec(args.idml, name=args.name, starter=args.starter)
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
