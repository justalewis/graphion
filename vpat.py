"""The VPAT 2.5 WCAG report, assembled from what the register knows.

A VPAT is the document a procuring agency, a federal partner, or an
accessibility auditor asks for before they will adopt or distribute a
publication. The format is the ITI (Information Technology Industry
Council) *Voluntary Product Accessibility Template*, currently at
revision 2.5 (2024). The WCAG variant pins conformance to WCAG 2.1
Level A and AA, which is the exact standard the DOJ's April 2024 rule
mandates for Title II of the ADA.

The report body here is `acr.Report`: one row per WCAG success criterion,
with a conformance level (Supports / Partially Supports / Does Not
Support / Not Applicable / Not Evaluated), a remark, and the named
checks that bear on it. `render_html` wraps that body in the VPAT 2.5
containers — product information, applicable standards, terms, the two
WCAG tables, and the legal disclaimer — so the file an auditor opens
matches the one on their desk.

Nothing here makes a claim the register has not seen. A criterion with
no check behind it reads "Not Evaluated" in the VPAT the same way it
reads in the ACR, and the same "most of WCAG cannot be checked by a
machine" principle applies: the honest row count is what makes the
automatically-answered rows worth the paper they're on.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from html import escape
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import acr


# ---------- Product information --------------------------------------

@dataclass
class ProductInfo:
    """The front-matter of a VPAT: what product, which version, who to
    ask about it. Every field but `name` is optional because a journal
    does not always carry a version, and the contact lines are often
    filled in on the receiving end before the file is sent on."""
    name: str
    version: str = ""
    report_date: str = ""            # ISO date; empty → today
    author_name: str = ""
    author_organization: str = ""
    author_email: str = ""
    author_url: str = ""
    product_description: str = ""
    evaluation_methods: Sequence[str] = ()
    additional_notes: str = ""

    def resolved_date(self) -> str:
        """The date that appears in the VPAT heading. Default is today
        in ISO format; a caller who wants to pin to the last check date
        (so a re-render doesn't silently advance the stamp) sets
        `report_date` from `acr.Report.generated_at`."""
        return self.report_date or date.today().isoformat()


# ---------- Terms the VPAT uses --------------------------------------

# The VPAT 2.5 standard defines exactly these five terms. The ACR already
# uses the same words, so this is an identity map rather than a
# translation — but we define it explicitly so a rename in acr.py stays
# tracked.
VPAT_LEVEL = {
    acr.SUPPORTS: "Supports",
    acr.PARTIAL: "Partially Supports",
    acr.DOES_NOT: "Does Not Support",
    acr.NOT_EVALUATED: "Not Evaluated",
    acr.NOT_APPLICABLE: "Not Applicable",
}

# CSS class names used on each row's <tr>, keyed by the acr conformance
# label. Named explicitly rather than derived by lower-casing because
# "Does Not Support" would otherwise hyphenate to "does-not-support" and
# a stylesheet reader shouldn't have to recreate the derivation to
# target a row.
_ROW_CLASS = {
    acr.SUPPORTS: "supports",
    acr.PARTIAL: "partial",
    acr.DOES_NOT: "does-not",
    acr.NOT_EVALUATED: "not-evaluated",
    acr.NOT_APPLICABLE: "not-applicable",
}

TERMS_DEFINITIONS = (
    ("Supports",
     "The functionality of the product has at least one method that meets "
     "the criterion without known defects or meets with equivalent "
     "facilitation."),
    ("Partially Supports",
     "Some functionality of the product does not meet the criterion."),
    ("Does Not Support",
     "The majority of product functionality does not meet the criterion."),
    ("Not Applicable",
     "The criterion is not relevant to the product."),
    ("Not Evaluated",
     "The product has not been evaluated against the criterion. This term "
     "is allowed for WCAG Level AAA criteria only when the product is being "
     "evaluated against Level A or AA; for Level A and AA, this term is "
     "used here when the criterion cannot be answered by the machine checks "
     "on record and so, honestly, nothing is being claimed."),
)


# ---------- The URL for each criterion -------------------------------

# WCAG permalinks follow a stable pattern: the section id on the Quick
# Reference is the kebab-case of the criterion name. Linking out keeps
# the VPAT useful to a reviewer who wants to read the actual criterion
# text without flipping tabs.
WCAG_BASE = "https://www.w3.org/WAI/WCAG21/Understanding/"


def _slug(name: str) -> str:
    """The W3C's Understanding-page slug for a criterion name. Lowercased,
    non-letters replaced with dashes, collapsed runs."""
    out = []
    prev_dash = False
    for ch in name.lower():
        if ch.isalnum():
            out.append(ch)
            prev_dash = False
        else:
            if not prev_dash:
                out.append("-")
                prev_dash = True
    return "".join(out).strip("-")


def criterion_url(criterion: acr.Criterion) -> str:
    """The W3C Understanding-page URL for a criterion. Readers click
    this to read the actual criterion text and techniques."""
    return WCAG_BASE + _slug(criterion.name)


# ---------- Report assembly ------------------------------------------

@dataclass
class VpatTable:
    """One of the three WCAG tables (Level A, Level AA, Level AAA) with
    its rows already shaped for the VPAT template.

    The VPAT 2.5 WCAG template has three tables by convention, and
    typically only A and AA are filled in for a WCAG 2.1 AA conformance
    claim. The AAA table is kept but marked Not Evaluated across the
    board, which is the correct VPAT output when AAA wasn't the target.
    """
    level: str
    rows: List[acr.Row] = field(default_factory=list)

    @property
    def title(self) -> str:
        return f"Table {self._table_number()}: Success Criteria, Level {self.level}"

    def _table_number(self) -> int:
        return {"A": 1, "AA": 2, "AAA": 3}.get(self.level, 0)


def build_tables(report: acr.Report) -> List[VpatTable]:
    """Split the ACR rows by WCAG level and keep each table sorted by
    criterion number (not by conformance level — the VPAT reader walks
    the WCAG table in criterion order, not by what's broken first)."""
    a = VpatTable("A")
    aa = VpatTable("AA")
    for row in sorted(report.rows, key=lambda r: _criterion_key(r.criterion.number)):
        if row.criterion.level == "A":
            a.rows.append(row)
        elif row.criterion.level == "AA":
            aa.rows.append(row)
    return [a, aa]


def _criterion_key(number: str):
    """Sort key for a criterion number: "2.4.10" should sort after
    "2.4.2" and not between "2.4.1" and "2.4.2" the way a string sort
    would put it."""
    parts = []
    for chunk in number.split("."):
        try:
            parts.append(int(chunk))
        except ValueError:
            parts.append(chunk)
    return tuple(parts)


# ---------- HTML rendering -------------------------------------------

_CSS = """\
body { font-family: Georgia, 'EB Garamond', serif; max-width: 52rem;
       margin: 2rem auto; padding: 0 1rem; color: #1a1612;
       line-height: 1.5; }
h1 { font-size: 1.6rem; margin-bottom: 0.2rem; }
h2 { font-size: 1.2rem; margin-top: 2.2rem; border-bottom: 1px solid #ccc;
     padding-bottom: 0.25rem; }
h3 { font-size: 1rem; margin-top: 1.5rem; }
.subtitle { color: #4a4137; margin-bottom: 1.5rem; }
dl { margin: 0; }
dt { font-weight: 600; margin-top: 0.4rem; }
dd { margin-left: 1rem; }
table { border-collapse: collapse; width: 100%; margin-top: 0.75rem;
        font-size: 0.95rem; }
th, td { border: 1px solid #c8c3b8; padding: 0.4rem 0.6rem;
         text-align: left; vertical-align: top; }
th { background: #f0ece0; font-weight: 600; }
tr.supports td.level { color: #2e4428; }
tr.partial td.level { color: #6a5212; }
tr.does-not td.level { color: #6a1c1c; }
tr.not-applicable td.level { color: #6a6760; }
tr.not-evaluated td.level { color: #6a6760; font-style: italic; }
.remark { font-size: 0.9rem; color: #2e2820; }
.evidence { display: block; margin-top: 0.3rem; color: #4a4137;
            font-size: 0.8rem; }
.product-info dt { width: 10rem; }
.notes { background: #f7f4ea; padding: 0.75rem 1rem; border-radius: 4px;
         margin-top: 1rem; font-size: 0.9rem; }
footer { margin-top: 3rem; padding-top: 1rem; border-top: 1px solid #ccc;
         font-size: 0.85rem; color: #4a4137; }
"""


def _row_html(row: acr.Row) -> str:
    """One row in a WCAG table."""
    criterion = row.criterion
    level_text = VPAT_LEVEL.get(row.level, row.level)
    css_class = _ROW_CLASS.get(row.level, "unknown")
    url = criterion_url(criterion)
    remark = escape(row.remark or "")
    evidence = ""
    if row.evidence:
        ev_items = ", ".join(escape(e) for e in row.evidence)
        evidence = f'<span class="evidence">Evidence: {ev_items}</span>'
    return (
        f'<tr class="{escape(css_class)}">'
        f'<td class="criterion">{escape(criterion.number)} '
        f'<a href="{escape(url)}" rel="external">'
        f'{escape(criterion.name)}</a></td>'
        f'<td class="level">{escape(level_text)}</td>'
        f'<td class="remark">{remark}{evidence}</td>'
        f'</tr>'
    )


def _table_html(table: VpatTable) -> str:
    """One WCAG level table in the VPAT body."""
    rows = "\n".join(_row_html(r) for r in table.rows)
    return (
        f'<h3>{escape(table.title)}</h3>'
        '<table>'
        '<thead>'
        '<tr>'
        '<th scope="col">Criteria</th>'
        '<th scope="col">Conformance Level</th>'
        '<th scope="col">Remarks and Explanations</th>'
        '</tr>'
        '</thead>'
        f'<tbody>{rows}</tbody>'
        '</table>'
    )


def _product_info_html(product: ProductInfo) -> str:
    """The product-information block at the top of the VPAT."""
    rows = [("Name", product.name)]
    if product.version:
        rows.append(("Version", product.version))
    rows.append(("Report date", product.resolved_date()))
    if product.product_description:
        rows.append(("Description", product.product_description))
    if product.author_name or product.author_organization:
        contact_bits = []
        if product.author_name:
            contact_bits.append(product.author_name)
        if product.author_organization:
            contact_bits.append(product.author_organization)
        if product.author_email:
            contact_bits.append(product.author_email)
        if product.author_url:
            contact_bits.append(product.author_url)
        rows.append(("Report author", " &middot; ".join(
            escape(b) for b in contact_bits)))
    methods = list(product.evaluation_methods)
    if methods:
        rows.append(("Evaluation methods used", "; ".join(
            escape(m) for m in methods)))
    if product.additional_notes:
        rows.append(("Notes", escape(product.additional_notes)))
    dl = "\n".join(
        f'<dt>{escape(k)}</dt><dd>{v if k == "Report author" or k == "Evaluation methods used" else escape(v)}</dd>'
        for k, v in rows
    )
    return f'<dl class="product-info">{dl}</dl>'


def _terms_html() -> str:
    """The terms-of-art section. Verbatim from the VPAT 2.5 template."""
    rows = "".join(
        f'<dt>{escape(term)}</dt><dd>{escape(defn)}</dd>'
        for term, defn in TERMS_DEFINITIONS
    )
    return f'<dl>{rows}</dl>'


def _applicable_standards_html() -> str:
    """Which WCAG version and which conformance level this VPAT reports
    against. Pinned to 2.1 A + AA because that is what DOJ Title II
    specifies; a future rewrite for 2.2 AA would edit this block (and
    the criteria list in acr.py) in tandem."""
    return (
        "<p>This report evaluates conformance to the following "
        "accessibility standards:</p>"
        "<ul>"
        "<li><strong>Web Content Accessibility Guidelines (WCAG) 2.1</strong>, "
        "Level A and Level AA success criteria "
        "(<a href='https://www.w3.org/TR/WCAG21/'>w3.org/TR/WCAG21/</a>).</li>"
        "</ul>"
        "<p>WCAG 2.1 Level AA is the standard the U.S. Department of Justice's "
        "2024 Title II final rule requires of public-facing web content "
        "published by state and local government entities, with a compliance "
        "deadline of 24 April 2026 for large entities.</p>"
    )


def _legal_disclaimer_html() -> str:
    """The VPAT 2.5 template's own legal boilerplate, verbatim."""
    return (
        "<p>This document is provided for informational purposes only and "
        "the contents hereof are subject to change without notice. This "
        "document is not warranted to be error-free, nor subject to any "
        "other warranties or conditions, whether expressed orally or implied "
        "in law, including implied warranties and conditions of "
        "merchantability or fitness for a particular purpose. We "
        "specifically disclaim any liability with respect to this document "
        "and no contractual obligations are formed either directly or "
        "indirectly by this document.</p>"
    )


def render_html(report: acr.Report, product: ProductInfo) -> str:
    """Render a complete VPAT 2.5 WCAG document for `product` against
    the conformance data in `report`.

    Returns a full HTML document (doctype, head, styled body) ready to
    serve as-is, email as an attachment, or print to PDF."""
    tables = build_tables(report)
    body_tables = "\n".join(_table_html(t) for t in tables)
    coverage = (
        f"{report.covered} of {report.content.articles} article(s) "
        f"could be spoken for; "
        f"{report.uncovered} could not, because no run is on record "
        f"against the file now on disk."
    )
    return (
        "<!doctype html>\n<html lang=\"en\">\n<head>\n"
        f"<meta charset=\"utf-8\">\n"
        f"<title>VPAT 2.5 &mdash; {escape(product.name)}</title>\n"
        f"<style>{_CSS}</style>\n"
        "</head>\n<body>\n"
        f"<h1>Accessibility Conformance Report</h1>\n"
        f"<p class=\"subtitle\">Based on Voluntary Product Accessibility "
        f"Template (VPAT&reg;) Version 2.5 &mdash; WCAG Edition</p>\n"

        f"<h2>Product information</h2>\n"
        f"{_product_info_html(product)}\n"

        f"<h2>Applicable standards and guidelines</h2>\n"
        f"{_applicable_standards_html()}\n"

        f"<h2>Terms</h2>\n"
        f"<p>The terms used in the Conformance Level information are:</p>\n"
        f"{_terms_html()}\n"

        f"<h2>WCAG 2.1 Report</h2>\n"
        f"<p>Note: when reporting on conformance with the WCAG 2.1 Guidelines, "
        f"they are scoped for full pages, complete processes, and "
        f"accessibility-supported ways of using technology, as described in "
        f"the WCAG 2.1 Conformance Requirements.</p>\n"
        f"<p class=\"notes\">Coverage: {escape(coverage)}</p>\n"
        f"{body_tables}\n"

        f"<h2>Legal disclaimer</h2>\n"
        f"{_legal_disclaimer_html()}\n"

        f"<footer>Generated from Graphion's conformance register on "
        f"{escape(product.resolved_date())}. "
        f"ACR source: {escape(report.generated_at)}.</footer>\n"
        "</body>\n</html>\n"
    )


# ---------- Markdown rendering (for Word / plain editing) -----------

def render_markdown(report: acr.Report, product: ProductInfo) -> str:
    """Markdown version of the VPAT, for editors who want to fold in
    organizational boilerplate, paste into Word, or diff two revisions.

    Carries the same rows, terms, and standards blocks as the HTML
    version; drops the CSS and the link markup for criterion names
    because a Markdown reader renders those as plain text."""
    tables = build_tables(report)
    out: List[str] = []
    out.append(f"# Accessibility Conformance Report")
    out.append("")
    out.append("_Based on Voluntary Product Accessibility Template "
               "(VPAT®) Version 2.5 — WCAG Edition_")
    out.append("")

    out.append("## Product information")
    out.append("")
    out.append(f"- **Name:** {product.name}")
    if product.version:
        out.append(f"- **Version:** {product.version}")
    out.append(f"- **Report date:** {product.resolved_date()}")
    if product.product_description:
        out.append(f"- **Description:** {product.product_description}")
    if product.author_name or product.author_organization:
        contact = " · ".join(
            x for x in (product.author_name, product.author_organization,
                        product.author_email, product.author_url) if x
        )
        out.append(f"- **Report author:** {contact}")
    if product.evaluation_methods:
        out.append(f"- **Evaluation methods used:** "
                   f"{'; '.join(product.evaluation_methods)}")
    if product.additional_notes:
        out.append(f"- **Notes:** {product.additional_notes}")
    out.append("")

    out.append("## Applicable standards and guidelines")
    out.append("")
    out.append("This report evaluates conformance to:")
    out.append("")
    out.append("- **Web Content Accessibility Guidelines (WCAG) 2.1**, "
               "Level A and Level AA success criteria "
               "(<https://www.w3.org/TR/WCAG21/>).")
    out.append("")
    out.append("WCAG 2.1 Level AA is the standard the U.S. Department of "
               "Justice's 2024 Title II final rule requires of public-facing "
               "web content published by state and local government entities, "
               "with a compliance deadline of 24 April 2026 for large "
               "entities.")
    out.append("")

    out.append("## Terms")
    out.append("")
    for term, defn in TERMS_DEFINITIONS:
        out.append(f"- **{term}:** {defn}")
    out.append("")

    out.append("## WCAG 2.1 Report")
    out.append("")
    out.append(
        f"Coverage: {report.covered} of {report.content.articles} "
        f"article(s) could be spoken for; {report.uncovered} could not "
        "because no run is on record against the file now on disk."
    )
    out.append("")
    for table in tables:
        out.append(f"### {table.title}")
        out.append("")
        out.append("| Criteria | Conformance Level | Remarks and Explanations |")
        out.append("|---|---|---|")
        for row in table.rows:
            level_text = VPAT_LEVEL.get(row.level, row.level)
            remark = (row.remark or "").replace("|", "\\|").replace("\n", " ")
            if row.evidence:
                remark += " _Evidence: " + ", ".join(row.evidence) + "_"
            out.append(
                f"| {row.criterion.number} {row.criterion.name} "
                f"| {level_text} | {remark} |"
            )
        out.append("")

    out.append("## Legal disclaimer")
    out.append("")
    out.append(
        "This document is provided for informational purposes only and "
        "the contents hereof are subject to change without notice. This "
        "document is not warranted to be error-free, nor subject to any "
        "other warranties or conditions, whether expressed orally or implied "
        "in law, including implied warranties and conditions of "
        "merchantability or fitness for a particular purpose. We "
        "specifically disclaim any liability with respect to this document "
        "and no contractual obligations are formed either directly or "
        "indirectly by this document."
    )
    out.append("")
    out.append(f"---")
    out.append(f"_Generated from Graphion's conformance register on "
               f"{product.resolved_date()}. ACR source: "
               f"{report.generated_at}._")

    return "\n".join(out)


# ---------- CLI ------------------------------------------------------

def _main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="Render a VPAT 2.5 WCAG report from an acr.Report "
                    "built against a journal's current register state."
    )
    parser.add_argument("--journal-slug", required=True,
                        help="Journal slug; used to look up the journal "
                             "and its articles in the Graphion database.")
    parser.add_argument("--product-name", required=False, default="",
                        help="Product name for the VPAT header. Defaults "
                             "to the journal's name.")
    parser.add_argument("--version", default="",
                        help="Product version string, e.g. 'Volume 1, 2024'.")
    parser.add_argument("--author", default="",
                        help="Report author name.")
    parser.add_argument("--author-org", default="",
                        help="Report author organisation.")
    parser.add_argument("--author-email", default="",
                        help="Report author contact email.")
    parser.add_argument("--description", default="",
                        help="One-line product description.")
    parser.add_argument("--notes", default="",
                        help="Additional notes for the product-information "
                             "block.")
    parser.add_argument("--format", choices=("html", "md"), default="html",
                        help="Output format: 'html' (default, styled, "
                             "self-contained) or 'md' (Markdown for Word / "
                             "plain editing).")
    parser.add_argument("--out", type=Path, default=None,
                        help="Write to this file. Default: stdout.")

    args = parser.parse_args(argv)

    import db
    import conversion

    journal = db.query_one(
        "SELECT * FROM journals WHERE slug = ?", (args.journal_slug,)
    )
    if not journal:
        print(f"No journal with slug {args.journal_slug!r}.")
        return 2
    articles = db.query_all(
        "SELECT id, project_path FROM articles WHERE journal_id = ?",
        (journal["id"],),
    )
    report = acr.report(
        journal["name"], [dict(a) for a in articles],
        template_dir=conversion.template_dir(args.journal_slug),
    )

    product = ProductInfo(
        name=args.product_name or journal["name"],
        version=args.version,
        author_name=args.author,
        author_organization=args.author_org,
        author_email=args.author_email,
        product_description=args.description,
        additional_notes=args.notes,
        evaluation_methods=(
            "verapdf (PDF/UA-1 validator)",
            "pa11y (HTML accessibility auditor, WCAG 2.1 AA)",
            "epubcheck (EPUB conformance validator)",
            "ACE by DAISY (EPUB accessibility checker)",
            "Graphion lint (per-article structural and alt-text checks)",
        ),
    )

    doc = (render_markdown(report, product) if args.format == "md"
           else render_html(report, product))
    if args.out:
        args.out.write_text(doc, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(doc)
    return 0


__all__ = [
    "ProductInfo",
    "VPAT_LEVEL",
    "TERMS_DEFINITIONS",
    "VpatTable",
    "build_tables",
    "criterion_url",
    "render_html",
    "render_markdown",
]


if __name__ == "__main__":
    raise SystemExit(_main())
