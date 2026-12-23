# §7.3 Prompt design — a thing to react to

**Date:** 2026-12-23
**Status:** draft awaiting Justin
**Why this document exists:** the handoff doc (§11, step 5) says to stop before building §7.3 — the API call that generates alt text — because prompt design is worth a round-trip before the first dollar leaves the account. This is the prompt in draft form, with the specific decisions called out, so Justin can edit in place rather than invent from scratch.

---

## 1. The call, at a glance

For each figure in a WACC book, the generator sends Claude:

- **A system prompt** (identical across all ~833 calls — cached via `cache_control: {"type": "ephemeral"}` so the first call primes the next ~5 minutes of calls).
- **A user message** carrying the figure's image and the context dict from §7.1 (book title, chapter title, caption, figure number, intro paragraph, surrounding paragraphs, is-in-table).
- **A structured response schema** so the proposal lands in the queue as parseable JSON, not free prose we have to re-extract.

Output goes to `_proposed_alt_text/{name}.json` via `describe.write_proposed()`. Cost goes to `cost_log.log_call()`. Nothing touches `article.md` until a human accepts the proposal.

---

## 2. The style benchmark: Radical Frameworks

We have ground truth. Radical Frameworks' 5 figures all carry InDesign-authored alt text already — these are the descriptions a human professional thought were right for this corpus. The generator's first fixture run is against these five, and the output should be comparable in length, register, and specificity.

**Action item for Justin:** pull the 5 Radical Frameworks alt-text strings into §6 of this document (or paste them below as a block quote) so the prompt can reference them as few-shot examples. If they're too long for few-shot, excerpts are fine — what matters is the model sees how a human in this corpus actually wrote these.

> *[Justin — paste the 5 Radical Frameworks alt-text strings here, or point to a file I can read them from.]*

---

## 3. Proposed system prompt (draft)

```
You are writing alt text for figures in scholarly books published by the WAC
Clearinghouse — a university press in rhetoric and composition, located at
Colorado State University. Every description you write will be reviewed by a
human editor before it reaches a reader.

Your job is to describe what's in the figure so a reader using a screen reader
gets the same information from the figure that a sighted reader does. That is
not the same as describing what the figure looks like. A bar chart's alt text
is about what the bars show, not that it is a bar chart.

Style:
- One or two sentences for most figures; three or four only when the figure
  carries data (a chart, a table-as-figure, a schematic diagram) that cannot
  be summarized in less.
- Start with the type of figure only when a reader needs it to parse the rest
  ("Scatter plot of ..."). Otherwise lead with the content.
- Match the register of the surrounding prose. Scholarly, direct, no padding.
- Do not begin with "Image of..." or "This figure shows..." — WCAG discourages
  it because screen readers already announce "image" before the alt text.
- Do not repeat the caption. The reader hears the caption separately. Alt text
  carries what the caption leaves out.
- No markdown, no line breaks, no HTML. Plain sentences.

Long description:
- Produce a long description ONLY for figures where a reader would need the
  specific values or spatial relationships to follow the argument — bar
  charts, scatter plots, maps, flow diagrams, multi-panel composites.
- A photograph, a book cover, a portrait, a decorative pattern, or a single-
  concept diagram does not need a long description. Return an empty string
  for `long_description` in those cases.
- When you do write one, order it the way a reader would read the figure
  itself: left to right, top to bottom, highest to lowest value, outer to
  inner. Not alphabetical.

If you cannot tell what the figure shows from the image and the context:
- Return the short description "Unable to describe without more context"
  and leave the long description empty.
- The queue will flag this for a human to write from scratch, which is the
  right outcome — a confident wrong description is worse than no description.
```

---

## 4. Proposed per-call user message shape

```
<book>{book_title}</book>
<chapter>{chapter_title}</chapter>
<figure_number>{figure_number}</figure_number>
<caption>{caption}</caption>
<intro_paragraph>
{intro_paragraph}
</intro_paragraph>
<surrounding_paragraphs>
{surrounding_paragraphs joined by double newlines}
</surrounding_paragraphs>
<is_in_table>{is_in_table}</is_in_table>

[image attached]
```

The image goes through §7.2 `to_vision_ready()` first (TIFF/PSD/EPS → PNG, CMYK → RGB, alpha flattened against white). The context dict comes from §7.1 `gather()`.

---

## 5. Proposed response schema

```json
{
  "description": "<short, 1-3 sentences>",
  "long_description": "<empty string OR extended description for data figures>",
  "confidence": "<high | medium | low>",
  "figure_type": "<photograph | chart | diagram | map | portrait | screenshot | decorative | other>",
  "notes_for_reviewer": "<optional one-line flag, e.g. 'figure is low-resolution; axis labels not readable'>"
}
```

- `confidence: low` means "I guessed; please review carefully." The queue can sort by confidence so Justin sees these first.
- `figure_type` is a cheap classification that lets us spot-check the mix (if the model thinks 60% of figures are "decorative," something is wrong).
- `notes_for_reviewer` is where the model flags image-quality or legibility problems a reviewer would otherwise have to discover themselves.

---

## 6. Open questions for Justin

### 6.1 Style register — matching WACC's voice

The draft system prompt above says "scholarly, direct, no padding." Is that right? WACC publishes across a range: *Radical Frameworks* reads formal-scholarly; *Writing Program Administrators* reads administrative-pragmatic; some reflective pieces in the Collection series read conversational. Should the prompt:

- **(a)** use one register across all 67 books, matching Radical Frameworks ("scholarly, direct");
- **(b)** vary by book — passing an extra `register` field to the prompt per book; or
- **(c)** vary per figure, letting the surrounding paragraphs set the tone implicitly?

**Current best guess:** (a). Variance in alt-text register would be distracting; the register the prompt picks will become part of WACC's accessibility style. But Justin should decide this is the right register to standardize on.

### 6.2 Length cap

WCAG 2.1 is silent on length but WebAIM's guidance (which auditors often reference) is "as short as possible while still conveying the content and function." Common operationalizations:

- **Twitter rule:** ≤125 characters (so a screen reader finishes it in one breath). Too tight for a scatter plot.
- **One-sentence rule:** short enough to not break reading flow. Works for photographs, breaks on data figures.
- **100-word rule:** generous, accommodates data figures. Risk is bloat on simple photos.

**Current draft prompt:** soft guidance ("one or two sentences for most figures") rather than a hard cap. Justin — do you want a hard cap enforced in post-processing (truncate + "..." if the model overshoots), or trust the model to the soft guidance?

### 6.3 Figure number — repeat in alt text?

If the caption reads "Figure 3.2. The relative frequency of X" and a screen-reader user hits the image, they'll hear:
1. The alt text (from `<img alt="">`), then
2. The caption (from the `<figcaption>` or surrounding paragraph).

If alt text repeats "Figure 3.2," the user hears "Figure 3.2" twice. If it doesn't, they hear the number only in the caption.

**Current draft prompt:** don't repeat. The caption handles numbering. Confirm?

### 6.4 Long description — when to generate

The draft rule: generate a `long_description` only for figures where a reader needs specific values or spatial relationships. Photographs, book covers, portraits, decorative patterns, and single-concept diagrams get empty long descriptions.

Is that the right line? A more conservative alternative: generate long descriptions for *every* figure and let the reviewer delete them where unneeded. Trades reviewer time for completeness.

**Current best guess:** the draft rule. A reviewer tossing out 400 unneeded long descriptions is worse than a reviewer writing 40 missing ones. But you know the editorial budget better than I do.

### 6.5 Confidence threshold — when to refuse

The draft prompt tells the model to return "Unable to describe without more context" when it can't tell what the figure shows. That means some figures will land in the queue with zero description, and a human will write them from scratch.

Trade-off:
- Refuse too eagerly → more human work, less value from the API spend.
- Refuse too rarely → bad descriptions published to screen readers.

**Current best guess:** lean toward refusing. The pilot's finding was that WACC's figures run from chart-of-known-data (easy) to historical photograph of someone's hand-drawn concept map (hard), and "a figure of a concept map" is not alt text. Reviewers will tolerate a 10-15% refusal rate; they will not tolerate publishing wrong descriptions. Is that calibration right?

### 6.6 Attribution — "AI-generated" marker during the review window

WACC's accessibility statement will say something like "alt text is AI-generated and reviewed by a human editor." But during the review window — proposals sitting in `_proposed_alt_text/` not yet accepted — should the alt text include "(AI-generated, awaiting review)"?

Pro: a reader hitting the site mid-review knows what they're hearing.
Con: the alt text is in `_proposed_alt_text/`, not `article.md`, so readers can't hit it until a human accepts it. The attribution would be invisible.

**Current best guess:** no attribution marker. The queue state carries the fact; a marker would just be noise.

### 6.7 Model choice for the first fixture run

Three choices, by price:
- **Haiku 4.5** — $0.80/MTok input, $4/MTok output. ~$0.004/figure. $3.30 for the whole 833.
- **Sonnet 4.5** — $3.00/MTok input, $15/MTok output. ~$0.015/figure. $12.50 for the whole 833.
- **Opus 4.5** — $15/MTok input, $75/MTok output. ~$0.075/figure. $62 for the whole 833.

Numbers assume ~2800 input tokens (system + context + image) and ~200 output tokens per call. Caching drops Sonnet to ~$10 for the whole run.

**Current best guess:** Sonnet 4.5 for the fixture run (5 figures = $0.08). If the quality is good enough, decide whether the full run stays on Sonnet ($12.50) or tries Haiku first and escalates (§7.8 model routing). Opus is overkill for alt text unless figures are unusually complex.

### 6.8 What happens on retry

If the model fails (API error, rate limit, timeout) or returns malformed JSON, the batch runner should:
- **(a)** retry 3× with exponential backoff, then skip and log;
- **(b)** retry 3× and halt the whole batch on the 3rd failure;
- **(c)** fall through to the `_carried_description` / caption-as-alt fallback.

**Current best guess:** (a). A 3-figure skip on a 833-figure run is noise; halting costs Justin a redo. The log gives him the skips to come back to with a rerun.

---

## 7. What this unblocks

Once Justin signs off on the prompt (or edits it) and answers the questions above:

1. `alt_text.py` ships — the module that builds the messages, calls the API, parses the response, writes to the §7.4 queue, logs to §6. Maybe 150 lines.
2. `batch_alt_text.py` ships — the CLI that walks a book's figures and calls `alt_text.describe_figure` on each. `--dry-run` exercises §7.1, §7.2, §7.4 with no API call.
3. First fixture run against Radical Frameworks. 5 proposals land in the queue. Side-by-side with the InDesign-authored alt text is the quality bar.
4. If the fixture passes: the full 833-figure run.

---

## 8. What I'd like from Justin

A reply (in chat, in this file, or in the Gmail draft — whatever's easiest) answering §6.1–§6.8 and pasting the Radical Frameworks reference alt text into §2. The rest I can build from your answers.

If some of the questions don't matter to you, say "whatever Claude thinks is reasonable" and I'll go with the "current best guess" above. The ones where I'd most like a human call are §6.1 (register), §6.2 (length), and §6.4 (when long descriptions are warranted) — those shape the prose. The rest I can judge.
