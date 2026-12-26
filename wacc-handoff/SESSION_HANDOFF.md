# WACC Accessibility — session handoff

**Date:** 2026-12-18
**Written for:** a fresh Claude session picking up the Perspectives on Writing alt-text build
**Status at handoff:** pilot complete and shipped to Mike Palmquist; budget proposal in review; batch-export script + directions sent; **alt-text pipeline foundations (§7.1 context, §7.2 format bridge, §7.4 review queue, §7.6 cost log) are built and tested; §7.5 batch runner is scaffolded with working dry-run mode; §7.3 prompt design is drafted in wacc-handoff/PROMPT_DESIGN.md awaiting Justin's review**; VPAT 2.5 export and language-of-parts check are done (see §13). Still gated on Mike's budget signoff + the Links folder + Justin's prompt-design signoff: the live API call (§7.3), §7.7 caching, and §7.8 routing.

---

## 1. What this project is

The WAC Clearinghouse (WACC) at Colorado State is a nonprofit open-access publisher of writing-studies scholarship, run by Mike Palmquist (Mike.Palmquist@ColoState.EDU). Mike asked Justin to assess whether a locally-hosted LLM would be the right way to retrofit accessibility onto WACC's back catalog. Justin ran an unpaid pilot on one book, then extended it to the whole **Perspectives on Writing** series (67 books, 1,424 PDFs, 43,550 pages) by extending Graphion. The pilot proved that an API-based approach is dramatically cheaper and higher-quality than a local open-weight model for this workload. Mike is now funding the finish.

**Scope for this build phase: Perspectives on Writing only.** Other WACC series (Reference Guides, Writing Program Administration, Lloyd-Jones, etc.) are deferred until Perspectives is through and we have real numbers to pitch leadership with.

## 2. Pilot results (as sent to Mike on 2026-12-15)

- Fixed-copy repairs across all 1,438 published PDFs. **1,062 (74%) now pass PDF/UA-1 where none did before.** Another 285 fail only for missing alt text — so **94% are passing or one alt-text pass away.**
- `lang` set in 99% of PDFs (up from 5%); titles in metadata 99% (up from 12%); described links 98% (up from 0%); printed page numbers in metadata 95% (up from 5%).
- 12 rebuilt EPUB 3s all pass epubcheck + ACE by DAISY with zero violations (9 of 11 originals were invalid; 4 had fatal errors).
- Radical Frameworks fully finished: 213 printed pages marked, all 5 figures carry alt text from InDesign, 2,948 validator failures → 0.
- Metadata check turned up 12 wrong DOIs on the site, 4 in printed books, a few misspelled names, 2 broken links. Mike is fixing these in WACC's database; we don't need to.

## 3. What's left to finish Perspectives

From Justin's 2026-12-15 email to Mike:

| Item | Scope | Needs |
|---|---|---|
| **Alt text for figures** | 833 figures across the full series | *This build* — Claude vision API + batch runner. Single biggest piece. |
| **Headings in 20 older books** | Their templates exported headings as plain paragraphs | Graphion-side config fix (new style map rules). No API calls. |
| **77 misc-failing files** | Mix of untagged pages and broken table structure | Per-book debug + Graphion fixes. No API calls. |
| **14 files needing tagged source** | No tagged content in origin PDF | Re-export from InDesign or hand-tag. External dependency. |
| **Tables without header cells** | ~90% of tables across the series | Mike is fixing in InDesign going forward; existing books get a Graphion-side inference pass. |

**This handoff is scoped to the alt-text piece.** Everything else is tracked separately.

## 4. The budget and what gates what

Justin sent Mike a budget proposal on 2026-12-18 (see the email thread in the parent chat). The flat-fee amount is deliberately open (`?`) so Mike anchors it — reimbursement is confirmed, API calls go on Justin's Anthropic account and are reimbursed against monthly invoices.

**Gated on Mike's budget signoff:** the actual batch run against 833 figures (the only part that spends API dollars).

**Not gated:** every build piece listed in §7 below. Start those immediately so we're ready to flip the switch the day Mike signs off and the Links folder arrives.

**Gated on the Links folder:** Mike has the `export_idml_batch.jsx` + directions .docx, both attached to the pending Gmail draft. Once he runs it and uploads the result to the shared Drive, we have the linked images we need for figures the published PDF doesn't carry cleanly (see §5).

## 5. Key paths and artifacts

| Thing | Where |
|---|---|
| Graphion repo | `C:\Users\Justin\Desktop\GitHub\graphion` |
| Existing alt-text stub | `llm_cleanup.py` → `generate_alt_text(image_path, surrounding_text)` |
| Existing describe queue | `describe.py` (Figure / Group / Queue classes, `write_description()`) |
| Existing IDML → book pipeline | `idml_book.py` |
| Batch export script + directions | `C:\Users\Justin\Desktop\GitHub\graphion\wacc-handoff\{export_idml_batch.jsx, wacc-batch-export-directions.docx}` |
| WACC shared Drive folder | https://drive.google.com/drive/folders/1CZxOlH3F_N1AoxI2AdR3urSpOJGRH9G9 |
| Accessibility audit (Word + MD) | In the shared Drive folder as "Accessibility audit" |
| Book configs / DOI corrections list | In the shared Drive folder → `Book configs/README.md` |
| Fixed PDFs and rebuilt EPUBs | In the shared Drive folder |

## 6. What already exists in Graphion

**Working single-image alt-text call** — `llm_cleanup.generate_alt_text(image_path: Path, surrounding_text: str = "") -> Optional[str]`:
- Takes an image path + up to 500 chars of surrounding text
- Base64-encodes the image, calls Claude via the `anthropic` Python SDK
- Model picked from `GRAPHION_CLAUDE_MODEL` env var (default `claude-haiku-4-5`)
- Returns a short alt-text string, stripped of leading quotes
- Supports PNG, JPG, GIF, WebP (via a `mime_map` dict)
- No-op returns `None` if `ANTHROPIC_API_KEY` isn't set or the `anthropic` package is missing
- Prompt currently asks for "brief (1-2 sentence) alt text ... Do not start with 'Image of' or 'Picture of'"

**Working describe queue** — `describe.py`:
- `Figure`, `Group`, `Queue` dataclasses model the "figures owed a description" state
- `build(articles)` constructs the queue from a corpus of articles
- `write_description(article_path, name, description)` writes one description into `article.md` idempotently
- `caption_of(match, body)` resolves a figure's caption from its article.md context
- 201 of 203 existing descriptions in Graphion's main corpus were written by hand against this queue

**PDF/UA validation** — `verapdf` is installed in the Fly container (not needed locally for this build, but means the finished product is validated).

**IDML style-map infrastructure** — `idml_book.py`'s `ROLES` and `LEAF_ROLES` constants carry per-template-generation maps. The alt-text build doesn't touch these but the heading-repair piece (deferred) does.

## 7. What to build, in order

Each item is explicit about inputs, outputs, file placement, and whether it costs API dollars.

### 7.1 Context assembly (no API cost) — **BUILT** (commit forthcoming)

**File:** `describe_context.py` in the Graphion repo root. 17 tests in `tests/test_describe_context.py`.

**Function signature:**
```python
def gather(figure: describe.Figure, book_dir: Path) -> dict
```

**Returns a dict with keys:**
- `book_title: str` — from the book's front-matter YAML
- `chapter_title: str` — the `h1` the figure lives under, resolved from `book.md`
- `caption: str` — already on `figure.caption`; included for prompt convenience
- `figure_number: Optional[str]` — e.g. "Figure 3.2" if the caption starts with one; else None
- `intro_paragraph: str` — the paragraph that references the figure (matched by figure name or number)
- `surrounding_paragraphs: List[str]` — the 1-2 paragraphs before and after, for context
- `is_in_table: bool` — figures in tables get described differently (short alt, no long-desc)

**Why this before anything else:** every downstream piece depends on this. The current `generate_alt_text` prompt is thin because its surrounding text is thin. Richer context = measurably better alt text with no model change.

**Test fixture:** `tests/test_describe_context.py` with Radical Frameworks as the fixture book. Pin exact output for one known figure.

### 7.2 Format bridge (no API cost) — **BUILT** (commit forthcoming)

**File:** `image_normalize.py` in the Graphion repo root. 12 tests in `tests/test_image_normalize.py`. Exports `to_vision_ready(image_path, cache_dir) -> Optional[Path]`: passthrough for PNG/JPG/GIF/WebP, PIL-driven conversion for TIFF/PSD/EPS/CMYK/RGBA (flattened against white), sha256-keyed cache. Returns None on unsupported formats so the batch runner falls back to the PDF-crop path cleanly.

**Function signature:**
```python
def to_vision_ready(image_path: Path, cache_dir: Path) -> Optional[Path]
```

**Behavior:**
- If `image_path` is already PNG/JPG/WebP, return it unchanged
- If `image_path` is TIFF, PSD, EPS: use Pillow + possibly `soffice`/`imagemagick` to convert to PNG at 300dpi equivalent, cache under `cache_dir/<sha256 of source>.png`, return the cached path
- Idempotent: hitting the cache is free
- Fail soft: return None if the format can't be converted, caller falls back to the PDF-crop

**Why:** Mike's Links folders are TIFF/PSD/EPS. `generate_alt_text` only reads PNG/JPG/WebP.

### 7.3 Two-tier output (small API cost for the probe)

**File:** extend `llm_cleanup.generate_alt_text` OR add a new `llm_cleanup.describe_figure(image_path, context: dict) -> dict`.

**Return shape:**
```python
{
    "alt": "short 1-2 sentence description for WCAG 1.1.1",
    "long_desc": "longer prose that describes labels, data points, structure — present only when the figure carries substantive text or data",
    "has_text_in_image": bool,
    "complexity": "simple" | "chart" | "table-image" | "diagram-with-text",
    "tokens": {"input": int, "output": int, "cached": int},
    "model": "claude-haiku-4-5" | "claude-sonnet-4-5",
}
```

**Flow:**
- One API call per figure, structured output via the system prompt
- Haiku for `simple` figures; re-route to Sonnet only when the probe flags `has_text_in_image=True` or `complexity != "simple"`
- `long_desc` is omitted for simple figures (matches WCAG 1.4.5 — no separate representation needed when there's no text / data)

**Prompt note:** use `response_format` with a JSON schema if the API supports it in the current version of the Python SDK, else parse structured output from a `<figure_description>` XML block in the response.

### 7.4 Review queue (no API cost) — **BUILT** (commit forthcoming)

**File:** extended `describe.py` + 20 tests in `tests/test_proposed_alt_text.py`.

**What landed:** `write_proposed`, `read_proposed`, `list_proposed`, `has_proposed`, `accept_proposed`, `revise_proposed`, `reject_proposed`, all keyed on `(article_path, name)`. Storage is one JSON per proposal at `{article_path}/_proposed_alt_text/{name}.json`, carrying the description + long_description + model + cost_log_id + context + timestamps. Accept moves the description into `article.md` via the existing `write_description` and deletes the JSON; revise replaces the text and preserves the receipt; reject deletes the file and leaves the figure owed. `Figure` gains a `has_proposal: bool` field (and a `proposed` property alias) set by `figures_in` so the review UI can flag "something to look at" without reading the file.

**Original spec:** extend `describe.py`.

**Behavior:**
- Add a `proposed` state to `Figure` (alongside the existing has-description / owes-description states)
- New `describe.write_proposed(article_path, name, description, long_desc=None, metadata=None)` writes a proposed description into a `_proposed_alt_text/` subdir alongside the book's `book.md`, NOT into `book.md` directly
- New `describe.accept_proposed(article_path, name)` moves an accepted proposal into `book.md` via the existing `write_description`
- New `describe.revise_proposed(article_path, name, new_text)` overwrites the proposal with a human edit
- New `describe.reject_proposed(article_path, name)` deletes the proposal; the figure stays in "owes" state

**Why:** 833 AI-generated descriptions need at minimum a spot-check pass. The queue is the natural review surface — Justin's description-writing page already renders the queue.

### 7.5 Batch runner + resume (API cost = the full run) — **SCAFFOLDED** (commit forthcoming)

**Files:** `alt_text.py` (per-figure entry point) + `batch_alt_text.py` (CLI) in the Graphion repo root. 18 tests across `tests/test_alt_text.py` + `tests/test_batch_alt_text.py`.

**What works today:** `python -m batch_alt_text --book <path> --dry-run` walks every figure under a book directory, resolves it via the Links/-preferred then PDF-crop-fallback path, pushes it through §7.2's format bridge, gathers §7.1 context, and emits a Markdown summary with per-figure token + cost estimates. Resume behavior is live: figures with an existing `_proposed_alt_text/` entry are skipped. Error states (missing image, corrupt source, unsupported format) are reported, not crashed-on.

**What's deliberately stubbed:** `alt_text.describe_figure(..., dry_run=False)` raises NotImplementedError pointing at `wacc-handoff/PROMPT_DESIGN.md`. The gate is intentional — live mode doesn't ship until the prompt design is settled. The whole rest of the pipeline is proven by the dry-run tests.

**Original spec:** new `batch_alt_text.py` in the Graphion repo root. CLI, invokable as `python -m batch_alt_text --book <path> [--limit N] [--dry-run]`.

**Flow for each book:**
1. Build the figure queue via `describe.build([book])`
2. Filter to figures owing a description AND lacking a `_proposed_alt_text/` entry (that's the resume behavior)
3. For each figure in order:
   - Resolve the image: prefer the Links-folder original, fall back to the PDF-crop path
   - Run through §7.2 format bridge
   - Gather §7.1 context
   - Call §7.3 describe_figure
   - Write the proposal via §7.4 write_proposed
   - Log cost via §7.6
4. On interrupt: do NOT rewrite proposals that have already landed. Next run picks up where it left off.

**Dry-run mode:** everything except the API call — resolves images, builds context, logs what WOULD cost. For verifying the pipeline against Radical Frameworks before spending real dollars.

### 7.6 Cost logging (no API cost itself) — **BUILT** (commit forthcoming)

**File:** `cost_log.py` in the Graphion repo root; dedicated SQLite file (default `alt_text_cost_log.sqlite` beside the main DB, env-overridable via `GRAPHION_COST_LOG_PATH`). 17 tests in `tests/test_cost_log.py`. Exports `log_call()`, `total()`, `report_month(y, m)`, `report_by_model()`, `recent(limit)`. Pricing table baked in (date-of-record price, not "current pricing") for Haiku 4.5 / Sonnet 4.5 / Opus 4.5 plus prior-generation fallbacks. CLI entry point: `python -m cost_log {total|month|by-model|tail}`.

**Logs per call:**
- Timestamp
- Model
- Figure identifier (book + article + figure name)
- Input tokens (raw + cached)
- Output tokens
- Cost in cents (at the pricing table that ships with the module)

**Monthly report:** `python -m cost_log report --month 2026-12` emits a summary that cross-foots against the Anthropic invoice for Justin's reimbursement submission.

### 7.7 Prompt caching

**Why:** the system prompt (what-is-alt-text, WCAG constraints, style rules, output format) is identical across 833 calls. Caching it drops per-call input cost from `(2800 × $3/M)` to `(2000 × $3/M + 800 × $0.30/M)` — roughly $0.011 → $0.009 per figure, plus a latency win.

**How:** use the Anthropic SDK's `cache_control: {"type": "ephemeral"}` on the system prompt block. The first call primes the cache; the next ~5 minutes of calls hit it. For a batch of 833 processed back-to-back this means essentially every call after the first is cached.

### 7.8 Model routing

Covered by §7.3's complexity probe. Call Haiku first for the probe + simple-case description; re-call Sonnet only when needed.

**Rough mix for Perspectives:** probably 70% Haiku-sufficient (photos, author portraits, simple screenshots) and 30% Sonnet-needed (charts, tables, diagrams). Real actuals depend on the corpus; the cost estimate in Justin's email to Mike assumed all-Sonnet as the conservative upper bound.

## 8. Order of operations

```
┌─────────────────────┐
│ 7.1 context         │ ← start here; nothing else works without it
└──────────┬──────────┘
           ▼
┌─────────────────────┐
│ 7.2 format bridge   │ ← needed before any call against WACC originals
└──────────┬──────────┘
           ▼
┌─────────────────────┐
│ 7.4 review queue    │ ← land this before any proposal gets written
└──────────┬──────────┘
           ▼
┌─────────────────────┐
│ 7.3 describe_figure │ ← depends on 7.1 (context) and 7.2 (format)
│ + 7.7 cache         │
│ + 7.8 model routing │
└──────────┬──────────┘
           ▼
┌─────────────────────┐
│ 7.6 cost log        │ ← write-through from 7.3
└──────────┬──────────┘
           ▼
┌─────────────────────┐
│ 7.5 batch runner    │ ← the one that burns dollars; gated on Mike's signoff
└─────────────────────┘
```

## 9. The test fixture

**Radical Frameworks, 5 figures.** All five already have hand-written alt text from InDesign, so we can grade the AI output against known-good references.

Run order on the first fixture pass:
1. Point `batch_alt_text.py --book Radical-Frameworks --dry-run` at it — no API calls, confirms context assembly + format bridge resolve all 5 figures cleanly
2. Point it without `--dry-run` — costs <$0.10, writes 5 proposals into the review queue
3. Compare proposed vs. InDesign-authored descriptions side by side
4. Iterate on prompt / context until all 5 proposals are acceptable or better than the hand-written ones

Only after this fixture passes do we point the runner at the remaining 66 books.

## 10. Guardrails

- **Nothing in this build writes to `book.md` directly.** Every AI output lands in `_proposed_alt_text/` until a human accepts it via the review queue.
- **`ANTHROPIC_API_KEY` is required.** The call falls through to `None` if it's unset; callers must handle that.
- **Training opt-out is on** at the Anthropic account level via Justin's Max plan — confirm this still shows on the account dashboard before the first batch run.
- **No figure leaves the local machine** except via the Anthropic API. The Drive folder is for finished outputs, not source images.
- **Cost logging is required**, not optional — Justin reimburses from Anthropic invoices and WAC needs the line items.

## 11. What to do in the first session after this handoff

1. Read §6 and §7. Pull up `llm_cleanup.py`, `describe.py`, and `idml_book.py` in the editor — those three are the surface area.
2. Build §7.1 (context assembly) end-to-end with a test against Radical Frameworks. Commit it.
3. Build §7.4 (review queue) next, so the first proposal has a landing spot. Commit it.
4. Build §7.2 (format bridge). Commit it.
5. Stop and check in with Justin before touching §7.3 (the API call) — prompt design is worth a round-trip conversation before the first dollar leaves the account.
6. When §7.3 is ready and Mike's signoff is in: Radical Frameworks fixture run, then the remaining 66 books.

## 12. References

- **Email thread with Mike:** in Justin's Gmail, subject "WACC Accessibility Pilot — First Take" (2026-12-15) and "Re: WACC Accessibility Pilot — First Take" (reply from Mike, 2026-12-18)
- **Shared Drive folder:** https://drive.google.com/drive/folders/1CZxOlH3F_N1AoxI2AdR3urSpOJGRH9G9
- **Batch export script + directions:** attached to the pending Gmail draft to Mike
- **Pilot audit:** in the shared Drive folder (Word + Markdown versions)
- **Prior Graphion project memory:** Rhet-Comp Index session memory file list under `C:\Users\Justin\.claude\projects\C--Users-Justin-Desktop-Rhet-Comp-Index\memory\MEMORY.md` — see entries for Graphion, Pinakes, LiCS
- **Mike Palmquist:** Mike.Palmquist@ColoState.EDU
- **Justin's WACC-facing address:** jlewis2@olympic.edu
- **Anthropic console (for monthly invoices):** https://console.anthropic.com/

---

## 13. Title II compliance backlog (WCAG 2.1 AA gap closing)

Context: the DOJ's April 2024 Title II final rule mandates **WCAG 2.1 Level AA** conformance for public-facing web content and mobile apps of state and local government entities. CSU is a large-entity public university; **compliance deadline for WACC is 2026-04-24**. The rule pins to WCAG 2.1 (not 2.2), which usefully bounds the scope — WCAG 2.2-only criteria (2.4.11 Focus Not Obscured, 2.4.12 Focus Appearance, 3.3.7 Accessible Authentication) are **out of scope**.

### 13.1 Where Graphion already stands

**Not a PDF/UA-only tool.** `acr.py` walks WCAG 2.1 Level A + AA criterion by criterion, with each criterion marked `basis` (what checks bear on it), `needs` (why it doesn't apply to this corpus), or a `note` explaining why it's "Not Evaluated." `register.py` stores every check result against the content hash of the file the check ran against, so passes go stale if the content changes. This is already the shape Title II recordkeeping wants.

**Automatically machine-checked criteria (11 of ~50 that engage for a static publication):**

| WCAG | Criterion | Checked by |
|---|---|---|
| 1.1.1 | Non-text Content | lint alt-text + verapdf + pa11y |
| 1.3.1 | Info and Relationships | verapdf tagging + pa11y |
| 1.3.2 | Meaningful Sequence | verapdf |
| 2.4.2 | Page Titled | pdfua + pa11y |
| 2.4.4 | Link Purpose | pa11y |
| 3.1.1 | Language of Page | pdfua + pa11y |
| 4.1.1 | Parsing | pa11y |
| 4.1.2 | Name, Role, Value | pa11y |
| 1.4.3 | Contrast (Minimum) | pa11y + bundle palette test |
| 1.4.5 | Images of Text | lint images-of-text |
| 2.4.6 | Headings and Labels | pa11y |

pa11y runs at its default `WCAG2AA` standard (no `--standard` flag in `validators.run_pa11y`), so the HTML side is already WCAG 2.1 AA. verapdf handles PDF/UA-1, which overlaps most PDF structural WCAG criteria.

### 13.2 Honestly "Not Evaluated" criteria that could be automated

1.3.3 Sensory Characteristics · 1.4.1 Use of Color · 1.4.4 Resize Text · 1.4.10 Reflow · 1.4.11 Non-text Contrast · 1.4.12 Text Spacing · 2.1.1 Keyboard · 2.1.2 No Keyboard Trap · 2.4.3 Focus Order · 3.1.2 Language of Parts · 3.2.3 Consistent Navigation · 3.2.4 Consistent Identification

### 13.3 Build items, ranked by cost-to-build (low → high)

**Tier 1 — automate criteria currently "Not Evaluated"** (highest value per hour):

1. **Language of parts (3.1.2)** — **BUILT** (commit forthcoming). `lang_parts.py` carries a pluggable detector protocol (production uses `lingua`, tests use a scripted stub), paragraph-level scan with MIN_PASSAGE_LENGTH + MIN_CONFIDENCE thresholds, Pandoc-native `::: {lang=fr}` annotation output, and a `check_article` finding helper. Wired into `lint.py` as `check_lang_parts` and into `acr.py`'s 3.1.2 criterion so WCAG 3.1.2 comes off the Not-Evaluated list once a detector is installed. 18 tests in `tests/test_lang_parts.py`.

2. **PDF reading-order / tab-order verification (2.4.3)** — walk the PDF's `/StructTreeRoot` and compare against the tab-order chain, report divergences. Use `pypdf` or `pikepdf`. ~2-3 days. *New module: `pdf_tab_order.py`. Hooks into `validate_galleys.py` as a new `KINDS` entry.*

3. **Reflow at 320 CSS pixels (1.4.10)** — HTML side only (PDFs handle reflow via tagged text, already verapdf-validated). Add a Playwright step that renders each galley HTML at 320px width and reports horizontal-scroll detection. ~1 day. *New module: `reflow_check.py`. Needs `playwright` + a Chromium image.*

4. **Text-spacing override (1.4.12)** — same Playwright step as (3), apply the WCAG override CSS (line-height 1.5, paragraph-spacing 2em, letter-spacing 0.12em, word-spacing 0.16em) and screenshot-compare against baseline for content loss. ~1-2 days. *Extends `reflow_check.py`.*

**Tier 2 — new checks Graphion currently leaves to human reading:**

5. **Non-text contrast inside figures (1.4.11)** — OCR each figure to find text regions, sample foreground/background colors, compute contrast. Doable with Tesseract + Pillow; accuracy varies by figure type. ~1 week + QA tuning. *New module: `figure_contrast.py`.*

6. **PDF focus-order visual verification** — render each page with tab-order arrows overlaid, produce a QA sheet for visual review. Supplements (2). ~2-3 days. *New module: `pdf_focus_overlay.py`.*

7. **Consistent-navigation audit across a series (3.2.3, 3.2.4)** — compare running head / nav structure across galleys from the same template bundle, report divergences. Graphion asserts this at template-bundle level already; this makes it machine-checked. ~2 days. *New module: `nav_consistency.py`.*

**Tier 3 — Title II documentation and reporting:**

8. **VPAT 2.5 export** — **BUILT** (commit `1a8e4fb`). `vpat.py` takes an `acr.Report` + `ProductInfo` and emits VPAT 2.5 WCAG HTML or Markdown. Route `/accessibility/<slug>/vpat` exposes it (`?format=md` for Markdown). 18 tests; sample at `wacc-handoff/vpat-sample.html`.

9. **Public conformance dashboard** — a page on WACC's own site showing "N books conform to WCAG 2.1 AA as of [date], M books partial-conform with the following gaps, K books not-yet-assessed." Pulled from Graphion's register. The current `assess.py`/`fidelity_audit.py` work could feed this. ~2-3 days. *New template under `templates/` + a new route in `app.py`.*

10. **Accessibility statement + complaint procedure** — Title II requires a public accessibility statement and a complaint-handling process on the publisher's site. Content work, not Graphion tooling, but Graphion could generate the statement from register data. ~1 day of templating. *Extends `vpat.py` or a sibling `a11y_statement.py`.*

**Tier 4 — future-proofing (not blocking April 2026):**

11. **Video / audio pipeline** — if WACC adds media (author interviews, book trailers, recorded events), needs auto-captions (Whisper), audio descriptions, transcripts. ~2-3 weeks when needed.

12. **Interactive-form accessibility** — if WACC ever adds forms. Not blocking.

### 13.4 Priority order

**Do before April 2026, in this order:**

1. ✅ VPAT 2.5 export (item 8) — DONE.
2. ✅ Language of parts (item 1) — DONE.
3. Finish the alt-text pipeline (§7) — foundations built (§7.1 context, §7.2 format bridge, §7.4 review queue, §7.6 cost log); still need §7.3 API call (prompt-design round-trip with Justin first), §7.5 batch runner, §7.7 caching, §7.8 routing. Gated on Mike's budget signoff + Links folder.
4. Public conformance dashboard (item 9) — recordkeeping surface for Title II.
5. Reflow + text-spacing (items 3, 4) — Playwright steps, shared build.
6. PDF reading-order verification (item 2).
7. Accessibility statement generator (item 10).

**Nice to have before April 2026, in this order:**

8. Non-text contrast inside figures (item 5).
9. Consistent-navigation audit (item 7).
10. PDF focus-order visual verification (item 6).

### 13.5 In-flight: VPAT 2.5 export

**Files:** new `vpat.py`; new `templates/vpat.html`; tests in `tests/test_vpat.py`; new route `/journals/<slug>/vpat` in `app.py` that renders the VPAT and offers download.

**Design:** `vpat.render(report: acr.Report, product: ProductInfo) -> str` returns an HTML document matching the ITI VPAT 2.5 WCAG template structure — product information, applicable standards, terms used, three WCAG tables (Level A, Level AA, Level AAA) with one row per criterion, then legal disclaimer. Criterion rows pull `level` + `remark` + `evidence` from the existing `acr.Row` objects — no new content, only a new container format.

**Why first:** VPAT is the one Title II deliverable Mike's leadership team will ask for by name. It's a small build (extends `acr.py`, no new dependencies), it produces a tangible artifact, and it tells the "we're not just hoping we're compliant, here's the document that says what works and what's Not Evaluated" story cleanly.

---

*End of handoff. Any question about priority, scope, or technical choice should default to §7's ordering unless Justin says otherwise in the new chat. Title II work is tracked in §13.*
