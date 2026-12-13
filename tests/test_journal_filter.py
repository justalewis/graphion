"""Regressions in the Writing Spaces Lua filter, and the routes that serve
the second galley.

The filter's work only shows up once Pandoc has run, so these tests shell
out to it and skip where it is missing; the rest of the suite stays
Pandoc-free on purpose.
"""
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

REPO = Path(__file__).resolve().parents[1]
FILTER = REPO / "content" / "journals" / "writing-spaces" / "template" / "journal-filter.lua"

pandoc = shutil.which("pandoc")
needs_pandoc = pytest.mark.skipif(pandoc is None, reason="Pandoc is not on PATH")


TEMPLATE = FILTER.with_name("article.html.j2")


def _render(md: str) -> str:
    """Render through the real template, because metadata only reaches the
    output that way: without it Pandoc emits the body alone and the licence
    URL this is about never appears."""
    out = subprocess.run(
        [pandoc, "-f", "markdown+yaml_metadata_block", "-t", "html5",
         "--standalone", f"--template={TEMPLATE}", f"--lua-filter={FILTER}"],
        input=md, capture_output=True, text=True, encoding="utf-8", check=True,
    )
    return out.stdout


DOC = textwrap.dedent("""\
    ---
    title: A Chapter
    license-url: https://creativecommons.org/licenses/by-nc-nd/4.0/
    ---

    # First Section

    Body text citing <https://www.jstor.org/stable/a-very-long-identifier-here>.
    """)


@needs_pandoc
def test_metadata_urls_are_not_given_break_points():
    """The filter inserts soft break points into long URLs so a Works Cited
    entry cannot run off the measure. Walking the whole document applied
    that to metadata as well, and the licence URL reached its href as
    "https:/<wbr>/<wbr>creativecommons<wbr>.org/...", which no longer
    resolves."""
    html = _render(DOC)
    assert "licenses/by-nc-nd/4.0/" in html
    meta_line = [l for l in html.splitlines() if "creativecommons.org" in l]
    assert meta_line, "licence URL did not reach the output"
    assert all("<wbr>" not in l for l in meta_line), meta_line


@needs_pandoc
def test_body_urls_still_get_break_points():
    """The guard that matters: fixing the metadata must not stop the body
    URLs breaking, which is what the filter is for."""
    html = _render(DOC)
    body = html[html.find("First Section"):]
    assert "<wbr>" in body


@needs_pandoc
def test_body_headings_are_demoted_so_the_title_keeps_the_only_h1():
    """"# First Section" in the Markdown is an h1 by default, which leaves a
    chapter with a dozen of them and no document heading."""
    html = _render(DOC)
    assert html.count("<h1") == 1, "the title should be the only h1"
    assert "First Section" in html
    assert "<h2" in html, "the body heading should have been demoted"


# ---------- routes ----------


def test_the_teacher_galley_has_routes_to_serve_it():
    """A galley nothing can serve is a galley nobody gets."""
    import app as app_module

    flask_app = app_module.create_app()
    rules = {r.endpoint: str(r) for r in flask_app.url_map.iter_rules()}
    assert "serve_teacher_pdf" in rules
    assert "serve_teacher_html" in rules
    assert rules["serve_teacher_pdf"].endswith("teacher-resources.pdf")
    assert rules["serve_teacher_html"].endswith("teacher-resources.html")


# ---------- the Typst path: the printed series' own conventions ----------


def _typst(md: str, design: str = "ws5", part: str = "chapter") -> str:
    out = subprocess.run(
        [pandoc, "-f", "markdown+yaml_metadata_block", "-t", "typst",
         f"--lua-filter={FILTER}", f"--metadata=design:{design}",
         f"--metadata=graphion-part:{part}"],
        input=md, capture_output=True, text=True, encoding="utf-8", check=True,
    )
    return out.stdout


NOTES = textwrap.dedent("""\
    ---
    title: A Chapter
    ---

    Opening words.[^licence] More text with a point.[^1]

    # Works Cited

    Author. *Book*. Press, 2010.

    [^licence]: This work is licensed under the Creative Commons Attribution License.

    [^1]: An ordinary note.
    """)


@needs_pandoc
def test_notes_stay_at_the_foot_of_the_page_without_a_notes_section():
    out = _typst(NOTES)
    assert "#footnote[An ordinary note.]" in out
    assert "Notes" not in out


@needs_pandoc
def test_volumes_one_to_four_mark_the_licence_note_with_an_asterisk():
    out = _typst(NOTES, design="ws2")
    assert '#footnote(numbering: "*")[This work is licensed' in out
    # outside the numbered sequence: the next note is still 1
    assert "#counter(footnote).update(n => n - 1)" in out
    assert "#footnote[An ordinary note.]" in out


@needs_pandoc
def test_later_volumes_number_the_licence_note_like_any_other():
    out = _typst(NOTES, design="ws5")
    assert '#footnote(numbering: "*")' not in out
    assert "#footnote[This work is licensed" in out


@needs_pandoc
def test_works_cited_runs_on_without_a_forced_page():
    out = _typst(NOTES)
    assert "#pagebreak()" not in out
    assert "size: 10pt" in out


@needs_pandoc
def test_an_epigraph_becomes_the_template_call_with_its_source():
    md = textwrap.dedent("""\
        ---
        title: A Chapter
        ---

        ::: {.epigraph align="center" source-gap="4.5pt"}
        *A line worth quoting.*

        *---Someone Famous*
        :::

        Body.
        """)
    out = _typst(md, design="ws1")
    assert "#epigraph(centered: true, source-gap: 4.5pt, source: [" in out
    assert "Someone Famous" in out.split("source: [", 1)[1].split("]", 1)[0]


@needs_pandoc
def test_volumes_one_and_two_print_no_drop_cap():
    md = "---\ntitle: A\n---\n\nFirst paragraph.\n\nSecond paragraph.\n"
    assert "#dropcap[" not in _typst(md, design="ws1")
    assert "#dropcap[" in _typst(md, design="ws5")


@needs_pandoc
def test_a_picture_with_its_caption_under_it_becomes_a_captioned_figure():
    md = "Text.\n\n![A described photo](assets/p.jpg){width=200pt}\\\nFigure 1. A caption.\n\nMore text.\n"
    out = _typst(md)
    assert "#figure(" in out and "caption: [" in out
    assert "Figure 1. A caption." in out
    assert 'alt: "A described photo"' in out


@needs_pandoc
def test_a_caption_set_apart_from_its_table_is_a_caption_paragraph():
    md = "Text.\n\nTable 1. Verb choices.\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n\nAfter the table.\n"
    out = _typst(md)
    assert "#caption-para[Table 1. Verb choices.]" in out
    # the paragraph after the table takes the body indent
    assert "#h(14.4pt)After the table." in out


@needs_pandoc
def test_a_paragraph_after_a_list_or_quotation_is_indented():
    md = "Text.\n\n- one\n- two\n\nAfter the list.\n\n> Quoted.\n\nAfter the quote.\n"
    out = _typst(md)
    assert "#h(14.4pt)After the list." in out
    assert "#h(14.4pt)After the quote." in out


@needs_pandoc
def test_caption_forms_print_sets_as_captions():
    """“Figures 2 and 3:”, a bare “Table 3” beside its table, and a caption
    beside a held box are captions; a head classed .references is one."""
    md = ("Text.\n\nFigures 2 and 3: Two banners.\n\nMore text.\n\n"
          "Table 3\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n\n"
          "Fig. 4. A sample page.\n\n::: {.tip}\nInside the box.\n:::\n\n"
          "# Sources {.references}\n\nAuthor. *Book*. Press, 2010.\n")
    out = _typst(md)
    assert "#caption-para[Figures 2 and 3: Two banners.]" in out
    assert "#caption-para[Table 3]" in out
    assert "#caption-para[Fig. 4. A sample page.]" in out
    assert "works-cited" in out


@needs_pandoc
def test_a_work_cited_head_takes_the_reference_list_setting():
    """Three chapters head their list "Work Cited", as print does (Rose,
    Sayed, murder-rhetorically). Matched only as "Works Cited", their
    entries set at body size with no hanging indent, and Rose's ran a page
    past print's."""
    out = _typst("Text.\n\n# Work Cited\n\nAuthor. *Book*. Press, 2010.\n")
    assert "works-cited" in out
