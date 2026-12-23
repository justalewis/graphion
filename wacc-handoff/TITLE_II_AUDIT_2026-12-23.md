# Writing Spaces — Title II compliance audit

**Date:** 2026-12-23  
**Corpus:** `content/journals/writing-spaces`  
**Articles:** 152 across 8 volumes  
**Figures:** 227  
**Lint crashes:** 0  
**Audit runtime:** 0.9s  

## Per-volume article counts

| Volume | Articles |
|---|---:|
| front-volume-7 | 1 |
| v1-n1-2010 | 18 |
| v2-n1-2011 | 22 |
| v3-n1-2020 | 15 |
| v4-n1-2022 | 20 |
| v5-n1-2023 | 24 |
| v6-n1-2024 | 18 |
| v7-n1-2027 | 34 |

## Figures by state

| State | Count |
|---|---:|
| described | 227 |
| **total** | **227** |
| of-text (fail 1.4.5) | 128 |
| has proposal pending review | 0 |
| source image exists on disk | 227 |

## Lint-check roll-up across the corpus

| Check | Pass | Warn | Fail | Units |
|---|---:|---:|---:|---|
| alt-text | 152 | 0 | 0 | figures=227; figures-described=227 |
| citation-coverage | 28 | 124 | 0 |  |
| cleanup-artifacts | 144 | 8 | 0 |  |
| doi-format | 152 | 0 | 0 |  |
| figure-coverage | 150 | 2 | 0 | figures-referred-absent=2; figures-referred-to=198 |
| figure-references | 152 | 0 | 0 |  |
| hyperlink-format | 151 | 1 | 0 |  |
| images-of-text | 108 | 44 | 0 | figures-judged-for-text=200; images-of-text=128 |
| lang-parts | 152 | 0 | 0 |  |
| long-descriptions | 152 | 0 | 0 | figures-long-described=6 |
| math-alt-text | 152 | 0 | 0 |  |
| orcid-format | 152 | 0 | 0 |  |
| reading-order | 149 | 3 | 0 | chapters-order-checked=8; order-descents=66 |
| required-fields | 143 | 0 | 9 |  |
| short-authors-length | 145 | 7 | 0 |  |
| short-title-length | 140 | 12 | 0 |  |
| short-title-matches | 148 | 4 | 0 |  |
| unreadable-characters | 152 | 0 | 0 |  |
| works-cited | 136 | 16 | 0 |  |

## WCAG 2.1 A+AA gap matrix

| # | Name | Level | Status | Basis | Reason |
|---|---|---|---|---|---|
| 1.4.5 | Images of Text | AA | **Does Not Support** | lint:images-of-text | images-of-text=128; figures-judged-for-text=200 |
| 1.1.1 | Non-text Content | A | **Partially Supports** | lint:alt-text, verapdf:verapdf, pa11y:pa11y | Lint checks pass; external validators (verapdf, pa11y) not run in this audit. |
| 1.2.1 | Audio-only and Video-only (Prerecorded) | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 1.2.2 | Captions (Prerecorded) | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 1.2.3 | Audio Description or Media Alternative (Prerecorded) | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 1.2.4 | Captions (Live) | AA | **Not Evaluated** | — | No machine check bears on this criterion. |
| 1.2.5 | Audio Description (Prerecorded) | AA | **Not Evaluated** | — | No machine check bears on this criterion. |
| 1.3.1 | Info and Relationships | A | **Not Evaluated** | pdfua:tagged, verapdf:verapdf, pa11y:pa11y | Depends on external validator(s): pdfua, verapdf, pa11y. Run against built galleys to settle. |
| 1.3.2 | Meaningful Sequence | A | **Not Evaluated** | verapdf:verapdf | Depends on external validator(s): verapdf. Run against built galleys to settle. |
| 1.3.3 | Sensory Characteristics | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 1.3.4 | Orientation | AA | **Not Evaluated** | — | No machine check bears on this criterion. |
| 1.3.5 | Identify Input Purpose | AA | **Not Evaluated** | — | No machine check bears on this criterion. |
| 1.4.1 | Use of Color | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 1.4.10 | Reflow | AA | **Not Evaluated** | — | No machine check bears on this criterion. |
| 1.4.11 | Non-text Contrast | AA | **Not Evaluated** | — | No machine check bears on this criterion. |
| 1.4.12 | Text Spacing | AA | **Not Evaluated** | — | No machine check bears on this criterion. |
| 1.4.13 | Content on Hover or Focus | AA | **Not Evaluated** | — | No machine check bears on this criterion. |
| 1.4.2 | Audio Control | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 1.4.3 | Contrast (Minimum) | AA | **Not Evaluated** | pa11y:pa11y | Depends on external validator(s): pa11y. Run against built galleys to settle. |
| 1.4.4 | Resize Text | AA | **Not Evaluated** | — | No machine check bears on this criterion. |
| 2.1.1 | Keyboard | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 2.1.2 | No Keyboard Trap | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 2.1.4 | Character Key Shortcuts | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 2.2.1 | Timing Adjustable | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 2.2.2 | Pause, Stop, Hide | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 2.3.1 | Three Flashes or Below Threshold | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 2.4.1 | Bypass Blocks | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 2.4.2 | Page Titled | A | **Not Evaluated** | pdfua:document-title, pdfua:display-doc-title, pa11y:pa11y | Depends on external validator(s): pdfua, pa11y. Run against built galleys to settle. |
| 2.4.3 | Focus Order | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 2.4.4 | Link Purpose (In Context) | A | **Not Evaluated** | pa11y:pa11y | Depends on external validator(s): pa11y. Run against built galleys to settle. |
| 2.4.5 | Multiple Ways | AA | **Not Evaluated** | — | No machine check bears on this criterion. |
| 2.4.6 | Headings and Labels | AA | **Not Evaluated** | pa11y:pa11y | Depends on external validator(s): pa11y. Run against built galleys to settle. |
| 2.4.7 | Focus Visible | AA | **Not Evaluated** | — | No machine check bears on this criterion. |
| 2.5.1 | Pointer Gestures | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 2.5.2 | Pointer Cancellation | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 2.5.3 | Label in Name | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 2.5.4 | Motion Actuation | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 3.1.1 | Language of Page | A | **Not Evaluated** | pdfua:document-language, pa11y:pa11y | Depends on external validator(s): pdfua, pa11y. Run against built galleys to settle. |
| 3.2.1 | On Focus | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 3.2.2 | On Input | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 3.2.3 | Consistent Navigation | AA | **Not Evaluated** | — | No machine check bears on this criterion. |
| 3.2.4 | Consistent Identification | AA | **Not Evaluated** | — | No machine check bears on this criterion. |
| 3.3.1 | Error Identification | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 3.3.2 | Labels or Instructions | A | **Not Evaluated** | — | No machine check bears on this criterion. |
| 3.3.3 | Error Suggestion | AA | **Not Evaluated** | — | No machine check bears on this criterion. |
| 3.3.4 | Error Prevention (Legal, Financial, Data) | AA | **Not Evaluated** | — | No machine check bears on this criterion. |
| 4.1.1 | Parsing | A | **Not Evaluated** | pa11y:pa11y | Depends on external validator(s): pa11y. Run against built galleys to settle. |
| 4.1.2 | Name, Role, Value | A | **Not Evaluated** | pa11y:pa11y | Depends on external validator(s): pa11y. Run against built galleys to settle. |
| 4.1.3 | Status Messages | AA | **Not Evaluated** | — | No machine check bears on this criterion. |
| 3.1.2 | Language of Parts | AA | **Supports** | lint:lang-parts | foreign-passages=0 |

## Corpus content survey (what's actually in the articles)

- Articles with media: 0
- Articles with forms: 0
- Articles with scripts: 0
- Articles total: 152
- Articles read: 152

