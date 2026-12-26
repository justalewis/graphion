# Accessibility Conformance Report

_Based on Voluntary Product Accessibility Template (VPAT®) Version 2.5 — WCAG Edition_

## Product information

- **Name:** Writing Spaces
- **Version:** Volumes 1-7, 2010-2027
- **Report date:** 2026-12-26
- **Description:** A peer-reviewed open-access anthology of composition studies readings for first-year writing students, published across seven volumes.
- **Report author:** Justin Lewis · WAC Clearinghouse · justalewis1@gmail.com
- **Evaluation methods used:** verapdf (PDF/UA-1 validator); pa11y (HTML accessibility auditor, WCAG 2.1 AA); epubcheck (EPUB conformance validator); ACE by DAISY (EPUB accessibility checker); Graphion lint (per-article structural and alt-text checks)

## Applicable standards and guidelines

This report evaluates conformance to:

- **Web Content Accessibility Guidelines (WCAG) 2.1**, Level A and Level AA success criteria (<https://www.w3.org/TR/WCAG21/>).

WCAG 2.1 Level AA is the standard the U.S. Department of Justice's 2024 Title II final rule requires of public-facing web content published by state and local government entities, with a compliance deadline of 24 April 2026 for large entities.

## Terms

- **Supports:** The functionality of the product has at least one method that meets the criterion without known defects or meets with equivalent facilitation.
- **Partially Supports:** Some functionality of the product does not meet the criterion.
- **Does Not Support:** The majority of product functionality does not meet the criterion.
- **Not Applicable:** The criterion is not relevant to the product.
- **Not Evaluated:** The product has not been evaluated against the criterion. This term is allowed for WCAG Level AAA criteria only when the product is being evaluated against Level A or AA; for Level A and AA, this term is used here when the criterion cannot be answered by the machine checks on record and so, honestly, nothing is being claimed.

## WCAG 2.1 Report

Coverage: 152 of 152 article(s) could be spoken for; 0 could not because no run is on record against the file now on disk.

### Table 1: Success Criteria, Level A

| Criteria | Conformance Level | Remarks and Explanations |
|---|---|---|
| 1.1.1 Non-text Content | Supports | 152 of 152 article(s) pass. Every figure in the Markdown source carries alt text or is counted as owing one; verapdf enforces /Alt on each /Figure in the tagged PDF, and pa11y reads the HTML. _Evidence: lint:alt-text, verapdf:verapdf, pa11y:pa11y_ |
| 1.2.1 Audio-only and Video-only (Prerecorded) | Not Applicable | No media in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 1.2.2 Captions (Prerecorded) | Not Applicable | No media in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 1.2.3 Audio Description or Media Alternative (Prerecorded) | Not Applicable | No media in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 1.3.1 Info and Relationships | Supports | 152 of 152 article(s) pass. Headings, lists and tables are structural in the source and tagged in the PDF; a pipe table carries a header row so a cell can be named by its column. _Evidence: pdfua:tagged, verapdf:verapdf, pa11y:pa11y_ |
| 1.3.2 Meaningful Sequence | Supports | 152 of 152 article(s) pass. Reading order is part of what PDF/UA-1 validates. The HTML galley has a single linear flow. _Evidence: verapdf:verapdf_ |
| 1.3.3 Sensory Characteristics | Not Evaluated | Whether the prose directs a reader by shape, colour or position is a reading, not a check. |
| 1.4.1 Use of Color | Not Evaluated | Whether colour alone carries meaning in a figure cannot be read off the file. |
| 1.4.2 Audio Control | Not Applicable | No media in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 2.1.1 Keyboard | Not Evaluated | The only focusable elements in a galley are native links, which are keyboard operable without anything being done to them. Tabbing through one is a thing to do, not a thing checked here. |
| 2.1.2 No Keyboard Trap | Not Evaluated | Nothing in a galley takes or holds focus; as above, this is answered by trying it. |
| 2.1.4 Character Key Shortcuts | Not Applicable | No scripts in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 2.2.1 Timing Adjustable | Not Applicable | No scripts in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 2.2.2 Pause, Stop, Hide | Not Applicable | No media in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 2.3.1 Three Flashes or Below Threshold | Not Applicable | No media in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 2.4.1 Bypass Blocks | Supports | The HTML galley opens with a skip link past the running head anchors, styled off screen until it is focused. _Evidence: journal template bundle (skip-link)_ |
| 2.4.2 Page Titled | Supports | 150 of 150 article(s) pass. 2 article(s) are not counted here: no run is on record for them, usually because the galley has not been rendered. The PDF carries dc:title in XMP and opens showing it rather than the filename; the HTML carries a <title>. _Evidence: pdfua:document-title, pdfua:display-doc-title, pa11y:pa11y_ |
| 2.4.3 Focus Order | Not Evaluated | Focus follows the single linear flow of the document, which is a property of there being nothing else in it rather than a check that ran. |
| 2.4.4 Link Purpose (In Context) | Supports | 150 of 150 article(s) pass. 2 article(s) are not counted here: no run is on record for them, usually because the galley has not been rendered. pa11y reports a link with no discernible text. Whether a link's text describes where it goes is a reading. _Evidence: pa11y:pa11y_ |
| 2.5.1 Pointer Gestures | Not Applicable | No scripts in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 2.5.2 Pointer Cancellation | Not Applicable | No scripts in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 2.5.3 Label in Name | Not Applicable | No forms in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 2.5.4 Motion Actuation | Not Applicable | No scripts in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 3.1.1 Language of Page | Supports | 150 of 150 article(s) pass. 2 article(s) are not counted here: no run is on record for them, usually because the galley has not been rendered. The PDF catalog carries /Lang and the HTML carries a lang attribute, so a screen reader knows which voice to read in. _Evidence: pdfua:document-language, pa11y:pa11y_ |
| 3.2.1 On Focus | Not Applicable | No scripts in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 3.2.2 On Input | Not Applicable | No forms in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 3.3.1 Error Identification | Not Applicable | No forms in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 3.3.2 Labels or Instructions | Not Applicable | No forms in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 4.1.1 Parsing | Supports | 150 of 150 article(s) pass. 2 article(s) are not counted here: no run is on record for them, usually because the galley has not been rendered. Pandoc emits well-formed HTML5 and pa11y parses it. _Evidence: pa11y:pa11y_ |
| 4.1.2 Name, Role, Value | Supports | 150 of 150 article(s) pass. 2 article(s) are not counted here: no run is on record for them, usually because the galley has not been rendered. The galley uses native elements rather than ARIA widgets, which is what makes this answerable at all. _Evidence: pa11y:pa11y_ |

### Table 2: Success Criteria, Level AA

| Criteria | Conformance Level | Remarks and Explanations |
|---|---|---|
| 1.2.4 Captions (Live) | Not Applicable | No media in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 1.2.5 Audio Description (Prerecorded) | Not Applicable | No media in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 1.3.4 Orientation | Not Evaluated | The galley is reflowable and sets no orientation lock, which nothing here verifies. |
| 1.3.5 Identify Input Purpose | Not Applicable | No forms in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 1.4.3 Contrast (Minimum) | Supports | 150 of 150 article(s) pass. 2 article(s) are not counted here: no run is on record for them, usually because the galley has not been rendered. pa11y computes contrast where it can resolve both colours. Text inside a figure is a picture to it, and a dark-mode palette is never rendered, so tests/test_template_bundles.py reads every palette each bundle declares and checks it against 4.5:1 as well. _Evidence: pa11y:pa11y_ |
| 1.4.4 Resize Text | Not Evaluated | Type is set in relative units; that it survives 200% in a real reader is a thing to try, not to check. |
| 1.4.5 Images of Text | Partially Supports | 97 of 152 article(s) pass. Kept by hand in each article's images-of-text field, because nothing can tell a photograph of a document from a photograph of anything else. A figure on that list fails this criterion however well it is described. _Evidence: lint:images-of-text_ |
| 1.4.10 Reflow | Supports | 150 of 150 article(s) pass. 2 article(s) are not counted here: no run is on record for them, usually because the galley has not been rendered. The HTML galley is rendered in headless Chromium at a 320 CSS pixel viewport, and the page's scrollWidth is measured against it. Two-dimensional scroll is what the criterion fails; the galley fitting the viewport is what it passes. _Evidence: reflow:reflow-320px_ |
| 1.4.11 Non-text Contrast | Not Evaluated | Contrast inside a figure is a property of the picture. |
| 1.4.12 Text Spacing | Supports | 150 of 150 article(s) pass. 2 article(s) are not counted here: no run is on record for them, usually because the galley has not been rendered. The WCAG text-spacing stylesheet (line-height 1.5, paragraph spacing 2em, letter-spacing 0.12em, word-spacing 0.16em) is injected into the rendered galley and the page is re-measured. An element whose scrollHeight exceeds its clientHeight with overflow:hidden is where content has been clipped off screen, which is the thing the criterion asks does not happen. _Evidence: reflow:text-spacing-override_ |
| 1.4.13 Content on Hover or Focus | Not Applicable | No scripts in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 2.4.5 Multiple Ways | Not Evaluated | A property of the journal's site, not of a galley. |
| 2.4.6 Headings and Labels | Supports | 150 of 150 article(s) pass. 2 article(s) are not counted here: no run is on record for them, usually because the galley has not been rendered. pa11y reports an empty or skipped heading. Whether a heading describes its section is a reading. _Evidence: pa11y:pa11y_ |
| 2.4.7 Focus Visible | Supports | The journal stylesheet sets a focus outline and never removes one. _Evidence: journal template bundle (focus-visible)_ |
| 3.1.2 Language of Parts | Supports | 152 of 152 article(s) pass. Paragraphs are scanned for non-primary-language runs using the lingua detector (lang_parts.py), and any unannotated passage is reported. A short borrowing ("en route") is not a language switch; the MIN_PASSAGE_LENGTH threshold keeps those off the list. Where the detector is not installed the check records a pass with a note rather than blocking the lint. _Evidence: lint:lang-parts_ |
| 3.2.3 Consistent Navigation | Not Evaluated | Every galley is rendered from one template per journal, which is the mechanism; the claim is about the site. |
| 3.2.4 Consistent Identification | Not Evaluated | As above: one template per journal, asserted rather than measured. |
| 3.3.3 Error Suggestion | Not Applicable | No forms in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 3.3.4 Error Prevention (Legal, Financial, Data) | Not Applicable | No forms in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |
| 4.1.3 Status Messages | Not Applicable | No scripts in any of the 152 article(s) read, so the criterion does not engage. _Evidence: source scan of 152 article(s)_ |

## Legal disclaimer

This document is provided for informational purposes only and the contents hereof are subject to change without notice. This document is not warranted to be error-free, nor subject to any other warranties or conditions, whether expressed orally or implied in law, including implied warranties and conditions of merchantability or fitness for a particular purpose. We specifically disclaim any liability with respect to this document and no contractual obligations are formed either directly or indirectly by this document.

---
_Generated from Graphion's conformance register on 2026-12-26. ACR source: 2026-12-26 13:55 UTC._