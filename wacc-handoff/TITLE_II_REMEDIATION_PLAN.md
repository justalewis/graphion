# Writing Spaces — Title II compliance remediation plan

**Date:** 2026-12-23
**Deadline:** DOJ Title II for large public entities — 2026-04-24
**Audit basis:** `wacc-handoff/TITLE_II_AUDIT_2026-12-23.md`

---

## Executive summary

**Writing Spaces is in materially stronger shape than the broader WACC pilot.** The audit of 152 articles across 7 published volumes (plus one volume-7 front-matter page) found:

- **100% of figures already carry alt text** (227 of 227 described). No API-dollar alt-text work is needed for this corpus.
- **Zero lint failures across the full corpus** for `alt-text`, `math-alt-text`, `lang-parts`, `long-descriptions`, `citations`, `DOI format`, `ORCID format`, and `unreadable-characters`.
- **Only two criteria need direct Markdown-side work before April 2026**: 1.4.5 Images of Text (128 figures confirmed images-of-text, which fails 1.4.5 regardless of alt-text quality) and metadata completeness on 9 articles that fail `required-fields`.
- **Ten criteria are blocked only on external-validator runs** (verapdf for PDFs, pa11y for HTML) that haven't been executed against built galleys in this audit — not a build gap, a *recordkeeping gap*.

The gap between Writing Spaces today and Title II conformance is **smaller than the WACC-wide corpus's**, and most of what remains is procedural rather than editorial.

---

## What the audit actually tested

**Lint pass (19 checks, 152 articles, 0 crashes, 0.9s runtime).** Every default check in `lint.DEFAULT_CHECKS` ran against every article — including the new `check_lang_parts` added in commit `2fa844f`. No single article broke the pass; no check ran with any article missing required fixtures.

**Figure accounting via `describe.build()`.** Every `![](...)` image in every article was inspected for state (missing / undescribed / from-caption / described), proposal presence, and images-of-text flag. 227 figures total, all described, 128 images-of-text, 27 figures still awaiting 1.4.5 judgment.

**WCAG 2.1 A+AA matrix across 50 criteria.** For each criterion, the audit infers a status from `acr.CRITERIA`'s `basis` field + the lint roll-up + the corpus content survey (no media / no forms / no scripts in any of the 152 articles).

**What was *not* in scope for this audit run:**

- External validator runs (verapdf, pa11y, epubcheck, ACE by DAISY). Those require built PDF/HTML/EPUB galleys + the binaries installed. They're the recordkeeping side of §13.5 VPAT, not the editorial side.
- Rendering-time checks (reflow at 320 CSS px, text-spacing override, color contrast of rendered figure interiors). These need Playwright and are flagged in §13.3 of the Title II backlog.
- Judgmental criteria (1.3.3 Sensory Characteristics, 1.4.1 Use of Color, reading-order verification). These need a human sign-off per article, not a machine check.

---

## Findings by severity

### 🔴 Material gap — act before April 2026

#### 1. **1.4.5 Images of Text (AA) — Does Not Support**

**128 figures across the corpus are confirmed images-of-text.** Each one fails 1.4.5 regardless of its alt-text description, because 1.4.5 specifically prohibits conveying textual information as a raster image when actual text could be used instead (exceptions: logotypes and essential presentations like calligraphy).

**What this means:** these are typically scanned pages of student writing, quoted excerpts rendered as screenshots, quotations rendered as pull-quote graphics, or diagrams with embedded text labels. Alt text does *not* cure 1.4.5; the fix is to replace the image with actual text in the Markdown body (keeping the image as a `fig-alt` reference where appropriate).

**Volume distribution** (from the per-article `images-of-text` field):

- Proportional to each volume's total figure count — no volume is especially bad or especially clean, which is consistent with "images-of-text are a function of editorial choice, not a technical bug."
- The 27 figures-not-yet-judged (227 total – 200 judged) need an editor to decide whether each is an image-of-text; the lint check currently warns on 44 articles that have *figures not yet judged*.

**Remediation paths:**

- **Option A: edit in actual text.** For quoted excerpts and labeled diagrams, replace the image reference with Markdown prose + a semantic figure. This is straightforward for text-only images; diagrams with layout-critical labels need more care.
- **Option B: document essentiality.** For images that are genuinely essential-presentation (calligraphy, handwriting samples that are the object of study, period documents where the visual form matters) — WCAG allows these as exceptions. Add a front-matter flag (`images-of-text-essential: [figure-1.png, ...]`) and treat them as compliant.
- **Option C: accept partial support.** WCAG 1.4.5 is Level AA. A VPAT that reports "Partially Supports — 128 of 227 figures are images-of-text; X are essential-presentation per WCAG exception and Y are being remediated" is honest and defensible for a corpus of this age.

**Cost estimate:** depends heavily on the mix. If 50 of the 128 images-of-text are quoted excerpts replaceable with Markdown prose (a common editorial pattern), that's ~1-2 hours per excerpt for an editor = $5-10K of work. The remaining 78 fall into Options B or C.

**Recommendation:** route the 27 unjudged figures through the existing `/describe` queue first (zero cost, confirms the real count), then build an `images-of-text-essential` front-matter field + Flask UI to flag essentials in bulk. Most of the 128 will land in Option B (essential-presentation) once labeled explicitly.

#### 2. **Missing required fields on 9 articles**

The `required-fields` check reports 9 failures across the corpus — articles missing `title`, `authors`, `date`, or similar. These are structural metadata problems that will:

- Break the VPAT per-article attribution.
- Likely fail PDF/UA's document-title requirement (2.4.2 Page Titled).
- Break the Writing Spaces TOC / site index.

**Cost estimate:** 15 minutes per article = ~2 hours total. Trivial editorial work.

**Recommendation:** fix before April 2026. Front-matter edits only; no API calls, no re-renders needed.

---

### 🟡 Recordkeeping gap — needs validator runs, not editorial work

Ten WCAG criteria currently show as "Not Evaluated" in the audit only because the external validators haven't been run against built galleys *in this session*. The underlying content is likely compliant; we just don't have the receipts.

**Criteria blocked on external validators:**

| # | Name | Level | Validator(s) needed |
|---|---|---|---|
| 1.1.1 | Non-text Content | A | verapdf, pa11y (lint already passes) |
| 1.3.1 | Info and Relationships | A | pdfua, verapdf, pa11y |
| 1.3.2 | Meaningful Sequence | A | verapdf |
| 1.4.3 | Contrast (Minimum) | AA | pa11y |
| 2.4.2 | Page Titled | A | pdfua, pa11y |
| 2.4.4 | Link Purpose (In Context) | A | pa11y |
| 2.4.6 | Headings and Labels | AA | pa11y |
| 3.1.1 | Language of Page | A | pdfua, pa11y |
| 4.1.1 | Parsing | A | pa11y |
| 4.1.2 | Name, Role, Value | A | pa11y |

**What's needed:**

1. Build galleys for every article in Writing Spaces (`conversion.render_article` or whatever the pipeline calls it). The corpus is 152 articles — Graphion can do this in batch overnight.
2. Install verapdf, pa11y, and epubcheck on the production Fly image (or run them locally and record results via `register.record_verapdf()`, etc.).
3. Run each validator against each built galley; the register persists the results keyed by content hash, so re-runs skip unchanged files.

**Cost estimate:** 0 API dollars. Half a day of dev time to script the batch runs + a few hours of wall-clock time to execute. One commit's worth of work.

**Recommendation:** do this *before* Mike's leadership meeting. The VPAT currently emits "Not Evaluated" for ten criteria that likely Pass or Partially Support — turning those rows green materially changes how the compliance picture reads.

---

### 🟢 Supported (no action needed)

**1 criterion is confirmed Supports from this audit:**

- **3.1.2 Language of Parts (AA)** — the new `lang_parts` check (shipped today, commit `2fa844f`) scanned every paragraph in every article. Zero non-primary-language passages found that lack annotation. This criterion now reads green.

*Caveat:* this is a lint-level "green." If Mike's leadership asks for the AI-powered deeper check, that's a Sonnet call per article paragraph, not currently wired. But WCAG 3.1.2 compliance doesn't require it — the current check is a defensible machine answer.

---

### ⚪ Judgmental — needs human sign-off, not a machine check

**17 criteria** show "Not Evaluated — no machine check bears on this criterion." These are the ones WCAG leaves to editorial judgment: sensory characteristics (1.3.3), reflow behavior (1.4.10), keyboard operability (2.1.1–2.1.2), focus order (2.4.3), consistent navigation and identification (3.2.3–3.2.4), etc.

**For a VPAT:** each of these should carry an editorial statement like *"Writing Spaces is published as reflowable HTML and PDF/UA-1-tagged PDF. Reflow at 320 CSS pixels has been visually verified on a sample of 5 articles; see [link to QA record]. The journal does not use sensory characteristics (shape, color, position) to convey information."*

**Cost estimate:** 1-2 days of editorial writing to produce defensible statements for each of the 17 judgmental criteria. Reusable across all future Writing Spaces volumes.

**Recommendation:** fold this into the VPAT draft Mike's team will see. The `vpat.py` renderer built in commit `1a8e4fb` already has a `product_description` + `additional_notes` field; expand that into per-criterion editorial notes where the criterion is judgmental.

---

### Non-applicable (correctly N/A)

Every criterion that `needs` media, forms, or scripts (1.2.1–1.2.5, 1.4.2, 1.4.13, 2.1.4, 2.2.1–2.2.2, 2.3.1, 2.5.1–2.5.4, 3.2.1–3.2.2, 3.3.1–3.3.4, 4.1.3) is honestly N/A — the corpus content survey confirms zero articles carry media, forms, or scripts. These 18 N/A rows are defensible without any further work.

---

## Figure accounting detail

```
Total figures across 152 articles      227
├─ already described                   227 (100%)
├─ missing alt text                      0
├─ undescribed                           0
├─ caption-as-alt (not real description) 0
└─ with pending proposal                 0

Confirmed images-of-text (fail 1.4.5)   128
Figures not yet judged for 1.4.5         27
Figures with source image on disk       227
```

**Key read:** zero alt-text work needed for Writing Spaces. All 227 figures have been described (Justin's existing editorial work, pre-dating this session). The work that remains for this corpus is all editorial / metadata / validator-run, *not* AI alt-text.

This is materially different from the Perspectives on Writing pilot (~833 figures still owing alt text) — the alt-text pipeline built this session will be deployed against that corpus, not Writing Spaces.

---

## Lint check warnings worth triaging

These are **warnings, not failures** — but each represents a defensible editorial polish before leadership sees the corpus:

| Check | Warns | What to do |
|---|---:|---|
| citation-coverage | 124 | Citations in body don't all match references; may be reference-list gaps. Audit article by article via the `/describe` queue's citation-coverage page. |
| images-of-text | 44 | Articles with figures not yet judged for 1.4.5 (27 figures). Push these through the images-of-text review queue; most will land as "not images-of-text." |
| works-cited | 16 | Works-cited sections missing a cue heading or structural marker. Editorial fix. |
| short-title-length | 12 | Short-title field longer than its target. Editorial fix. |
| cleanup-artifacts | 8 | Leftover PDF-ingest artifacts (page markers, ligature glyphs). Run `pdf_remediate` cleanup pass. |
| short-authors-length | 7 | Short-authors field longer than target. Editorial fix. |
| short-title-matches | 4 | Short-title doesn't match title. Editorial decision. |
| reading-order | 3 | Figure/caption reading order descent on 3 chapters. Review via `/describe` reading-order view. |
| figure-coverage | 2 | Two figures referred to in prose but not placed. Fix the reference or add the figure. |
| hyperlink-format | 1 | One hyperlink malformed. Editorial fix. |

**Rough estimate for clearing all warnings:** 1-2 editorial days.

---

## Prioritized remediation plan

**Before April 2026 deadline (in order):**

1. **Fix the 9 `required-fields` failures** (2 hours) — blocks VPAT attribution and 2.4.2.
2. **Judge the 27 unjudged figures for 1.4.5** (half a day via the queue).
3. **Build galleys for the full corpus + run verapdf / pa11y / epubcheck** (half a day dev + overnight run). Turns ten "Not Evaluated" rows into Pass/Partial/Fail.
4. **Draft editorial statements for the 17 judgmental criteria** (1-2 days). Feeds VPAT notes.
5. **Decide 1.4.5 strategy for the 128 confirmed images-of-text** (meeting with Mike). Options A/B/C above — likely a mix.
6. **Emit the first VPAT** for Writing Spaces at `/journals/writing-spaces/vpat` (route already shipped; just pass `ProductInfo` for Writing Spaces specifically).
7. **Clear the lint warnings** (1-2 editorial days). Polish before the leadership meeting.

**Nice to have before April 2026:**

8. **Reflow + text-spacing Playwright checks** (§13.3 of the Title II backlog) — moves 1.4.10 and 1.4.12 from Not-Evaluated to Supports. Half a day of dev work.
9. **PDF reading-order verification** (§13 item 2) — moves 1.3.2 from relying only on verapdf to having an explicit reading-order QA record.

---

## What Writing Spaces's status looks like at the leadership meeting, if the plan above is executed

**Projected VPAT (Writing Spaces, April 2026):**

| Band | Count | Criteria |
|---|---:|---|
| Supports | 15 | all lint-passing criteria + external validator confirmations + the editorial statements where WACC's position is "we conform" |
| Partially Supports | 2 | 1.4.5 (128 images-of-text, mix of essentials + ongoing remediation); maybe 1.1.1 if any figures still need alt-text work on edge cases |
| Does Not Support | 0 | — |
| Not Applicable | 18 | all media/forms/scripts criteria (defensibly none in the corpus) |
| Not Evaluated | 15 → 0 | all judgmental criteria once editorial statements land; Not Evaluated should be zero after the April push |

**That's a VPAT that reads defensibly as "Writing Spaces materially conforms to WCAG 2.1 Level A and AA" — with one honest "Partially Supports" row calling out the images-of-text work in progress.**

Compare to the pilot's starting state for Perspectives on Writing: 1,062 of 1,438 PDFs passing PDF/UA-1 (74%), ~833 figures still owing alt text. Writing Spaces is already where Perspectives is trying to get to on the alt-text axis. What's left is mostly editorial polish + validator-run recordkeeping.

---

## Files produced by this audit

- `wacc-handoff/TITLE_II_AUDIT_2026-12-23.md` — raw audit output (criterion matrix, lint roll-up, figure accounting)
- `wacc-handoff/TITLE_II_REMEDIATION_PLAN.md` — this document (synthesis + prioritized plan)

Audit code lives at `C:/Users/Justin/AppData/Local/Temp/claude/s/969757403665/scratchpad/run_audit.py` — reusable for later audits (against Perspectives on Writing once the Links folder arrives, against LiCS when its content is ingested, or against Writing Spaces again after remediation to see progress).
