# CLAUDE.md

Guidance for Claude Code when working in this repository.

## What this is

Graphion is a single-editor publishing workstation for scholarly journals.
Markdown source in; accessible HTML, tagged PDF, EPUB, JATS XML, and CrossRef
deposit XML out. Flask + SQLite + Pandoc + Typst. Originally built for
*Literacy in Composition Studies* (LiCS), now multi-journal.

Read these before making structural changes; do not duplicate their content here:

- `README.md` for the product overview, install, and output formats.
- `docs/help/11-developers.md` for the full architecture walkthrough, module map,
  pipeline stages, and step-by-step recipes (new output format, new lint check,
  new cleanup pass, new journal).
- `docs/audit-and-roadmap.md` for what is planned next.
- `docs/deployment.md` for the Fly.io deployment, the volume layout, backups,
  and the login hardening.

## Running it

```bash
pip install -r requirements.txt
python seed.py     # first run only; prompts for admin username + password
python app.py      # http://127.0.0.1:5050
```

Tests (931 functions, 997 cases once the parametrized ones expand: 151 in
`test_pdf_ingest.py`, 96 in `test_cleanups.py`, 64 in `test_assess.py`,
50 in `test_jobs.py`, 29 in `test_collections.py`,
22 in `test_assess_route.py`,
50 in `test_lint.py`, 46 in `test_ingest_volume.py`, 38 in
`test_describe.py`, 42 in `test_register.py`, 23 in
`test_stated_headings.py`, 14 in `test_structure.py`,
29 in `test_teacher_resources.py`,
29 in `test_metadata_roundtrip.py`, 26 in `test_pdf_tags.py`,
24 in `test_math_alt.py`,
18 in `test_acr.py`, 25 in `test_epub_a11y.py`,
34 in `test_template_bundles.py`, 15 in `test_validate_galleys.py`,
9 in `test_pdf_ua.py`, 8 in `test_accessibility_routes.py`,
37 in `test_reading_order.py`,
17 in `test_long_descriptions.py`,
8 in `test_heading_levels.py`, 7 in `test_fig_alt.py`,
6 in `test_standalone_html.py`,
21 in `test_validators.py`,
4 in `test_journal_filter.py`, 3 in `test_preprocessors.py`). The total
moves with the number of journals on disk, which is worth knowing before
treating a drop as a regression: `test_template_bundles.py` parametrizes
over `content/journals/*/template`, so each journal or collection adds 15
cases and deleting one takes them away. The count above is for the two
bundles a clean checkout carries. Most of the suite
runs without Pandoc; `test_journal_filter.py`, `test_fig_alt.py` and
`test_heading_levels.py` and `test_long_descriptions.py` need it, and
`test_math_alt.py` needs it for the
filter round trip alone. All skip where it is absent. `test_assess.py` runs verapdf and pa11y where they
are on PATH and says less where they are not, which is how the no-write
contract gets tested against a real subprocess:

```bash
python -m pytest tests/ -q
```

End-to-end pipeline check during development:

```bash
python smoketest.py
```

## Fresh environment checklist

`data/graphion.db` and every rendered artifact under `content/` are gitignored,
so a clean clone has no database and no galleys. Before anything will run:

1. `pip install -r requirements.txt`
2. **Pandoc 3+ must be on PATH.** It is not a pip dependency. Without it, ingest
   and every render path fails. Override the binary with `PANDOC_PATH`.
3. `python seed.py` to create `data/graphion.db`, the LiCS journal row, and an
   admin user.

Typst arrives through `typst-py` (pip), so it needs no separate install.
LibreOffice, Tesseract, verapdf, pa11y, and epubcheck are optional on a
development machine and only gate optional features; see "Optional
dependencies" below. The deployed image carries all but Tesseract, so a
check that is greyed out locally may well run in production.

Do not assume a sandbox or CI runner has Pandoc. Check before writing code that
depends on a render succeeding.

## Conventions that are easy to violate

**No em-dashes in app-generated prose.** UI copy, log entries, flash messages,
and status strings use semicolons, colons, parentheses, or commas instead. This
is a deliberate house style; treat it as a lint rule when writing any
user-visible string.

**Filesystem-first.** Article and issue content lives on disk under `content/`.
SQLite indexes it; SQLite does not own it. The layout is meant to stay legible
to a successor editor after this app is gone. Never move canonical content into
the database.

**Migrations are additive only.** Schema changes go in `db.py::_apply_migrations()`
as new entries appended to the bottom of the `additions` dict. Never drop,
rename, or reorder a column. The function is idempotent and skips columns that
already exist.

**No ORM.** Raw `sqlite3` with a `Row` factory, through the `cursor()`
contextmanager and the `query_one` / `query_all` / `execute` helpers in `db.py`.

**No JS framework.** Vanilla JS. ProseMirror and CodeMirror load as ESM from CDN.

**Cleanup passes are pure and idempotent.** Every Stage 2 pass in `cleanups.py`
has the signature `(text: str, log: CleanupLog) -> str`, records its work via
`log.record(name, count)` (an optional `note=` argument exists), and is
registered in `DEFAULT_PASSES` (`cleanups.py:1587`). Running the pipeline twice
must produce identical output.
Any new pass needs a unit test in `tests/test_cleanups.py` with at least one
input/output pair plus an idempotence assertion.

Two ways a pass goes wrong are worth knowing, because `unfragment_works_cited`
did both. It merges a paragraph in the Works Cited into the entry above it
unless the paragraph looks like a new entry, and the first row of a pipe table
does not look like one, so a table that came to rest after the Works Cited was
joined to the last citation: Pandoc then read the citation as the table's
header row and printed it inside a cell, leaving the Works Cited one entry
short. The stop pattern has to name everything that ends the section, tables
and figures included. And the heading pattern ends `\s*$`, which takes the
blank line after the heading with it, so the reassembly below put a fresh one
back and the pass gained a line on every run. An idempotence assertion written
against the shape the pass actually meets is what catches that; one written
against a two-entry bibliography does not.

**`run_cleanups()` is not the same thing, and it is not idempotent.** The
passes are pure; the function around them rebuilds `article.md` from
`article-raw.md`, so it discards everything written to the front matter after
the first run: the volume facts `ingest_volume.py` stamps in, and any metadata
an editor has typed. Every caller re-applies that itself. The re-clean route in
`app.py` reads the front matter, runs the cleanups, and writes the metadata back
(`app.py:2104`); `ingest_volume.py` is safe only because it enriches after
cleaning, not before. Re-running it over already-ingested articles reverts them,
and the only thing that gets the metadata back is `.versions/`.

**Alt text has the same exposure and is carried, not re-applied.** A
description an editor wrote lives in the body, so a second ingest rewrites it
away exactly as the front matter is, and nothing above the pipeline holds a
copy. Re-ingesting volume 6 chapter 15 to pick up a caption fix replaced all
seven of its descriptions with machine text, which is the one thing in a
galley that cannot be regenerated: a caption says what a figure is called and
alt text says what is in it, and only the first of those is on the page. 201
of the 203 figures across 50 chapters of the Writing Spaces archive are
described by hand; the figure read 200 for as long as the pattern below could
not see a description holding a bracket. `conversion.carry_alt_text()` matches them back by asset path, which is
stable because the filenames are built from the page the raster sits on, and
both `ingest_pdf` and `run_cleanups` call it before they write. An
`undescribed_alt` placeholder is not carried, so a run that has since found a
caption may improve on it and `lint.check_alt_text` goes on counting what is
still owed. Any new path that rebuilds the body has to call it too.

Two things about that match are easy to get wrong, and the archive holds
one of each. The alt is read with a lazy pattern rather than a class
excluding `]`, because a description may carry a bracket of its own:
`the-complexity-of-simplicity` describes a photograph as "labelled
[desk]". A class stopping at the first `]` does not match such an image
at all, so the carry reads no description off it and writes none onto it,
saying nothing either way; `lint._IMAGE_RE` already spells it lazily. And
a caption that footnotes its source hands the next run an alt ending
`[^5]`, which is what triggered that and is wrong by itself: alt text is
read aloud with no way to reach a note, and the marker is a second
reference to one the caption already carries, which Pandoc answers by
setting the note twice. `caption_alt_text` strips a footnote reference and
only that, since `[desk]` is a description's own bracket.

**A description can be in either slot, and one function knows which.** Use
`conversion._carried_description()`; do not write the regex. A figure that
has been through `pair_figure_captions` keeps the printed caption in the
bracket and the description in `fig-alt`, so a reader that looks only at the
bracket counts captions as descriptions and misses the placeholders beside
them. That one-line reader has been written three times in this codebase and
been wrong every time: it is what let the original bracket defect through,
what had `verify_all.py` reporting 203 descriptions and 1 placeholder where
the truth was 201 and 3, and what reported three descriptions altered during
the figure-placement work when they had merely changed slots. It looks
obvious and it is wrong for exactly the figures that have captions.
`lint.check_alt_text` calls it rather than matching the bracket itself,
which is the difference between reporting a description as still owed and
reporting one that has already been written into the other slot; the archive
holds no figure in that shape today, so no run would have caught it and
`test_both_slots_are_read_the_same_way` is what holds it instead.

At the time of writing the archive holds 203 figures across 50 chapters, 201
of them described by hand and 2 still carrying a placeholder.
`_carried_description` is what that was counted with, and the number now
comes off `register`'s work table rather than out of a one-off script, so it
is a reading anybody can repeat.

**A figure is read one way and written one way, and `describe.py` is the
reason that now matters.** The queue takes a figure's state from
`lint.figure_state` and writes a description with
`conversion.with_description`, keeping no reading of its own. Two readings of
one figure is the failure with no symptom: the register reports a description
as owed, the queue never shows the figure, nobody writes it, and where that
surfaces is a reader hearing nothing. `figure_state` is `check_alt_text`'s own
loop lifted out, so the two cannot drift; the four states are exhaustive and
disjoint and `lint.OWED` names the three that are work.

Why the queue had to exist is in the numbers. 201 of the archive's 203
descriptions were written in a text editor, because `article_figures` could
not see the figures: it matches an image on a line of its own, and PDF ingest
writes a figure and the caption printed under it as one paragraph joined by a
hard line break, so the trailing backslash put every reconstructed figure
outside the pattern. 34 of 204 images matched and 38 of the 51 articles
holding figures showed an empty page. The caption group was also a class
excluding `]`, which drops a description carrying a bracket, for the reason
`_BODY_IMAGE_RE` is lazy. `_rewrite` has to put the hard break back, or the
caption parts from the figure it belongs to. The two pages write different
slots on purpose now: `article_figures` owns the bracket and the `#fig:`
label, the queue owns the description, and only the queue knows which slot a
given figure keeps one in.

`lint.printed_caption` is the caption an editor sees beside the field, and it
reads the label through `conversion._CAPTION_START_RE`, which knows all three
of this series' abbreviations. Matching only "Figure 1" lost 13 of the
archive's 167 captions, twice over: `check_alt_text` could not see that the
alt text was still the printed caption, and the queue had nothing to put on
the screen. `describe.caption_of` adds the one case that is not a line on the
page at all, a figure through `pair_figure_captions`, where Pandoc reads the
bracket as the caption; saying the page printed none there hides the caption
in the one slot the editor is not writing in. 168 of 203 figures have a
caption to show.

**And until `filters/fig-alt.lua` existed, the description in that slot
reached no galley at all.** Pandoc 3.11 writes a `fig-alt` attribute into
HTML as `data-fig-alt`, which no assistive technology reads, and its Typst
writer drops it, so every writer took the alt text from the bracket. On a
figure through `pair_figure_captions` the bracket is the printed caption,
so the HTML, EPUB and PDF galleys all published the caption as the alt
text, with `<figcaption aria-hidden="true">` hiding the visible caption
because it duplicated it: a reader heard what the figure was called, once,
and never what was in it. `an-introduction-to-and-strategies-for-multimodal-composing`
is the one article in the archive in that shape, and its `article.pdf`
carries the caption in the `/Alt` of its eighth figure to this day. It was
about to stop being rare, because the description queue writes `fig-alt`
for every paired figure.

The filter moves the attribute's value into the image's own inlines, which
is what every writer turns into alt text, and leaves the Figure's caption
alone, which is what becomes the `<figcaption>` or the printed caption.
Pandoc then drops the `aria-hidden` by itself, since the two no longer say
the same thing. It is app level beside `math-alt.lua` by the same test: how
a caption is set is a journal's design and whether a figure can be read
aloud is not. Every path that renders Markdown through Pandoc needs it, so
`_fig_alt_filter_args()` is called from `render_html`, `render_pdf`,
`render_epub` and `_md_to_typst_fragment`. An empty attribute is dropped
and declines rather than writing an empty alt, which would cost the galley
its conformance.

**A description is prose typed into a web form and it lands in Markdown.** A
newline closes the image and leaves the rest standing in the body as a
paragraph, and `](` closes the link early. Neither fails a check: the words
are all there and the galley renders. `conversion._single_line` collapses the
whitespace and spaces the `](` apart. Both substitutions read the same aloud,
which is the test any of them has to pass; the attribute slot also turns a
quotation mark and a closing brace into something that cannot end it.

**An empty `images-of-text` is a record and a missing one is not.** Absent
means nobody has looked at the chapter's figures; empty means somebody looked
and found none carrying text as a picture. `conversion._KEEP_WHEN_EMPTY` is
why `write_article_metadata` keeps that one empty field where it drops every
other, `carry_editor_fields` carries it through a re-ingest, and
`check_images_of_text` reads the difference and counts
`figures-judged-for-text` beside it so the rollup can say how much of the zero
is an open question. Collapsing the two leaves a number nobody can read, and
it leaves the lane unfinishable for a chapter whose honest answer is none: it
is the same hole `register.UNRUN` exists to keep out of the register, where no
is a finding and nobody asked is not. 37 of the 50 chapters holding figures
have an answer on record.

Three fields in the front matter have that exposure too, and
`conversion.carry_editor_fields()` carries them for the same reason, from
`ingest_pdf`, so they ride through inside `article-raw.md` and survive the
rebuild. `images-of-text` is the costliest: the list is kept by hand
because nothing can tell a photograph of a document from a photograph of
anything else without looking, and losing it fails no check and changes no
galley, so the chapter simply reads as one with no images of text and
`lint.check_images_of_text` warns about nothing. `teacher-resources` decides
whether the chapter renders as two galleys, which is a property of how the
piece is written rather than anything the page states. `math-alt` is what an
equation says aloud, and it is the same shape again: a lost one leaves the
galley conformant and a reader hearing that there is a formula rather than
hearing the formula. The volume facts are
deliberately not carried: `ingest_volume.py` stamps those after cleaning, so
carrying them here would let a stale value look like a recovered one, and
the licence is the field in this archive that least tolerates being rounded
off. Reading the front matter before a re-ingest and writing it back is what
a caller has to do for those; `ingest_volume.py` re-reads at line 365, after
`run_cleanups`, so what it re-applies is whatever ingest produced.

**Alt text says what a figure is; a long description says what it shows.**
A flowchart, a whiteboard collage or a data plot carries an argument, and
that will not fit an `alt` and should not: an alt is read aloud with no
structure and no way back, so a paragraph in one is a paragraph a listener
cannot navigate. §3.8 of `docs/accessibility-service.md` named the gap and
there was nowhere to put one.

`long-descriptions` is the slot, keyed by the figure's asset name, which is
what an editor has in front of them, and `lint.long_descriptions` is the one
reader of it. It is the fourth entry in `CARRIED_FIELDS` for the reason the
other three are there: nothing can derive it, the page does not state it,
and losing it fails no check and changes no galley to look at, leaving the
figure with its alt text and a reader with the short answer only.

**It reports what is written and not what is owed, and that is the honest
shape.** Nothing can tell a complex figure from a simple one, so there is
no denominator: a count of figures owed a long description would be
invented, which is the inflation a failed-check count already threatened.
`check_images_of_text` is in the same position for the same reason.

What is derivable is the orphan, and it is the only silent failure here. A
description keyed to a figure the body does not place reaches nobody: the
galley renders, the alt text is still there, every checker passes, and the
prose sits in the front matter read by nothing. A re-ingest that renames an
asset does it, and so does a typed key, so `check_long_descriptions` warns
on one and names it.

`filters/long-description.lua` puts it on the page, and it is emitted
**visibly** on purpose. A description hidden from sighted readers is one
nobody proofreads, and it rots; one on the page is read, corrected and
kept. HTML gets a `<details>` with `aria-describedby` tying it to the
image, so it is reachable from the figure without taking over the page, and
every other writer gets a plain labelled paragraph, because Typst has no
disclosure widget and a PDF reader has no way to open one. The filter needs
no sentinel, unlike `math-alt.lua`, because there is no translation to be
done twice: Pandoc hands the front matter to a filter as Blocks already.
The map is dropped from the metadata on the way through, or it lands in the
EPUB package document and the JATS header for nothing.
`_long_description_filter_args()` is called from all four render paths, or
the description reaches one galley and not the other, which is exactly how
`fig-alt` went unnoticed.

`lint.image_names` is where the body's figures are enumerated now.
`describe.py` held its own matcher over the same images and calls this
instead, because two readings of one figure is the failure with no symptom
and this codebase has paid for it three times.

**Lint checks** follow the same shape in `lint.py`: return `_ok(...)` or
`_warn(...)`, then register in `DEFAULT_CHECKS` (`lint.py:614`).

**`assess.py` answers the question that comes before ingest, and it writes
nothing.** Every check in `lint.py` takes an article row and reads
`article.md`, so all of them run on content Graphion already holds. Taking
content in is `ingest_pdf`, which is slow and destructive and the wrong
thing to point at a stranger's back catalogue, so what a journal asks first,
which is what remediating its archive would cost, could not be answered
without first committing to the archive. `assess.py` reads instead: no
article directory, no database row, no file beside the PDF. A run over a
folder someone sent leaves the folder as it was, and
`test_assessing_a_folder_leaves_it_exactly_as_it_was` is what holds that.

It reports in three registers on purpose. The conformance a PDF arrives
with is a fact the file states, read off the catalog and the XMP. What a
checker makes of that statement is a second fact and not the same one, so
`--validate` runs verapdf over the PDFs and pa11y over any HTML beside
them, and `Assessment.contradicted` is the case to read first: a file that
declares PDF/UA-1 and does not pass it has already been through somebody's
pipeline, so what it is short of is usually narrow and nobody has been
told. And what remediation would have to produce is a count of work,
reported with the reasoning attached so the number can be checked. What it
cannot know is reported too, because nothing can tell a photograph of a
document from a photograph of anything else, and `images-of-text` is the
number that decides whether an archive is finished.

Three things keep the checker register from saying more than it found.
A verdict is read off `validationResult[0].compliant` and not off the exit
code, because verapdf exits non-zero both for a file that does not comply
and for one it could not process, and only the first of those is about the
document. A tool that is not on PATH leaves the verdict None, which is
never counted either way; `validate_galleys.py` refuses to start in that
case rather than recording it, because a register row is the newest answer
for its kind and a non-answer there would bury a real one, and nothing here
is stored so there is nothing to bury. And a failed-check count is a size,
not a quantity of work: one plain typeset chapter of this archive fails
1,462 checks across 11 rules, of which 727 are runs of text with no
language and 678 are content neither tagged nor marked as an artifact, and
tagging the document answers both at once. The rules are carried, capped at
`MAX_FAILED_CLAUSES`, and the instances stay beside each one rather than
being summed anywhere.

Both tools write their report to stdout, which is what lets them be called
from a pass that leaves the folder alone;
`test_assessing_a_folder_leaves_it_exactly_as_it_was` runs with them on as
well as off, because a subprocess is where a file would appear beside the
one it read.

**And for a year it could only be run from a terminal.** Every
accessibility page in this app reads an article Graphion already owns,
filed under a journal and an issue: `/accessibility` opens with
`SELECT * FROM journals`, and the upload route takes one file, demands a
journal that exists and refuses it without a short title and short
authors for the running headers. So the module written precisely to
answer a stranger's archive had no way in from a browser, and the
question it exists for could still only be asked by somebody with a
shell. `/assess` is that way in and deliberately nothing more: a route, a
template and an upload that takes many files.

It keeps `assess.py`'s contract one level up. The uploads go to a
`tempfile.TemporaryDirectory` that goes away with the request, inside
which the reading happens and after which everything is already data, so
a server does not accumulate a stranger's PDFs any more than a folder
does. `test_nothing_is_written_where_the_request_could_reach` points
`tempfile.tempdir` at a scratch directory and asserts it is empty
afterwards, which is the route's half of
`test_assessing_a_folder_leaves_it_exactly_as_it_was`.

Three things it had to get right. **`assess.rollup()` is the one adder.**
`report()` worked the corpus totals out inline, which was right while
prose was the only output; a page needs them as data, and two places
adding up the same files is how one count comes to mean two things, which
is the shape `_carried_description` and `lint.figure_state` are in.
`report()` calls it now, so the terminal and the browser cannot quote a
journal different figures for one archive.

**A note is a finding and a flag is a surface.** Three notes in
`_add_notes` named a command line flag, which is right in a shell and
nonsense in a browser: an editor who has just ticked a checkbox was told
to pass `--validate`. The notes state what was found and `main()` prints
the flags on stderr, where a piped report is unchanged;
`test_no_note_tells_the_reader_to_pass_a_flag` holds it, because the next
note somebody writes will want to name one.

**And the larger request body stays on the one route.** A batch needed
more than `MAX_UPLOAD_BYTES`, and `MAX_CONTENT_LENGTH` is per
application, so raising it would have handed every upload that writes
into `content/` six times the headroom it has ever had. The ceiling is
the larger of the two and a `before_request` holds everything but
`ASSESS_ENDPOINT` to the smaller one. The exemption is by endpoint name
rather than by path, so a rename detaches it loudly rather than widening
the limit in silence, and a test pins the name to a route that exists.

The caps are about what a request can carry rather than about what the
module can read: 25 files a pass at about two seconds each, 10 with
verapdf on at about thirteen, against the 300 second gunicorn timeout
`deploy/entrypoint.sh` configures. A whole back catalogue is still
`python assess.py <folder>`, which has no cap because nothing is waiting
on it, and the page says so.

**A course cartridge is remediated by `repack.py`, and four decisions in it
are the product.** `/remediate` takes an `.imscc` and hands back a
remediated copy, a change log and a worklist, as a job
(`remediate_cartridge`), because a cartridge with its media is hundreds of
megabytes. The plan, the measurements behind it and the reasons for each
refusal are in `docs/cartridge-audit.md`; read it before adding a pass.

It screens first and refuses. A cartridge carrying student work is not
processed, kept or partly processed: `Refusal` names the container and
never the content, and `jobs.Refusal` turns it into a message rather than
a traceback, because a refusal is the job working and not breaking. Four
of the 35 cartridges measured carried a named student's recorded
reflection as a caption transcript inside `course_settings/
media_tracks.xml`, which no filename check sees.

It never writes a file it could not prove changed no words. Each changed
page or PDF is compared before and after through `invariance`, and a fix
that moved a word is dropped for that file, which ships as it arrived and
is listed. One bad page does not cost the cartridge its run.

It verifies what it wrote and not what it meant to write. The zip is
reopened after it is closed: integrity, member names, a CRC comparison on
every untouched member, and the text of every changed member compared
again from the bytes on disk. A check on the in-memory result passes with
a zip that fails to write.

Nothing is renamed and nothing is added. The manifest is copied untouched
and every member keeps its path, date and compression, so every id inside
the course still points where it did. The change log lives beside the
cartridge, because a member the manifest does not list is something an
importer either ignores or chokes on.

Two limits are worth knowing. `CARTRIDGE_ENDPOINTS` carries its own
request ceiling, looked up per request by `_request_limit`, so raising
what a cartridge may weigh does not raise what a batch of PDFs may. And
results live in `RESULTS_DIR`, apart from `JOBS_DIR`, because staged input
is deleted when a job ends and a result must not be; they hold a copy of
somebody's course, so they are never backed up and the job page offers to
delete them.

**A scanned page gets a text layer by overlay, and its proof is pixels.**
`ocrlayer.py` lays Tesseract's text-only output over the original page, so
the scanned image is the same bytes it arrived as. Every other pass proves
it changed no word by comparing visible text, which cannot apply where text
appearing is the point, so a layered page is rendered before and after and
the images compared, again on the bytes written. `Result.proof` is `"text"`
or `"pixels"` and `repack` applies the matching check per file; a layer
whose page moved ships as it arrived.

It never guesses the language (the wrong model produces confident
nonsense), skips a rotated page rather than misplacing the words, and counts
no layer as finished: a page that scored 92 percent still read "Schoo! of
Engineering", and a real PDF lost a drop cap's first letter. Scanned pages
are reported even when the option is off. Tesseract is optional here
(`TESSERACT_PATH`, `ocr.available()`), absent from the production image, and
the route refuses a request for it at the door when it cannot run.

**Pictures a course owes are described by their author, never by this tool.**
`pictures.py` finds them (web pages, Word, PowerPoint), the job page links to
a queue under `/jobs/<id>/describe`, and an `apply_descriptions` job writes
the author's decisions into a new cartridge. It writes only what a person
typed: a machine description is present, so no checker flags it, and it is
often wrong. A drafting service would also send the author's images to an
outside company, so it is not built and needs its own consent step.

It edits one attribute. A web page goes through `remediate.serialise_html`;
a Word or PowerPoint file is a zip inside the cartridge and is **not**
round-tripped through a library, which can drop comments and tracked changes.
The one XML part is edited as text, each picture found again by its own `id`
and `name`, and every other part keeps its bytes. `serialise_html` keeps the
meta charset and the doctype, decided from the source bytes and never from
lxml, which reports an implied doctype for a page that has none. Verification
reopens the written file: untouched members by CRC, edited ones by text,
untouched Office parts by CRC.

**`jobs.py` is the job runner, and what it mostly has to get right is
not throughput.** Everything slow here has been a script for one reason:
a chapter is minutes of pdfplumber and each validator is a subprocess
with a 120 second timeout, so `ingest_volume.py` and
`validate_galleys.py` are commands and the corpus route runs only the two
in-process checks. That is the right trade for one editor with a terminal
and it is the whole barrier for anybody else, because the work a journal
most wants done is exactly the work nobody could ask for from a browser.

A job is a row, a staging directory and a handler. **The handler drives
`ingest_volume.plan`, `volume_furniture` and `ingest_one` rather than
reimplementing any of them**, which is the point of it being a job and
not a second pipeline: a batch taken in from a browser and one taken in
from the command line are the same ingest, not two that have to be kept
in step. `app.py` decides nothing about what a chapter is.

What it has to get right is telling the truth about what happened, and
each of these is a failure with no symptom.

**A `staging` state exists because queuing and then saving is a race.** A
batch of twenty-five is seconds of saving and `claim()` is immediate, so
the obvious order has the worker reading a directory that is still
filling up and ingesting part of a volume as the whole of one. `create()`
opens the row in `staging`, `release()` hands it over, and `claim()` only
ever looks for `queued`. A `staging` row found at start-up is dropped
rather than queued, since there is nothing to resume.

**`interrupted` is not `failed`, and `running` is not either.** A process
that dies mid-batch leaves a row saying `running` with nothing to advance
it, and the flattering reading of that is a batch still going, so
`recover()` runs at app start and renames it. Folding it into `failed`
would read as a pipeline that breaks on its own; leaving it as `running`
is the same lie the register exists to stop. `cancelled` is separate for
the same reason: somebody stopped it, which is not the job going wrong.

**Progress is written on every step and not at the end.** Holding the
list in memory is cheaper and loses everything the job had learned if the
process dies, which is exactly the run worth knowing about. A step is a
chapter and a chapter is minutes, so the write is free.

**One failed item does not stop the batch.** One unopenable PDF in
twenty-five is a finding about that PDF, and stopping there costs the
other twenty-four an afternoon. Each item carries its own state, which is
`ingest_one`'s own vocabulary rather than a second one over the top.

**One worker, which is the assumption this app already makes.**
`deploy/entrypoint.sh` configures a single gunicorn worker and the login
limiter counts in-process on that basis. The worker is one daemon thread
waiting on an event rather than polling, with a timeout on the wait so a
wake-up that arrived between the claim and the wait cannot strand a job.
`claim()` is still a conditional update, so two of them would take two
jobs, but nothing else here is safe to run twice and the limiter would be
wrong first; raising `GUNICORN_WORKERS` means replacing both.

**The staged upload lives under `DATA_DIR`, not `CONTENT_DIR`.** It is
input, and `content/` is meant to stay legible to a successor editor,
which a queue of raw uploads is not. It is deleted when the job reaches
an end, whichever end, because it is a copy of what somebody already has
and what came of reading it is in `content/`.

**The licence is not pre-filled, and that is deliberate.** The CLI
defaults to the Writing Spaces terms, which is right for the archive it
was written for and wrong for anything else; the form defaults to keeping
whatever each chapter's own pages carry, and writes neither key when it
is told to. Volume 1 is why: twelve of its chapters permit derivatives
and five do not, so one value stamped across the run published the
stricter terms over twelve of them.

**The job page polls; it does not refresh.** A
`<meta http-equiv="refresh">` is fewer lines and reloads under the
reader, moves focus to the top and cannot be turned off, which is WCAG
2.2.1. `/jobs/<id>/state` hands back the counts and twenty lines of
vanilla JS write them into the text already on the page, inside an
`aria-live="polite"` region so the count reaches a screen reader without
taking the page over.

`BATCH_ENDPOINTS` is now the two routes that take many files rather than
one manuscript. A rename detaches a name from the exemption, which would
have that route refusing a batch while every other route silently kept
the larger limit, so a test pins each name to a route that exists.

**The second kind is `validate`, which is the pass the script was written
for.** `/accessibility/<slug>/validate` queues verapdf, pa11y and
epubcheck over a whole journal, and the handler drives
`validate_galleys`' own `TOOLS`, `to_do` and `run_one` the way
`ingest_batch` drives `ingest_volume`. Nothing about validation is
decided in `app.py` or in `jobs.py`.

Three of the script's rules carry over and each is load-bearing. A tool
that is not installed is **left out and named**, because the reason for
refusing is about that one kind's rows; the missing tool is counted in
the job's total, since a line nobody looks at under a progress count
reading done is the same as not saying it. A pass where **no** tool is
installed raises instead, because a pass that checked nothing is not a
pass and finishing `done` would be that claim one level up. And
`run_one` returning no level means the galley went missing between the
plan and the run, which is a render owed and not a check failed, so it
records `skipped`.

A validate job stages nothing (`create(..., stage=False)`), because its
input is already in `content/`. The `staging` state still does its work:
the row is not claimable until `release`.

**The colour of a level is `register`'s answer, not a second one.**
`register.LEVEL_TONE` is where `Standing.tone` reads it from and where
`jobs.ITEM_TONE` folds it in, because a validate job's items are register
levels and two places deciding what a failure looks like is how one of
them goes quietly wrong. `unrun` is in `ITEM_TONE` and deliberately not
in `LEVEL_TONE`: it is not a finding, so it reads as unknown rather than
being given a verdict's colour.

**A collection is a journal row saying less, and the smallness is the
argument.** Somebody else's archive, taken in to be read and remediated
rather than published, is the same work almost all the way down: it holds
articles, it renders galleys from a template bundle, and the register,
the description queue and the conformance report all read it unchanged.
A separate table would have been a copy of `journals` with two columns
missing and a second class of thing to keep working, so it is
`journals.kind`, additive, defaulting to `'journal'`.

Remediation here is re-publication rather than repair, which is why a
collection genuinely needs a template bundle the way a journal does. That
is also the thing to say out loud to anybody sending an archive: what
comes back is their content re-typeset in a Graphion template, not their
file fixed.

**What it refuses is depositing, and that is not cosmetic.** A CrossRef
deposit asserts that these DOIs are yours under your prefix and an OJS
push puts the content into your own journal's workflow. Doing either for
an archive somebody sent you to assess is a claim about ownership, and
the sort that is hard to take back once a registry holds it. So
`/crossref` leaves collections out rather than listing them as not ready,
since a row reading "missing: crossref_prefix" invites somebody to go and
supply one; the settings page drops those fields and says why; the
article and issue pages drop the links; and the five routes themselves
refuse, because a rule enforced only in a template is a rule a bookmark
walks past. JATS stays, because it describes an article rather than
claiming it.

**`new_journal.kind_of()` is the one reader.** A row written before the
column reads NULL, and a template or a query testing `kind` directly
would call that neither kind, which drops a real journal out of the
CrossRef page with nothing on the page to say so. `is_collection` and
`kind_label` are Jinja globals for the same reason: every template asks
the same function rather than each one deciding.

**And `new_journal.scaffold()` exists because the script was the
barrier.** Every other thing a stranger's archive needs had a page, and
the first step, starting the thing those pages hang off, needed a shell
on the machine, which is most of why this app stayed pointed at the two
archives it was written for. The whole body was inside `main()`;
`scaffold()` is that body with `print` and `sys.exit` replaced by a
return value and `ScaffoldError`, and `main()` now calls it. It checks
everything before it writes anything, so a refused scaffold leaves no
half-made bundle and no row. The rules stay in the module, the way
`ingest_volume`'s and `validate_galleys`' do, so a journal started from
the form and one started from a terminal are the same journal.

**`assess.read_html` reads a page the way `assess_pdf` reads a PDF**, and
reading is not behind `--validate`, because it costs what reading a file
costs. HTML states itself more plainly: an `<img>` either carries an `alt`
or it does not, so there is no structure tree to disagree with a raster
count and these numbers are exact where the PDF's are a reading. The
uncertainty moves rather than going away. A figure set as a CSS background
is not in the markup at all, so an archive that sets its figures that way
reads here as one with no figures, and whether the words in a picture are
words is as unreadable here as it is there.

**A table that is a page layout owes no headers.** Three chapters here
reproduce an annotated draft, the essay in one column and a reviewer's
margin balloons in the other, drawn as ruled boxes of live type.
`find_page_tables` reads those boxes as tables on purpose, because that is
what stops the draft and the comments interleaving into each other line by
line, and `is_bare_table_label` exists because volume 1 chapter 6 prints a
bare "Fig 2" over each box. So 24 of the archive's 65 rendered tables carry
no header cell, and reporting them as a 1.3.1 shortfall quotes a journal
for naming columns that are not columns. `assess._is_layout_table` reads a
declaration first and the cells second, the way `_is_decorative` reads an
image: measured over those 65, the 41 with a header cell have a longest
cell of 124 characters at the median and 1,419 at the most, and the 24 with
none have a longest cell of 673 at the least, so `PROSE_CELL` sits at 300
in the gap. The inference is only reached where there is no header at all.

The remedy an audit would name is not available here, and that is worth
knowing before somebody tries it again. `role="presentation"` on the table
is what drops the semantics a screen reader announces, and a Lua filter
emits it cleanly, but pa11y then fails all three chapters on WCAG F92,
"role is presentation but contains child elements with semantic meaning",
and it goes on failing with the `<colgroup>` suppressed, because `<tbody>`,
`<tr>` and `<td>` are the remaining children. ARIA says the role propagates
to a table's required owned elements and the screen readers honour it, so
this is the checker being stricter than the spec; the point is that the
galleys cannot carry the fix and keep a clean pa11y run, and which of those
to serve is an editor's call. The alternative is to stop emitting a table
for these at all, which changes `article.md` for three chapters and loses
the two-column arrangement the book prints.

Six states, and two of them are claims rather than omissions, so neither
counts as work. `alt=""` says the image carries nothing a reader needs,
which is right for a rule and wrong for a figure, and an archive that
emptied every alt to quiet a checker looks identical to a described one on
a count of failures alone. And an alt that is word for word the caption
beside it can have got there either way round: Pandoc makes a `<figure>`
of a lone image and uses its alt as the `<figcaption>`, which is how 31 of
this archive's own hand-written descriptions appear twice on the page.
Counting those as owed would quote a journal for work it has already paid
for. The label is what separates the two, since a caption names a figure
and carries its number, and `lint.looks_like_a_caption` is the one place
that test lives, as `lint.alt_is_caption` is the one place the window for
comparing an alt with a caption lives.

**A symbol font is counted in fonts, not in characters.**
`assess._page_symbol_fonts` finds them two ways and both are needed. A
family `pdf_ingest.symbol_family` knows catches a run that lands on
ordinary punctuation, which no codepoint test can see: a Wingdings open
circle extracts as an opening brace. A character in the private use area
catches a font nobody here has seen, since that codepoint is unreadable
whatever set it. The reading is asked of `symbol_family` rather than of
`_SYMBOL_FAMILIES` behind it, for the reason `_carried_description` is one
function, and `page.chars` hands back more than one character for a
ligature, so a codepoint test written for one raises on the first `fi` it
meets.

What is reported is the font, because only the font knows which picture
sits at which code and the font name is gone by Stage 2, so an unmapped
family is one reading somebody does off the page and writes into
`SYMBOL_FONT_CHARS` once, whether it sets nine characters or nine hundred.
Reporting the characters as work would be the inflation a failed-check
count already threatened above. Over this series 13 of 118 chapters set
symbol type on 21 pages in two families, both already translated, and 28
of those characters landed in the private use area.

**A structure tree is what a reconstruction could be checked against, and
`structure.py` is what reads one.** All 118 originals here carry a tree,
which is why counting that one exists answers nothing; 101 carry one that
reaches the text, at a median of 97.8% of the characters, and the other 17
tag the publisher's cover page and leave the chapter alone.
`Outline.usable` gates on that coverage rather than on existence, and
`coverage` is None where no text was read, because a zero there would be a
number reported for a reading that never happened.

**The RoleMap throws the headings away, and the file still holds them.**
InDesign exports a style that has to map two ways twice, once to its real
type and once flattened to `/P`, and the document uses the flattened one,
so `Header_A` maps to `/P` while `Header_A_1` maps to `/H2`. Applying the
RoleMap faithfully reads a chapter as having no headings at all, which is
the shape 18 of these files are in. `structure.heading_levels()` pairs a
flattened style with its numbered twin and reads the level back off the
file's own map; a name that merely ends in a number is not a twin, since
promoting `Sidebar` because `Sidebar_2` exists would invent a level. It is
the discipline `learn_layout` already follows: learned per document, never
hardcoded.

What that measured is the reason to read a tree at all. Over the 39
chapters whose tree reaches the text and names headings, **262 of 784
stated headings were missing from `article.md`**, and H5 was gone almost
entirely, 90 of 92, because that level is set at body size in italic and
`classify` read it as emphasis inside a paragraph. Ingest invented
nothing; it lost depth. `introduction-to-primary-research` states 48
headings and published 13. Every galley involved is PDF/UA-1 and
pa11y-clean, because conformance asks that a heading be marked up
correctly and not that a document keep its headings, which is why nothing
had reported it.

**So ingest reads the tree where it reaches the text.**
`pdf_ingest.apply_stated_headings` marks a line from the file's own
heading elements and `classify` lets that level win, which is the point:
size and position are exactly what miss `Header_B`. The join is the
marked content id and nothing else, so `Line` carries the ids its
characters sit in; matching on how a line looks would be the same guess
again. `extract(read_structure=False)` reads a file the way this module
read every file before, which is what the comparison was run with.

Four things that had to be got right, each of which is a test.

The marking happens **after** `strip_furniture`, because a file can call
its running heads a heading level and mean it: 21 of these originals map a
`Running_Headers` style to a heading, so the author's name and the folio
are stated headings. The furniture rule still decides what is furniture.

A level is the **book's**, where the chapter title is the top and the
galley prints that from the front matter, so `blocks_to_markdown` shifts
the shallowest level left in the body down to one. Volume 6 calls its
section heads H2; without the shift every one of them renders a level
below the title with nothing in between, and the galley's own template
already puts a body `#` at `<h2>`.

Emphasis wrapping the whole of a stated head comes off, through the
`unemphasize` the captions already use, because volume 6 names its fourth
level `Header_D_Italics` and that is how the page sets a level rather
than something a reader is meant to hear.

And two heads in a row no longer merge where the levels differ. That
merge is older than all of this and loses a chapter a heading; with
nothing stated both sides are None and it behaves as it always did.

The level rides in the block kind (`head`, `head2`, `head3`) rather than
in a third field, so the pair `assemble` has always returned is the pair
it still returns and every test that builds blocks still builds them.
`head_level()` is the one reader of that. Over fifteen sampled chapters
the heading count goes from 136 to 267 against 337 stated; what is still
short is the chapter title and the byline, which belong in the front
matter, and anything a cover page carried.

One walker, in `structure.walk`. `assess._read_structure` counts figures
and headings off its elements rather than walking the tree a second time,
for the reason `_carried_description` is one function; the two readings
agreed on this archive's figure counts before they were collapsed, which
is how that was checked rather than assumed.

**Where a structure tree exists, it decides, and the obvious subtraction is
wrong for exactly the files that have one.** A tagged PDF states how many
`/Figure` elements it holds and how many carry an `/Alt`, so what is owed is
the difference between those two. Taking the raster count as the base
instead looks equivalent: it is not, because the two readings count
different things. Volume 2's `critical-thinking-in-college-writing` tags six
figures, describes one, and embeds a single raster that clears the size
floor, the other five being vector art or too small; read the wrong way
round that chapter owes nothing, read from the tree it owes five, and five
is what the page shows. This was found by running the pass over the
archive rather than over its fixtures, which is the only way it could
have been. The raster count stays as the fallback for an untagged file,
which states nothing, and the two counts are both reported when they
disagree rather than silently resolved.

**`_may_clip` is a prefilter and not a determination.** It matches the least
a page must contain for the clip operator to be there at all, which over
this series is 197 pages against the 15 that actually clip, so reporting its
hits as clipped ink is wrong thirteen times in fourteen. Call
`pdf_ingest.clipped_glyphs`, which runs `_may_clip` itself and spares most
pages the second parse anyway. The first version of `assess.py` reported a
Typst galley as clipping ink for want of this.

The unreadable-character count calls `lint.check_unreadable_characters`
rather than carrying its own copy of the pattern. One function knows, for
the reason `_carried_description` exists.

**`register.py` records what was checked, when, and against which bytes, and
a result that is not current does not count.** `lint.run()` rendered its
results into a page and discarded them, and the two validator reports landed
beside the galley with no date and nothing saying which version of the
article they described, so "where does this journal stand" meant opening 115
pages. The register stores each run against a sha256 of the file the check
read, and `register.standing()` compares that hash with the file now on disk.

That comparison is the feature. A stored pass whose hash no longer matches is
`stale`, not `pass`, and `Rollup` counts it under `unanswered` beside the runs
that never happened. Reporting the latest row's level instead would make the
page read better the longer nobody refreshed it, with every number wrong in
the flattering direction and nothing on the page to show it; an accessibility
conformance report built on that would be citing checks that ran before the
content moved. `Standing.settled` is the one predicate every count goes
through, and `Standing.tone` decides the colour in Python so a template cannot
quietly answer it differently.

Three more distinctions are load-bearing and each would be easy to collapse.
A run is identified by its `run_id` rather than reconstructed as the newest
row per check name, because those differ the moment the set of checks changes:
a check retired from `DEFAULT_CHECKS` is forever the newest of its name, and
would go on reporting a finding nothing is looking for. `absent` is not
`fail`, because an article with no `article.pdf` owes a render rather than a
conformance failure, and folding the two would overstate remediation and
understate what already conforms; 3 of Writing Spaces' 118 articles are in
that state. And a validator that could not run records `unrun`, which is not
an answer at all: `Standing.settled` reads the level as well as the state and
`KindRollup` counts it among the unanswered. It recorded `warn` until a
corpus pass was written, and writing one made the flaw plain. On a machine
with neither tool installed, a pass over 118 articles would have reported
every one as checked, warnings and all, with nothing having executed; the
page would have read 118 of 118 answered. That is the failure this module
exists to prevent, in the one place it was not looking for it.

**The fourth kind reads the galley instead of being handed a verdict.**
Lint, verapdf and pa11y pass their results to `register`;
`register.record_pdfua()` opens `article.pdf` itself and asks what it declares
about its own conformance, through `assess.read_declaration()`. That is the
question `_compile_typst`'s fallback used to answer in a render log and nowhere
a count could reach. Typst validates PDF/UA rather than stamping it, so one
undescribed figure or one bare equation aborts the compile; the fallback then
writes the galley unconstrained, which is how an editor keeps a galley out of
it, and what ships is readable and unconformant with a log line as its only
trace.

Reading the artifact answers more than catching the compile would. A galley
rendered before any of this existed states its conformance as plainly as one
rendered this morning, so the archive could be answered for without
re-rendering 115 chapters. And the shortfall is caught however it arrived,
which it had to be: the six issue front matters that silently lost the
standard did so for want of a title and not for want of alt text. What the
artifact cannot say is why, and the render log still holds that.

Five lines go on record per galley, and the title is two fields of which one
counts: clause 5 reads `dc:title` in the XMP packet, the Info dictionary's
`/Title` is a different entry, and the summary says so where it finds exactly
that pairing. A `teacher-resources.pdf` is read into the same run, since a
second galley that lost the standard is the same hole as the first; that
leaves the run dated to `article.pdf` alone, which is the soft edge here and
is worth more than leaving the teacher galley unread. A file pypdf cannot open
records `warn`, by the rule a validator missing from PATH already follows. Run
over the archive, all 115 rendered galleys declare all five and 66 of them
carry a teacher galley that declares them too, so nothing in this series is
currently shipping through the fallback.

`assess.read_declaration()` is that reading: `assess_pdf()` without the
page-by-page counting that follows it, so there is one reader and not two.
What a packet declares is read by `pdf_tags`, beside the code that writes
one, for the reason `_carried_description` exists.

The hash is taken by the caller, before the check runs, and passed to
`record_*`. Hashing inside the write would date the run to whenever the
writing happened, which is after the reading. It is exact for one writer and
assumes the single gunicorn worker `deploy/entrypoint.sh` configures, which is
the assumption the login limiter already makes. `record_pdfua` is the one
exception and hashes for itself, because it is also the reader and there is no
gap between the two for the bytes to move in.

`check_runs` is a new table, so it goes in `db.py`'s `SCHEMA` as
`CREATE TABLE IF NOT EXISTS`, the way `conversions` does, and not in
`_apply_migrations()`, which adds columns to tables that exist. Its
`article_id` foreign key carries `ON DELETE CASCADE` on purpose: a deleted
article has to take its recorded runs with it.

Standings are read by hashing on every page load rather than cached. Measured
over the archive that is 348 files and 61 MB for 118 articles: 0.5s of hashing
and 0.8s of lookups, four to an article, and a cache keyed on mtime would be
the weak evidence this exists to replace. Two kinds read `article.pdf`, so
`standing()` hashes each file once per call rather than once per kind. The
corpus route runs the two in-process checks, lint and the declaration:
verapdf and pa11y are subprocesses with a 120s timeout each, so a pass over
118 articles belongs in a job runner rather than in a request.

**The fifth kind opens the EPUB, which nothing did.** `epub_a11y.stamp`
replaces Pandoc's accessibility block with values worked out from the
article, and writes `dcterms:conformsTo` with `a11y:certifiedBy` naming who
says so, only where the article's own checks bear it. Those are real claims
about what a reader can do with the book, and the register carried four
kinds and not one of them opened an EPUB: a false accessibility claim is
worse than a missing one, because it tells a reader the book will work for
them and they find out afterwards.

`epubcheck` is that kind, reading `article.epub` through
`validators.run_epubcheck`. Three things it does the way the others
learned to. The verdict is read off the report and not the exit code, for
the reason `assess.read_declaration` reads verapdf that way: a checker
exits non-zero both for a file that does not conform and for one it could
not open, and only the first is about the document. Warnings without errors
are a pass, because epubcheck warns about what a reading system tolerates.
And the tool is called by the path `shutil.which` returned, since the
launcher is `epubcheck.bat` on Windows and `CreateProcess` will not run it
from the name; it is a jar with a launcher beside it, so `EPUBCHECK_PATH`
overrides, the way `PANDOC_PATH` does.

**`validate_galleys.py` now leaves a kind out rather than refusing the
pass.** Refusing outright was right while the two tools came from the same
download and wrong at three: epubcheck is a separate install, and verapdf
and pa11y should not wait on it. The reason for refusing is about one
kind's rows, so writing none of them answers it, and the run says which
tool it could not reach.

**It found two real defects on its first run, and that is the argument for
it.** A stylesheet may not reach outside the container, and both bundles
import EB Garamond from Google Fonts: epubcheck reports RSC-006 on it, so
every EPUB either journal has ever produced was invalid. The bundle's own
`@import` is right for the HTML galley, which fetches the font, and the PDF
never sees the stylesheet, so neither of the other two checks could see
this. `conversion.stylesheet_for_epub` ships a copy without the remote
rules, written to `.epub.css` beside the article so the bundle is never
edited, and only an `@import` of an absolute URL goes: a relative one names
a file Pandoc carries in, and a remote `@font-face` is a rule these bundles
do not use.

The second was a footnote reference in an article's **abstract**, which
becomes a dangling fragment: Pandoc puts the abstract on the EPUB's title
page and the note's definition in the body, so `#fn1` names nothing in the
file that links to it (RSC-012). It resolves in the single-file HTML
galley, which is why nothing had seen it. `8-diab` and `12-laflen` both
carry one.

`abstract_for_epub` resolves it, and which way depends on whether the body
refers to the same note. Where it does, the marker comes off the abstract
and the reader meets the note where it is printed. Where the abstract is
the only reference, the marker **moves** to the end of the body's first
paragraph, because taking it off alone would leave the definition pointed
at by nothing and Pandoc drops such a definition with a warning and no
output: the note would be gone from the book.

Folding the definition's prose into the abstract was tried first and is
wrong for the case it fires on. `12-laflen`'s only abstract reference is
the licence notice, so the abstract came out ending "...visit
http://writingspaces.org/terms-of-use.)" in parentheses. A licence belongs
in a note the galley carries, not inside the summary of the argument, and
the licence is the field in this archive that least tolerates being
rounded off. The marker is also kept off a heading, an image, a quotation
and a definition, since the first prints it inside a heading and the last
would point a note at itself.

Written into `.epub.md` rather than into `article.md`, which stays the one
canonical copy the way `.chapter.md` and `.teacher.md` do, and the moves
go into `conversion.log` under "EPUB abstract", because a galley whose
abstract reads differently from another galley's is something an editor
has to know.

**Both chapters now validate with no errors and no warnings**, and
`12-laflen` keeps its licence note.

Nothing in this archive has an EPUB except one chapter, because the EPUB
renders on demand and none had been rendered. So the kind reads 117
`absent` and one `never`, which is the distinction worth having: `absent`
is a render owed, `never` is a file nothing has checked. Rendering that one
also confirmed the container is sound, with `mimetype` first and stored,
both figures carried by `--resource-path`, and `epub_a11y`'s claims
accurate: `alternativeText` asserted because both figures are described,
and no `dcterms:conformsTo` because one of them sets text as a picture.

**A level says whether, and a journal asks how much first.**
`lint.LintResult` carries `units`, the count behind its summary, and
`register` stores that beside the finding so an archive can be totalled.
`Rollup.work` adds the units up; `WORK_ROWS` declares which ones a page
shows and what to call them. Over Writing Spaces it comes to 119 units
outstanding: 115 figures carrying text as a picture, 2 whose alt text says
only that they are undescribed, and 2 the prose refers to and the galley
does not hold, against 201 figures already described by hand.

Three rules hold it together. A unit name belongs to exactly one check,
because the rollup sums a name across articles and two checks both
reporting `figures` would double every figure in the archive;
`check_images_of_text` reads the same images `check_alt_text` counts and
deliberately does not count them again, and
`test_no_two_checks_claim_the_same_unit` runs every check over the same
bodies to hold that. A passing result carries its units too, or the
denominator is only the articles with something wrong with them. And only
an article whose lint run is current is totalled, by the rule the rest of
the register runs on: a work total drawn from runs taken against content
that has since moved would drift the flattering way and say nothing about
it, so `Work.note()` carries the coverage next to the number.

`units_json` is a column added to `check_runs` by `_apply_migrations()`,
which is where a column on an existing table goes; the table itself was new
and so went in `SCHEMA`. A row written before it reads back as no units
rather than as zero.

The counts were always worked out and then written into a sentence, which is
why `assess.py` read one back with a regex over `lint`'s own prose. It takes
the number off `units` now, and that was the last place in this codebase
reading a number out of its own output.

**A tool that is not installed is not a result.** `validate_galleys.py`
runs verapdf and pa11y over a journal and records each through `register`.
It is a script rather than a route because each is a subprocess with a 120
second timeout, so a pass over 118 articles is an hour at best; the corpus
route runs only the two in-process checks for the same reason.

It refuses to start where a tool is missing, and the reason is what makes
refusing cheap. A recorded run is the newest run for its kind, so a pass
with verapdf uninstalled would write "not checked" over every verdict a
real pass had left, and `register.latest_run` would hand that back as the
current answer: results that cost an hour to get, replaced by rows that
answer nothing. The two validator routes in `app.py` call `available()`
first for the same reason, since the button has the same exposure one
article at a time.

A tool that is installed and then cannot answer is a different fact and is
recorded. A galley verapdf times out on has told you something about the
galley; a laptop without verapdf has told you something about the laptop,
and only the first belongs in a register about content.

`--skip-current` leaves out an article whose run is already current, which
is what makes a second pass cheap and an interrupted one resumable. A stale
run and an `unrun` one are both back in the plan, since neither is an
answer. The report JSON lands beside the galley exactly where the
per-article button writes it, so the article page shows what the pass
found.

**Neither tool is an executable on Windows, so call the path and not the
name.** verapdf installs a `verapdf.BAT` launcher and npm writes a
`pa11y.CMD` shim. `shutil.which` finds both through PATHEXT, and
`CreateProcess` runs neither from the bare name, so
`subprocess.run(["verapdf", ...])` raises FileNotFoundError while
`verapdf_available()` says the tool is there. That pairing is the worst of
the three answers available, because the probe gates the call: the register
would have taken 115 crashes from a tool it had just confirmed was
installed. `run_verapdf` passes the path `shutil.which` returned, which
`run_pa11y` already did. Installed here at `C:/Users/jlewis2/verapdf`,
which is not on the system PATH; the shell that runs the pass has to put it
there.

**Galleys are PDF/UA-1.** `conversion._compile_typst()` compiles every PDF
with `pdf_standards` set from `config.PDF_UA_STANDARD`, which is what emits
the conformance identifier and the ViewerPreferences `/DisplayDocTitle` entry
that an accessibility audit checks for (ISO 14289-1 clause 5; WCAG 2.4.2).
Typst validates the standard rather than merely declaring it, so content that
cannot conform aborts the compile. The helper falls back to an unconstrained
render and logs why, so an editor never loses a galley to this, and
`register.record_pdfua()` reads the galley afterwards so the fallback is
counted rather than left in a log nobody totals. The usual cause is an image
with no alt text, which `lint.check_alt_text` fails on first. A bound issue is as conformant as its parts and no more, which is what
`pdf_tags.py` is for.

**An equation is the other thing Typst refuses, and it refused silently.**
A `math.equation` carrying no `alt` aborts the compile the way an undescribed
figure does, and Pandoc's Typst writer emits a bare `$...$`, so one formula
anywhere in an article sent `_compile_typst` down the fallback path above and
the galley shipped with no conformance identifier. Nothing reported it either:
`lint.check_alt_text` matches Markdown image syntax, an equation is not an
image, and the article linted clean. It had
never fired only because neither journal here had set an equation yet, so a
journal with mathematics in it would have hit this on its first article.

`filters/math-alt.lua` puts the `alt` on, by wrapping each equation in a
content block that sets it. That leaves Pandoc to write the math, which
matters: the TeX to Typst translation (`\frac{a}{b}` to `frac(a, b)`,
`\bar{x}` to `macron(x)`) is Pandoc's, and a second copy of it in a filter
would be a worse one. The filter is app level rather than per journal, unlike
the figures and journal filters beside it at the call sites, because how a
caption is set is a journal's design and whether a formula can be read aloud
is not; the accessible half of the HTML template living in one bundle is
already how this codebase learned that a per journal copy is a copy that does
not travel.

What the equation says aloud is decided in `math_alt.py`, and the filter only
emits a sentinel holding the expression hex encoded, which
`conversion._fill_math_alt` substitutes. Python owns it because
`lint.check_math_alt_text` reports the same descriptions the galley carries,
and two copies of that judgement would drift apart; hex because the sentinel
has to survive a Typst string literal and a formula is mostly backslashes and
quotation marks. Any new path that renders Markdown to Typst needs
`_math_alt_filter_args()` and `_fill_math_alt()` both, or it is back where
this started. `_md_to_typst_fragment` has them, because the issue front
matter is where this codebase has already lost conformance once without
noticing.

`speak()` reads only a vocabulary it can read one way and returns None for
everything else, which is the point of it rather than a shortfall. A formula
read half right is present and wrong in a galley that passes every audit: a
reader told "a over b over c" for a nested fraction has been told something
false, and no checker can see it. So a compound numerator carries an explicit
end marker, since the page shows a grouping that speech does not, and
anything outside the vocabulary declines whole rather than in part. The tilde
is the plainest case for leaving a symbol out: it reads "is similar to" in
geometry and "is distributed as" in statistics, the expression cannot say
which, and so it declines. An expression that declines gets
`math_alt.undescribed()`, which keeps the galley conformant and leaves
`lint.check_math_alt_text` counting what is owed, exactly as
`undescribed_alt` does for a figure whose page printed no caption.

An author's own reading always wins and is kept by hand in the article's
`math-alt` front matter, keyed by the expression as written and matched on
whitespace alone. Write the key in single-quoted YAML, where a backslash is
literal; double quotes need every one of them doubled, and getting that wrong
aborts the render with a YAML parse error rather than losing the key quietly.
It is the third entry in `CARRIED_FIELDS`, for the reason the other two are
there: nothing can derive it, and losing it fails no check and changes no
galley to look at.

The HTML, EPUB and JATS galleys need none of this. Pandoc's writers emit real
MathML with an `application/x-tex` annotation, so the filter is gated on
`FORMAT == "typst"` and a raw Typst inline in the HTML would be a
regression.

**An issue has an address.** `/accessibility/<slug>/issues/<id>` carries
the same rollup, work table and article list for one issue, and the
heading on the journal page links to it. It was a heading and nothing
else, so "volume 2 stands here" could only be said by sending somebody the
whole journal and telling them where to scroll.

`app._issue_label()` names an issue, once, because the journal page groups
its headings by that string and the issue page titles itself with it: two
copies would drift and the first thing a reader would notice is a heading
that does not match the page it opened. The three tables are macros in
`templates/_register_tables.html` for the same reason, and the register
styling moved into `static/style.css`, where it should have been before a
broken `.tally` selector survived being written into two templates.

**The conformance report is derived, so it cannot say more than the checks
found.** `acr.py` and `/accessibility/<slug>/acr` put all 50 WCAG 2.1 Level
A and AA criteria on a page with a support level against each, the checks
that back it named on the row, and the date stamped. An ACR typed by hand
is a snapshot of somebody's belief on the afternoon they wrote it and
starts drifting immediately; this one goes stale visibly, because a run
taken against content that has since changed stops counting and the
coverage drops rather than the levels quietly staying good.

Three rules decide every row and each is there because the opposite is the
easy mistake.

A criterion with no check behind it reads `Not Evaluated` and never
`Supports`. That is 14 of the 50, which is the honest shape of a generated
report rather than a shortfall in it: most of WCAG cannot be checked by a
machine, and a report that quietly filled those in would be harder to catch
than a hand-typed one because it would look systematic. The rows that do
carry a level carry a named check with them.

`Not Applicable` is a claim too, so it is made from evidence. The criteria
about captions, pointer gestures and form errors do not engage a
publication with no media, no forms and no scripts, but that is a fact
about the content, so `acr.survey()` reads it off every article's source
and a journal whose articles could not be read makes no applicability
claims at all. 2.1.1, 2.1.2 and 2.4.3 are deliberately not in that set: a
galley with no scripts still has links, and a link is functionality, so the
honest answer is that nobody has tabbed through one.

And a level is derived only from the articles the register can currently
speak for, with the count said on the row. "115 of 115 pass" under a
journal of 118 would otherwise leave a reader working out where the other
three went.

2.4.1 and 2.4.7 are backed by the template bundle rather than by a per
article run, and `tests/test_template_bundles.py` reads them through the
same predicates in `acr.py`, so the report cannot claim a criterion that
test would fail on. Over Writing Spaces the report comes out 11 Supports,
2 Partially Supports, 23 Not Applicable, 14 Not Evaluated, the two
shortfalls being 1.1.1 at 117 of 118 and 1.4.5 at 81 of 118.

**The EPUB declares what a reader can do with it, and Pandoc's version of
that is two claims it has not checked.** Pandoc 3 writes an accessibility
block into every EPUB it converts: `accessMode: textual`,
`accessModeSufficient: textual`, `accessibilityFeature: alternativeText,
readingOrder, structuralNavigation, tableOfContents`, and
`accessibilityHazard: none`. The same block every time. `alternativeText`
is asserted whether or not a single figure carries a description, and
`accessModeSufficient: textual` says a reader who cannot see the pictures
is missing nothing. For a chapter with an undescribed figure both are
false, and a false accessibility claim is worse than a missing one: it
tells a reader the book will work for them, and they find out afterwards.

`epub_a11y.describe()` works each value out from the article and
`epub_a11y.stamp()` replaces Pandoc's block rather than adding to it, so
two `accessModeSufficient` values never sit side by side contradicting each
other. The counts come from `lint`, which already works them out for the
accessibility page, so what the EPUB says and what the page reports cannot
drift. `MathML` names the markup, which Pandoc emits either way; whether a
formula also carries a reading is what the conformance claim turns on.

`dcterms:conformsTo` is written only where the article's own checks bear
it, with `a11y:certifiedBy` naming who says so. WCAG 2.1 AA includes 1.4.5,
so a chapter that sets words as a picture does not conform however well the
figure is described, and it gets the discoverability metadata, which every
publication owes, and no claim. Over Writing Spaces that is 78 claiming and
37 withholding, all 37 for 1.4.5. `accessibilitySummary` is written either
way and says what is not true as well as what is, because a catalogue
prints it verbatim.

Pandoc's `--epub-metadata` cannot carry any of this: the `<meta property>`
elements in that file are dropped and the defaults written instead. So the
package document is edited after Pandoc has written it, which means
rebuilding the zip, which means putting `mimetype` back first and
uncompressed. That is what a reading system checks before it trusts
anything else in the container, and a rewrite that deflates it produces a
file that opens nowhere while every other test passes.

**The EPUB had never carried its figures.** Pandoc resolves a relative
resource path against the working directory rather than against the file it
is reading, so a body saying `assets/figure-p007-1.jpg` found nothing and
every image was dropped with a warning on stderr. `--resource-path` set to
the article directory fixes it; one chapter went from 22 KB and no pictures
to 229 KB and five. Nothing had noticed because the EPUB renders on demand
and none had ever been rendered in this archive, and because the HTML
galley sits in the article directory, where a browser resolves the same
path correctly.

**The accessible markup belongs to the bundles, not to the journal that
got remediated.** Writing Spaces had a skip link, a `<main>` landmark,
`aria-labelledby` pointing at real headings and a licence statement; LiCS
had none of them, named its sections with `aria-label`, and had no
`:focus-visible` rule at all, so tabbing a galley showed nothing.
`new_journal.py` clones LiCS, so every journal added would have started
from the worse of the two and the remediation would have stayed where
nothing copies it.

The fix raised LiCS rather than switching which bundle is cloned, because
that also fixes the galleys LiCS is already publishing.
`tests/test_template_bundles.py` reads whatever is under
`content/journals/*/template/` and checks each one, so the contract covers
a journal added tomorrow without anybody remembering to add it. Seven of
the eight checks it held at the time would have failed on the LiCS bundle
as it stood.

**Contrast is checked there too, because pa11y cannot reach it.** Both
bundles declare their colours once as custom properties and override them
per media query, so the variables are the palette and `acr.palettes` reads
them without needing a cascade engine. pa11y does compute contrast and
backs 1.4.3 in the report, but it renders a page with default preferences,
so whatever a bundle declares for `prefers-color-scheme: dark` is exercised
by nothing: Writing Spaces carries a dark palette and a print one, and LiCS
carries neither. `text_contrast_failures` checks every palette's text
entries against `--paper` at 4.5:1 and names the palette and the entry in a
failure, so "the stylesheet is wrong" is not the whole of the report.
Measured today, LiCS reads 9.3 to 16.8 and Writing Spaces 7.0 to 18.4
light, 8.5 to 14.7 dark.

Only text is asserted on. A rule or a frame edge is left alone because
1.4.11 asks 3:1 of a meaningful graphic and a decorative hairline is
neither: LiCS sets `--rule` at about 2:1 against its paper, and reporting
that would quote a journal for a line nobody has to see. A palette entry
naming another variable is left unresolved rather than scored, by the rule
`register.UNRUN` follows.

Writing an `_MEDIA_RE` for the stylesheet is what broke `survey()` while
this was being added. `acr.py` already had one, the pattern that decides
whether a journal publishes video or audio at all, and a second definition
of that name silently replaced it, so every applicability claim about media
turned on whether the stylesheet held an `@media` block. The pattern for
the stylesheet is `_CSS_MEDIA_RE`, and
`test_content_that_does_engage_a_criterion_is_not_waved_through` is what
caught it, which is the third time a name collision has done real damage in
this codebase after `_read_images` and the one-line description reader.

Two of those checks pair the markup with the stylesheet, and that pairing
is the point of them: markup without the CSS puts a visible "Skip to the
article" link above every title, and CSS that takes it off screen with no
`:focus` rule hides it from the one reader it exists for. `aria-label` on a
section that has a visible heading is the other half: it replaces the
heading text with a second copy that can drift from the first, so a section
with a heading names itself by that heading and a footer without one keeps
`aria-label`.

Adding the licence to the LiCS template made a dormant bug live, which is
this whole item in miniature. The LiCS journal filter still walked the
whole document with the URL filter, and that filter inserts soft break
points into long URLs, so `<wbr>` went through the licence href and the
link pointed nowhere. Writing Spaces had been fixed for exactly this and
LiCS had not. Both now walk `doc.blocks`, and a Pandoc-gated test renders
each bundle and reads the hrefs back.

**A bound issue is tagged by merging, not by re-rendering.** Adding a page to
a pypdf writer copies the page. The structure tree, the `/ParentTree` that
reaches it from each page, and `/MarkInfo` all hang off the source catalog and
none of them comes with a page, so the obvious concatenation of conformant
galleys is one untagged file. Those are the four failures an audit reported
against every `issue.pdf` in this series while all 115 articles in them
passed: not tagged, no document title, no XMP metadata, link annotation not
tagged. The missing title is worth knowing about, because the old code did
set one. It set `/Title` in the Info dictionary, and clause 5 reads `dc:title`
in XMP, which a concatenation carries no trace of.
`pdf_tags.concatenate_tagged()` rebuilds both trees from the parts instead.
Each source's elements are copied with `/Pg` repointed at the page that page
became, its `/ParentTree` keys shifted past every source before it, and each
copied page's `/StructParents` shifted to match, so what the bound file
carries is the tagging Typst already validated chapter by chapter. Compiling
the whole issue as one Typst document would also have worked and is the wrong
trade: the bound issue would then be a second rendering of each chapter rather
than the one the standalone galley serves.

Four things do not survive a plain copy and each one fails silently. A
`/ParentTree` key is a per-document counter, so two sources both begin at 0
and the second overwrites the first; every page of the first then resolves
into the second's elements, which no checker sees and a screen reader reads as
the wrong paragraph. An `/OBJR` is the entry that makes a link annotation
tagged, and it names the annotation object, which the page copy replaced with
a new one; a dangling `/OBJR` is itself a conformance error, so one that
cannot be repointed is dropped and counted rather than written out.
Repointing it is only half of a tagged link, and having only that half is
the quietest shape in this file: a checker satisfies ISO 32000 7.18.5 from
the annotation inwards, through its own `/StructParent` into the parent tree,
expecting the element that holds the `/OBJR`. `/StructParent` is the same
per-document counter as a page's `/StructParents`, so shifting pages and not
annotations leaves every link indexing whichever element its own chapter
happened to number. All 61 links in the series bound that way: the `/OBJR`
resolved, the merge counted each one tagged, and an audit reported every one
untagged, which is how `issue.pdf` still failed the fourth of the four
failures above while the report said PDF/UA-1. The count of tagged
annotations cannot stand in for the round trip, so the merge now walks it
from the annotation and `MergeReport.unresolved_annotations` names the pages.
And an
element `/ID` has to be unique across a document, while Typst numbers them per
chapter from the same origin, so each source's ids are prefixed and the
`/IDTree` is rebuilt over the prefixed names, sorted.

Before it writes, the merge follows every page's `/StructParents` back into
the tree it just built. The keys and the pages come from the same offsets, so
they agree by construction, and the check is there because this is the one
failure with no symptom: an unreachable page renders identically, reports
itself as tagged, and reaches a screen reader with nothing above it.
`MergeReport.unresolved_pages` numbers any that do not resolve, and
`assemble_issue` reports them.

The merge carries conformance; it cannot create it. `concatenate_tagged`
stamps `pdfuaid:part` only where every part declared it, no part arrived
untagged, no annotation was dropped, every page resolves, and every link
reaches its own tag from its annotation. A part that
falls short is named in the report `assemble_issue` passes out as
`AssemblyResult.notes` and the assemble route flashes. That gate is what
found the other half of this bug: the issue front matter set no
`document(title:)`, so `_compile_typst` fell back to an unconstrained render
for all six volumes, and nothing said so because `render_front_matter` passed
no log path. Three roman-numbered pages per issue were tagged and claimed
nothing, and no merge can claim it on their behalf. Both halves are fixed; the
front matter now sets a title and passes `log_to`, so a future fallback is on
the record.

**PDF ingest infers structure; it does not read it.** A DOCX still knows what
a paragraph is, so Pandoc can be handed the file. A PDF knows only where ink
sits, so `pdf_ingest.py` reconstructs paragraphs from the first-line indent,
heads from type size and centring, emphasis from font names, and word breaks
from a vocabulary built out of the document itself. Every one of those is a
judgement that can be wrong, so the upload route says so to the editor, and
new heuristics need a case in `tests/test_pdf_ingest.py`. The geometry is
learned per document rather than hardcoded: a series that redesigns between
volumes should degrade, not silently misread. Use pdfplumber, not PyMuPDF,
which is AGPL and would reach the whole deployed app.

**Ink a page clips away was never printed.** A content stream can set a
clipping path with `W` or `W*` and then draw past it, and what falls outside
the path does not appear on the page. pdfminer parses both operators and does
nothing with them, since `do_W` and `do_W_a` are empty method bodies, so every
clipped glyph is reported as though it were ink. Volume 1's chapter 6
reproduces draft Word pages inside ruled boxes and lets the text overflow the
box; the overflow and the prose beside it sit at baselines within pdfplumber's
3pt tolerance, so `extract_text_lines` read the two as one line and the
chapter published `IW ue sseindc etrheliys h ocpaeu tai olenssaorny`, two
texts merged character by character in x order. The same chapter published a
duplicate of several passages, the clipped overflow collected after the Works
Cited, and the bare `Fig 2` to `Fig 5` labels that Word prints over its own
text frames and the book prints nowhere.

So the question each glyph has to answer is not where it sits but whether the
page printed it, and the content stream answers that directly.
`clipped_glyphs` reads the clip with an interpreter of its own,
`drop_clipped_ink` filters the page, and `extract` calls it at the top of the
page loop and counts what it dropped into a note. Nothing is inferred from the
look of the page. The obvious reading of this defect is that the two streams
are columns to be separated by the horizontal gaps between their characters;
they are not columns, because they overlap in x, so there is no boundary to
find.

Two coarser attributions pass on that chapter and destroy others. Every glyph
of the figure carries `tag='PlacedPDF'` and no body glyph does, so taking the
union of the clips set inside each marked-content section and dropping that
section's glyphs outside it looks sound; `11Cicchino` page 11 is a ruled table
whose cells each set their own clip, the union covers only some of them, and
1,760 printed characters of the table fall outside it. Dropping anything
outside any clip on the page is worse. `antlitz--taking-flight` page 10 and
`purdy--wikipedia-is-good-for-you` page 9 set a clip for an image while no
marked-content section is open, so the whole body of each page is untagged and
outside it, which costs 1,118 and 1,614 characters of ordinary prose. Only
per-glyph attribution survives the series, and that needs the interpreter.

The reader has to get four things right, and each of them cost something in
testing. The clip is part of the graphics state and pdfminer's is not: `do_q`
and `do_Q` stack the matrix, the text state and the graphics state, so the
clip is carried in overrides of both, or a frame set for one figure goes on
clipping the rest of the page. `curpath` holds the operands as the stream
wrote them, in user space, because applying the CTM is the device's job, so
the reader applies it itself. A clip that is not a rectangle comes out too
large, since a curve contributes its control points and their box contains the
curve. And `outside_clip` asks whether the clip removes a glyph altogether
rather than whether it touches it, because a box reported a fraction of a
point past the frame it sits in is far commoner than one the frame genuinely
halves. Those last two err in the same direction on purpose: a clip read too
large is the better failure, because the ink it keeps was drawn where the page
prints nothing and costs a reader a stray character, while one read too small
drops a word that was printed.

`drop_clipped_ink` runs before `find_page_tables`, not merely before line
assembly. Volume 2's chapter 3 was carrying 71 characters of a comment balloon
that the page truncates inside a detected table, so the galley printed inside
a cell text the book does not show. That is the failure
`drop_lines_inside_tables` exists to prevent, and it is invisible for the same
reason.

The second parse roughly doubles the cost of a page, so `_may_clip` reads the
raw stream for `W` followed by a non-alphanumeric byte, which is the least a
page must contain for the operator to be there at all. It matches 197 of the
series' 1,965 pages and misses none of the 15 that clip, so nine pages in ten
skip the second reading; an ordinary chapter costs about 3% more, and chapter
6, which clips on ten pages, about 75%. Matching more than the operator only
costs a parse. Matching less would lose a page, which is why the test is on
the byte and not on `W\s+n`.

Both readings have to be of the same page for a glyph box to mean anything, so
`clipped_glyphs` compares its own glyph count with `len(page.chars)` and
returns nothing when they disagree. They never disagreed across this series,
and a page where they ever do comes through as it always did.

**The chapter does not always begin on page one.** The standalone chapter
download in volumes 1 to 3 opens on a page the bound book does not have: the
series boilerplate, the publisher's copyright page with its CIP block, and
the licence, printed above the chapter so a reader who found the chapter
alone can tell what it came from. Read as content it does real damage, and
all of it quiet. `extract_front_matter` consumes the title and byline from
that page, so the chapter's own title and byline are left in the body and the
galley prints them twice; the boilerplate lands in `abstract`, which the
template prints under an **Overview** head, with the byline running inline
inside it and the list of download sites flattened to prose; and the CIP
block arrives as a footnote. 49 of the series' chapters published that way.
`is_cover_page` wants two of its three marker groups present, because a
chapter may well discuss a Creative Commons licence and none of them prints
a CIP block to discuss, and `count_cover_pages` looks only at the first page
or two, because a cover page that is not at the front is not one. The drop
happens before `learn_layout`, so the cover's own type cannot vote on what
the body size is, and before `build_vocabulary`, so
"Cataloging-in-Publication" is never a word the chapter knows. Volumes 4 to 6
set no such page and are untouched.

**The largest type on an opening page is not always the title, and
`is_initial` is the one test for that.** A dropped initial is set far
larger than anything else on the page: `The Informed Writer` sets its at
51pt against a 20pt chapter title and a 10pt body. Reading the largest
type as the title gave two of its chapters the titles "B" and "O", left
the real title to come through as a body heading, and stranded the rest
of the opening sentence beside it as "y making explicit the sources of
your ideas". The chapter published no title and a heading it should not
have had.

It is tested on the text and not on the size, because the size does not
separate the two shapes this takes. That initial is 5.1 times the body
and `classify` calls it a `dropcap`; the stray capital on the Graff
chapter's opening page is 16pt against a 14.5pt title, which no size rule
tells from a title at all. What both have in common is one letter on the
line. A digit is deliberately not caught, because a chapter number set on
its own line is part of the title block and `extract_front_matter` reads
it off the front of the joined title.

**Three things follow from taking it out, and each was a separate
defect.** An initial ends the front matter, because a dropped initial is
the page saying the body starts here: without that, the prose it opens
read as the overview and the first sentence went into `abstract`. An
initial on a line of its own is joined to the paragraph below it, through
the same `split_dropcap` that already decides whether a space belongs, so
"B" and "y making explicit" become "By making explicit" while "A" and
"few semesters" become "A few". And the lines set beside it stop reading
as a block quotation, since they are indented to clear the initial and
that is indistinguishable from a quotation's inset by position alone.
A single-letter line that is too small to be an initial is dropped and
recorded in `report["stray_initials"]`, kept apart from `declined_heads`
because one list holding both would make the count mean two things.

**None of this could have been found here.** Neither LiCS nor Writing
Spaces sets an initial that pdfplumber hands back on a line of its own,
so no fixture and no corpus pass over this archive would ever have fired
it; it took running the pipeline over a third publisher. Measured the
other way round as well: re-ingesting ten Writing Spaces chapters with
the change in place produced identical word counts, heading counts and
titles, and no title in the 137 articles held here is a single character.

**A footnote is not always numbered.** The series marks the licence note on a
chapter's opening page with an asterisk, which falls past `_NOTE_RE` and was
written out as it was read. Markdown then reads the asterisk as a list marker,
and 69 chapters printed their licence as a bulleted item in the middle of the
text. `escape_list_marker` escapes a leading bullet or numbered-list marker
on a note that is not written out as a footnote definition, which leaves the
printed text as the page set it. Where it puts the backslash matters: a
backslash escapes punctuation and nothing else, so it goes in front of a
bullet and after the digits of a number, and in front of a digit it is not
an escape at all and Pandoc prints it. The licence belongs in the body: a
published chapter prints its own terms and `should_print_license()` relies
on finding them.

**A numbered note nothing refers to is not a footnote.** Some chapters print
an endnote section headed "Note" or "Notes" at the end, and `_NOTE_RE` reads
its numbered item exactly as it reads a footnote at the foot of a page, so
`blocks_to_markdown` lifted the text out from under its own heading and
wrote it as a Markdown definition. Pandoc drops a definition nothing
references, with a warning on stderr and nothing in the document, so four
notes across volume 2 printed in neither galley: the acknowledgement in
`the-complexity-of-simplicity` crediting by name the student who
photographed the whiteboard work the chapter is built on, both of
`everything-changes`, and one of `reading-games` whose own text says it is
speaking in a footnote. Three of the four are an author crediting other
people, which is the part of a chapter a pipeline has least business
dropping. So a numbered note stays where the page put it unless something
refers to it, counted over the blocks and over the abstract as well, since
that is front matter rather than a block and a reference in it does resolve
(`12-laflen` carries one). Two of the four are footnotes whose superscript
marker was never read rather than endnotes, and there is no raised digit in
those chapters for `_superscript_runs` to find, so they are kept near where
they were printed without being reattached to a sentence. That is the same
trade as `undescribed_alt`: in the document imperfectly beats absent.

**Text set in a symbol font is not text.** A symbol font stores pictures at
ordinary character codes, so extracting a Wingdings run gives punctuation:
byte 0x7B is an open circle and arrives as `{`, byte 0x4A is a smiling face
and arrives as `J`. Others land in the private use area as U+F0xx, which is
worse, because a private use codepoint means nothing to a screen reader and
Typst validates PDF/UA rather than declaring it, so one of them aborts the
compile and the chapter ships without the conformance identifier. Only the
font knows which is which and the font name is gone by Stage 2, so
`SYMBOL_FONT_CHARS` and `translate_symbol_char()` do the substitution in
`pdf_ingest.py`, during line assembly, where it is still in hand. Every
entry was read off the page it came from; subsetted archive encodings need
not agree with a published chart. Match on the whole family after the
subset prefix, never a substring: `OpenSymbol` and `SymbolMT` decode their
bullet correctly already and must be left alone. `table.extract()` strips
the font off, so `_symbol_translations()` rebuilds the mapping from the
chars inside the table's box; a code that appears there both as symbol and
as text is left alone, since the extracted string carries no positions.
`lint.check_unreadable_characters` is the backstop for whatever a new
source brings in that the table does not know.

**Figures come out too, and the caption is the hard part.** `extract()` takes
an `assets_dir`; given one it writes every embedded raster there and places it
in the body. An image qualifies by `big_enough()`, which measures each
side against its own floor: `MIN_FIGURE_PX` for the longer, a much smaller
`MIN_FIGURE_THIN_PX` for the shorter. Testing both sides against the one
number threw away a five-stage flowchart 315 by 34, because a figure set to
the full text measure is often short and this archive's measure is about
315pt. Size rejects a rule; the furniture rule rejects a publisher's mark,
which is why relaxing the floor does not let every volume's cover thumbnail
back in. A raster is re-encoded to PNG unless its own suffix is already
a web format, and PNG has no CMYK, so `for_png()` converts a press image on
the way out. Without it PIL raises and `extract_figures`' `except` drops the
figure in silence, which is how volume 6 lost a flowchart; 50 of the series'
figures are CMYK, and only that one needed re-encoding because the rest are
JPEGs written through as bytes. Name the modes that carry alpha rather than
testing for an "A" in the mode string, since LAB has one. pypdf is asked for the rasters because it resolves the stream
filters and names the format; pdfplumber reads the captions, since the lines
are already being read there. A figure is paired with a caption by page and by
order down the page.

Three things about captions are easy to get wrong, and each cost this archive
figures. A caption is set a point smaller than the body, which is also what a
footnote is, so `classify` reads one as the other: a caption therefore has to
start its own block (`is_caption` in `assemble`) or it is appended to whatever
footnote precedes it, and it has to be emitted in place in
`blocks_to_markdown` or it is collected to the end of the chapter with the
notes. And punctuation cannot tell a caption from a reference to one, because
the archive writes all three of "Figure 4.1: ", "Figure 3.3. " and
"Figure 15.1 "; what separates them is the capital that follows, since a
caption continues with the figure's name and prose continues with a verb
("Figure 7.6 shows that"). The capital is still required but not first,
because four captions in the series name a quoted title and put a left
quotation mark there instead: `16-vankooten`'s Figures 1 and 2 both begin
with "A College Collage", `14-blakesley`'s Figure 2 and
`assessing-source-credibility`'s Figure 3 the same way. Those two figures of
`16-vankooten` were the ones that looked uncaptioned, and the cost was not
the caption but what followed from it, below. Measured over the archive, 172
captions follow their label with a capital, 4 with a quotation mark, and the
12 lines that are prose referring to a figure all continue in lower case, so
admitting the quotation mark lets none of them through. `is_table_caption`
has the same shape and the archive holds no instance of it.

The label itself is abbreviated three ways, consistently within a volume and
not across the series: volume 2 prints "Fig. 1." over all seventeen of its
captions, volume 6 prints "Fig 1.0", and the rest print "Figure 1". Matching
only the long form read volume 2 as a book that captions nothing and sent
twenty of its twenty-two figures to the undescribed pile with their
descriptions sitting in the text above them, so `_FIGURE_CAPTION_RE` takes
all three. The capital-letter test still does the work of telling a caption
from a reference, which is what keeps "Fig. 1, we see that" out.

A caption may also be set in italic, so it arrives wrapped in emphasis
and a pattern anchored at the start never sees the label. `unemphasize`
takes off wrapping that covers the whole line, and only that: emphasis
inside a caption is the caption's own. One figure in volume 2 was
printing after the Works Cited for want of this. `_caption_key` strips
it too, and that is the half that actually places the figure:
recognising the caption only gets it into `caption_at`, while the key
is matched between the caption as the page prints it and the caption as
the block holds it, and only the block has been through `_line_text`.

A chapter can print more captions than it has images: `beyond-black-on-white`
captions five figures and embeds one, because the other four are set as live
type rather than placed as pictures. Pairing is by page and by order down the
page for that reason, never by counting captions off against images.

A figure goes in as an image and a hard line break above its caption, in one
paragraph, and never as a lone image in one. A lone image becomes a Pandoc
Figure, and the figures filter numbers every Figure from 1 in document order,
which would print "Figure 1." over a caption reading "Figure 7.1" and leave
every "see Figure 7.3" in the prose pointing at the wrong picture. A
reconstruction keeps the printed numbering.

**A figure whose page printed no caption is placed by the hole it left.**
With no caption to be paired with it has no position either, so it used to
follow the last captioned figure before it or close the document. 35 figures
in 14 chapters came out that way, and volume 2's
`the-complexity-of-simplicity` captions none of its seven collages, so there
was no last captioned figure and all seven closed the document together,
printing after the Works Cited in a chapter whose own prose calls them a
visual essay embedded in the following pages.

A figure is set into the text block, so the lines part around it and leave a
gap many times `layout.line_pitch`. That gap is a record of where in the
prose it stood and it is in the lines already being read, so nothing has to
make pypdf and pdfplumber agree about which image on a page is which.

The gap means nothing on its own, and this is the part to keep. A captioned
figure parts the text identically, so does a table, and so does a section
ending partway down its page: over those fourteen chapters a gap rule alone
catches 22 of the 24 stranded-figure pages and 59 of the 236 pages that
strand nothing. Placing a figure on that evidence would be the failure this
module least wants, present and wrong, and nothing downstream can see a
picture sitting in the wrong paragraph. So
`figure_anchors_from_holes()` counts a hole only where nothing else on the
page could have left it: no caption line, no table, and exactly as many
holes as the page has uncaptioned figures. The anchor is the line above the
hole, or the last line of the page before where the hole is at the head of
the page, and `_anchor_position` places it by the same tiers and the same
reading-order floor the tables use. 13 of the 35 are placed and 22 keep the
old behaviour with the reason in the notes, which is the right way round:
volume 6's `15-bennett` sets five of its figures on a design spread whose
only lines are the series wordmark forwards and reversed, and the table test
declines that page.

Recognising a caption comes first. Three of the seven chapters this moved
were stranding figures only because `_FIGURE_CAPTION_RE` turned down a
quoted title, and reading the hole for them placed the image in the prose
and left the caption behind as a loose paragraph after the licence note,
which is worse than where it started. A figure placed this way still carries
`undescribed_alt`, because where a figure sits and what is in it are
different questions and only the first is answerable from the page.

**Tables are found by their rules, never by the alignment of their text.**
`TABLE_SETTINGS` asks pdfplumber for the "lines" strategy only. This archive
rules its tables, and the "text" strategy reads a page of ordinary prose as a
48-row table. Missing an unruled table is the better failure, because a table
that was never found leaves the prose alone.

`drop_lines_inside_tables` is the half that matters. Read across its columns,
a two-column table interleaves its cells into prose: chapter 11 of volume 5
came through with "detailing as being the most import- lab procedures ant
while", one word cut in half with a cell from the next column inside it. That
is worse than a missing figure, because it is present and wrong, and no
conformance check sees it: the text is there, so the galley passes. The lines
a table is made of come out of the prose and the table goes in as a pipe
table, whose header row is what lets a screen reader name the column a cell
is in. It runs before the vocabulary is built, so shredded cells do not teach
it their fragments as words.

A table's caption has to stay with its table, and `blocks_to_markdown` is
where that is decided. The series sets a table caption the same size as a
figure caption, which is the same size as a footnote, so `classify` reads it
as a note and the note branch collects it at the end of the chapter. Testing
only `is_figure_caption` there left volume 6's fifth chapter printing "Table
5.1", "Table 5.2" and "Table 5.4" in a row on its last page, each one pages
away from the table it names, while `place_tables` had put every table in the
right place.

A table the series did not caption has nothing to be paired with, and the end
of the chapter is a poor guess: chapter 2 of volume 1 introduces its table
with "Let's break down the writing situation in college:" on page 6 and had
it printing after the Works Cited on page 14. `drop_lines_inside_tables`
therefore keeps the line left standing immediately above each table as that
table's anchor, which is the only record of where in the prose the table
stood, and `_anchor_position` matches it back: the whole anchor first, then
its last few words, for a line that has been through `join_lines` by then
and sits inside a paragraph. A caption still wins where there is one; the
anchor is the fallback, and a word broken across the line break defeats it,
which drops the table to the end with the note that says so.

The order of those matters, and matching on the tail alone put volume 1
chapter 6's zero draft after the Conclusion. The line above that table is
the "Zero Draft" head, so the tail is the whole of two words, and five
blocks in the chapter contain them: the head, the paragraphs either side of
it, and one in the Discussion saying what a zero draft is for. The search
ran backwards and took the last. Matched whole, the head is the only block
that is those two words, which is the general case: the line above a table
is often a head, and a head is a block whose text is exactly that line.

Between the two sits a third tier, a block that merely *begins* with the
anchor, which is what a head reads as once something has been joined to it.
Volume 5 chapter 22 prints "Rhetorical Reading Rubric" over its rubric and
"Activities to Incorporate 'Writing to Learn'" under it, and with the
table's own lines gone those two heads are consecutive lines, so `assemble`
joins them into one and no block is the anchor any more. The merged head is
then the nearest thing to it, and that is where the table goes. Without the
tier the anchor fell through to the tail, which matches a paragraph a page
earlier that mentions the rubric by name, so fixing the zero draft alone
moved this table a section too early. The merge itself is older than any of
this and loses the chapter a heading; it is the same shape as the caption
and label merges above, and it has not been fixed.

A short tail is weak however it is searched, so `_anchor_position` takes a
`floor`,
the position the table before it took. Tables arrive in page order and their
anchors are lines in reading order, so among several candidates the first at
or after the floor is the one in reading order. It is a tie-break, not a
rule: where nothing matches at or after the floor the last match is still
taken, since a mis-ordered table beats one at the end of the chapter, and
`place_tables` counts those separately and says so. That count is the thing
the notes were missing. `anchored` counts the tables an anchor resolved for,
not the ones put where the page printed them, so the run reported all twelve
of that chapter's as anchored while one was pages from its head.

A table is paired with its caption in reading order, which is where this
differs from the figures. A figure and its caption share a page by
definition, since the caption is set under the picture; a table's caption is
set above it and the two part company across a page break, as both of chapter
11's did. pdfplumber also reports the cells inside a table as further tables,
so anything inside another's box is dropped.

Pairing the nth table with the nth caption means both counts have to be
right, and two things threw them out. A table too long for its page is set
again at the top of the next one with its header repeated and no caption,
because the caption was printed over the first part, so counting it against
the next caption in the chapter shifts every table after it one caption
along: that is how the second half of volume 6 chapter 15's Table 15.2 came
to stand under the label of the teacher activity's Table 1, with the
activity's own tables one label out behind it. `continues_previous` leaves it
out of the count and lets it take its anchor instead, which is the last line
of the page it carries on from and therefore the part it continues. A
repeated header on the next page is not enough on its own, since volume 6
chapter 5 sets Tables 5.2 and 5.3 on facing pages under the same four column
names; what separates them is that 5.3's page prints its caption above it and
a continuation's page prints none. Seven tables in the series continue this
way and that pair is the only one the test has to turn down.

The other is a label with no description after it. `is_table_caption` wants a
capital to follow, which is what tells a caption from a reference to one, so
the bare "Table 1" that is all volume 3's `vieregge` prints over its only
table matched nothing and the table fell to its anchor, coming to rest two
paragraphs and a block quote below the label naming it. `is_bare_table_label`
counts it, and it tests the word, because volume 1 chapter 6 sets a bare
"Fig 2" over each of its draft boxes and those boxes are read as tables.

Alt text comes from the caption with its label and any source credit removed.
The archive sets the credit two ways, in brackets at the end and as a
trailing sentence ("Photo by Jenae Cohn", "Menu image courtesy of Mistie
Cohn"), and `_CREDIT_TAIL_RE` takes the second only where it names itself a
credit: a bare "by" belongs to the description far more often, as in "chord
changes for 'Heart of Gold' by Neil Young". A caption that is nothing but a
credit keeps it, since an empty alt costs the galley its conformance and is
no better for a reader than the credit is.

That is a starting point, not an answer: a caption says what a figure is
called and alt text says what is in it. A figure whose page printed no caption
gets `undescribed_alt()` rather than an empty string, because empty alt text
costs the galley its PDF/UA conformance and leaving the figure out costs the
reader the figure. `lint.check_alt_text` warns on both kinds so the writing
still owed is countable, and `lint.check_figure_coverage` catches an article
that refers to figures it does not contain, which `check_alt_text` cannot see
and reads as a pass.

Writing alt text satisfies WCAG 1.1.1 and leaves 1.4.5 exactly where it
was. 115 of this series' 203 figures carry text as a picture, across 37 of
its chapters, which is a property of what the books are: a technical writing volume teaches a genre
by showing one, and volume 2 reproduces student essays as collages. Nothing
can tell a photograph of a document from a photograph of anything else
without looking, so each one is listed by hand in the article's
`images-of-text` front matter and `lint.check_images_of_text` warns on the
list. A warning, not a failure: the galley conforms and the figure is
described, and what is wanted is that the shortfall stays countable rather
than being closed over by the alt text.

`ingest_volume.py` runs a folder of chapter PDFs through that in one pass.
It never fetches anything: the volume is downloaded by hand and the runner
is pointed at the folder, so a mass download cannot happen by accident and
`--dry-run` shows the whole plan before anything is written. Chapters land
as drafts. `ingest_pdf` stamps `source-file` into the front matter, which is
how a chapter is recognised as already taken in; matching on the slug alone
fails, because a slug is built from the title and the same PDF ingested with
and without a manifest lands under two of them.

The archive has renamed its chapters twice over the life of the series, so
`parse_filename` reads three conventions: a chapter number followed by
surnames (`19Irvin.pdf`, volumes 4 to 6), a surname and an abbreviated title
(`bunn--how-to-read.pdf`, volumes 1 and 2), and a bare surname
(`gagich.pdf`, volume 3). Only the first carries chapter order, so the
earlier volumes need a manifest to sit in order within a volume. Volumes 5
and 6 are numbered and need none.

Every volume folder also holds the collected book as one PDF beside its
chapters, and the runner plans it, reports it, and then does not ingest it:
reading a few hundred typeset pages as a single article is a long ingest
producing a draft nobody wants. `COLLECTED_RE` catches five of the six by
name, but volume 6 names its copy for the volume's theme
(`technical.pdf`), so length decides it. A chapter in this archive runs 5
to 29 pages and matter 1 to 8, while a collected volume runs 219 to 410, so
`COLLECTED_MIN_PAGES` sits at 100 with room either side. File size does not
separate them; the longest chapter outweighs the shortest volume. A
manifest entry naming a file overrides the skip, and a PDF that will not
open is left in the plan for ingest to report by name.

**`--replace` wrote a second copy and repointed the row at it.**
`ingest_one` found the existing article, by `(volume, source-file)` the way
`existing_sources` intends, and then called
`conversion.article_dir(journal, None, slug)`, whose `None` names the
`_unfiled` directory. So a replace over the whole of volume 2 reported 21
chapters replaced, wrote 21 fresh drafts under `_unfiled`, pointed all 21
database rows at those, and never touched the published text or the
galleys beside it. That is the shape with no symptom: the run says it
worked, the article page serves a draft with no galleys, and the files
that were actually published are orphaned from the row that names them.
`replace_dir` writes where the article lives, and makes `assets` and
`.versions` there, because a path out of the database has only ever been
a directory. A row whose directory is gone falls back to the draft, since
rebuilding an article somewhere nothing files it is the worse of the two.

**A sentence is not a heading, whichever style the file set it in.** Volume
2's `walk-talk-cook-eat` is written as a dialogue and sets its stage
directions in `Header_C`, which is the style the series uses for a third
level section head and which its RoleMap maps straight to `/H3`. So the
file states that "Marvin types it in." is a heading, while that chapter's
own heads, "Discussion" and "Works Cited", are H1s in the same series.
Reading the tree faithfully published twelve stage directions as headings,
which is a worse galley than the sixteen it was missing: a reader
navigating by heading hears "Marvin types it in" announced as a section,
and the levels are incoherent anyway, three deep under nothing.
`states_a_sentence` is the one place that judgement lives, and it needed
two tests rather than one. A full stop is what ends a sentence, and the
stop alone was wrong: measured over the 18 stated headings in this archive
that end in one, 12 are those stage directions and 6 are real heads, since
`on-the-other-hand` heads five sections "Step 1:" to "Step 5:" and ends
each with a stop. Turning them all down would have cost six real headings
to stop twelve false ones, which is the trade the measurement exists to
catch and a fixture would not have. What separates them is the case: a
title capitalises its substantial words and a sentence does not, so
"Step 5: Imagine Hostile Audiences." parts from "Marvin types it in." The
stage directions capitalise at most a quarter of their long words and the
real heads all of them, so `TITLE_CASE_SHARE` sits at a half in the gap.
Only words of four letters or more vote, because a title leaves its
function words alone, and the first word never votes, because a sentence
capitalises that too; a line with no long word left reads as a title
rather than being turned down on no evidence.

Terminal punctuation in general is not the test: a head may ask a
question and `writing-eyeball-to-eyeball` closes on "What Difference Does
a Mindful Collaboration Make?". An ellipsis is not a full stop either,
spaced or not, which is two more heads here. Emphasis comes off first, for
the reason the captions do, since a stage direction is set in italic and
arrives wrapped, and it goes back on where the line is kept as body,
because there the italic is the direction's own and a reader is meant to
hear it.

**And it is asked in `flush`, because a heading wraps.**
`apply_stated_headings` marks lines and decides nothing: asked of one
physical line, the test let five of the twelve stage directions through,
the long ones, since the first line of a wrapped sentence carries no full
stop at all. `assemble`'s `flush` holds the text `join_lines` has already
put back together, which is the only place the whole heading exists; it is
also after the hyphen is rejoined, and
`annoying-ways-people-use-sources` breaks "Useless" across the line in a
head. So the stated level is applied there or turned into body there, and
`assemble` fills `declined_heads` in the optional `report` so `extract`
can say so in a note. An out parameter rather than a second return value,
because the pair `assemble` returns is what every caller and every test
builds, and a stated head overruled is something to say out loud rather
than something to act on. This is the one place ingest overrules what a
file states about itself, so it names the lines and the reason.

**A book's levels are not a conformant outline, and `filters/heading-levels.lua`
is what closes the gap.** PDF/UA wants a heading outline that starts at
level 1 and skips nothing. Reading the structure trees made both live at
once, and both are the book being reproduced faithfully:
`on-the-other-hand` sets its sections in `Header_A` and its five steps in
`Header_C` with no `Header_B` between, so the chapter goes from a first
level to a third, and `the-complexity-of-simplicity` does the same at
"Study Guide". Typst validates rather than declares, so each aborted the
compile and `_compile_typst` shipped the galley unconstrained. Four
galleys lost the conformance identifier the first time these headings
reached a render, and `register.record_pdfua` is what would have counted
it.

The other two were the teacher halves of `3-ilyasova` and `4-zhou`, and
they fail differently: "the first heading must be of level 1". A split
article renders two documents out of one body, and the teacher
intermediate drops the `Teacher Resources` heading because the template
prints it as that galley's title, so the document opens on whatever sat
under it. That was a `#` before and is a `##` now, which is the same
recovery working correctly and costing the galley its conformance.

So this is a filter rather than a fix to `blocks_to_markdown`. The
constraint belongs to the document being rendered, one `article.md`
renders as two of them, and the canonical copy keeps the levels the book
states. Each galley is normalised on its own way out, by
`_heading_levels_filter_args()` from `render_html`, `render_pdf`,
`render_epub` and `_md_to_typst_fragment`, which is the same four call
sites `fig-alt.lua` needs and for the same reason.

The transform is a stack of the levels seen, and the depth written is the
stack's height, so a heading deeper than the one before it goes exactly
one deeper and nesting survives. Ranking the distinct levels instead does
not work: a chapter can hold every level and still skip one positionally,
which is a `#` followed by a `###` with the `##` elsewhere in the
document. `test_a_positional_skip_is_caught_where_ranking_would_miss_it`
is what holds that.

What it does not fix is that chapter's one split head. The page sets a
marginal pull quote down the side, and its lines interleave in reading
order with the two lines of the heading, so nothing is adjacent to be
merged and the galley carries "Uncle Barry and His Encyclopedia of Use-"
and "less Information" as two. That interleaving is older than any of
this; the same lines were in the same order before, as paragraphs rather
than heads, which is where reading the tree made a pre-existing defect
legible rather than causing one. Separating a marginal column from the
text block is the fix and it is not written.

**Nothing checked the order until `structure.reading_order` did, and the
order is where this module's worst defects live.** Every check in `lint.py`
reads what the reconstruction produced and asks whether it is well formed.
None of them could ask whether it is in the right order, because the words
are all present either way: the galley renders, lint passes, verapdf
passes, pa11y passes, and a reader meets a pull quote spliced through a
heading. That is the whole history above. Two texts merged character by
character inside a clipped figure. A two-column table read across its
columns as "detailing as being the most import- lab procedures ant while".
Seven figures closing a document after the Works Cited. Every one of them
was found by a person reading a galley and noticing.

A tagged PDF states the order, and that is the only thing a reconstruction
can be checked against. Any other reading of what order a page should come
out in is the same inference that produced the reconstruction, so it would
agree with itself and prove nothing.

**Descents, not an agreement figure.** `order_descents` counts the places
where consecutive output text runs backwards through the file's order, and
does not score the chapter as a whole. The defect is local and a
whole-chapter figure buries it: the interleaved pull quote in
`annoying-ways-people-use-sources` is sixteen lines out of five hundred, so
as a share of the pairs that could be out of order it is 0.02%, which no
threshold separates from a clean chapter, and as a count of places where
the text jumps backwards it is sixteen against zero. `Descent` carries the
gap and the words either side, because the number says there is a problem
and only the words say what it is.

**The tree decides what is body flow, and the answer is inherited.** The
first version asked `pdf_ingest` to guess from how a line read, and it was
wrong three ways over the archive, each one a chapter reporting a fault
that was not there. A caption sits in its own branch, so
`introduction-to-primary-research` jumped back 734 marked ids after
"Fig. 2: A sample timeline for Jared's research project" with nothing
wrong. `is_figure_caption` then missed "Figs. 2-6." for want of a plural.
And every one of `7-welhausen`'s ten descents was a footnote, which this
series prints with no stop after the number, so `_NOTE_RE` could not see
them either.

`NOT_BODY_FLOW` and `carries_body_flow` read it off the file instead, and
both the role and the style are tested, because the RoleMap flattens:
`why-blog-searching-for-writing-on-the-web` holds its caption as role `/P`
with style `/Caption`, the same export trick that hides the heading levels.
The flag is inherited and `walk` works it out as it goes, because an
element on its own cannot answer: a `/P` inside a `/Note` is still a note,
and the text usually sits in a `/Span` below that again. Testing the
element alone left all ten of those footnote descents standing. A line the
file places nowhere in the body flow is reported unplaced, never as text in
the wrong place, and `share_placed` is the evidence behind the count.

**Measured at ingest, reported by lint, and that split is deliberate.**
`pdf_ingest.measure_reading_order` runs over the lines on their way into
`assemble`, where both orders are already in memory and the comparison
costs nothing. Those lines are past `strip_furniture` and past the front
matter, and `assemble` only groups lines already adjacent, so their order
going in is their order coming out; what moves afterwards moves on purpose,
since `blocks_to_markdown` collects the notes to the end because Markdown
requires it there and the figures and tables are placed by anchor.
Comparing the finished Markdown would report every one of those as a fault.

`lint.check_reading_order` then reads the number off the front matter and
works none of it out again. Reading a structure tree in a lint check would
cost a pdfplumber pass over the source on every corpus run, and the route
that runs these checks over a whole journal exists because lint and the
declaration are cheap enough for a request. A note would have been the
other option and it reaches nobody: `conversion.py:561` writes the ingest
notes into `conversion.log`, no route serves that file and no template
shows them, so every note this module leaves is already unread.

A chapter with no record has not been checked, which is not the same as a
chapter with nothing wrong, so it passes with the gap said out loud and
counts nothing: `chapters-order-checked` is what separates the two, by the
rule `register.UNRUN` exists for and the one `check_images_of_text` draws
beside its own zero. The units are recorded and deliberately kept out of
`WORK_ROWS`, because a descent is a place for somebody to look and not an
hour of editorial labour, and summing it with the figures still to be
described would make the one number a journal asks for mean two things at
once.

**What it found, and what it cannot see.** `8-diab` reports 18 descents at
a worst of 349, and reading them shows two columns interleaving and
merging mid-word: "The author divided the parts of the rhe-" then "target
students and teachers". That is the same defect
`drop_lines_inside_tables` was written for, live and undetected in a
chapter nobody had looked at.

The limitation is the files with no usable tree. 18 of the 115 state no
order at all, and volume 1's chapter 6, which is the worst reconstruction
in this archive by a distance, is one of them: its tree covers the
publisher's cover page. So the check is blind in exactly the place the
reconstruction is weakest, and a chapter reporting no descents may simply
be a chapter nothing could be asked about. That is why the count of
chapters checked is reported next to the count of descents rather than
underneath it.

**Two columns with no rule between them are split by asking the file.**
Pages 12 and 13 of volume 5's `8-diab` reproduce a student's draft at 11pt
beside a reviewer's commentary at 9pt, and rule nothing. pdfplumber reads a
line of ink across the whole measure, so the two came out alternating word
by word: "purpose) into three separate paragraphs in the US who might un-
which helps the reader locate each easily, intentionally contribute to thus
read, comprehend, and use the text". No check saw it, which is why
`lint.check_reading_order` exists; it reported the chapter at 18 descents
against a median of 0 and that is how this was found.

Neither path above reaches it. `find_page_tables` asks for ruled lines and
the page has one, a decorative rule in the margin, so there is no box. And
`infer_column_rules` wants a frame, horizontal rules running between two
verticals, which is the shape a Word table leaves and not this.

The geometry cannot be read instead, and that is worth knowing before
somebody tries it. The page alternates between two columns and full-width
prose four times, so no gutter holds down its height and there is no region
to find. A test on the obvious signal, a wide horizontal gap where the type
size changes, fires on 335 lines across 69 pages of this archive, of which
67 need nothing: the comment balloons of volumes 1 and 2 are already
repaired by the ruled-table path, and `1-rose` sets a Wingdings checkbox
form that reads the same way.

So `column_runs` asks the tree. Two characters printed side by side whose
elements sit hundreds of places apart in the file's stated order are not
neighbours, whatever the ink says, and the split goes between them. It
repairs the other chapter the check flagged as well:
`annoying-ways-people-use-sources` ran its marginal gloss through the
middle of a sentence, publishing "Everyone in the car hears it: buh-BUMP.
*dropping in a quotation* The driver insists to the passengers, "But
*without introducing it* that armadillo", and the body sentence now comes
through whole with the gloss beside it.
`COLUMN_ORDER_JUMP` is 100, measured over this chapter: an inline link or a
run of italic is its own element and jumps 3 to 23, while the columns jump
319 to 350. It is gated on the page and not the document, because whether
the tree reaches the text is a per-page question and a page it does not
reach has to come through exactly as it did before.

**Sorting the lines into that order was built next and taken out.** It
looked like the other half of the same fix, and it did close the chapter
from 33 descents to 2 and rejoin four words broken across the column break.
It also changed nineteen chapters that have no column anywhere, relocating
a paragraph in each with no word lost.
`how-to-read-like-a-writer` prints "I came to realize that all writing
consists of a series of choices" as a display line and its tree places it
elsewhere, so the sort moved the continuation of "re-read entire para-"
away from the word it finishes and put the display line there instead. The
two orders differ for reasons that are not errors. Deciding where a line
ends is safe; deciding where the text goes is not, and a file's stated
order is not authority enough for it.

What this does not fix is the paragraphing, and that is pre-existing.
`starts_para` fires on every indented line, because in this series a
paragraph's first line is indented and its turn lines are flush. The quoted
draft is indented as a whole, 18pt from a learned `body_left` of 58.5, so
every line of it reads as a paragraph start and comes out as its own block.
The published galley already did that; what changed is that the words are
no longer shredded and nothing is missing.

One measurement trap, because it cost an hour. Comparing an `extract` body
against a published `article.md` reads as a 72-word loss that is not there:
`extract` places no figures without an `assets_dir`, and this chapter's two
figure descriptions are hand-written and long. Exclude the image markup
from both sides, and the split is exactly word for word neutral.

**A tree states where its figures sit, and sometimes that is the exporter
talking.** `structure.stated_placements` reads it: for each `/Figure` and
`/Table`, the reading-order position of the body text it follows, numbered
by `reading_order` itself so the two cannot drift. It was read in order to
check the placement decisions in this module, since a figure beside the
wrong paragraph renders identically and nothing has ever looked.

The reading is sound and the check is not built, because the premise needed
qualifying first and the qualification is the finding.
`the-complexity-of-simplicity` states all seven of its collages after a
Works Cited entry at 97% of the text, which is exactly the defect
`figure_anchors_from_holes` was written to repair; the galley now spreads
them through the prose at 4 to 87%, where the chapter's own words put them.
There the tree is wrong and this module is right, so a check that trusted
it would report the correct answer as a fault.

`collects_figures_at_one_place` is the gate, and what it tests is a run of
figures sharing one stated position, not a position near the end. Being
late was the first guess and it let `15-bennett` through, which states six
of its seven at 75% while the galley has them at 6 to 11%: one is late and
one is not, and both are a run the exporter gave a single place. Two
sharing is ordinary, since a page can print a pair side by side. Measured
over the 41 chapters here that state more than one figure, the largest run
runs [1 x22, 2 x10, 3 x2, 4 x2, 5 x2, 6 x2, 7 x1], and as a share of the
chapter's figures the seven worst sit at 80 to 88% against a next value of
67%, so `GROUPED_SHARE` is 75.

So the placements can be trusted for 34 of those 41 and the check remains
specified rather than written. What it still needs is not plumbing: it is
ground truth for the chapters where the tree and the galley disagree
without a grouping artefact, which means somebody looking at the book. The
plumbing is worth naming too, since it is not free: a block would have to
carry the reading-order span of the lines that made it, through
`assemble`'s `report`, and `place_figures` would have to say which block
index it chose and why.

**An article can render as two galleys.** `teacher-resources: separate` in
the front matter splits a chapter at its `Teacher Resources` heading, so the
material addressed to instructors renders as its own document
(`teacher-resources.pdf` / `.html`) beside the chapter. It is opt-in per
article, not per journal, because it is a property of how a piece is
written. `article.md` stays the one canonical copy: the split writes derived
`.chapter.md` / `.teacher.md` intermediates, which are gitignored. Footnote
definitions move to whichever half refers to them, since Markdown collects
them at the end of the document, behind the teacher material. `render_pdf`
and `render_html` take a `part`, pass it to the filters as
`graphion-part`, and write to separate intermediates; the Writing Spaces
filter uses it to keep the drop cap out of the teacher galley. Both galleys
are served from the article page; see `serve_teacher_pdf` in `app.py`.

**A volume usually shares one licence, and one of them does not.**
`ingest_volume.py` writes `license` and `license-url` over every chapter in a
run, rather than leaving each to the notice printed on its own opening page: a
chapter whose footnote failed to extract would otherwise publish with no
licence recorded. That is right for five of the six volumes and wrong for
volume 1, which prints Share Alike over twelve chapters and No Derivative
Works over five. Stamping one value across the run published the stricter of
the two over chapters that permit derivatives, in galleys that told a reader
so; the licence a work is under is not a detail a pipeline may round off. So
a manifest entry's `license` / `license-url` overrides the run's, which is
the only way the runner can know, and `docs/manifests/` holds the two
manifests the earlier volumes need anyway for chapter order. Volumes 1 and 2
are under the 3.0 **United States** licences, not 4.0 International, and the
jurisdiction is part of the URL (`/by-nc-sa/3.0/us/`). The chapter's own
footnote names its deed ("To view a copy of this license, visit ..."), which
is the authority to check a recorded value against; across the series 108 of
115 chapters print one, and the 7 that do not are collective front matter
plus `22-thaiss-wade`, which relies on the colophon.

The HTML galley carries the field as `rel="license"`, a `dcterms.rights`
meta, and a visible statement closing the document, all unconditionally
(`article.html.j2:88`), so a wrong value there is published prose and not
just metadata. The PDF gets a colophon, but only when
`conversion.should_print_license()` finds the body silent: a published
chapter prints its own terms as a footnote on its opening page and ingest
recovers that, so printing the metadata licence as well would state it twice
on one galley. Recovering it is not the same as guaranteeing it, which is
what the colophon is for. A Lua filter that walks the whole document reaches
metadata too, which is how soft break points for long URLs ended up inside
the licence href; walk `doc.blocks`, not `doc`.

**YAML round-trips are validated.** `write_article_metadata()` refuses to write
YAML that fails `safe_load`, and normalizes whitespace in scalar fields to
prevent wraparound corruption. `safe_dump` uses `width=10_000` to keep scalars
on one line. Do not lower that width.

**Snapshot before write.** `_snapshot_version()` runs before any `article.md`
write; the last 5 versions are kept under `.versions/` (`VERSIONS_KEEP` in
`config.py`).

**Writing Spaces 7 was the first volume ingested after the toolbox was
built, and what it exposed is now handled in ingest rather than by hand.**
Each fix carries its own docstring and test; the list is here so the next
new volume starts from it. Measured by re-ingesting the volume with the old
and the new code on the same files: URLs split by a space at a line break
145 to 0 (`cleanups.rejoin_split_urls`), bullet glyphs left in quoted
paragraphs 223 to 0 (`cleanups.bullets_to_lists`), paragraphs split
mid-sentence 30 to 0 (`assemble` reopens a paragraph the page's footnotes
interrupted, and `_continues_inset` keeps a box set inset as one paragraph),
blocks stranded after the notes 8 to 0 (small type with text or a caption
below it on its page is `inset`, not a note; a note's run-over joins the
note), duplicate note labels 6 to 0 (`_separate_restarted_notes`), and
scrambled small caps 6 to 0 (`_recase_small_caps`). Ingest also carries a
tagged figure's /Alt (`apply_stated_alts`), drops text laid over a figure
raster (`_overlay_regions`), leaves out a printed contents page
(`contents_pages`), keeps a wrapped byline, takes no overview from front or
back matter (`matter=True`), and reads a bold small-caps line as a head.

**A collected teacher-resources file is split, not skipped.**
`ingest_volume.py` recognises one by name (`TEACHER_COLLECTION_RE`), ingests
it once after the chapters, cuts it at its "Teacher Resources for …" heads
and appends each section to its chapter as `# Teacher Resources` with
`teacher-resources: separate`, so the existing split renders it. Sections
pair with chapters by position when the counts agree, naming any whose title
differs (volume 7's sixth still carries a working title), and by title
otherwise. A chapter that already has the section keeps it unless
`--replace`.

**Descents of 24 marked ids or fewer are inline jumps, not displaced text.**
`INLINE_ORDER_JUMP` was measured over all seven volumes: every descent is 23
or under, or 240 and over. `reading_order_record` stores the small ones as
`inline-jumps` and `descents` counts the rest, so a chapter that italicises
every quotation no longer fails the check on prose read in order.

**An issue that arrived on disk is indexed by `index_issue.py`.** A deploy
seeds content onto the volume no-clobber and nothing put it in the database;
see `docs/deployment.md`, "Publishing an issue ingested on another machine".
An article's `toc-section` front matter is its table-of-contents section.

**The Pandoc floor is 3.11.** Earlier Typst writers emit no image `alt:`, so
every figure loses its description and the galley falls back from PDF/UA.
The Dockerfile pinned 3.1.11 for a while; `tests/test_toolchain.py` holds
the pin and checks the local Pandoc.

## Optional dependencies degrade, they do not crash

The app probes for optional tooling and greys out UI rather than failing at
startup. Two probe shapes exist; match the one already used by the module:

- Single-dependency modules expose `available()`: `stylize.py`, `llm_cleanup.py`,
  `ocr.py`.
- Multi-tool wrappers expose one probe per tool: `preprocessors.py`
  (`mammoth_available()`, `libreoffice_available()`), `validators.py`
  (`verapdf_available()`, `pa11y_available()`).
- `ojs_client.py` has no probe; it is configured by journal settings or env vars
  and defers its `requests` import.

Anything touching Claude (`stylize.py`, `llm_cleanup.py`) requires
`ANTHROPIC_API_KEY` in the environment and must stay optional.

## Fidelity to a printed original

A collection re-typeset from published PDFs is held to the original's look,
not to the series' general style, and two modules measure and enforce that.

**`visual_diff.py` compares a rebuilt galley with its original** page by
page: text missing or added, words that overprint (how "14" landed on the W
of a title), style and size changes, indents, folios, running heads, margin
tabs, rules, page and line starts, and the share of ink in the same place,
with an overlay image of every page that has a defect.
`python visual_diff.py <issue dir> --originals <folder> --out <dir>` finds each
article's original by its `source-file`. A defect is wrong whatever the
typesetting; drift (a page or line breaking elsewhere) is scored but does not
put a page in the report by itself.

**`line_lock.py` holds a rebuild to the original's line breaks.**
`python line_lock.py <issue dir> --originals <folder>` writes `layout.json`
beside each `article.md`: the original's word tokens, which begin a line,
where a word was hyphenated at a line end, and the title's lines; the same
for its footnotes under `notes`; a `teacher` record covers Teacher Resources
the book printed. `render_pdf` aligns those tokens with the generated Typst
and writes `#lockbreak;` (a justified break where the paragraph is justified)
before each matched line start, in the body and inside footnote bodies.
Breaks are never written inside code, strings or tables, or where a
paragraph, head, list item or cell already begins one. Text an editor has
changed simply loses the breaks around the change. A drop cap's paragraph
gets `#dropcap-split;` where its third line ends; the template sets the lines
before it beside the 50.8pt initial.

The record also carries the chapter's own opener (`opener`: the title's
first baseline, the title-to-byline and byline-to-Overview gaps, or a Teacher
Resources title's baseline), which `apply_opener` writes into the template's
`opener-fit`, and whether and where the original sets a drop cap
(`dropcap`, `dropcap_at`): the cap is moved to that paragraph or removed,
since the series' chapters differ and the filter can only guess the first
paragraph. Text with held lines is set without automatic hyphenation (every
break and its hyphen is the original's) and may tighten its letterspacing by
up to 0.025em (`justification-limits`), as InDesign did: a printed line can
be 2% narrower than the face's own widths, and Typst otherwise breaks it
early. A chapter set on other margins than its volume's gives
`geometry-top`/`geometry-bottom` in its front matter.

**`table_lock.py` holds tables to the original's drawing of them.** It finds
each table's region in the original (by the printed words of its cells, or
as the picture between the paragraphs around it when the original pasted in
a screenshot), crops it at 600 dpi into `assets/held/`, and records it under
`held` in `layout.json`. The template's `held-table` shows the crop as an
artifact and sets the Markdown table over it with no ink, scaled to the
region, so screen readers, search and copy get the real cells. A table the
original prints away from where the Markdown has it is reported; move it in
the Markdown. Typst cannot embed PDF pages in PDF/UA mode, hence raster.

**`idml_styles.py` holds a chapter to the styling of the book's InDesign
layout**, where the publisher's IDML is to hand (volume 7's, from the
"WritingSpaces7-Accessibility Check Folder" package: the `.indd` needs
InDesign, its `.idml` twin is plain XML).
`python idml_styles.py <issue dir> --idml <file.idml> [--only NAME]
[--report out.json] [--apply]` reads every story's paragraphs with each
character's look resolved through character style, paragraph style and
local overrides; gives each chapter the stories whose words its body holds
(60% or more of the story's); aligns the two texts word by word; and marks
in `article.md` the bold, italic, underline, strike-through and colour the
layout sets, wherever they differ from the paragraph style's own look (a
head's weight and an italic paragraph's slope are the template's). Heads
take the layout's level (Header A, B, C are 1, 2, 3): the fit sets their look
from print either way, but the level is the tag. Without `--apply` it only
reports. Each rewritten paragraph is read back and refused unless its words
and styling come out as meant.
  - Only the paragraphs whose styling changes are rewritten (pandoc, JSON in
    and Markdown out, one run per article); note references are held as
    placeholders so a paragraph can be read without its notes. Tables,
    figures, fenced blocks and indented continuations are left alone.
  - Colour is `[text]{color="#3474ba" cmyk="81 52 0 0"}`: the journal filter
    fills the Typst glyphs with the process colour and gives HTML the sRGB
    (MuPDF's rendering of it, which is what the audit reads print as).
    Word's pasted near-blacks (#424242) count as black. A URL is coloured
    whole, or the filter that lets it break would see pieces.
  - What the layout cannot give: line and page breaks (InDesign composes
    them on opening; they stay `line_lock`'s, from the PDF), the Teacher
    Resources (not in volume 7's layout), and text where the layout is a
    later revision than the printed PDFs (volume 7's differs on 23 pages:
    words that disagree are left as they are).
  - It showed the template setting volume 7's second-level heads in small
    caps; the layout's Header B is upper and lower case, and no head in the
    book overrides that.
  - InDesign's own PDF of volume 7 fails PDF/UA-1 (1,745 checks: untagged
    content, links without descriptions, notes without IDs), so the layout
    is a source of facts for the pipeline, never its output.
  - A URL the PDF broke at a line end is two words in the Markdown and one
    in the layout: the words are paired by their letters run together.
  - What the layout settled for the other volumes, checked against their
    print and applied to all seven (December 2026):
    - Body text sets no ligatures (`Ligatures="false"`): print in every
      volume joins none of its fi and fl pairs. The template had "liga" in
      `features`, which overrides `ligatures: false`; heads keep theirs.
    - Print's figures are proportional in every volume (a 1 is 4.7pt, a 0
      5.7pt), not the tabular 5.5pt the template set: `number-width`.
    - The same word measures 0.0042em a letter pair wider in print than in
      Typst (roman; about 0.0055em italic), in every volume: InDesign kerns
      optically. The template tracks body text by that much. Punctuation
      goes the other way (InDesign sets a full stop or parenthesis
      0.2-0.4pt tighter than the font's pairs), which tracking cannot mend.
    - The composer justified with word spacing 80/100/133% and letter
      spacing 0/0/0, and print agrees (a line's letter gaps do not move with
      its word gaps in volumes 1-5 and 7; volume 6 was set with letter
      spacing on). Typst shares any tightening between spaces and letters
      by how far each may go, never letters last, so taking the letters'
      room away entirely lost 20 page starts in volume 7: lines the rebuild
      sets differently from print (a first line indented where print is
      flush) no longer fit. The spaces now go down to 50% and the letters
      keep a 2.5% reserve, so a tight line closes mostly in its spaces.
    - Print hangs nothing past the measure. In every volume, a justified
      line ending on a hyphen, stop, comma, colon or dash ends within 0.05pt
      of a line ending on a letter, and no line starts left of the rest.
      Typst hangs those glyphs by default: a hyphen 1.94pt, a stop, comma
      or dash 2.2pt, a colon 0.83pt, which is about one line in three.
      `overhang: false` in the body's `set text`. Compiled with and without
      it, 247 galleys keep every line break, page and baseline; 17,845 lines
      move only sideways, by up to 2.3pt. Rendered and audited against the
      run before: no page start or critical finding changed, and there are
      11 fewer major findings (spacing 7, the tile check 5). A line that
      ends on punctuation now has those 2pt less room, as print's does: a
      handful of tight lines read a few tenths of a percent tighter, and two
      crossed `letter fit`'s 4%. `tests/test_layout_fit.py` renders a
      paragraph held to end on each glyph through the template.
    - InDesign's underline is one unbroken rule 0.1em under the baseline;
      Typst's evaded descenders by default, so an underlined "danger" came
      out as two rules, neither under 60% of the word, and the audit
      reported it lost. `#show underline: set underline(evade: false, ...)`.
    - The contributors' bios are flush (Body Copy Flush Left) in volumes 3,
      4, 5 and 7, not 6: front matter `first-line-indent: 0pt`. The fit had
      corrected one or two bios a chapter and the letter squeeze had
      crammed the rest in.
    - Volume 7's PDF ingest set 13 of the layout's Header A heads at level
      2, all centred in print as only a top-level head is. `idml_styles.py
      --print` gives volumes 1-6 the same reading from print: 15 heads.
    - The ingest never read bold. `--print` reads each glyph's face, fill
      and rules from the printed PDF (the audit's page model) and marks
      the bold, italic, colour, underline and strike-through it shows; a
      word's look is not enough (the comma after an italic word is often
      roman). Volume 5's Miller prints a revision's insertions and
      deletions in colour, underlined and struck through.
    - The letter squeeze had also hidden ingest errors that only show once
      a line cannot close up: a body paragraph glued onto the list item
      before it (volume 4's Taczak lost seven page starts to it), and 25
      paragraphs or list items split mid-sentence where print turned a page
      (a screen reader announces a new paragraph there; a list item loses
      its second half). They are joined in the Markdown; one that is meant
      to break (an address) is not. Before joining a list item to the text
      after it, look at print: seven items had swallowed the opening
      sentence of the body paragraph after them (a sentence that starts a
      print line at the body indent, 72.9pt), and those are split out
      instead. Volume 7's King had print's centred "***" as a stray "*" at
      an item's end; it is a `* * *` scene break now.
    - The filter caps only a first paragraph that opens on a letter, so a
      chapter opening on bold words (volume 6's Lanius and Weber,
      "**Scenario 1:**") had no cap for line_lock to move. line_lock now sets
      it where the original does (`_place_initial`).
    - A printed colour under WCAG's 4.5:1 on white keeps its hue and is
      darkened only as far as 4.5:1 (journal-filter's `readable`): volume
      5's Miller prints insertions in orange (3.3:1) and comments in teal
      (4.3:1). The underline and strike-through print draws with them stay,
      so colour is never the only sign.
    - The audit's heading-tag count reads a line set wholly in bold as a
      head, so print's Semibold passages (volume 1's student examples) now
      count as untagged heads. The rebuild matches print there.
    - The audit judged a word visible if any of its characters fell outside
      every hidden span, and a soft hyphen has no width: on the edge of a
      held table's invisible text it read as visible, and volume 2's
      Critical Thinking reported text printed over its tables. A character
      with no width no longer decides it.
    - The layout pulls a few text frames a line or two taller. The fit now
      draws the lines print sets under the frame's foot there (`long`, under
      `layout_fit.py`): 15 pages in 13 chapters of volumes 1-5 (none in 6
      or 7), worth 49 page starts (1,374 to 1,423 of 1,555 in volumes 1-5;
      Tremain 2 to 12 of 12, Taking Flight 13 to 25 of 25, Assessing Source
      Credibility 7 to 13 of 13), and four chapters lost the extra page they
      ran to. Cicchino and DePiero-Dippre gained a page start each: the long
      page was not their only cause (Cicchino's next page hangs a figure's
      caption below the frame; DePiero's seventh page comes out nearly
      empty).
    - Found along the way: a held page break inside a paragraph
      (`pagelock`) was spacing, and spacing in a Typst paragraph ends it, so
      each such paragraph was tagged as two `P` elements, the second opening
      on the next page (714 of them across the seven volumes). PDF/UA does
      not catch it; a screen reader announced a new paragraph there. Fixed
      since: "A page break held inside a paragraph", under `layout_fit.py`.
    - Not causes, though they looked likely: the 198 passages tracked +20
      hold 924 characters in all, and the stretched lines fall in body
      text, not the Works Cited (which the layout sets ragged at 10pt).

**`layout_fit.py` fits the rest, chapter by chapter.** It renders, compares
every line and picture with the original (true baselines from the text
matrix, not the font descriptor's bounding boxes, which two embeddings of one
face disagree on) and records corrections under `fit` in `layout.json`:
space before a block (`v`) or picture (`image`), a paragraph's indent
(`indent`), a page break held before a line (`page`; `#pagelock;` inside a
paragraph, a line made too deep for the next to fit, and `#blockbreak`
before a block, spacing a page tall; unlike a column break, both work inside
quotations and list items), and
styles written before a block (`pre`: a head's face, size, weight, small
caps, alignment and `track`, the tracking that sets it to the original's
width; a quotation's insets; a list's marker and text positions). A head's
width is measured whole, its lines end to end: a stand-in face a percent
wide turns a full-measure head onto a second line, and that line's first
half alone would pass as the right width (this is also how small caps are
told from upper and lower case). It loops until nothing moves, or for at
most `--rounds`, and keeps the best round it measured (most pages starting
right, then most lines placed; never one that overprinted): a chapter that
does not settle would otherwise end on a round nobody measured, which can
be its worst. Space is
measured relative to the line before and only on pages that already start
where the original's do, so a page that broke elsewhere is not mistaken for
space to take out; and a block whose correction made lines overprint is
listed under `blocked` and never pulled up again. That includes two blocks
pulled so close that they read back as one line, words overprinting
inside it. Run the three in order: `line_lock.py`, render, `table_lock.py`,
`layout_fit.py`.

Smaller fits it makes along the way: a figure's caption is set at the
original's distance under the picture (`figure` → `cap`; the series varies
it from 12.8pt to 18pt in a single volume, and 3pt too much is enough to
send a figure at a page's foot over to the next page). A held page break
between top-level blocks is weak spacing (`blockbreak`), so one that falls
at the very top of a page, the page before having filled exactly, vanishes
instead of leaving that page empty. Inside a list item or content block it
is plain spacing (`hardbreak`; `_page_break` picks): weak spacing at a
container's edge is dropped with it, and the page would not break at all.
A break before a paragraph that opens with an indent or an emphasis
goes before all of that markup, or the indent alone sets a blank line at the
top of the page. An indent goes before the dash that opens an epigraph's
attribution ("---Name"), never between the two, and is never fitted past
60pt: one that wants more is in the wrong place, and adding to it only grows
it. A chapter whose original prints its title with no byline (contributors,
editors, acknowledgments) is recorded with `byline: false` in its opener,
and the template drops the byline and runs the title in both running heads,
as those printed pages do.

**A page break held inside a paragraph** (`pagelock`, `pagelock-ragged`)
leaves the paragraph one paragraph. It used to be a line break and then weak
spacing a page tall. But spacing in a Typst paragraph ends the paragraph, so
each one was tagged as two `P` elements and a screen reader announced a new
paragraph mid-sentence. PDF/UA does not catch that. Inside an explicit
`par(...)` body Typst ignores the spacing altogether (with a warning that `v`
may not occur in a paragraph), and the page did not turn at all. That was
the drop cap's paragraph, given to `par` for its flush rest: ten chapters'
held breaks there did nothing, and volume 7's Paz turned its first page a line late.
The rest now takes `set par(first-line-indent: 0pt)`.

The break now ends its line with an empty box hung below the baseline, as
deep as the room left under that line. The next line no longer fits and
opens the next page, inside the same paragraph. The room is read from the
layout before:
- The frame's foot is the bottom margin, or, on a page with notes, the top
  of the first note, less the entries' gap, the separator and its clearance
  (`frame-foot`). The template marks where each footnote entry begins and
  ends (`note-start`, `note-end`, in the entry's show rule). Metadata inside
  the separator gets one location for the whole document, not one per page.
- The line keeps 6pt to spare.
- A box too deep pushes the line itself onto the next page, and that
  layout is self-consistent: Typst settles on it. So the box is used only
  once the line has stood in the same place in two layouts running. A
  metadata mark, `<graphion-pagelock>`, carries where it stood in the layout
  before.
- Until then, and where the foot cannot be told (a note run on from the
  page before, whose part on this page starts no one knows where), the break
  is the old weak spacing. The page still turns, but the paragraph is tagged
  as two.
- The empty box ends the line in both cases, so its words sit the same either
  way and the layout settles.

It costs a layout more than the spacing did, and Typst allows five. Two
things in the template took a layout each besides, and now take none:
- `outer-list` updated its depth only where it read 0, so each level of a
  nest of lists settled a layout later. Volume 7's VanScooter did not settle
  at all. Every list now counts itself in and out.
- Content measured off the page (a held table's, to scale it) reads the
  depth as 0, and its lists are outer ones, as they always were.

Across 155 galleys, 714 held breaks now each leave one paragraph. The `P`
count fell by 748, counting the empty paragraphs the spacing left where a
break fell at a paragraph's end, and no page count changed. Lines move where
the old break was wrong:
- Paz's first page now turns where print's does.
- A Works Cited entry turned over a page keeps its hanging indent on the next
  page, as print does: the split had set its continuation flush (volume 4's
  Effectively and Efficiently, 5's DeRise, 7's Nora-Wrench).
- Hyphens and stops on held lines no longer hang past the measure (the
  trailing box stopped it; the template no longer hangs them anywhere, see
  `overhang` above).

Refit and audited against the run before (`--compare`):
- Page starts: volumes 1-5 stay at 1,423 of 1,555, volume 6 at 297, and
  volume 7 goes from 378 to 379 (Paz).
- No critical finding changed, and there are 10 fewer major ones. Most are
  the ten drop-cap chapters, whose held breaks now turn the page.
- All 254 PDFs pass veraPDF.

`tests/test_line_lock.py` compiles held breaks under PDF/UA: in a paragraph,
and in a quotation and a list item with a note on the held line.

**Refitting a fitted chapter leaves it as it was** unless a round does
better. It used to drift. Each round subtracts the offset it measures from a
block's correction. Space before a line or picture that opens its page in
the rebuild cannot move it, because Typst ends the page before with that
space. So the offset came back every round, and the correction grew by it
each time. A round with a tied score replaced the best one
(`score >= best[0]`), so the record kept the largest value. One refit took
Backpacks' `v.3164` from 92.19 to 210.72 and doubled other values, while no
page start moved. The committed template did the same, so the held page
break was not the cause. Now:
- `measure` corrects no block or picture that opens its rebuild page
  (`opens_page`).
- On a tie the earlier round stands (`score > best[0]`), so a refit's first
  round, the record as it was, is kept unless a later one does better.

Two full refits of all seven volumes in a row: the first changed 3 of 211
fits, and the second 1 (a head's tracking, 0.32 to 0.34pt, converging).
Lanius-Weber placed 23 more lines in the first. The fits' page starts stayed
at 2,093, and the audit and veraPDF were unchanged. Values grown before the
fix stay in the records and no longer change. Backpacks' 210.72pt does
nothing while its block opens a page, but would if an edit moved it.

A picture's `dx` grew the same way where the picture is not a `#figure`.
Three pictures in the corpus are a bare `#box(image(...))`:
- Complexity of Simplicity's (-133pt, then -266pt);
- the two halves of Molloy's meme: 13.5pt, then 31.5pt, and 2.25pt. The
  second starts no line, so nothing was written for it.

`line_lock` wrote `figure-fit` before them, and only the figure show rule
reads it, so the state did nothing there and waited for the next figure.
None reached one: there is none after Complexity's, and Molloy's next
figure sets its own. Now:
- `line_lock._picture_anchors` says which pictures are set inline
  (`inline_pictures`), and `_fit_inserts` writes no `figure-fit` before
  them.
- `measure` records no `figure` correction for them.
- `fit_article` drops an old record of one before its first round. A tie
  keeps that round, so the record would otherwise keep it.

Their vertical correction (`image`, a `#v` before the line) still applies.
Volumes 2 and 6 were refit twice in a row:
- The first refit dropped those three records and changed nothing else.
- The second changed none of the 211 fits.
- The audit against the run before matched exactly: v2 has 315 page
  starts, 4 critical and 387 major findings; v6 has 297, 11 and 200.
- All 254 PDFs pass veraPDF.

Tests:
- `tests/test_layout_fit.py`:
  - `test_no_space_is_put_before_a_block_that_opens_its_page`;
  - `test_a_refit_that_does_no_better_leaves_the_record_as_it_was`;
  - `test_a_picture_set_inline_gets_no_figure_correction`;
  - `test_a_refit_drops_a_figure_correction_no_render_reads`.
- `tests/test_line_lock.py`:
  `test_a_figure_correction_is_written_only_before_a_figure`.

**Long pages: `long`.** InDesign's frames are drawn by hand, and now and
then the designer pulled one page's frame down a line or so to keep a
paragraph's last line on it, or so the next page would not open on one.
The template has one frame for every page, so that line went over and every
page after it started a line late (Cicchino and Tremain in volume 5 kept 2
or 3 of 12 to 15 page starts). Each print page whose body lines run under
the deepest baseline the frame allows (648pt less the design's `bottom` and
an 11pt line's depth, or the chapter's `geometry-bottom`), by no more than
30pt, records them under `long`: the first one's first token (or `s` and
the index of a word broken at the line above, as `page` has it), print's
left edge and measure for them, the first one's baseline under the line
above (`dy`), and the last one's last token. line_lock writes their source
after the last word of the line above as `#longline(x, w, dy:, justify:)[...]`:
a box that takes no room, whose content is placed `dy` under that line's
baseline at print's left edge, broken where print breaks it. A weak
`#h(0pt, weak: true)` before it takes the word space with it, so the line
above still ends at the measure, and where the long line ends its paragraph
`#linebreak(justify: true)` after the box keeps the line above justified.
The words stay in their paragraph's tag, in reading order, and PDF/UA
passes. Not taken: lines that open a block (a list item, a paragraph), a
caption (smaller than 10.5pt: that is the figure's `over`), and source that
is not whole markup by itself (an emphasis opened above the line or closed
below it, a note); those still go over.

**Running heads, chapter by chapter.** The verso names sit on a tab stop the
series moved from chapter to chapter (18pt, 27.5pt and 29.9pt from the folio's
left edge in volume 7 alone, with no rule in the folio's width), so
`line_lock.build` measures it off the original's versos into the opener as
`verso-at`, and the template uses it over its 18pt/27.5pt default. Every page
after the opening one carries running head and margin tab: where the opener
fills its page exactly, the state that says the body has begun is updated
just below the next page's header, and gating on it alone left that page
bare. "Past the opening page" is `p > start-page-val`, not `!=`: on the
opening page the page counter has not yet been set when the header and
background are drawn.

**Ink and rules, as printed.** Text is solid black. The furniture's tint
(`grey` in a design: the margin tab's label and rule, the footnote rule, the
Overview rule where it is a single one) is RGB 50.3/51/52% from volume 3 on,
60% black in volume 6, black in volumes 1 and 2; the tab rule is 0.5pt,
122.4pt long (137.4pt in volume 6). Volumes 5 and 7 rule off the Overview
with two black hairlines 0.042pt thick and 0.21pt apart
(`overview-hairlines`), not a 0.5pt rule.

**Nested lists.** `layout_fit.py` positions a list nested in an item as well
as a top-level one, measuring its indent from the text of the item it hangs
from (where Typst measures it from). Pandoc indents a nested list as far as
its parent's text, so the item above, or its run-on text at the same
depth, is what marks a nested list's first item. Word's open-circle
second-level bullet (Wingdings, or Courier "o") is drawn by the template as
`ring`: no body face carries the glyph.

**Originals with bleed.** `visual_diff.read_pdf` and its renders work on the
trim box: volume 7's contributors file is a printer's file, its pages set
21pt in on a larger sheet with crop marks, and read raw every line of it
compared 21pt out.

**A chapter that changes text block after its first page.** The
contributors' pages in volumes 3, 4, 5 and 7 open on the volume's block and
run on in the 2010 one (297pt at x 67.5, first baseline 75.5).
`line_lock.build` records that as `continuation`, and `apply_opener` writes
a `#set page(...)` with those margins where the original's second page
begins, when a block begins there (a page setting breaks the page, so inside
a paragraph it would cut it in two).

**The opening page's note.** A few chapters set the licence note on their
opening page higher or lower than their volume does (12pt higher in three
of volume 2's, 10pt lower in volume 5's Tremain). The opener records the
original's last note baseline there (`note-last`) when the page has one
note, and the template pads that entry so it and its rule land there: a
negative pad hangs it below the frame's foot, which is how the printed page
fits a body line the rule would otherwise push over.

**Tables held across pages.** A table run on over several printed pages
repeats its heads and common words, so the next table's text matches those
pages too. `table_lock.find_regions` gives each printed page to the one
table with the most of its words there, never to two; before, a continued
table and the next one could both claim a page, which was then drawn twice.

**Title breaks.** `apply_title` breaks each title line at its word count
through the lines before it, falling back to a search for the whole line. A
search for a line's first two words alone found "to Be" in "Last to Be
Written, First / to Be Read" a line early.

**A figure pushed to the next page** has the space above it closed to the
original's, measured from the last line printed above it in the original,
not the last line the record starts (the second half of a hyphenated word
is not one).

**The text frame's foot.** InDesign lets a line onto the page when its
baseline is within the frame, so an original's 11pt body line and its 9pt
note both end at a 589.5 baseline (volumes 3 on). Typst wants the line's
depth inside the frame too, so the frame is cut for the deeper body line,
with 0.1pt to spare (a line the original sets at 589.48 comes out at 589.51
and would otherwise miss), and each footnote entry stands `note-foot` (0.6pt)
above what follows it, taken
out of the gap between entries: the notes keep their printed baselines, and
a body line at 589.3 is no longer pushed to the next page.

**`fidelity_audit.py`: what a reader would see differ.** `visual_diff.py`
scores how closely line and page starts follow the original and how much ink
lands in place. Those scores stay high when the line breaks are held, even on
a page that is plainly wrong, so spot checks in December 2026 found faults it
ranked low or missed: a drop cap on the wrong word with the Overview cut to
one line (Vetter and Moroz), heads run together and a rule struck through a
table row (Cecil-Lemkin and Gluck), a held table set over its caption
(Laflen), a page left with one line (Blakesley), a quotation pushed down by
extra space and its attribution squeezed (DeMint Bailey et al.). The audit
looks for such faults directly, page by page (pages paired by folio), each
finding graded critical, major or minor:

- content: runs of text missing or added; words in another role (the
  Overview's text set as body, a head set as text); heads run together or set
  in another weight, case, size or alignment; drop caps missing, extra, on
  another letter or moved.
- layout: page starts and nearly empty pages; lines breaking elsewhere;
  space between lines and blocks (before a quotation, after a head);
  indents; alignment (centred, flush, right); stretched lines; reference
  lists' hanging indents; list markers; text past the measure or into the
  margins; text printed over text.
- type: italic and bold lost or gained; faces other than print's and
  fallback faces; missing glyphs; colour; size; letters set tighter or looser
  than print (a line squeezed to fit).
- pictures and rules: a rule through text or across tight lines; rules the
  original does not draw; text over a picture; pictures and tables missing,
  placed off, scaled or with other content; captions' lines, weight and room;
  no space after a table; resolution.
- notes, furniture (folios, running heads, margin tab), and accessibility:
  words in the text layer print does not have (letters out of order, words
  run together), heading tags (missing, flattened to one level, skipping),
  figures without a real description, tables without header cells, lists not
  tagged, language and title.
- a catch-all: ink compared tile by tile on pages that start where print's
  do, reported where no other check names the difference.

Run it on a pair, an issue or the corpus (`--corpus issues --originals-root
"writing spaces"`); it writes `report.json` and `index.html` (galleys worst
first, every finding with crops of both pages). The words are read in each
span's own order: a ligature's second letter has no width and shares its x
with the next letter, so sorting by x reads "The" as "Teh". The spot-check
PDFs live in `Desktop\writing spaces\audit-fixtures`; `tests/test_fidelity_audit.py`
runs them when present.

**Run to run, and the canary set.** Each of these came from a fault a fix
pass found by hand that no check had caught:
- **`--compare <earlier report.json>`** lists per-galley changes (critical,
  major, page starts, the fitter's lines placed, tag counts) and flags a
  galley that gains a critical finding, loses two or more page starts, whose
  fit newly stops on an error, or whose tags change (`compare_reports`;
  `compare.json` and a section at the top of `index.html`). Run 2 of the fix
  pass cost 15 chapters page starts, found only by comparing runs by hand.
- **A fit that stops on an error is critical.** `layout_fit` writes each
  galley's result into the layout record (`fit_report`, with `error` and
  `error_round` where a round would not compile; "the fit did not finish"
  until it does), and the audit reads it (`fit_record`, `note_fit`). A
  `#set enum(...) #v(4.5pt)` line that did not compile left so-you've-got
  and Smith–Saxman at 1 and 5 page starts without a word.
- **Page starts are the audit's own count** (`page_starts` on each galley),
  and a page counts only if nothing on it prints over anything else
  (`page_starts_overprinted` counts the rest).
- **Where drift starts** (`drift` on each galley): the first line of each
  stretch where print's lines and the rebuild's part by a line or more, how
  (lower, a page later), and the block just before it (a head, a caption, a
  picture, an indented block, a long page). "Page start wrong on six pages"
  becomes one cause.
- **Long pages**: a page whose last line print sets below the deepest line
  the rebuild sets anywhere (the median of its three deepest feet) is one
  `long page` finding where the rebuild's page does not reach as far (the
  fit draws such lines under the frame's foot where it can: `long`, under
  `layout_fit.py`). Print's own feet vary by a line or more, so print's
  commonest foot is no measure.
- **Styling lost either way**: colour print has that the rebuild sets black
  (Miller's revision markup), strike-through and underline print draws that
  the rebuild loses (`decoration`), and coloured text under WCAG's 4.5:1
  (`contrast`).
- **Markup on the page**: a Typst call, Pandoc attribute or link the
  rebuild's text layer carries and print's does not is critical (`_LEAK`).
  It found `\#h(21.60pt)` printed in five galleys (below).
- **Tag counts** per galley (`structure`: H and each level, L, LI, Table,
  Figure, Caption, Note, BlockQuote), for the compare's parity check.
- **Width calibration** (`width` on each galley): each face's median width
  ratio, word for word, rebuild over print. The rebuild's Adobe Garamond
  sets about 1% narrower than print's and its italic about 1.6% narrower,
  in every galley; `letter fit` measures a line against its face's ratio,
  so a face's metrics are not reported as squeezed lines (a minor `fonts`
  finding notes a face 1.5% or more off).
- **The Markdown against print** (`check_ingest`, given the galley's
  Markdown). Each pattern is judged by print's layout, because the text
  alone misleads:
  - A list item that runs past where print ends it. The item's first word
    must open its print line (after a marker), or its opening words may be
    another sentence's ("What have you learned" asked twice in one list).
    The out line must be shaped like a paragraph's first line: it sits at
    the paragraph indent, or at the margin after lines the item hung. It
    opens with a capital, and either the line before ends a sentence or
    the lines after it sit further out. A line that opens with a marker is
    another item, and so is not "further out" evidence: print wraps a
    lettered sub-item ("b. … in the United / States.") back under its
    letter, and the next numbered item sits further out below it.
  - A paragraph ending mid-sentence that goes on in a quotation, flagged
    only where print sets the quotation's first line at the text's own
    leading under it (a hung turn). A block quotation set into a sentence
    ("as Handa puts it, > rhetoric's …") has print's space round it, and
    all five such text-only findings were that.
  - One caption holding two caption labels ("Fig. 1. …", "Figs. 2–6. …",
    a capital after each) where print starts the second on a line of its
    own.

  It catches every fault the fix pass found by hand in the backups (the
  hung turns in Westfall, Writing with Your Peers and DeMint et al.; the
  item splits; why-blog's caption). It also found three items still
  swallowing a paragraph (below). Across the corpus it found 41 more in 30
  galleys, now fixed, plus one false alarm (the lettered sub-item above).

`ws_canary.py` records, fits and audits only the chapters
`content/journals/writing-spaces/canary.yaml` names, one per feature that
has broken a run (a drop cap before a list, a held table under its caption,
hung turns, a long page, revision markup, footnotes, a table across two
pages ...), and compares with its last run (`previous.json` beside
`report.json`). It exits 1 on a flag, a fit error or a failed step. The
audit alone (`--audit-only`) takes 15 seconds. Add a chapter when a fix
pass finds a new way to break. Its `--only` names must be unique as
substrings within their issue (the lock scripts match substrings);
`ws_canary.check` refuses one that is not.

What the audit does not count as a fault, and why:
- **Words read in another order nearby.** Print reads a table row by row
  across its cells; the rebuild's text over a held drawing reads cell by
  cell. A run counts as missing or added only if fewer than 80% of its
  words are among the other side's unmatched words within 350 words of it
  (`REORDER_SPAN`), a table a page off print's included: the page checks
  report the page. Within a table on the paired page, words matched in
  another order are not "set elsewhere". (Sorting table words instead
  failed: a held box's unseen text counts as table text in the rebuild
  while print reads the same words as body.)
- **A word print breaks mid-row in a cell** ("Com-" ending the first cell's
  line, "position" under the cell's first word) is joined (`cell_hyphens`),
  in visible text only; and words joined by a slash are two words, whether
  set "Composition/Communication" or "Composition / Communication".
- **A table drawn as frames stacked edge to edge** (a head row's frame on
  the body's) is one table (`_stacked`); a picture inside a table is one of
  its cells; a print picture inside a rebuild block (a table held whole) is
  there.
- **Underlines** are neither a table's rules (a form's stacked "Initial
  response:" read as one) nor a rule across text, nor is any rule print
  draws in the same place.

**Fixes the audit drove (December 2026).**
- A held break after a line print leaves short is a plain `#linebreak();`
  (`ragged` in the layout record, body and notes; `#pagelock-ragged;` where
  a page breaks there). Where the Markdown runs a paragraph's or list item's
  end on into the next (a lettered sub-list flattened into its item, a lost
  paragraph break), the justified break spread that short line across the
  measure.
- The accessible table over a held drawing hides Pandoc's `table.hline()`
  with `set table.hline(stroke: none)`: a show rule does not remove it, and
  it struck through the drawing's second row.
- Volume 3 titles its teaching resources "Teacher Resources for Title by
  Author", unquoted; `_teacher_front_matter` takes that form from the
  Markdown heading when the heading has it.
- An APA caption ("Table 1", then the title on its own line, bold or italic
  in print) is a caption beside its table though it has no stop after the
  number, and its Markdown carries the line break and the emphasis.
- Heading levels follow print: the chapter's first section head is level 1,
  and styles less prominent than it are its subsections (a centred Works
  Cited is a design, not a level above the sections). Every head tagged H1
  gave screen readers a flat outline in 63 galleys.
- Italic and bold print has were restored to the Markdown where the phrase
  occurs once (contributors' names, run-in heads, list lead-ins, bold
  sentences), a list's number kept outside the emphasis.
- Lists are numbered as print numbers them (a., A), i.), not always 1.
- A quotation whose first words are emphasised ("**Quote 1**:") still
  takes its measured inset: `_container_start` reads past `#strong[`.
- The fitter keeps its best round, a round with corrections counting one
  page start more than the first, uncorrected render (its indents, insets
  and head styles do not depend on where a page broke). Only one: given an
  outright lead, a corrected round that lost the opener and every page after
  it (Seeley, 20 of 400 lines placed against 187) beat the render it broke.
- Quotations are always justified. A line print leaves short is held with a
  ragged break; a ragged quotation (`justify: false`) lost the space
  tightening a print-full line needs, and turned it a word early.
- A list inside a quotation takes its indent from the quotation's inset (the
  last fitted `quote-fit` before it, else the volume's), which is where
  Typst measures it from; measured from the margin it sat 18pt too far in.
- The alignment of print's words to the source's (`line_lock._align`) runs a
  second pass, `_align_moved`: a stretch of six or more words the first pass
  left out because the two hold it in another order (a side box, read after
  the page in print, mid-page in the source) is matched where it is. Without
  it every break after a side box on the page was lost.
- **Footnotes sit under a separator rule.** `visual_diff._mark_notes` takes
  small type at a page's foot as notes only under a short rule drawn just
  above it (print's 72pt rule; the rebuild draws its own in the same place).
  Without the rule, a Works Cited set at 10pt under its 12pt head, every
  entry below the page's last larger line, read as footnotes and was never
  line-locked; a picture's caption at a page's foot likewise.
- **No correction moves a line up over another.** `layout_fit` caps an
  upward pull at the room the rebuild leaves under the line above it (1.1
  times the type size, `_room_above`): an entry the rebuild turns once more
  than print ("Ac-cessed") had the next entry pulled 12pt over its last line.
- **Code before a block never goes inside its first words' markup.**
  `_block_slot` counts brackets with escaped ones (`\[Teens]`) and inline
  markup openers (`#strong[`, `#emph[`, ...) set aside; it put a block's
  space inside the bracket, and its indent was skipped.
- A word print breaks in capitals ("COMMU-/NICATE") is joined like one
  broken in lower case (`line_lock.continues`).
- The fitter's small-caps flip is judged only once the head has been set in
  the face measured for it; in the first round a level-3 head still has the
  template's italic and measured narrow, and flipped to small caps.
- A drop cap after a long opening (an Overview and a picture, Molloy's on
  its fourth page) is kept: the record's `dropcap` follows the cap its
  tokens find, where it looked at the first two pages and, finding none,
  unwrapped the rebuild's.
- A drop cap takes in an opening quotation mark, as print cuts “P of
  “Peer review” at the cap's size. A starred footnote
  (`#footnote(numbering: "*")[`) inside the drop-cap paragraph is skipped
  when the third line's end is marked, as a plain one was.
- **A held table under its caption** sits as far under the caption's last
  baseline as print sets it (3 to 7pt; the caption paragraph keeps 13.2pt
  below it). `table_lock.caption_gap` records `capgap` on a region with a
  "Table N"/"Figure N" caption over it; `line_lock` writes it only when the
  Markdown's caption paragraph is straight before the table; the template
  sets `v(capgap - 15.7pt)` before it. At a page's top the extra 9pt carried
  a full-page region to the next page and every page after it (Zhou). The
  fitter's close-up for a picture pushed a page on skips these regions,
  which have print's space already; it doubled the pull.
- A held region ending at the text frame's foot hangs its last point below
  it: fitted spacing rounded to hundredths of a point carried a table ending
  exactly at the foot to the next page.
- A ruled table's region is clipped to its rules: matched words clear of
  them (a line of the next paragraph whose common words match the table's),
  if a tenth of the words or fewer, are dropped (`table_lock._inside_rules`).
  The region took in the line, and print's drawing of it overprinted the
  rebuild's.
- A held table's text is set unhyphenated, and print's hyphens are not
  written into it: unseen, they only reached the text a screen reader gets
  ("hence- forth").
- Space or a page break before a list item goes at the end of the item
  before it, its last line indented even where that line opens with markup
  (`#emph[...]`, a URL's `#box(...)`). Taken for code, it went on a line of
  its own, which ended the list, and the numbering started again ("1.
  Vulture" in why-blog). Not after an item's `#set`, `#show` or `#let`,
  which must end its line: `#set enum(...) #v(4.5pt)` does not compile, and
  the fitter kept the uncorrected render (so-you've-got and Smith–Saxman
  fell to 1 and 5 page starts).
- A quotation's insets come from every printed line down to the next
  block, not from the record's line starts, which leave out a line that
  continues a hyphenated word. DePeter's second quoted paragraph (v3) has
  two such lines in three; one line was measured, the right inset fell back
  to the left (36pt), and its first line broke after "small".
- A drop-cap paragraph of one or two lines with a list after it is marked
  `#dropcap-float;`: the template places the cap, taking no room, and the
  list's first items run beside it as print sets them (Slattery, v6). The
  grid gave the cap its full height, the list started a line late, and
  every later page was a line behind. A paragraph after such a cap still
  starts under it: print wraps it round the cap, which the template cannot.
- A page held to open on a caption breaks before `#caption-para[`, not
  inside it: page-tall spacing in the caption's block made the block a page
  tall and left a blank page (Southergill's Table 2, v7, went from 10 to 16
  page starts). Quotations already broke before themselves.
- Ingest's hung paragraphs: a paragraph whose lines after the first are
  indented further (a dialogue or interview turn, an option "D)") comes out
  as a paragraph of its first line and a one-line quotation of the rest,
  often splitting a word ("under-" / "stood"). Found and rejoined in
  Writing with Your Peers (v4), DeMint et al. (v5) and the v1 introduction;
  look for a paragraph ending mid-sentence with `> ` and a lower-case or
  continuing line after it. Turns go in one quotation where print insets
  them, a paragraph each; the fitter measures the hang.
- Ingest's hung list items: a numbered list's last item that took the
  first line of the paragraph after it, the paragraph's other lines
  starting a new paragraph mid-word ("3. Idiolects, … As a teacher of
  writing, I have talked about these two myths (mono-" / "lingualism and
  standard language) …"). Print sets that first line at the paragraph
  indent after the item ends. Ended the item there and joined the word in
  ten places (so-you've-got, Pennell, Beyond Language Difference ×3,
  Zhou, Surtees et al. …). Not every item that ends mid-word is hung: an
  item whose next print line sits at the item's text indent runs on
  (finding-the-good-argument "organic farm-ing", Frandsen's question 1),
  and there the join is the whole fix. Check print's indent before
  joining: joining a hung item into one item set its paragraph as list
  text, and Pennell fell from 8 page starts to 2.
- The audit's text-layer check does not count words a dash joins
  ("for—studying") as run together when print has each part: print's text
  layer reads "for— studying", the rebuild's "for—studying", and both read
  as two words. Pennell (v6) carried a false critical for it.
- A head whose first line print sets flush to the right edge is justified
  (`head-fit` `justify: true`, from layout_fit): print closed its spaces to
  fit, and set ragged the held line overran the measure, turning its last
  word onto a line of its own (Catchmark and Palmeri's "Lens: What
  unstated values … to hold", v7; 7 page starts to 8).
- A galley whose print states no licence sets `print-license: false` in its
  front matter (Thaiss and Wade, volume 7's contributors); the volume's
  licence stays in its metadata, and no colophon is added.
- Captions: "Figures 2 and 3:" and "Tables 1 and 2:" are captions; a bare
  "Table 3" (APA, the title on the next line) is one beside its table; and
  "Fig. N" beside a held box (`{.tip}`, `{.callout}`) as beside a table or
  figure. A head classed `{.references}` is a reference list's head,
  whatever its words.
- The opening's rule-to-text gap is measured per chapter
  (`opener-fit.after-rule`, from `line_lock._after_rule`, the short rule's
  top on `Page.seps`): Seeley prints 22.4pt where the volume prints 26.9pt,
  and her drop cap did not fit the opening page.
- A fall in page starts after the room-above cap is not always a loss:
  pulls the cap now blocks (a paragraph start already one line under the
  text above it) were made before by overprinting, and the audit counted
  those pages right. The fix is upstream, where the text above it set an
  extra line.
- A fitted indent never goes between an escape and the character it
  escapes. Pandoc writes a paragraph that opens "6. In this case" as
  `\6. In`; the indent went after the backslash, and `\#h(21.60pt)` printed
  as text in notes in five galleys (everything-changes ×2, googlepedia,
  complexity-of-simplicity, reflective-writing, reinventing-invention).
  Line breaks already stepped back over an escape; indents and inline code
  now do too.
- Three more list items swallowed a paragraph print sets apart, found by
  the ingest check: Pennell's "3. The Reviewer" ("Each step in the
  process …") and "2. Use timely sources." ("This last point …"), and
  so-you've-got's item 4 in the quoted assignment ("Research should be
  properly documented …"). These split mid-sentence, not mid-word, so the
  split-word scan missed them.
- Then 41 more in 30 galleys, all of one kind: the paragraph after a list
  lost its first line or lines into the last item, and the rest became a
  block of its own after print's page break. Each fix ends the item where
  print does and joins the paragraph back together. The exception is
  DePeter's "In Jack's case …", a whole paragraph the item had taken in.
  Rice–Aquino–Sterling's "Adaptation:" follows print: print sets it as a
  paragraph, not as item 5, and the rebuild now does too. The fixes are in
  `article.md`. `.chapter.md` is generated from it and gitignored, so an
  edit there is lost at the next render. Keep each file's line endings when
  editing: most chapters are CRLF. After the re-lock every one of the 30
  kept its page starts, and the corpus went 1,750 → 1,633 major with no
  page start lost.
- Heads set in small caps print does not use. Jones's "Activity: …" heads
  are plain upper and lower case in print but level 1 in the Markdown, so
  they took volume 1's small caps and set 10–15% wide. Making them `##`
  would have matched the look but tagged an H2 before any H1, which
  PDF/UA-1 fails, so the fitter sets the style instead.
  - Two things in `layout_fit` stopped it doing so. A head was judged only
    from the second round, so the switch out of small caps showed in the
    third, and Jones's fit swings round to round and keeps its second.
    Now a head the template already sets in print's face, size and weight
    is judged from the first round.
  - `SC_TOL` was 10% where wrong small caps run 9–15% wide (Jiang's "Step
    3" was 9.3%); it is now 6%. The stand-in faces come within 2% of print,
    and the audit reports 8%.
  - When the fitter keeps an earlier round, it now tries that round with
    the latest round's head styles. It keeps them if they cost no page
    start and no line; head styles do not depend on where a page broke.
  - Jones's five heads now match print (165.1pt against 165.1pt), and
    Jiang's six and two of Donate's switched too. Donate's "FightCamp
    Blog" sits directly under another head, and the fitter records no
    style for the second of two stacked heads.
- Lost text: lines print has and the Markdown does not, found by reading
  every print line (outside running heads, folios, captions, tables and
  pictures) and searching the chapter's Markdown for its middle words.
  The first pass found 583. Leaving out table cells (read across columns)
  and reading past link targets, footnote marks and attributes left 77.
  Most of those were print's superscripts ("21st"), ligatures, mid-word
  italics print sets, and columns of annotated samples read across. Ten
  were real, and two earlier findings (Rose, Bennett) were checked:
  - `strip_furniture` dropped any line more than 4pt above the learned
    text block, and eight Writing Spaces 1 pages start 4.3–4.5pt above the
    rest. Each page lost its first line: navigating-genres ("ventions.
    These similarities within genres help us to communicate suc-"),
    why-visit (a paragraph's first line), i-need-you, finding-your-way-in,
    wikipedia, finding-the-good-argument (the head "10. The Usage Rule"),
    taking-flight ("Debbie Antlitz at 6:33pm April 24") and
    reinventing-invention (the second "Step 6"). The allowance is now half
    a line pitch. No running head in volumes 1–7 sits closer than 18.9pt.
  - Storytelling's "And Maxwell and Dickman believe passion …" was split
    after "And" into a one-item list "1."; Diab's "accessibilit Use" had
    lost "y.".
  - Rose's Work Cited was one paragraph after the teacher part; it is 26
    entries under its head again, with the URL breaks print made mended.
    Back under the head, they set at 11pt with no hanging indent and ran
    the chapter a page past print's: the filter knew "Works Cited" and not
    the singular "Work Cited" that Rose, Sayed and murder-rhetorically
    print. `is_references_heading` now matches both.
  - Bennett's Kress entry is right where it is. Print sets it on p.303
    above "Teacher Resources", and the audit's teacher galley starts at that
    page, so it read the entry as teacher text.
  - Mending the ingest showed `assemble` crashing on three v1 chapters
    (jones, purdy, lessner-and-craig): a figure caption between a
    paragraph's two halves was put out as a caption, which forgets the
    paragraph, and the reopen rule unpacked what it had forgotten. It now
    checks again after putting the caption out.
- Front and back matter the books print and the rebuild did not have. The
  book front matter is the cover and the contents by design; the half-title,
  series editors, title and copyright pages stay out of every volume.
  - Acknowledgments: volumes 1, 2 and 7 print them in the front matter and
    none was rebuilt (volume 5's was, after the chapters). Each is now an
    article after the last one, as volume 5's is: `acknowledgments-volume-N`,
    read with `matter=True` from `acknowledgments.pdf`, cut from the volume
    PDF (v1, v2) or `front.pdf` (v7) into the originals folder so the audit
    finds it. Print states no licence on them, so each has `print-license:
    false`; v7's sign-off is two paragraphs, since print sets both its lines
    at the paragraph indent.
  - Volume 1's dedication ("For Wendy Bishop") is `dedication:` in its
    `_issue.yaml`, set on a page of its own between cover and contents.
  - Volume 5 numbered its acknowledgments and its contributors both from
    392, so the bound volume printed 392–394 twice. Contributors keeps
    print's 392 and the acknowledgments follow it.
  - Volume 7's contributors were locked at 520, the folio of the
    `contributors.pdf` in the originals (an earlier draft's numbering), so
    the bound volume jumped from 420 to 520. Print's contents has 421, and
    so does the rebuild now.
- Volume 7's print reference is the revised interior Parlor Press sent in
  December 2026 (`9781643176338_Int_Rev.pdf`, InDesign, 438 pages). The
  originals folder for v7 is `writingspaces7-rev`, beside `writingspaces7`:
  the old chapter files, with six replaced by pages split from the revised
  interior (its README lists them). Every other page matches the old files
  word for word; the revised file sets soft hyphens (U+00AD) at line ends,
  which `line_lock.HYPHENS` and the audit already read as hyphens.
  - Surtees-Harms-Vanshika resets its "Hot tip" paragraph and the Vanshika
    and Keith dialogue to the full measure and moves two page breaks; Li
    and Frandsen move page breaks; Stewart-Ahlers-Bateman repeats its
    table's header row on p. 204; the contributors rewrite five bios
    (Jennings, Kelenyi, Nora, Tekin, Wrench), taken into `article.md`.
  - Williams' Figure 1 (a podcast script) is a picture in print. The old
    file carried a hidden OCR text layer over it, ingest read that as a
    six-paragraph block quote, and the line lock held the quote to the OCR's
    breaks: gappy lines and a twelfth page. It is a figure now, listed in
    `images-of-text`, with the script in full as its long description
    (inkless in the PDF, a disclosure in HTML and EPUB); 11 of 11 pages.
  - Stewart's demographics table had been ingested as two tables split at
    print's page break, the second headed by its first data row (Hannah, as
    TH). It is one table; `held-table` shows a region per page, and the
    audit reports the repeated header on p. 204 as words in a picture, which
    is what a repeated header is in a tagged PDF.
  - Refitting a chapter after its line record changes can settle far worse
    than the fit it replaced: Surtees went to 6 of 14 page starts and an
    extra page, from 13. Seeding `fit` from the previous `layout.json`, with
    `fit.page` swapped to the new page starts, brought it back to 13.
- EPUB takes no journal filter (it would demote headings and re-cut the
  chapters), so the colour marks `idml_styles.py` writes reached EPUB as a
  bare `color` attribute, which epubcheck rejects. The colour step is
  `template/colour-filter.lua`: `journal-filter.lua` loads it, and
  `render_epub` runs it on its own.
- A region placed beside the text (a callout) takes no picture correction:
  drawn where print has it, it takes no room, so space before its mark moved
  only the text after it, and the fitter, never seeing the picture move,
  pulled the text 66pt up over the page.
- Five sources set print's structure wrong, and each first wrong page
  pushed every later one (44 page starts in all). Found by comparing
  print with the rebuild line by line at each worst chapter's first wrong
  page. All five are fixed in `article.md`:
  - Writing Toward Racial Literacy: a paragraph's last sentence ("examine
    the effects of race …") was a bullet item.
  - Rhetorical Possibilities: the italic scenario paragraph was split into
    a paragraph, an H2 and an H1. Print sets its last four lines at 12pt
    on 14.4pt (its own slip), which is why ingest took them for heads. The
    rebuild sets one 11pt paragraph, and the audit reports print's 12pt
    lines as "a head set as body text".
  - Nora-Wrench: a quotation that opens "(1) autism, (2) …" was a numbered
    list (Pandoc's `fancy_lists`); the source escapes it, `\(1)`.
  - Wilkes: Duffy's two questions, inside a paragraph in print, were two
    bullets.
  - Clinnin-Huffman-Keating, three fixes:
    - "… reading filters in" / "Table 1. You can apply …" was two
      paragraphs and is now one;
    - Table 1's caption followed the table and now precedes it;
    - the "What Works Well" table sat under Table 1, five pages before
      print's, and now follows "the table structure below".
  - Nora-Wrench's refit needed two more fixes before its quotation took
    print's insets (36pt left, 0 right, where the default is 32.4pt each
    side and lines broke short):
    - `layout_fit._horizontal` measured a quotation's insets only with
      nothing between `#quote(block: true)[` and its first line. The
      chapter's `#set enum` from its list days stood there, so it kept
      itself. The block's own `pre` line no longer counts.
    - `line_lock._container_start` wrote no style for a quotation whose
      first word follows anything but quote marks. The lock places
      `\(1) autism`'s first word at the 1, so the `quote-fit` was never
      written. It now also passes over an opening bracket, escaped or not.
  - Page starts, refit twice (the second changed no fit):
    - Writing Toward Racial Literacy 2 → 14, Rhetorical Possibilities
      2 → 12, Clinnin 8 → 14, Wilkes 11 → 16, Nora-Wrench 2 → 12.
    - The bracket fix reached quotations that had never been refit:
      Composition as a Write of Passage 9 → 12, Jimenez-Salonga 11 → 12.
    - The corpus went from 2,099 to 2,146 of 2,320 page starts, 79 to 77
      critical findings and 1,308 to 1,250 major. No galley lost a page
      start, and all 254 PDFs pass veraPDF.
    - HTML and EPUB were rendered again from the fixed sources.
- Three more heads were a two-line head split in two, with the second
  line made an H1. Each is one head again, at its first line's level:
  - writing-in-global-contexts' "Question 5: …" (H2);
  - effectively-and-efficiently's "Recognizing the Difference Between
    Primary Sources and Secondary Sources While Reading Laterally" (H2);
  - writing-with-your-peers' teacher "Reflection guidelines: …" (H4).

  A scan for a head followed straight by a higher one finds no others.
  Each galley loses one false H1. No page start or finding changed, and
  the second refit changed no fit.

**Boxes and callouts: `::: {.tip}` and `::: {.callout}`.** A ruled box
("Useful tip:" in Technical Writing Spaces) is a `{.tip}` div; a comment
set in a box beside a sample text (Diab's memo) is a `{.callout}` div. The
filter writes either as `#tip-box([...])` (a callout as
`#tip-box(kind: "callout", [...])`), and `table_lock.py` holds it as it holds
a table (`line_lock.held_spans` covers both openers): the print's drawing is
shown, the tip's text is tagged and set invisibly over it. Place the div in
the Markdown where print has the box. Three rules:
- A held tip sits 9.4pt under the baseline above and 18.6pt over the next
  baseline, as Slattery's boxes do (weak spacing, dropped at a page's top).
- A box print sets *beside* text (the text wraps round it: `_beside_text`
  finds a printed word level with it, left or right) is **placed**: it takes
  no room in the flow, and the page foreground draws it where print does,
  on the page its mark lands on. So its div goes after a paragraph printed
  on the same page, never between pages. The text's held short lines leave
  the room for it.
- Several held blocks may share a page; two compete for a place only where
  their regions overlap (`_overlaps`). Where one drawn shape holds most of
  a block's matched words, the words outside it (a common word matched in
  the text beside) are dropped. A picture inside the region a table's words
  cover is one of its cells, not the table.

How a side box is read and set:
- **Reading order.** `visual_diff._group_lines` and the audit's
  `reading_runs` read a box beside the text as one column after the page's
  text. A box line is one of smaller type (1pt or more) right of a text line
  past a gap that stands out from the spaces of the text before it (8pt and
  1.5 times their median; 14pt after a single word: `vd.side_splits`). It is
  split off where it shares the text's line, taken whole where it is merely
  level with one (8pt clear), and the box's other lines (its size, within
  its width, within 15pt) join it. A fixed gap failed both ways: print's
  text beside a box is justified with 9pt spaces (box 18.5pt on), the
  rebuild's tip box sets its text 4.4pt in where print's is 9.2pt (13.7pt).
  Read level by level instead, its lines interleave with the text's, and a
  word it hyphenates joins the text's next word. Smaller type to the *left*
  is not taken (a table's 10pt number beside its 14pt sample text).
  `Line.side` marks these lines. A note the text's own size is taken where
  a vertical rule stands in the gap and every word past it is italic
  (`vd.rule_splits`; Stedman's margin notes in volume 2, 11pt italic past a
  rule at x 258.7), and a line of italic standing whole past such a rule.
  table_lock keeps such a note's region to the words of those lines when
  most of its matched words are there: the note repeats the head beside it
  ("Armadillo Roadkill"), and the region took in the head and the text.
- **Narrowed lines.** Print justifies the text beside a box to the box's
  edge. `_narrow_starts` records, per box on a page, each full line of that
  narrowed column (its right edge the column's, within 2pt) as `narrow`
  (`narrow_splits` for a word hyphenated at its end): how far short of the
  measure it ends. `apply` writes the break as `#h(<that>pt)#lockbreak;`, so
  Typst justifies the line to the measure less the fixed space; Typst drops
  the word space beside `h()`. A narrowed line set ragged, or justified
  across the measure, ran under the box.
- **Its tagged text** is placed (`context` + `here().position()`) at the
  region's own position, over the drawing, not at the container's top-left,
  where it lay over the text and read into it for selection and the audit.
- **No frame of its own**: a `tip-box` inside a held table (`held-ink`
  state true) draws no rule; its 0.75pt frame, shorter than print's, showed
  over the drawing.

**Long descriptions in print.** `filters/long-description.lua` prints a
figure's long description visibly, on purpose. An issue rebuilt to match a
printed original that had none sets `long-descriptions-print: hidden` in
`_issue.yaml`: the PDF then carries it as 1pt text with no ink, taking no
room (tagged, so a screen reader reaches it; `visual_diff` ignores type
under 2.5pt), and HTML and EPUB keep the disclosure.

**One template, several designs.** `_issue.yaml`'s `design:` picks a profile
in the Writing Spaces template (`ws1`, `ws2`: the 2010-2011 design with no
chapter number, roman heads and no margin tab; `ws3`-`ws6`; `ws7`), and
`margin-tab:` overrides the tab's text. Every value in a profile is a measured
baseline or offset, documented where it is set. The text block is 297pt wide
at x 67.5 (2010) and 315pt at x 58.5 (2020): measured from justified lines'
right edges, not from margins. A box in Typst sits its bottom edge on the
baseline, so with this template's 0.75em/0.25em line metrics every inline box
(URL segments, list markers) is lowered by `baseline: 0.25em`, or it rides
2.5pt high and makes its line taller.

**The printed faces.** The series is set in Adobe Garamond Pro (body, and
titles and heads in volumes 1 and 7), Minion Pro (titles and heads in 2 to 6)
and Lora (volume 7's chapter numbers). `conversion._issue_design_args` passes
`faces: original` only when Typst can find Adobe Garamond Pro and Minion Pro
(`TYPST_FONT_PATHS` or the system font folders); otherwise the template falls
back to EB Garamond tracked 0.0091em to the same widths. Volume 7's heads are
Adobe Garamond Pro Semibold small caps; without that weight installed
(`garamond-semibold: true` when it is), they are drawn from the Bold, capitals
at 0.76em tracked 0.03em (within 1.2% of the printed widths).

## Layout notes

- `app.py` (3327 lines) is the whole HTTP surface. `conversion.py` (2937) is the
  pipeline. Those two hold most of the complexity.
- `assess.py` (1712) reads a PDF that Graphion does not hold and writes
  nothing. `/assess` is its only route and the only page here that is not
  scoped to a journal; everything else reads an article already filed
  under one.
- `jobs.py` is work that does not fit in a request: a row, a staging
  directory under `DATA_DIR` and a handler, worked by one daemon thread.
  It owns no pipeline of its own. `ingest_batch` drives `ingest_volume`'s
  `plan`, `volume_furniture` and `ingest_one`, so a batch from the
  browser and one from the command line are the same ingest.
- `describe.py` (422) is the description queue behind
  `/accessibility/<slug>/describe`. It owns no judgement of its own: a
  figure's state comes from `lint.figure_state` and a description is
  written by `conversion.with_description`, so what it holds is the order
  the work is done in and the counts an editor works to.
- `structure.py` (690) is what reads a PDF's own structure tree: the walk,
  the join to the page on the marked-content id, and the heading level a
  RoleMap flattened. It is the only tree walker now; `assess` counts
  figures and headings off its elements, and `pdf_ingest` takes its
  headings from `heading_map()` where the tree reaches the text.
- `epub_a11y.py` is the only module that touches EPUB package structure,
  for the same reason `pdf_tags.py` is the only one that touches PDF
  object structure: rewriting a container is a thing to do in one place.
  It imports `lint` inside `describe()` rather than at the top, because
  `conversion` imports this module and `lint` imports `conversion`.
- `pdf_tags.py` (713) is the only module that touches PDF object structure
  directly; it binds rendered galleys into a tagged issue. It reaches into
  pypdf's `_add_object` and `_root_object` because pypdf exposes no public API
  for a structure tree or the catalog's `/Lang`. It also reads an XMP packet
  back (`xmp_packet_text`, `declared_ua_part`, `declared_title`), beside the
  `_xmp_packet` that writes one, so the reading cannot drift from the
  writing; `assess.py` calls those rather than keeping a pattern of its own.
  Its pdfuaid:part pattern takes an element or a quoted attribute and nothing
  else, because the looser one `assess.py` used to hold reads a digit out of
  a neighbouring attribute, and a conformance claim invented that way is the
  failure with no symptom. Across the 311 PDFs here the two readings agree,
  so the choice decides the next source's reading rather than this one's.
- Per-journal template bundles live at `content/journals/<slug>/template/`:
  CSS, Pandoc HTML template, Typst template, Lua filters, CSL stylesheet,
  wordmark, and the Claude `style-guide.md`. The LiCS bundle is the worked
  example; `new_journal.py <slug> "Name"` clones it.
- `filters/` holds the Pandoc Lua filters that belong to the app rather than
  to a journal: `math-alt.lua`, which puts alt text on every equation,
  `fig-alt.lua`, which puts a figure's description where a writer will turn
  it into alt text, and `heading-levels.lua`, which makes a galley's
  outline start at level 1 and skip nothing. The test for whether a filter
  goes here or in a bundle is whether a new journal should be able to start
  without it: `new_journal.py` clones a bundle, so anything it clones is
  something a journal can also drop. How a caption is set and how deep a
  book sets its sections are a journal's design; whether a figure can be
  read aloud, a formula heard, or an outline navigated is not.
- Typst compiles with `root=CONTENT_DIR` so templates can reference image assets
  under `content/`.
- Pandoc 3 emits Figure blocks rather than `Para[Image]`; the figures filter
  handles both shapes.

## Deployment

Production runs on Fly.io at a public `.fly.dev` hostname; see
`docs/deployment.md`. Three things follow from that and are easy to get wrong:

- **Paths are env-driven.** `GRAPHION_CONTENT_DIR` and `GRAPHION_DATA_DIR`
  (`config.py`) point at a mounted volume in the container. Never hardcode
  `BASE_DIR / "content"`; import `CONTENT_DIR` and `DATA_DIR` from `config`.
- **The production path never touches `app.py`'s `__main__` block.** Gunicorn
  imports `wsgi:app`. Flask's debugger stays off anywhere but loopback, which is
  what the `loopback` check at the bottom of `app.py` enforces; do not weaken it.

- **`/login` is the only unauthenticated route, and it is public.** It is rate
  limited per address and per account in `app.py`; the counters are in-process,
  so they assume the single gunicorn worker that `deploy/entrypoint.sh`
  configures. Do not raise `GUNICORN_WORKERS` without replacing the limiter,
  and do not add an unauthenticated route without thinking about exposure.

- **The job worker is a thread in that same process**, so it shares the
  assumption. `jobs.recover()` runs in `create_app()`, which means each worker
  would run it, and each would start a thread; `jobs.claim()` is a conditional
  update so two of them would take two jobs rather than one, but nothing else
  in `jobs.py` is safe to run twice. Raising `GUNICORN_WORKERS` means
  replacing the limiter and moving the worker out of the web process.

- **`data/jobs/` is staged input, not content.** It holds an upload between
  arriving and being read, it is removed when the job ends, and
  `deploy/backup.py` correctly does not archive it: the files are a copy of
  what the sender already has, and what came of reading them is in `content/`.
  It is on the volume so a queued batch survives a restart.

- **The image carries all three external checkers**, so the validate job
  runs in production and not only on a laptop. verapdf and epubcheck share
  one `default-jre-headless`; pa11y drives the system Chromium, with
  `PUPPETEER_SKIP_DOWNLOAD` stopping puppeteer fetching a second copy of
  the same browser. Tesseract stays out, because `ocr.py` is an editing aid
  used one article at a time rather than something a corpus pass needs.
  They are installed above `COPY . .` so an app edit does not reinstall
  them. Two things about that are worth knowing before changing it.

  **Chromium will not start as root and the container runs as root.**
  `run_pa11y` had no way to pass launch arguments, so it writes a
  `--config` naming `--no-sandbox` and `--disable-dev-shm-usage`, and
  `validators.pa11y_needs_no_sandbox()` decides by asking whether the
  process is root rather than by a setting somebody has to remember. A
  developer's machine therefore keeps the sandbox, which is a real
  protection and not ceremony. The second flag is not a precaution either:
  Docker gives a container 64 MB of `/dev/shm` and Chromium crashes
  partway through a page without it.

  **And pa11y is why `fly.toml` says 2 GB.** It ran on 1 GB until the
  checkers went in; Chromium wants several hundred megabytes beside
  gunicorn, Typst and LibreOffice, and an OOM takes the whole app down
  rather than only the check. Nothing launches Chromium until somebody
  asks for a pa11y run, so 1 GB looks fine right up to the first
  validation pass, which is the shape of failure the second gigabyte
  buys off. The JVM heap is capped at 512 MB through `JAVA_TOOL_OPTIONS`
  for the same reason, and that cap is still sized for the smaller
  machine.

Shell scripts and the Dockerfile must keep LF endings (`.gitattributes` pins
this). A CRLF shebang makes the container fail to start.

`.dockerignore` is not `.gitignore`. Ignore rules do not apply to paths git
already tracks, so a pattern that is harmless in one can silently drop a
committed source file from the build context in the other.

**The volume holds two kinds of thing.** `deploy/entrypoint.sh` refreshes
per-journal template bundles from the image on every boot, because they are
versioned source; it seeds article and issue content no-clobber, because that is
data an editor produced. `template/assets/` is volume-owned so uploaded
wordmarks survive. A template edited on the volume is replaced by the next
deploy; edit it in git.

## Committing

The remote is `https://github.com/justalewis/graphion.git`. Work is only portable
across machines once it is pushed, so commit and push before switching
workstations. Never commit `data/graphion.db`, rendered galleys, or anything
under `content/**/_unfiled/`; `.gitignore` already covers these.
