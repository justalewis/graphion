"""Convert GROBID's TEI output to a (front-matter, body) pair ready to
write as article-raw.md.

GROBID's TEI shape is predictable enough to walk directly with lxml.
The document splits into:
  * <teiHeader>           — metadata: title, authors, abstract
  * <text>/<body>         — content: sections, paragraphs, figures
  * <text>/<back>/<listBibl> — references

What we extract, and where it lands:

  <titleStmt>/<title>          → YAML title:
  <author>/<persName>          → YAML author: list (with affiliation)
  <abstract>                   → YAML abstract:
  <body>/<div>/<head @n>       → # / ## / ### headings (level from @n)
  <body>/<div>/<p>             → paragraphs (with light inline markup)
  <body>/<figure>              → either a cropped PNG + caption, or a
                                 caption-only placeholder paragraph —
                                 see `extract_figures` below.
  <listBibl>/<biblStruct>      → formatted MLA-ish Works Cited entry

What this deliberately skips:

  * Formulas. GROBID can emit MathML but the downstream Typst
    template doesn't render it today. Rendered as literal text.
  * Footnotes. GROBID carries them in <note> elements; left to a
    follow-up because their position in the body is lossy.

Figure images used to be skipped. They are extracted now when the
caller passes an `extract_figures` callback to `convert`: that callback
is invoked once per `<figure>` and returns the relative path of a
cropped PNG, which this module then splices into the Markdown as a
real image reference. When no callback is passed the module keeps its
old caption-only placeholder behaviour, so it stays usable standalone.

The output intentionally mirrors what the DOCX path produces, so the
Stage 2 cleanups run unchanged.
"""
from __future__ import annotations

from typing import Callable, List, Optional, Tuple


TEI_NS = "http://www.tei-c.org/ns/1.0"
_NS = {"t": TEI_NS}


def _q(tag: str) -> str:
    return f"{{{TEI_NS}}}{tag}"


def _inline_text(el) -> str:
    """Flatten an element's text while preserving the small set of inline
    markup we care about: italic, bold, and bibliographic refs.

    Everything else collapses to plain text. That is deliberate: the
    downstream editor is where fine-grained formatting belongs.
    """
    from lxml import etree

    parts: List[str] = []
    if el.text:
        parts.append(el.text)
    for child in el:
        tag = etree.QName(child).localname
        inner = _inline_text(child)
        rend = (child.get("rend") or "").lower()
        if tag == "ref" and (child.get("type") or "") == "bibr":
            # GROBID uses the attached target to tie a citation to a
            # <biblStruct>. Render as inline text; the Works Cited block
            # carries the full entry.
            parts.append(inner or (child.text or "") or "")
        elif tag == "hi" and rend in ("italic", "i"):
            parts.append(f"*{inner}*" if inner else "")
        elif tag == "hi" and rend in ("bold", "b"):
            parts.append(f"**{inner}**" if inner else "")
        else:
            parts.append(inner)
        if child.tail:
            parts.append(child.tail)
    return "".join(parts)


def _authors_from_bibl(bibl_struct) -> List[dict]:
    """Walk <author> elements under a <biblStruct>. Returns a list of
    {name, affiliation?} dicts in document order."""
    out: List[dict] = []
    for a in bibl_struct.findall(_q("author")):
        persname = a.find(_q("persName"))
        if persname is None:
            continue
        fore = " ".join((f.text or "").strip()
                        for f in persname.findall(_q("forename"))
                        if (f.text or "").strip())
        sur = " ".join((s.text or "").strip()
                       for s in persname.findall(_q("surname"))
                       if (s.text or "").strip())
        name = f"{fore} {sur}".strip()
        if not name:
            continue
        rec: dict = {"name": name}
        aff = a.find(_q("affiliation"))
        if aff is not None:
            org = aff.find(f".//{_q('orgName')}")
            if org is not None and (org.text or "").strip():
                rec["affiliation"] = (org.text or "").strip()
        out.append(rec)
    return out


def _heading_level(head) -> int:
    """Map GROBID's hierarchical `n="1.2.3"` attribute to a markdown heading
    level, capped at 4 so nothing exceeds the template's rendered depth."""
    n = (head.get("n") or "1").strip()
    depth = len([p for p in n.split(".") if p])
    return max(1, min(depth or 1, 4))


def _format_reference(bibl) -> str:
    """One <biblStruct> → one MLA-ish single-line entry.

    MLA is not round-trippable from GROBID's output — GROBID gives us
    author / title / container / date / page range and we assemble a
    plausible reference line. The editor's job is to sanity-check against
    the original PDF. This is "good enough to copy-edit from," not
    "ready to publish as."
    """
    bits: List[str] = []

    authors = _authors_from_bibl(bibl)
    if authors:
        names = []
        for i, a in enumerate(authors):
            parts = a["name"].rsplit(" ", 1)
            if i == 0 and len(parts) == 2:
                names.append(f"{parts[1]}, {parts[0]}")
            else:
                names.append(a["name"])
        if len(names) == 1:
            bits.append(names[0] + ".")
        elif len(names) == 2:
            bits.append(f"{names[0]}, and {names[1]}.")
        else:
            bits.append(", ".join(names[:-1]) + f", and {names[-1]}.")

    # GROBID emits analytic (article) title AND monogr (container) title
    # for a journal article; only monogr for a book. Pick per shape.
    analytic_title = bibl.find(f"{_q('analytic')}/{_q('title')}")
    monogr_title = bibl.find(f"{_q('monogr')}/{_q('title')}[@level='j']") \
        or bibl.find(f"{_q('monogr')}/{_q('title')}[@level='m']") \
        or bibl.find(f"{_q('monogr')}/{_q('title')}")

    if analytic_title is not None and (analytic_title.text or "").strip():
        bits.append(f'"{(analytic_title.text or "").strip()}."')
    if monogr_title is not None and (monogr_title.text or "").strip():
        bits.append(f"*{(monogr_title.text or '').strip()}*,")

    # Volume / issue / date / pages — any present, in that order.
    imprint = bibl.find(f"{_q('monogr')}/{_q('imprint')}")
    if imprint is not None:
        vol = imprint.find(f"{_q('biblScope')}[@unit='volume']")
        if vol is not None and (vol.text or "").strip():
            bits.append(f"vol. {(vol.text or '').strip()},")
        issue = imprint.find(f"{_q('biblScope')}[@unit='issue']")
        if issue is not None and (issue.text or "").strip():
            bits.append(f"no. {(issue.text or '').strip()},")
        date = imprint.find(_q("date"))
        if date is not None:
            year = (date.get("when") or date.text or "")[:4]
            if year:
                bits.append(f"{year},")
        pages = imprint.find(f"{_q('biblScope')}[@unit='page']")
        if pages is not None:
            frm = pages.get("from"); to = pages.get("to")
            if frm and to:
                bits.append(f"pp. {frm}–{to}.")
            elif (pages.text or "").strip():
                bits.append(f"pp. {(pages.text or '').strip()}.")

    # Publisher for books.
    pub = bibl.find(f"{_q('monogr')}/{_q('imprint')}/{_q('publisher')}")
    if pub is not None and (pub.text or "").strip():
        bits.append(f"{(pub.text or '').strip()}.")

    entry = " ".join(b for b in bits if b).strip()
    # Collapse the common "…, ," slipup when a field was empty.
    while ", ," in entry:
        entry = entry.replace(", ,", ",")
    return entry.rstrip(",") + ("" if entry.endswith(".") else ".")


#: Callback type: given a <figure> element and its 1-indexed order in
#: the document, return the relative asset path of a written PNG, or
#: None to signal "could not extract this one; fall back to placeholder."
FigureExtractor = Callable[[object, int], Optional[str]]


def _figure_markdown(fig, caption_text: str, image_rel: Optional[str], number: int) -> str:
    """Render one <figure>'s Markdown line.

    With an image path → `![caption](path){#fig:N}` so `figures-filter.lua`
    can auto-number and cross-reference it. Without one → the legacy
    italic-placeholder form, so a standalone caller still gets readable
    output.

    The identifier prefix is `fig:` because that is what the downstream
    Lua filter keys off; the integer after it is just a per-document
    unique disambiguator — the Lua filter re-numbers on registration
    order, which is document order, which is also this order.
    """
    cap = (caption_text or "").strip()
    if image_rel:
        # Pipe `|` would open an attribute list without braces; we use
        # the `{#fig:N}` form unconditionally so the filter picks it up.
        return f"![{cap}]({image_rel}){{#fig:{number}}}"
    if cap:
        return f"*Figure caption (image not extracted): {cap}*"
    return ""


def convert(
    tei_xml: str,
    extract_figures: Optional[FigureExtractor] = None,
) -> Tuple[dict, str]:
    """Parse a GROBID TEI string → (front_matter dict, body markdown str).

    front_matter is a dict suitable to `yaml.safe_dump` as the YAML block
    at the top of article-raw.md. body is plain markdown; headings use
    ATX form so it matches what the DOCX path produces.

    `extract_figures`, when passed, is called once for each <figure> in
    document order with `(figure_element, figure_number)`. It returns a
    relative image path to splice into the Markdown, or None to fall
    back to the caption-only placeholder for that figure. When no
    callback is passed every figure gets the placeholder — this keeps
    the module usable without a PDF alongside.
    """
    from lxml import etree

    root = etree.fromstring(
        tei_xml.encode("utf-8") if isinstance(tei_xml, str) else tei_xml
    )

    fm: dict = {}

    # Title
    title = root.find(f".//{_q('fileDesc')}/{_q('titleStmt')}/{_q('title')}")
    if title is not None and (title.text or "").strip():
        fm["title"] = (title.text or "").strip()

    # Authors (from the analytic biblStruct, which GROBID reserves for
    # the article's own metadata, not for the references)
    bibl = root.find(f".//{_q('sourceDesc')}/{_q('biblStruct')}")
    if bibl is not None:
        header_authors = _authors_from_bibl(bibl)
        if header_authors:
            fm["author"] = header_authors

    # Abstract
    abstract_el = root.find(f".//{_q('profileDesc')}/{_q('abstract')}")
    if abstract_el is not None:
        paras = [
            _inline_text(p).strip()
            for p in abstract_el.findall(_q("p"))
            if _inline_text(p).strip()
        ]
        if paras:
            fm["abstract"] = "\n\n".join(paras)

    # Body
    body_lines: List[str] = []
    figure_counter = 0
    body = root.find(f".//{_q('text')}/{_q('body')}")
    if body is not None:
        # GROBID nests sections as <div> siblings under <body>, each with
        # a <head> and 1..n <p>. Sub-sections are represented by @n
        # (e.g. "1", "1.1") rather than nesting.
        for div in body.findall(_q("div")):
            head = div.find(_q("head"))
            if head is not None and (head.text or "").strip():
                hashes = "#" * _heading_level(head)
                body_lines.append(f"{hashes} {(head.text or '').strip()}")
            for p in div.findall(_q("p")):
                txt = _inline_text(p).strip()
                if txt:
                    body_lines.append(txt)
            # Figures. Each gets a doc-wide 1-indexed number so the
            # cropped PNG is named consistently with the Markdown
            # reference the Lua filter later numbers.
            for fig in div.findall(_q("figure")):
                figure_counter += 1
                # `figDesc` is GROBID's preferred caption element; `head`
                # is the fallback. lxml makes element truth-testing a
                # FutureWarning (an empty-child element reads as falsy
                # today, always-True tomorrow), so the fallback is
                # explicit rather than a short-circuit `or`.
                cap = fig.find(_q("figDesc"))
                if cap is None:
                    cap = fig.find(_q("head"))
                caption_text = _inline_text(cap) if cap is not None else ""
                image_rel: Optional[str] = None
                if extract_figures is not None:
                    try:
                        image_rel = extract_figures(fig, figure_counter)
                    except Exception:
                        image_rel = None
                line = _figure_markdown(fig, caption_text, image_rel,
                                        figure_counter)
                if line:
                    body_lines.append(line)

    # References
    ref_lines: List[str] = []
    for ref in root.findall(f".//{_q('listBibl')}/{_q('biblStruct')}"):
        line = _format_reference(ref)
        if line:
            ref_lines.append(line)
    if ref_lines:
        body_lines.append("# Works Cited")
        body_lines.extend(ref_lines)

    return fm, "\n\n".join(body_lines) + ("\n" if body_lines else "")


__all__ = ["convert"]
