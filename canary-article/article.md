---
title: "Canary Article: Verifying a New Layout"
subtitle: "A preview sample that exercises every block type the templates render"
short-title: "Canary"
short-authors: "Canary et al."
footer: ""
journal-short: "SAMPLE"
volume: 1
issue: 1
year: 2026
author:
  - name: "Jane Doe"
    affiliation: "University of Elsewhere"
  - name: "John Smith"
    affiliation: "Institute of Example"
keywords:
  - layout verification
  - typography
  - preview
abstract: |
  This sample article exercises every block type the template renders so a
  layout change is immediately visible against the sample. It carries two
  authors, three keywords, a short abstract, a few body paragraphs with the
  usual markup, a blockquote, a scene break, three heading levels, and a
  short Works Cited section. If something looks off against the reference
  PDF, the mismatch is likely either in the extracted spec or in the
  starter's hand-coded defaults for whatever element shows the drift.
kind: article
---

# Introduction

In this canary article we exercise every element the template is expected
to render, so an editor can verify a draft spec at a glance. The opening
paragraph above ("In this canary…") should carry the drop cap — the
first letter sits across two body lines, with the rest of the paragraph
flowing beside it.

This is a second body paragraph. The first-line indent should be
visible here, marking the paragraph boundary without a blank line. Body
text runs at the spec's body size and leading. If the type looks
cramped against the reference, the leading value in the spec is
probably too low; if it feels loose, too high.

A third paragraph with some *italic emphasis*, some **bold emphasis**,
and a [hyperlink to example.com](https://example.com). Inline emphasis
should match the body font's own italic and bold variants; the link
color should pick up the spec's `colors.link` value, without an
underline.

## A level-two heading

Body text immediately under a level-two heading should NOT first-line
indent — the heading is enough of a paragraph marker on its own. The
heading itself follows the spec's `headings.h2` treatment: in the
classic-scholarly starter that is italic Didot at 11pt, centered.

A second paragraph inside the h2 section. This one DOES first-line
indent, because only the paragraph immediately following a heading
suppresses its indent.

### A level-three heading

Finer subdivisions use level three. In the classic-scholarly default
this renders as a body-sized italic in muted ink, left aligned — more
restrained than the display-font treatment of h1 and h2.

A body paragraph following the level-three heading.

> This is a block quotation. It should appear indented from the left
> margin by roughly half an inch, set in the body font at the body
> size, with no border or background — the indent itself is the visual
> marker. Right margin is slightly less indented than the left.

Running text picks up after the blockquote, with the first-line indent
restored.

## Scene breaks

Between sections of the same argument that don't warrant their own
heading, a scene break appears as a centered character (the spec's
`scene_break.character`, usually `*`) flanked by vertical space.

* * *

The paragraph after a scene break carries its first-line indent back.

## Closing

A closing paragraph with a modest length, so the body text has a few
different line-length samples to show. The template should hold its
measure and its leading across the whole article without the editor
having to pin anything down manually.

# Works Cited

Example, Alice. *A Sample Book of Examples*. University of Nowhere Press, 2020.

Model, Beth, and Carl Case. "A Sample Article with a Long Title Set to Overflow a Single Line." *Journal of Sample Studies*, vol. 1, no. 2, 2021, pp. 1–20, <https://example.com/sample>.

Reference, Dana. *Another Reference Work*. Imprint Press, 2019.
