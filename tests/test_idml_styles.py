"""Holding a chapter's Markdown to the styling its InDesign layout records
(idml_styles.py), and the filter and line_lock support for what it writes.

The layout here is a minimal IDML package built in the test: the parts the
reader opens (styles, swatches, the design map, a spread, a story), with
the constructs volume 7's layout uses: a bold and an underlined run, a
hyperlink character style in a process colour, a Word near-black, a
footnote, a deleted tracked change and a table.
"""
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import idml_styles as ix  # noqa: E402
from config import PANDOC_PATH  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
FILTER = REPO / "content" / "journals" / "writing-spaces" / "template" / "journal-filter.lua"
needs_pandoc = pytest.mark.skipif(shutil.which(PANDOC_PATH) is None and not Path(PANDOC_PATH).exists(),
                                  reason="Pandoc is not available")

NS = 'xmlns:idPkg="http://ns.adobe.com/AdobeInDesign/idml/1.0/packaging"'
NONE = 'AppliedCharacterStyle="CharacterStyle/$ID/[No character style]"'

STYLES = f"""<idPkg:Styles {NS}>
<RootCharacterStyleGroup Self="c">
 <CharacterStyle Self="CharacterStyle/$ID/[No character style]" Name="$ID/[No character style]"/>
 <CharacterStyle Self="CharacterStyle/Hyperlink" Name="Hyperlink" FillColor="Color/link" FontStyle="Regular"/>
</RootCharacterStyleGroup>
<RootParagraphStyleGroup Self="p">
 <ParagraphStyle Self="ParagraphStyle/$ID/[No paragraph style]" Name="$ID/[No paragraph style]" FontStyle="Regular"/>
 <ParagraphStyle Self="ParagraphStyle/Body Copy" Name="Body Copy">
  <Properties><BasedOn type="object">ParagraphStyle/$ID/[No paragraph style]</BasedOn></Properties>
 </ParagraphStyle>
 <ParagraphStyle Self="ParagraphStyle/Header A" Name="Header A" FontStyle="Semibold">
  <Properties><BasedOn type="object">ParagraphStyle/Body Copy</BasedOn></Properties>
 </ParagraphStyle>
 <ParagraphStyle Self="ParagraphStyle/Epigraph" Name="Epigraph" FontStyle="Italic">
  <Properties><BasedOn type="object">ParagraphStyle/Body Copy</BasedOn></Properties>
 </ParagraphStyle>
</RootParagraphStyleGroup>
</idPkg:Styles>"""

GRAPHIC = f"""<idPkg:Graphic {NS}>
 <Color Self="Color/link" Space="CMYK" ColorValue="81 52 0 0"/>
 <Color Self="Color/word" Space="RGB" ColorValue="66 66 66"/>
 <Color Self="Color/Black" Space="CMYK" ColorValue="0 0 0 100"/>
</idPkg:Graphic>"""

STORY = f"""<idPkg:Story {NS}><Story Self="s1">
<ParagraphStyleRange AppliedParagraphStyle="ParagraphStyle/Header A">
 <CharacterStyleRange {NONE}><Content>Using Sources</Content><Br/></CharacterStyleRange>
</ParagraphStyleRange>
<ParagraphStyleRange AppliedParagraphStyle="ParagraphStyle/Epigraph">
 <CharacterStyleRange {NONE}><Content>Words set in italic by their paragraph.</Content><Br/></CharacterStyleRange>
</ParagraphStyleRange>
<ParagraphStyleRange AppliedParagraphStyle="ParagraphStyle/Body Copy">
 <CharacterStyleRange {NONE}><Content>Summaries will be </Content></CharacterStyleRange>
 <CharacterStyleRange {NONE} FontStyle="Bold"><Content>bolded</Content></CharacterStyleRange>
 <CharacterStyleRange {NONE}><Content> and paraphrases </Content></CharacterStyleRange>
 <CharacterStyleRange {NONE} Underline="true"><Content>underlined</Content></CharacterStyleRange>
 <CharacterStyleRange {NONE}><Content>, as Smith shows</Content>
  <Change ChangeType="DeletedText"><Content> not here</Content></Change></CharacterStyleRange>
 <CharacterStyleRange {NONE} FillColor="Color/word"><Content>—</Content></CharacterStyleRange>
 <CharacterStyleRange {NONE}><Content>see </Content>
  <Table Self="t"><Cell><ParagraphStyleRange AppliedParagraphStyle="ParagraphStyle/Body Copy">
   <CharacterStyleRange {NONE}><Content>cell text</Content></CharacterStyleRange></ParagraphStyleRange></Cell></Table>
 </CharacterStyleRange>
 <CharacterStyleRange AppliedCharacterStyle="CharacterStyle/Hyperlink"><Content>https://example.org/a_b</Content></CharacterStyleRange>
 <CharacterStyleRange {NONE}><Content>.</Content>
  <Footnote><ParagraphStyleRange AppliedParagraphStyle="ParagraphStyle/Body Copy">
   <CharacterStyleRange {NONE}><Content>A note in </Content></CharacterStyleRange>
   <CharacterStyleRange {NONE} FontStyle="Italic"><Content>italic</Content></CharacterStyleRange>
   <CharacterStyleRange {NONE}><Content>.</Content></CharacterStyleRange>
  </ParagraphStyleRange></Footnote>
  <Br/></CharacterStyleRange>
</ParagraphStyleRange>
</Story></idPkg:Story>"""


@pytest.fixture
def layout(tmp_path):
    path = tmp_path / "book.idml"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Resources/Styles.xml", STYLES)
        z.writestr("Resources/Graphic.xml", GRAPHIC)
        z.writestr("designmap.xml", f'<Document {NS}><idPkg:Spread src="Spreads/Spread_a.xml"/>'
                                    '<idPkg:Story src="Stories/Story_s1.xml"/></Document>')
        z.writestr("Spreads/Spread_a.xml", f'<idPkg:Spread {NS}><Spread Self="a">'
                                           '<TextFrame Self="f" ParentStory="s1"/></Spread></idPkg:Spread>')
        z.writestr("Stories/Story_s1.xml", STORY)
    return path


def test_read_resolves_each_character_s_look(layout):
    (story,) = ix.read(layout)
    head, epigraph, body = story.paras
    assert head.style == "Header A" and head.base.strong
    assert epigraph.base.emph
    # the deleted change and the table's cell are not the paragraph's text
    assert body.text == "Summaries will be bolded and paraphrases underlined, as Smith shows—see https://example.org/a_b."

    def look(word):
        return body.looks[body.text.index(word)]
    assert look("bolded").strong and not look("Summaries").strong
    assert look("underlined").underline
    link = look("https")
    assert link.cmyk == "81 52 0 0" and link.color.startswith("#") and not link.strong
    assert look("—").color is None          # a Word near-black is black
    (note,) = story.notes
    assert note.note and note.text == "A note in italic."
    assert note.looks[note.text.index("italic")].emph


MD = ("---\ntitle: T\n---\n\n## Using Sources\n\nWords set in italic by their paragraph.\n\n"
      "Summaries will be bolded and paraphrases underlined, as Smith shows---see https://example.org/a_b.[^1]\n\n"
      "[^1]: A note in italic.\n")


@needs_pandoc
def test_restyle_marks_what_the_layout_sets(layout):
    (story,) = ix.read(layout)
    res = ix.restyle(MD, story.paras, story.notes)
    md = res.md
    assert "**bolded**" in md and "[underlined]{.underline}" in md
    # a URL is coloured whole, its full stop is not, and its note stays put
    assert '[https://example.org/a_b]{color="' in md and 'cmyk="81 52 0 0"}.[^1]' in md
    assert "[^1]: A note in *italic*." in md
    # the head takes the layout's level and none of its weight
    assert "\n# Using Sources\n" in md and "**Using" not in md
    # an italic paragraph's italic is the paragraph's
    assert "\nWords set in italic by their paragraph.\n" in md
    assert not res.refused


@needs_pandoc
def test_a_word_the_layout_spells_otherwise_is_left_alone(layout):
    (story,) = ix.read(layout)
    md = MD.replace("underlined", "underscored")
    res = ix.restyle(md, story.paras, story.notes)
    assert "underscored," in res.md and "{.underline}" not in res.md
    assert "**bolded**" in res.md


def test_groups_join_a_url_the_pdf_broke_at_a_line_end():
    md = [(0, [], w) for w in ("see", "https://", "a.org/x/.", "now")]
    lay = [(0, 0, 0, w) for w in ("see", "https://a.org/x/.", "now")]
    assert ix._groups(md, lay) == [([0], [0]), ([1, 2], [1]), ([3], [2])]


@needs_pandoc
def test_restyle_keeps_the_file_s_line_ends(layout):
    (story,) = ix.read(layout)
    res = ix.restyle(MD.replace("\n", "\r\n"), story.paras, story.notes)
    assert "**bolded**" in res.md
    assert res.md.count("\r\n") == res.md.count("\n")


@needs_pandoc
def test_assign_finds_a_chapter_s_story(layout):
    stories = ix.read(layout)
    owned = ix.assign(stories, {"a-chapter": ix.article_words(MD),
                                "another": ix.article_words("Nothing alike at all here.\n")})
    assert owned["a-chapter"] == stories and owned["another"] == []


def _filter(md: str, to: str) -> str:
    return subprocess.run([PANDOC_PATH, "-f", "markdown", "-t", to, f"--lua-filter={FILTER}"],
                          input=md, capture_output=True, text=True, encoding="utf-8", check=True).stdout


@needs_pandoc
def test_the_filter_fills_a_coloured_run():
    md = 'See [https://example.org/a]{color="#3474ba" cmyk="81 52 0 0"} and [this]{color="#1155cc"}.\n'
    typ = _filter(md, "typst")
    assert "#text(fill: cmyk(81%, 52%, 0%, 0%))[" in typ
    assert '#text(fill: rgb("#1155cc"))[this]' in typ
    html = _filter(md, "html5")
    assert 'style="color: #3474ba"' in html and "cmyk" not in html


@needs_pandoc
def test_the_filter_darkens_a_printed_colour_too_faint_to_read():
    # volume 5's Miller prints a revision's insertions in orange, 3.3:1 on white
    md = 'An [insertion]{color="#e36c0a" cmyk="0 60 100 10"} in print.\n'
    typ = _filter(md, "typst")
    import re
    hexes = re.findall(r'rgb\("#([0-9a-f]{6})"\)', typ)
    assert len(hexes) == 1 and "cmyk" not in typ
    r, g, b = (int(hexes[0][i:i + 2], 16) for i in (0, 2, 4))

    def lin(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    ratio = 1.05 / (0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b) + 0.05)
    assert 4.5 <= ratio < 5.0              # as dark as it must be, no darker
    assert r > g > b                       # still an orange


@needs_pandoc
def test_the_epub_render_s_colour_step_writes_a_style_not_a_color_attribute(tmp_path):
    # render_epub runs colour-filter.lua without the journal filter; Pandoc
    # passes a bare `color` through to EPUB's XHTML, which epubcheck rejects
    md = 'See [https://example.org/a]{color="#3474ba" cmyk="81 52 0 0"}.\n'
    out = tmp_path / "a.epub"
    subprocess.run([PANDOC_PATH, "-f", "markdown", "-t", "epub3", "-o", str(out),
                    f"--lua-filter={FILTER.parent / 'colour-filter.lua'}", "--metadata", "title=t"],
                   input=md, capture_output=True, text=True, encoding="utf-8", check=True)
    with zipfile.ZipFile(out) as z:
        xhtml = "".join(z.read(n).decode("utf-8") for n in z.namelist() if n.endswith(".xhtml"))
    assert 'style="color: #3474ba"' in xhtml
    assert ' color="' not in xhtml and "cmyk" not in xhtml


def test_line_lock_reads_a_coloured_run_as_inline_markup():
    import line_lock as ll
    assert ll._INLINE_OPEN.match("#text(fill: cmyk(81%, 52%, 0%, 0%))[")
    assert ll._INLINE_OPEN.match('#text(fill: rgb("#1155cc"))[')
    typ = 'Some #text(fill: rgb("#1155cc"))[coloured words] here.'
    assert [w[2] for w in ll.words(typ)] == ["Some", "coloured", "words", "here"]


def test_mark_initial_splits_inside_an_underline():
    """The drop-cap split closes the run it falls in and opens it again
    after: underlined (Paz) as much as italic or bold."""
    import line_lock as ll
    brk = "#lockbreak;"
    typ = "#let dropcap-split = 1\n#dropcap[One two three #underline[four five six seven] eight nine.]\n"
    words = [typ.index(w) for w in ("two", "four", "six", "eight")]
    inserts = {w: brk for w in words}
    ll._mark_initial(typ, inserts, 0, brk)
    assert inserts[words[2]] == "]" + ll.DROPCAP_SPLIT + "#underline["


def _printed(path: Path) -> Path:
    """A printed page: body lines at 11pt, one word bold, one underlined,
    one blue, an italic word followed by a roman comma, and a centred head."""
    import fitz
    doc = fitz.open()
    page = doc.new_page(width=432, height=648)
    y = 120.0
    head = fitz.get_text_length("Using Sources", fontname="Times-Roman", fontsize=12)
    page.insert_text((216 - head / 2, y), "Using Sources", fontname="Times-Roman", fontsize=12)
    y += 30
    page.insert_text((58.5, y), "Summaries will be", fontname="Times-Roman", fontsize=11)
    x = 58.5 + fitz.get_text_length("Summaries will be ", fontname="Times-Roman", fontsize=11)
    page.insert_text((x, y), "bolded", fontname="Times-Bold", fontsize=11)
    x += fitz.get_text_length("bolded ", fontname="Times-Bold", fontsize=11)
    page.insert_text((x, y), "and paraphrases", fontname="Times-Roman", fontsize=11)
    x += fitz.get_text_length("and paraphrases ", fontname="Times-Roman", fontsize=11)
    w = fitz.get_text_length("underlined", fontname="Times-Roman", fontsize=11)
    page.insert_text((x, y), "underlined", fontname="Times-Roman", fontsize=11)
    page.draw_line((x, y + 1.1), (x + w, y + 1.1), width=0.55)
    y += 13.2
    page.insert_text((58.5, y), "as Smith shows in", fontname="Times-Roman", fontsize=11)
    x = 58.5 + fitz.get_text_length("as Smith shows in ", fontname="Times-Roman", fontsize=11)
    page.insert_text((x, y), "Rhetoric", fontname="Times-Italic", fontsize=11)
    x += fitz.get_text_length("Rhetoric", fontname="Times-Italic", fontsize=11)
    page.insert_text((x, y), ", see", fontname="Times-Roman", fontsize=11)
    x += fitz.get_text_length(", see ", fontname="Times-Roman", fontsize=11)
    page.insert_text((x, y), "online", fontname="Times-Roman", fontsize=11, color=(0.2, 0.45, 0.73))
    x += fitz.get_text_length("online ", fontname="Times-Roman", fontsize=11)
    page.insert_text((x, y), "today.", fontname="Times-Roman", fontsize=11)
    for k in range(6):
        y += 13.2
        page.insert_text((58.5, y), "More words of the body set here in roman to fill the page out.",
                         fontname="Times-Roman", fontsize=11)
    out = path / "printed.pdf"
    doc.save(str(out))
    return out


def test_read_print_reads_each_glyph_s_look(tmp_path):
    paras, notes = ix.read_print(_printed(tmp_path))
    text = " ".join(p.text for p in paras)
    looks = [lk for p in paras for lk in p.looks + [ix.Look()]]
    at = lambda w, k=0: looks[text.index(w) + k]
    assert at("bolded").strong and not at("and").strong
    assert at("underlined").underline and not at("paraphrases").underline
    assert at("Rhetoric").emph and not at("Rhetoric,", len("Rhetoric")).emph   # the comma is roman
    assert at("online").color and not at("today").color
    assert not notes


@needs_pandoc
def test_restyle_from_print_marks_what_print_shows(tmp_path):
    paras, notes = ix.read_print(_printed(tmp_path))
    md = ("---\ntitle: T\n---\n\n## Using Sources\n\nSummaries will be bolded and paraphrases underlined\n"
          "as Smith shows in *Rhetoric,* see online today.\n")
    res = ix.restyle(md, paras, notes)
    assert "**bolded**" in res.md and "[underlined]{.underline}" in res.md
    assert "*Rhetoric*," in res.md and '[online]{color="#' in res.md
    # print centres it, as only a top-level head is centred
    assert "\n# Using Sources\n" in res.md
    assert not res.refused
