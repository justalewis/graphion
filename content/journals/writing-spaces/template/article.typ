// Writing Spaces Pandoc Typst template (6 x 9 trade book trim).
//
// Geometry is measured off the published series PDFs rather than guessed
// (Writing Spaces 5, chapter 1, as distributed by the WAC Clearinghouse):
//
//   page        432 x 648pt (6 x 9in)
//   text block  x 58.5 to 373.5pt, so 58.5pt left and 58.5pt right
//   body        11pt on a 13.2pt baseline, justified, hyphenated
//   indent      14.4pt first line, no space between paragraphs
//   drop cap    3 lines, opening the first body paragraph
//   heads       12pt small caps, centred
//   title       chapter number hanging at 76.5pt, title small caps at 90pt
//   overview    centred head, full-measure text, then a 142pt centred rule
//   running     verso: folio then short authors; recto: short title then folio
//   margin tab  the volume label, rotated, in the outer margin
//
// Adobe Garamond Pro and Minion Pro set the printed series. Neither ships
// here, so both stacks lead with free faces chosen to sit close and fall
// through to what the production container actually carries. A stack that
// names a licensed face it may not find is how a galley silently comes out
// in the wrong style, so nothing here names Minion or AGaramond.

#import "@preview/droplet:0.3.1": dropcap as droplet-dropcap

// The printed text is solid black (RGB 0 0 0; 100% K in volume 6).
#let ink = rgb("#000000")
#let ink-soft = rgb("#5c5c5c")
#let rule-color = rgb("#8d8d8d")

// The printed faces. conversion.py sets `faces: original` only when it has
// found Adobe Garamond Pro and Minion Pro among the fonts Typst will read,
// so a machine without them never names a face it cannot find; it renders
// with the free stand-ins below instead, tracked out to the same widths.
#let original-faces = "$if(faces)$$faces$$endif$" == "original"
// EB Garamond stands in for Adobe Garamond: same humanist Garamond model,
// and the production container already ships it.
#let free-body-font = ("EB Garamond", "EB Garamond 12", "Garamond", "Georgia")
#let body-font = if original-faces { ("Adobe Garamond Pro",) + free-body-font } else { free-body-font }

// The display stack carries every small-capped line: the chapter title and
// all four kinds of head. That constrains it more than taste does.
//
// Typst does not synthesize small caps. It substitutes real `smcp` glyphs or
// it silently leaves the words in upper and lower case, with no warning and
// no visible error, so a face without the table does not approximate this
// design, it loses it. Confirmed by rendering on this machine: Georgia,
// Cambria, Constantia and Palatino Linotype carry small caps; the "Garamond"
// Windows ships (Monotype's) does not, and it is early in the body stack.
//
// So the display stack leads with EB Garamond, which carries small caps and
// is what the container has, and every fallback behind it is a face checked
// to carry them. Source Serif would be the closer stand-in for the series'
// Minion, being another Slimbach humanist, but its small-caps coverage is
// not guaranteed across releases, and small caps matter more here than the
// precise shape of the display face.
#let free-display-font = (
  "EB Garamond", "EB Garamond 12", "Constantia", "Cambria",
  "Georgia", "Palatino Linotype",
)
// The display roles, by the face each volume printed them in: Minion Pro for
// titles, numbers and heads from volume 2 to 6; Adobe Garamond in volumes 1
// and 7, whose chapter numbers are Lora.
#let faces = (
  minion: if original-faces { ("Minion Pro",) + free-display-font } else { free-display-font },
  garamond: if original-faces { ("Adobe Garamond Pro",) + free-display-font } else { free-display-font },
  lora: if original-faces { ("Lora",) + free-display-font } else { free-display-font },
)
#let display-font = faces.minion

// Filled in from Python with proper escaping (conversion._fill_typst_authors),
// because a value carrying a quotation mark ends the string literal early and
// fails the whole render.
#let short-title-val = GRAPHION_SHORT_TITLE_STRING
#let short-authors-val = GRAPHION_SHORT_AUTHORS_STRING
#let footer-val = GRAPHION_FOOTER_STRING

#let start-page-val = $if(start-page)$$start-page$$else$1$endif$
// Author proofs go out before pagination is settled; assembly clears the flag.
#let hide-folios = $if(hide-page-numbers)$true$else$false$endif$
#let folio-style = "$if(page-numbering)$$page-numbering$$else$1$endif$"

// Book-series fields. A journal article has a volume and an issue; a Writing
// Spaces chapter has a volume title and a chapter number, and the front
// matter schema in this bundle carries both.
#let has-chapter-number = $if(chapter-number)$true$else$false$endif$
#let chapter-number-content = [$if(chapter-number)$$chapter-number$$endif$]
#let has-volume-label = $if(volume-title)$true$else$false$endif$
#let volume-label-content = [$if(volume-title)$$volume-title$$endif$]

// ---------- Designs ----------
//
// The series was set to two designs, and a rebuild has to look like the
// volume it came from rather than like the series in general. Each entry is
// measured off that volume's own chapter PDFs (positions are baselines, in
// points from the page's top-left corner), and `visual_diff.py` checks a
// rendered chapter against its original to keep them honest.
//
// ws1, ws2 (2010, 2011): a 297pt measure at x 67.5; the title in upper and
// lower case with no chapter number; roman running heads, title or names
// flush left and folio flush right; no margin tab, no drop cap, no Overview.
// Volume 1 sets its heads at regular weight, volume 2 at semibold.
//
// ws3 to ws6 (2020 to 2024): a 315pt measure at x 58.5; the chapter number
// at 20pt opens the title's first line, whose turn lines hang at x 90; italic
// running heads; the volume label rotated in the outer margin; an Overview.
// ws7 sets its number at 18pt and its Overview head at 13pt.
//
// Common to every volume: 11pt body on a 13.2pt baseline, a 14.4pt indent,
// the byline 22.5pt in from the text edge, and folios flush with the measure.
#let design-name = "$if(design)$$design$$else$ws5$endif$"
// The teacher galley is the chapter's Teacher Resources, which the printed
// volumes set as continuation pages of the chapter: running head, margin tab
// and folio in the head from its first page, and a 14pt title flush left.
#let teacher-part = "$graphion-part$" == "teacher"
#let tab-label-val = "$if(margin-tab)$$margin-tab$$endif$"
// `bottom` puts the foot of the text frame where the originals' last
// baselines fall (580.5 in volume 1, 585 in volume 2, 589.5 from volume 3
// on), body or note, plus a body line's depth; whole lines of body then fill
// the frame above, 39 a page in volumes 1 and 2 and 40 after, exactly as
// printed. InDesign lets any line whose baseline reaches that far onto the
// page, so the frame is cut for the deepest of them, an 11pt body line, with
// 0.1pt to spare (a line the original sets at 589.48 comes out at 589.51),
// and the footnotes, being smaller, stand `note-foot` clear of it (see the
// footnote entries below).
// Faces by role (see `faces` above): `title-face` sets the chapter and
// Teacher Resources titles, `head-face` every head and the Overview's.
// `strong-weight` is what the volume's bold body words are set in: semibold
// in volumes 1 and 6, bold elsewhere.
#let ws2010 = (
  left: 67.5pt, measure: 297pt, bottom: 64.4pt, note-rule-gap: 12pt, note-foot: 0.6pt,
  heads: "2010", opener: "2010", title-baseline: 157pt,
  title-face: "garamond", head-face: "garamond", number-face: "minion",
  head-weight: 400, head-size: 12pt, head-above: 17.05pt, head-below: 16.35pt,
  tab: false, drop-cap: false, strong-weight: 600, grey: rgb("#000000"),
  note-size: 10pt, note-leading: 12pt, quote-indent: 36pt,
)
#let ws2020 = (
  left: 58.5pt, measure: 315pt, top: 58.25pt, bottom: 55.65pt, head-ascent: 13.5pt,
  note-rule-gap: 10.8pt, note-foot: 0.6pt,
  heads: "2020", opener: "2020", title-baseline: 73pt,
  title-face: "minion", head-face: "minion", number-face: "minion",
  number-size: 20pt, number-raise: 7pt,
  overview-size: 12pt, overview-gap: 33.3pt, rule-width: 142.4pt,
  rule-gap: 20.8pt, after-rule: 26.9pt,
  head-weight: 600, head-size: 12pt, head-above: 20.65pt, head-below: 12.75pt,
  tab: true, drop-cap: true, strong-weight: 700, grey: rgb(50.3%, 51%, 52%),
  note-size: 9pt, note-leading: 10.8pt, quote-indent: 32.4pt,
)
// `grey` is the furniture's tint: the margin tab's label and rule and the
// footnote rule (and the Overview's rule where it is one), RGB 50.3/51/52%
// from volume 3 on, 60% black in volume 6, black in volumes 1 and 2.
// `tab-rule` is the margin tab's rule (122.4pt; 137.4pt in volume 6).
// `overview-hairlines`: volumes 5 and 7 rule off the Overview with two black
// hairlines 0.042pt thick and 0.21pt apart, not a 0.5pt rule.
#let designs = (
  ws1: ws2010 + (top: 67.25pt, head-ascent: 22.5pt),
  ws2: ws2010 + (top: 62.75pt, bottom: 59.9pt, head-ascent: 18pt, head-weight: 600,
                 title-face: "minion", head-face: "minion", strong-weight: 700,
                 head-above: 20.65pt, head-below: 12.75pt),
  ws3: ws2020 + (rule-width: 104.4pt), ws4: ws2020, ws5: ws2020 + (overview-hairlines: true),
  ws6: ws2020 + (strong-weight: 600, grey: cmyk(0%, 0%, 0%, 60%), tab-rule: 137.4pt),
  ws7: ws2020 + (overview-hairlines: true, title-baseline: 76.6pt, number-size: 18pt, number-raise: 5pt,
                 title-face: "garamond", head-face: "garamond", number-face: "lora",
                 overview-size: 13pt, overview-gap: 34.5pt, rule-gap: 22pt,
                 after-rule: 31.4pt, head-size: 13pt, head-above: 21.1pt,
                 head-below: 12.5pt),
)
#let d = designs.at(design-name, default: designs.ws5)
// A chapter set on other margins than its volume's says so in its front
// matter (`geometry-top`, `geometry-bottom`: the volume 1 introduction was
// set on volume 2's).
#let d = d + (
  $if(geometry-top)$top: $geometry-top$,$endif$
  $if(geometry-bottom)$bottom: $geometry-bottom$,$endif$
  geometry: "fitted",
)
#let title-font = faces.at(d.title-face)
#let head-font = faces.at(d.head-face)
#let number-font = faces.at(d.number-face)
// Every line box is exactly its type size tall (see the `top-edge` rule
// below), so a baseline sits 0.75em below the top of its box and 0.25em
// above the bottom. The opener spacing is computed from that.
#let asc(size) = 0.75 * size
#let desc(size) = 0.25 * size

#let title-content = [$if(title)$$title$$endif$]
// The chapter's own opener, measured from its original by line_lock.py and
// written in here at render time: the title's first baseline and the gap
// from its last line to the byline's (`title`, `byline-gap`), or for Teacher
// Resources the title's baseline (`teacher-title`). Each falls back to the
// volume's value.
#let opener-fit = (:)
#let recto-label = if short-title-val != "" { [#short-title-val] } else { title-content }
// Back matter that prints its title alone (`byline: false`) runs its title
// on both pages, as the printed contributors pages do.
#let verso-label = if opener-fit.at("byline", default: true) == false { recto-label } else if short-authors-val != "" { [#short-authors-val] } else { [] }

// Gates the running head, the folio and the margin tab, so the chapter's
// opening page stays clean while the rest of the chapter carries furniture.
// The header callbacks live on the initial `#set page` because a second
// mid-document `#set page` that changes furniture forces a page break.
//
// Do not write that state's name in a comment: Pandoc's template engine does
// not know Typst comment syntax and expands the token wherever it appears.
#let body-started = state("body-started", false)
// The folio of the page `loc` is on. On a galley's first page the page
// counter has not yet been set to the chapter's first folio where the
// header, footer and background are drawn, so it is held to that folio.
#let folio-at(loc) = calc.max(counter(page).at(loc).first(), start-page-val)

// A line break held from the original (line_lock.py): justified wherever
// the paragraph it falls in is justified, ragged where it is not.
#let lockbreak = context linebreak(justify: par.justify)
// Where each footnote entry begins and ends on its page (see the entries
// below): a page break held inside a paragraph measures the room above a
// page's notes from them.
#let note-start = metadata("graphion-note-start")
#let note-end = metadata("graphion-note-end")
// The foot of the text frame on page `p` as the layout before set it: the
// top of the notes there, less their rule, its gap and its clearance, or else
// the bottom margin. None where it cannot be told: a note run on from the
// page before, whose part on this page begins no one knows where. Lengths
// given in em are taken at the break's own size of type.
#let frame-foot(p) = {
  let m = page.margin
  if type(page.height) != length or type(m) != dictionary or "bottom" not in m { return none }
  let mb = m.bottom
  if type(mb) == relative and mb.ratio == 0% { mb = mb.length }
  if type(mb) != length { return none }
  mb = mb.to-absolute()
  let first = none
  for n in query(metadata.where(value: "graphion-note-start")) {
    let q = n.location().position()
    if q.page == p and (first == none or q.y < first) { first = q.y }
  }
  for n in query(metadata.where(value: "graphion-note-end")) {
    let q = n.location().position()
    if q.page == p and (first == none or q.y < first) { return none }
  }
  if first == none { return page.height.to-absolute() - mb }
  let e = footnote.entry
  first - e.gap.to-absolute() - measure(e.separator).height - e.clearance.to-absolute()
}
// A page break held from the original inside a paragraph (line_lock.py, where
// print turns a page mid-paragraph). The paragraph stays one paragraph, tagged
// as one P, so a screen reader reads on where print turns the page: the line
// before the break is made as deep as the room left under it on its page (an
// empty box hung from its baseline), and the next line, finding no room, opens
// the next page. The line before is justified, as a line inside a paragraph
// is; `pagelock-ragged` is the same after a line print leaves short.
//
// The room is measured on the layout before (Typst lays a document out again
// until nothing moves): from the line's baseline to the frame's foot, or to
// the notes' rule and clearance where the page has notes, less 6pt, which no
// line fits in. A box deeper than the room would push the line itself over,
// and the line would stay there, the room measured from the next page then
// being deeper still. So the box is used only once the line has stood in the
// same place in two layouts running: the mark written below is where it stood
// in the layout before, and its value where it stood in the one before that.
//
// Until then, and where the room cannot be told, the break is spacing as tall
// as the page, as it was before: unlike a column break it is allowed inside a
// quotation, list item or other container, and spacing that runs past the
// foot of a page does not carry over to the next. It is weak, so where the
// page before ended full and the break falls at the top of the next, it goes
// rather than leave that page empty. Spacing ends the paragraph, so the line
// after it is set flush, being no paragraph's first, and the paragraph is
// tagged as two.
//
// The empty box ends the line in both cases, so the line sets the same either
// way and the layout settles. The weak space before it takes the word space
// with it, as a line break would.
#let pagelock-at(justify) = context {
  let mark = query(selector(<graphion-pagelock>).after(here())).at(0, default: none)
  let at = if mark != none { let q = mark.location().position(); (q.page, q.y) }
  let foot = if at != none and mark.value == at { frame-foot(at.first()) }
  let room = if foot != none { calc.max(foot - at.last() - 6pt, 0pt) } else { 0pt }
  h(0pt, weak: true)
  [#metadata(at)<graphion-pagelock>]
  box(width: 0pt, height: room, baseline: room)
  linebreak(justify: justify)
  if foot == none {
    v(page.height, weak: true)
    h(-par.first-line-indent.amount)
  }
}
#let pagelock = pagelock-at(true)
#let pagelock-ragged = pagelock-at(false)
// A page break held before a block: a head, list item or paragraph. It is
// spacing as tall as the page, weak, as above.
#let blockbreak = context v(page.height, weak: true)
// The same inside a list item or content block, written at its end or start
// (line_lock.py picks it): weak spacing there is dropped with the
// container's edge and the page would not break, so this one is not weak.
#let hardbreak = context v(page.height)
// The line print sets below the frame's foot on a long page, where the
// designer pulled one page's text frame down to keep a line on it
// (layout_fit.py, `long`). Typst has one frame for every page, so the line
// is written after the last word of the line above it and drawn one of
// print's baselines (`dy`) below that, at print's left edge (`x`, from the
// page's left) and measure (`w`). Its words stay where they are in the
// paragraph, for a screen reader, search and copy. The box takes no room,
// and line_lock writes a weak space before it, which takes the word space
// with it, so the line above still ends at the measure.
#let longline(x, w, dy: 13.2pt, justify: true, body) = box(width: 0pt, height: 0pt, context {
  let p = here().position()
  place(top + left, dx: x - p.x, dy: dy - 0.75em, box(width: w, {
    body
    if justify { linebreak(justify: true) }
  }))
})

// A scene break is a centred asterisk, not a rule across the measure.
#let scene-break = {
  v(0.8em)
  align(center, text(size: 11pt, fill: ink-soft, "*"))
  v(0.8em)
}
#let horizontalrule = scene-break
#let divider() = scene-break

// The filter hands over the whole opening paragraph; droplet sets its first
// letter large and flows the rest beside it.
//
// The height is given as a length rather than a line count. Asked for three
// lines, droplet scales the glyph so its bounds fill three whole line boxes,
// which at a 13.2pt baseline is a 57pt cap: noticeably heavier than the
// series sets. The printed cap is 50.8pt type, so its inked height is about
// 35.6pt, which spans 2.7 baselines and therefore still clears three lines of
// text, exactly as the printed page does.
// The printed initial: Adobe Garamond at 50.8pt, set flush at the text edge
// with its baseline on the paragraph's third line, and the text of those
// three lines starting at its advance width. line_lock writes `dropcap-split`
// where the third line ends; the lines before it are set beside the initial,
// the rest of the paragraph below it at full measure.
#let dropcap-split = metadata("dropcap-split")
#let is-split(c) = c.func() == metadata and c.value == "dropcap-split"
// line_lock's mark on a paragraph of one or two lines with a list after
// it: the cap is placed, taking no room, and the list's first items run
// beside it as print sets them, their bullets clear of it.
#let dropcap-float = metadata("dropcap-float")
#let is-float(c) = c.func() == metadata and c.value == "dropcap-float"
#let initial-at(body) = {
  let kids = if body.func() == [].func() { body.children } else { (body,) }
  let at = kids.position(is-split)
  let first = kids.at(0, default: none)
  if first == none or first.func() != text or first.text.len() == 0 {
    return none
  }
  // an opening quotation mark is cut with the letter, at the cap's size
  // (print's “P of “Peer review”)
  let cl = first.text.clusters()
  let openers = ("\u{201C}", "\u{2018}", "\"", "'", "(", "\u{BF}", "\u{A1}")
  let n = if cl.len() > 1 and cl.first() in openers { 2 } else { 1 }
  let letter = cl.slice(0, n).join()
  let rest-of-first = first.text.slice(letter.len())
  // a paragraph of three lines or fewer is set beside the initial whole
  let beside = text(rest-of-first) + kids.slice(1, if at == none { kids.len() } else { at }).join()
  let below = if at == none { none } else { kids.slice(at + 1).join() }
  // The cap's baseline on the third line's: 2 x 13.2pt below the first
  // line's, which sits 0.75em below the top of the paragraph.
  let cap-height = 0.66 * 50.8pt
  let drop = asc(11pt) + 2 * 13.2pt - cap-height
  let cap = text(font: body-font, size: 50.8pt, top-edge: "cap-height",
                 bottom-edge: "baseline", letter)
  if kids.any(is-float) {
    return context block(above: 2.2pt, below: 2.2pt, {
      place(top + left, dy: drop, cap)
      pad(left: measure(cap).width, par(first-line-indent: 0pt, justify: true, beside))
    })
  }
  block(above: 2.2pt, below: 2.2pt, grid(
    columns: (auto, 1fr), column-gutter: 0pt,
    move(dy: drop, text(font: body-font, size: 50.8pt, top-edge: "cap-height",
                        bottom-edge: "baseline", letter)),
    par(first-line-indent: 0pt, justify: true,
        if below != none { beside + linebreak(justify: true) } else { beside }),
  ))
  // The rest at full measure, flush. Not given to `par`: inside its body a
  // held page break's spacing is ignored (Typst warns that `v` may not occur
  // in a paragraph), and print's page turned elsewhere.
  if below != none {
    set par(first-line-indent: 0pt)
    below
  }
}
#let dropcap(body) = if d.drop-cap and original-faces {
  let held = initial-at(body)
  if held != none { held } else { droplet-dropcap(height: 3, gap: 0pt, font: body-font, body) }
} else if d.drop-cap {
  droplet-dropcap(height: 35.6pt, gap: 2pt, font: body-font, body)
} else {
  // Volumes 1 and 2 open plainly: the first paragraph is flush, no initial.
  par(body)
}

// An epigraph: italic, set as an indented block (or centred), with its
// source flush right beneath it. ingest writes it as a fenced div with the
// class `epigraph`; journal-filter.lua turns that into this call.
// A boxed tip ("Useful tip:"): a 0.75pt rule round the measure, Gill Sans
// at 9pt. Where the original prints one, table_lock.py holds it to the
// print's drawing (the original's Book and SemiBold are not installed);
// this is the box where it does not. Inside a held table (held-ink true)
// the drawing is the box, and its own rule would show over it.
#let held-ink = state("held-ink", false)
#let tip-box(kind: "tip", body) = context block(width: 100%, above: 11pt, below: 11pt,
  breakable: false, stroke: if held-ink.get() { none } else { 0.75pt + ink },
  inset: (x: 4.4pt, top: 3.5pt, bottom: 3.5pt), {
    set par(first-line-indent: 0pt, justify: false, leading: 2pt, spacing: 4pt)
    set text(font: ("Gill Sans Nova", "Minion Pro"), size: 9pt)
    set list(indent: 0pt, body-indent: 6pt, spacing: 2pt)
    body
  })

#let epigraph(centered: false, source: none, source-gap: 0pt, body) = block(
  width: 100%, above: 0pt, below: 11.2pt, breakable: false, {
    // The source carries the italic, so a roman word inside stays roman.
    set par(first-line-indent: 0pt, justify: not centered, leading: 2.2pt, spacing: 2.2pt)
    let inset = if centered { 0pt } else { 18pt }
    if centered { align(center, body) } else { pad(left: inset, right: inset, body) }
    if source != none {
      v(source-gap)
      pad(right: inset, align(right, source))
    }
  },
)

// The title goes in as a filled string, not as markup: Typst flattens a
// markup title's smart quotes to straight ones when it writes the metadata,
// so “Isn’t it, like, outdated?” reached the PDF as "Isn't it ...".
#set document(
  $if(title)$title: GRAPHION_TITLE_STRING,$endif$
  author: (GRAPHION_AUTHORS_PLACEHOLDER),
  keywords: (GRAPHION_KEYWORDS_PLACEHOLDER),
)

#set page(
  width: 6in,
  height: 9in,
  // The bottom margin holds the volume's lines per page exactly: 39 lines in
  // volumes 1 and 2, 40 from volume 3 on. Running heads sit on baseline 42.5
  // and the opening page's folio on 605.2 (2010) or 609.2 (2020).
  margin: (top: d.top, bottom: d.bottom, left: d.left, right: 432pt - d.left - d.measure),
  header-ascent: d.head-ascent,
  footer-descent: if d.heads == "2010" { 605.2pt - 6.75pt - (648pt - d.bottom) } else { 609.2pt - 6.75pt - (648pt - d.bottom) },
  header: context {
    let p = folio-at(here())
    // Every page after the opening one carries the furniture, the page the
    // body begins on included: where the opener fills its page exactly, the
    // body's start falls just below this header. Teaching pages carry it
    // from their first page on.
    // (Past it, not other than it: on the opening page the counter has
    // not yet been set to the chapter's first folio where this is drawn.)
    let started = body-started.at(here()) or p > start-page-val or teacher-part
    if not started or (p == start-page-val and not teacher-part) {
      // The opening page carries the chapter title; a running head would sit
      // on top of it. Its folio goes in the footer instead.
      none
    } else {
      // The 2020 design sets its italic heads with wide word spaces:
      // measured, 130% of the face's own.
      let styled(s) = text(size: 9pt, fill: ink, font: body-font,
                           spacing: if d.heads == "2020" { 130% } else { 100% },
                           top-edge: 0.75em, bottom-edge: -0.25em, s)
      let folio = if hide-folios { [] } else { styled(numbering(folio-style, p)) }
      let fw = measure(folio).width
      set par(first-line-indent: 0pt, justify: false)
      if d.heads == "2010" {
        // Roman, at the two edges of the measure.
        if calc.even(p) {
          folio + h(1fr) + styled(verso-label)
        } else {
          styled(recto-label) + h(1fr) + folio
        }
      } else {
        // Italic, on tab stops: the names at 18pt from the edge (27.5pt past
        // a three-figure folio) unless the chapter's original set them
        // elsewhere (`verso-at`, measured by line_lock.py); the title ending
        // 27pt short of the folio's right edge.
        if calc.even(p) {
          let at = opener-fit.at("verso-at", default: if fw > 10pt { 27.5pt } else { 18pt })
          folio + h(at - fw) + styled(emph(verso-label))
        } else {
          align(right, styled(emph(recto-label)) + h(27pt - fw) + folio)
        }
      }
    }
  },
  footer: context {
    let p = folio-at(here())
    // The opening page foots its folio even where the opener fills it and
    // the body begins overleaf.
    let started = body-started.at(here()) or p == start-page-val
    // Only the opening page foots a folio; every later page carries it in the
    // running head, so footing it again would print it twice.
    if hide-folios or not started or p != start-page-val or teacher-part {
      if footer-val != "" and started {
        align(center, text(size: 8pt, fill: ink-soft, font: body-font, footer-val))
      } else {
        none
      }
    } else {
      let folio = text(size: 9pt, fill: ink, font: body-font,
                       top-edge: 0.75em, bottom-edge: -0.25em, numbering(folio-style, p))
      if calc.even(p) { align(left, folio) } else { align(right, folio) }
    }
  },
  // The volume label, rotated into the outer margin, with a hairline between
  // it and the text block. Verso reads upward out of the left margin; recto
  // reads downward out of the right, so the label always runs away from the
  // spine. All four numbers are measured off the printed series: the label
  // centres on x 32.1 (verso) / 398.6 (recto) and y 99.9, and the rule drops
  // from y 57 to y 179.4 at x 40.2 / 390.
  //
  // The label is rotated about the centre of a fixed box and placed by that
  // centre, because anchoring a rotated box by a corner moves it as the
  // string length changes, and a volume title is not a fixed width.
  background: context {
    let p = folio-at(here())
    let started = body-started.at(here()) or p > start-page-val
    if not (d.tab and (started or teacher-part) and has-volume-label and (p != start-page-val or teacher-part)) {
      none
    } else {
      // Capitals of the body face at 9pt, as printed.
      let label-text = if tab-label-val != "" { tab-label-val } else { volume-label-content }
      let label = box(width: 160pt, height: 12pt, align(center + horizon, text(
        size: 9pt, fill: d.grey, font: body-font,
        tracking: if original-faces { 0.045em } else { 0.08em },
        top-edge: 0.75em, bottom-edge: -0.25em,
        upper(label-text),
      )))
      let rule = line(
        angle: 90deg, length: d.at("tab-rule", default: 122.4pt), stroke: 0.5pt + d.grey,
      )
      if calc.even(p) {
        place(top + left, dx: 40.2pt, dy: 57pt, rule)
        place(top + left, dx: 32.1pt - 80pt, dy: 99.9pt - 6pt,
          rotate(-90deg, origin: center + horizon, reflow: false, label))
      } else {
        place(top + left, dx: 390pt, dy: 57pt, rule)
        place(top + left, dx: 398.6pt - 80pt, dy: 99.9pt - 6pt,
          rotate(90deg, origin: center + horizon, reflow: false, label))
      }
    }
  },
  // held callouts set beside the text, drawn where print draws them
  foreground: context {
    for m in query(<held-placed>) {
      if m.location().page() == here().page() {
        let r = m.value
        place(top + left, dx: r.x, dy: r.top,
          pdf.artifact(image(r.src, width: r.w, height: r.h)))
      }
    }
  },
)

#counter(page).update(start-page-val)

#set text(
  font: body-font,
  size: 11pt,
  fill: ink,
  lang: "en",
  // Adobe Garamond Pro's figures are lining by default, as printed; EB
  // Garamond's default old-style figures are turned to lining to match.
  // No "liga": body text sets no ligatures (see `ligatures` below).
  features: ("kern", "lnum"),
  // Print's figures are proportional in every volume (a 1 is 4.7pt, a 0
  // 5.7pt); tabular ones, 5.5pt each, ran a line of dates or statistics
  // past the measure.
  number-width: "proportional",
  // Print hangs nothing past the measure: a line ending in a hyphen, stop,
  // comma, colon or dash ends where a line ending in a letter does, in every
  // volume, and none starts left of it. Typst hangs them in justified text
  // by default, a hyphen 1.9pt, a stop or comma 2.2pt, a colon 0.8pt.
  overhang: false,
)
#set strong(delta: d.strong-weight - 400)
// The series sets justified and hyphenated text; its lines break mid-word
// (com-/plete, writ-/ing) rather than opening up the word spacing, which is
// the opposite of the LiCS house setting and deliberate here.
#set text(hyphenate: true)
// EB Garamond sets 2.4% narrower than the series' Adobe Garamond Pro, which
// is enough to put a word more on most lines and end every page early.
// Measured over 160 ragged lines of volumes 1 and 5, 0.1pt of tracking at
// 11pt (scaled here with the size) brings the roman to within 0.2%; the
// italic is already within 1% and takes half as much.
// In the printed faces the letters still run looser than Typst sets them:
// the same word measures 0.0042em a letter pair wider in print, roman, and
// about 0.0055em italic, in every volume (December 2026, some 40,000 words).
// InDesign kerned optically (volume 7's layout says so); Typst kerns by the
// font's own pairs.
#set text(tracking: if original-faces { 0.0042em } else { 0.0091em })
#show emph: set text(tracking: if original-faces { 0.0055em } else { 0.0045em })
// Body text sets no ligatures: print joins none of its fi and fl pairs in any
// volume, and volume 7's layout turns them off for every body style. Heads
// keep them (head-text), as print's do.
#set text(ligatures: false)
// InDesign's underline is one unbroken rule 0.1em under the baseline; Typst's
// would break around every descender, and sit a little higher.
#show underline: set underline(evade: false, offset: 0.1em)
// Widow and orphan control is the original's, not Typst's: where InDesign
// held lines back, the fitted layout holds the page break (layout_fit.py),
// and Typst's own rules would only move a line the original kept, such as
// the fourth line of a drop-cap paragraph, which the template sets as a
// paragraph of its own.
#set text(costs: (widow: 0%, orphan: 0%))
// 11pt on a 13.2pt baseline, held exactly. Typst derives a line's height from
// the font's own ascender and descender, so leading given in em lands on a
// different baseline in every face, and the face here is not guaranteed:
// where EB Garamond is missing the stack falls through. Pinning top-edge and
// bottom-edge to explicit lengths makes every line box exactly 1em tall
// whatever the font, so baseline-to-baseline is simply 11pt + leading.
#set text(top-edge: 0.75em, bottom-edge: -0.25em)
// Paragraph spacing equals leading: paragraphs are marked by the 14.4pt
// first-line indent alone, with no blank space between them.
#set par(
  justify: true,
  leading: 2.2pt,
  spacing: 2.2pt,
  // A chapter whose paragraphs print sets flush (the contributors' bios in
  // volumes 3, 4, 5 and 7: volume 7's layout calls them Body Copy Flush
  // Left) says so in its front matter: `first-line-indent: 0pt`.
  first-line-indent: $if(first-line-indent)$$first-line-indent$$else$14.4pt$endif$,
  linebreaks: "optimized",
  // InDesign justified with word spacing alone (volume 7's layout: letter
  // spacing 0/0/0), and print agrees: a line's letter gaps do not move with
  // its word gaps in volumes 1-5 and 7. Typst, though, shares any
  // tightening between spaces and letters by how far each may go; it does
  // not keep the letters for last. So the spaces are given far more room
  // (down to half) than the letters (2.5%, a reserve for a line the rebuild
  // sets differently from print, such as a first line indented where print
  // is flush), and a tight line closes mostly in its spaces. Volume 6 was set
  // with letter spacing on, its letters looser or tighter by about 0.1pt with
  // the word spaces, so its letters may also open.
  justification-limits: (spacing: (min: 50%, max: 150%),
    tracking: (min: -0.025em, max: if design-name == "ws6" { 0.009em } else { 0em })),
)

// Section heads: 12pt small caps, centred. The series runs every structural
// head at one size (Overview, the named body sections, Works Cited,
// Discussion Questions), so levels 1 and 2 differ only in the space around
// them. `sticky` keeps a head attached to the text beneath it; `breakable:
// false` keeps a two-line head from splitting across the spread.
// Raised by journal-filter.lua when the body opens with a head, which then
// sits on the opener's spacing instead of the space a head takes in the text.
#let first-head = state("first-head", false)
#let has-overview = $if(abstract)$true$else$false$endif$
// Measured: a head opening the body sits 33.3pt below the byline, or 37.1pt
// below the Overview's rule. The opener's own spacing supplies the rest.
#let first-head-above = if has-overview and d.opener == "2020" { 9.45pt } else { 4.95pt }
// How each level of head is set, volume by volume (see `designs`): the
// face, size, weight, italic, small caps, and centred or flush left.
#let head-styles = (
  ws1: ((face: "garamond", size: 12pt, weight: 400, italic: false, sc: true, align: "center"),
        (face: "garamond", size: 12pt, weight: 400, italic: false, sc: false, align: "left"),
        (face: "garamond", size: 11pt, weight: 400, italic: true, sc: false, align: "left")),
  ws2: ((face: "minion", size: 12pt, weight: 600, italic: false, sc: true, align: "center"),
        (face: "minion", size: 11pt, weight: 600, italic: false, sc: false, align: "left"),
        (face: "minion", size: 11pt, weight: 400, italic: true, sc: false, align: "left")),
  ws2020: ((face: "minion", size: 12pt, weight: 600, italic: false, sc: true, align: "center"),
           (face: "minion", size: 12pt, weight: 600, italic: false, sc: true, align: "left"),
           (face: "minion", size: 11pt, weight: 400, italic: true, sc: false, align: "left")),
  // Volume 7's layout (its IDML) sets Header B in upper and lower case, and
  // no second-level head in the book overrides that.
  ws7: ((face: "garamond", size: 13pt, weight: 600, italic: false, sc: true, align: "center"),
        (face: "garamond", size: 12pt, weight: 600, italic: false, sc: false, align: "left"),
        (face: "garamond", size: 11pt, weight: 400, italic: true, sc: false, align: "left")),
)
#let head-style(level) = {
  let key = if design-name in ("ws1", "ws2", "ws7") { design-name } else { "ws2020" }
  let all = head-styles.at(key)
  all.at(calc.min(level, all.len()) - 1)
}
// A chapter's own head styles, where they differ from its volume's: written
// in before a head by line_lock from the fitted layout (layout_fit.py).
#let head-fit = state("head-fit", none)
#let head-gaps = ((d.head-above, d.head-below), (13.2pt, 6.6pt), (13.2pt, 4.4pt))

// Volume 7 sets its heads in Adobe Garamond Pro Semibold small caps. Where
// that weight is not installed (conversion.py says which), its small caps are
// drawn from the Bold: capitals at 0.76em, tracked 0.03em, which comes within
// 1.2% of the printed heads' widths.
#let garamond-semibold = "$if(garamond-semibold)$$garamond-semibold$$endif$" == "true"
// `track` is the fitted tracking that sets a head to its printed width
// (layout_fit.py); none by default.
#let head-text(s, body) = {
  let style = if s.italic { "italic" } else { "normal" }
  let track = s.at("track", default: 0pt)
  if s.sc and s.face == "garamond" and s.weight == 600 and original-faces and not garamond-semibold {
    show regex("\p{Ll}+"): it => text(size: 0.76em, tracking: 0.03em + track, upper(it))
    text(font: faces.at(s.face), size: s.size, weight: 700, style: style, tracking: track, ligatures: true, body)
  } else {
    text(font: faces.at(s.face), size: s.size, weight: s.weight, style: style, tracking: track, ligatures: true,
         if s.sc { smallcaps(body) } else { body })
  }
}

// Section heads. `sticky` keeps a head with the text beneath it;
// `breakable: false` keeps a two-line head whole.
#show heading: it => context {
  let first = first-head.get()
  let s = head-style(it.level)
  let f = head-fit.get()
  if f != none and f.at("level", default: it.level) == it.level { s = s + f }
  let gaps = head-gaps.at(calc.min(it.level, 3) - 1)
  let above = if first and it.level == 1 { first-head-above } else { gaps.at(0) }
  block(breakable: false, sticky: true, width: 100%, above: above, below: gaps.at(1), {
    // heads run on 1.2em, as printed (15.6pt at 13pt)
    // justified where print set a line of it flush right (layout_fit's
    // `justify`): the held line may close its spaces as print's did
    set par(first-line-indent: 0pt, leading: 0.2em, justify: s.at("justify", default: false))
    // Body copy in this series hyphenates; display type never does. Without
    // this a two-line head breaks mid-word ("by Taylor Lu-/cas"), which the
    // printed series does not do anywhere.
    set text(hyphenate: false)
    let t = head-text(s, it.body)
    if s.align == "center" { align(center, t) } else { pad(left: s.at("dx", default: 0pt), t) }
  })
  if first { first-head.update(false) }
}

// Block quotations: indented both sides at body size, no rule and no italic.
// The insets are the volume's (36pt in volumes 1 and 2, 32.4pt after) unless
// the fitted layout gives a quotation its own.
#let quote-fit = state("quote-fit", none)
#show quote.where(block: true): it => context {
  let f = quote-fit.get()
  let left = if f != none { f.left } else { d.quote-indent }
  let right = if f != none { f.right } else { d.quote-indent }
  // ragged where the original sets its quotations ragged (layout_fit.py)
  let just = if f != none { f.at("justify", default: true) } else { true }
  block(above: 9.4pt, below: 9.4pt, {
    set par(first-line-indent: 0pt, leading: 2.2pt, spacing: 2.2pt, justify: just)
    pad(left: left, right: right, text(size: 11pt, it.body))
  })
}

// Lists: hanging indent with the marker clear of the text column, which is
// how the series sets its Discussion Questions and Recommended Activities.
// Measured: numbers 14.4pt in, bullets 14.4pt in volume 1, 18pt in volume 2
// and 23.4pt after; the text and its turn lines 32.4pt in (36pt for volume
// 2's bullets). The marker sits in a fixed box so the text column does not
// move with the width of a bullet or a two-figure number. A box sits its
// bottom edge on the baseline, so with these line metrics each is lowered
// by the text's 0.25em depth to sit on the line.
// The open circle Word sets a second-level bullet in (Wingdings at 7pt):
// measured, 5pt across on a 0.45pt stroke, sitting on the baseline 0.6pt
// past where the glyph begins. Drawn, as no body face carries it; the
// fitted layout (layout_fit.py) uses it where the original printed it.
#let ring = h(0.6pt) + box(baseline: -0.22pt, circle(radius: 2.27pt, stroke: 0.45pt + ink))
#let bullet-at = (ws1: (14.4pt, 32.4pt), ws2: (18pt, 36pt)).at(design-name, default: (23.4pt, 32.4pt))
#set list(indent: bullet-at.at(0), body-indent: 0pt, spacing: 2.2pt,
          marker: box(width: bullet-at.at(1) - bullet-at.at(0), baseline: 0.25em, [•]))
#set enum(indent: 14.4pt, body-indent: 0pt, spacing: 2.2pt, number-align: start + top,
          numbering: n => box(width: 18pt, baseline: 0.25em, [#n.]))
// The outer list of a nest stands 15.4pt clear of the text around it; a list
// nested in an item does not. Every list counts itself in and out of
// `list-depth`, whatever its depth, so the updates are the same in every
// layout and the depth is right from the second. Updating only where the
// depth read 0 made which updates there were depend on the depth, and a nest
// of lists took Typst a layout more per level to settle: with the held page
// break's own layout, more than the five Typst allows. Content measured off
// the page (a held table's, to scale it) reads the depth as 0, and its lists
// are taken for outer ones, as they always were.
#let list-depth = state("list-depth", 0)
#let outer-list(it) = {
  list-depth.update(n => n + 1)
  context if list-depth.get() <= 1 { block(above: 15.4pt, below: 15.4pt, it) } else { it }
  list-depth.update(n => n - 1)
}
#show list: outer-list
#show enum: outer-list

#set table(
  inset: 7pt,
  stroke: (top: 0.8pt + ink, bottom: 0.8pt + ink, left: 0pt, right: 0pt, x: 0pt, y: 0.4pt + rule-color),
)
#show table: it => {
  set text(size: 10pt)
  set par(first-line-indent: 0pt, leading: 0.3em, justify: false)
  v(0.4em)
  it
  v(0.4em)
}

// A figure's long description in an issue that prints none
// (filters/long-description.lua): set at 1pt with no ink and taking no
// room, so it is in the PDF's text and tags for a screen reader and
// nowhere on the page.
#let hidden-description(body) = place(top + left, block(width: 100%, {
  set text(size: 1pt, fill: rgb(0, 0, 0, 0))
  set par(first-line-indent: 0pt, leading: 0pt, spacing: 0pt)
  body
}))

// A caption standing apart from its table or picture: 10pt on 12pt, flush
// and justified, as the series sets every caption.
#let caption-para(body) = block(width: 100%, above: 13.2pt, below: 13.2pt, {
  set par(first-line-indent: 0pt, justify: true, leading: 2pt, spacing: 2pt)
  set text(size: 10pt, top-edge: 0.75em, bottom-edge: -0.25em)
  body
})

// A table held to the original's drawing of it (table_lock.py): the drawing,
// cropped from the printed PDF, is what shows, and is an artifact; the
// chapter's own table is set over it with no ink, so screen readers, search
// and copy get the real cells. Each region is one page's part of the table.
#let held-table(regions, body) = {
  // A callout print sets beside the text (the text wraps round it) takes
  // no room in the flow; the text's own held line breaks leave the room.
  // Its drawing goes on the page where this mark lands, where print has it
  // (the page foreground draws it); its tagged text stays here in reading
  // order, unseen, laid over the drawing, so selecting it, and reading the
  // page's geometry, find it where print has it rather than over the text.
  if regions.len() == 1 and regions.first().at("placed", default: false) {
    let r = regions.first()
    [#metadata(r)<held-placed>]
    context {
      let p = here().position()
      place(left, dx: r.x - p.x, dy: r.top - p.y, box(width: r.w, height: 0pt, {
        set text(fill: rgb(0, 0, 0, 0), size: 1pt, hyphenate: false)
        show image: it => hide(it)
        held-ink.update(true)
        body
        held-ink.update(false)
      }))
    }
    return
  }
  for (i, r) in regions.enumerate() {
    if i > 0 { colbreak() }
    // Under its caption (line_lock passes `capgap` only there): as far
    // under the caption's last baseline as print sets it. The caption's
    // line ends 2.5pt under its baseline and keeps 13.2pt below it.
    if i == 0 and "capgap" in r { v(r.capgap - 15.7pt) }
    // a region running past the foot of the text frame hangs there, as
    // printed; one ending at the foot hangs its last point, or rounding in
    // the fit above it (hundredths of a point) carries it to the next page
    let over = calc.max(0pt, r.at("foot", default: 0pt) - (648pt - d.bottom) + 1pt)
    block(width: 100%, height: r.h - over, above: 0pt, below: 0pt, breakable: false, {
      pdf.artifact(place(top + left, dx: r.x - d.left, image(r.src, width: r.w, height: r.h)))
      if i == 0 {
        // scaled to the drawing's box, so none of it spills onto the text
        // around the table
        place(top + left, dx: r.x - d.left, context {
          let t = block(width: r.w, {
            // unhyphenated: a word broken here reads as two in the text
            // a screen reader gets
            set text(fill: rgb(0, 0, 0, 0), size: 8pt, hyphenate: false)
            set table(stroke: none, fill: none, inset: 2pt)
            // a rule Pandoc draws under the header (table.hline()) is not
            // removed by a show rule, only by taking its stroke away; left,
            // it struck through the held drawing's second row
            set table.hline(stroke: none)
            set table.vline(stroke: none)
            set figure(gap: 0pt)
            show figure: it => it.body
            // a picture in a cell is in the drawing already: drawn again it
            // sat a few points off it; hidden, it keeps its room and its
            // alt text in the tags
            show image: it => hide(it)
            held-ink.update(true)
            body
            held-ink.update(false)
          })
          let f = calc.min(1, r.h / calc.max(measure(t).height, 1pt))
          scale(f * 100%, origin: top + left, reflow: true, t)
        })
      }
    })
  }
}

// figures-filter.lua has already numbered figures and prefixed the caption,
// so Typst's own numbering stays off or captions read "Figure 1: FIGURE 1."
#set figure(supplement: none, numbering: none, gap: 0pt)
// A picture with its caption beneath it, as the series sets it: the caption
// 10pt on 12pt, flush left and justified, under the picture. A table may run
// longer than the page has room for; held unbreakable, its last rows overran
// the foot of the page and printed over the text below. Pictures stay whole.
//
// The fitted layout (layout_fit.py) may move a picture across the measure
// to where the original has it (`dx` from the centred place), and let it hang
// past the foot of the text frame by `over`, as a picture at the foot of a
// printed page does: the block then takes that much less room than it draws.
// `cap` moves the caption from its 6pt under the picture to the original's
// distance, which the series varies from figure to figure.
#let figure-fit = state("figure-fit", none)
#show figure: it => context {
  let f = figure-fit.get()
  let dx = if f != none { f.at("dx", default: 0pt) } else { 0pt }
  let over = if f != none { f.at("over", default: 0pt) } else { 0pt }
  let cap = if f != none { f.at("cap", default: 0pt) } else { 0pt }
  block(breakable: it.kind == table, width: 100%, above: 13.2pt, below: 13.2pt, {
    set par(first-line-indent: 0pt, justify: false)
    align(center, move(dx: dx, it.body))
    if it.caption != none {
      v(6pt + cap)
      set par(justify: true, leading: 2pt, spacing: 2pt)
      set text(size: 10pt, top-edge: 0.75em, bottom-edge: -0.25em)
      align(left, it.caption.body)
    }
    if over > 0pt { v(-over) }
  })
  if f != none { figure-fit.update(none) }
}

// Footnotes run at 9pt on a 10.8pt baseline under a 72pt rule, which is where
// the series puts its CC licence note on the opening page.
// Measured: the 72pt rule sits 12pt above the first note's baseline in
// volumes 1 and 2 (10pt notes on 12pt) and 10.8pt above it after (9pt on
// 10.8pt); notes follow one another on the same leading.
// Typst sets the gap between entries after the rule as well, so the rule's
// block is that much shorter. The body may run to within 3.7pt of the rule:
// the closest a printed page comes is a last baseline 6.5pt above it.
// Each entry stands `note-foot` above whatever follows it, taken out of the
// gap, so the last one ends that far above the frame's foot and the notes'
// last baseline is the printed one.
#let note-gap = d.note-leading - d.note-size - d.note-foot
#set footnote.entry(
  separator: block(height: d.note-rule-gap - asc(d.note-size) - note-gap,
                   above: 0pt, below: 0pt, line(length: 72pt, stroke: 0.5pt + d.grey)),
  clearance: 3.7pt,
  gap: note-gap,
  indent: 0pt,
)
// The note's label as printed: "1." and a word space in volumes 5 and 7;
// the figure (or the licence note's asterisk) and an en space elsewhere.
#show footnote.entry: it => {
  set par(first-line-indent: 0pt, leading: d.note-leading - d.note-size, justify: true)
  set text(size: d.note-size)
  let loc = it.note.location()
  let label = numbering(it.note.numbering, ..counter(footnote).at(loc))
  // The opening page's note where the chapter's original set it
  // (`note-last` in `opener-fit`, its last baseline): standing further
  // above the frame's foot, or hanging below it, moves it and its rule.
  let foot = d.note-foot
  let last = opener-fit.at("note-last", default: none)
  if last != none and not teacher-part and counter(page).at(loc).first() == start-page-val {
    foot = (648pt - d.bottom) - desc(d.note-size) - last
  }
  // marked where it begins and ends, for a held page break (`frame-foot`)
  note-start
  pad(bottom: foot, block(above: 0pt, below: 0pt,
    if design-name in ("ws5", "ws7") and it.note.numbering != "*" {
      [#label. #it.note.body]
    } else {
      [#label#h(0.5em)#it.note.body]
    }))
  note-end
}

#show link: it => text(fill: ink, it)

// ---------- Chapter opening ----------

// Measured off each volume's opening pages (see the design notes at the top).
// The title is one paragraph hanging 13.5pt, 18pt in from the text edge, on
// 24pt baselines, its first baseline at `title-baseline`. From volume 3 on,
// the chapter number opens its first line: Minion at 20pt with its baseline
// 7pt above the title's (Lora at 18pt, 5pt above, in volume 7), followed by
// a word space of the title's.
#let number-size = d.at("number-size", default: 18pt)
#let number-raise = d.at("number-raise", default: 0pt)
#let number-box = box(
  baseline: desc(number-size) - number-raise,
  text(size: number-size, weight: 400, number-type: "lining", number-width: "proportional",
       font: number-font, chapter-number-content),
)
#let numbered = d.opener == "2020" and has-chapter-number
// Teacher Resources: the title at 14pt on 16.8pt baselines from baseline
// 68.7, flush left; the first head's baseline 23.4pt below its last line.
#if teacher-part {
  v(opener-fit.at("teacher-title", default: 68.7pt) - asc(14pt) - d.top)
  block(width: 100%, above: 0pt, below: 0pt, {
    set text(hyphenate: false, top-edge: 0.75em, bottom-edge: -0.25em)
    if design-name == "ws6" {
      // Volume 6 heads its teaching pages "Teacher Resources" alone, as a
      // centred head; the chapter's title is in the running head.
      align(center, head-text((face: d.head-face, size: 12pt, weight: 600, italic: false, sc: true),
                              [Teacher Resources]))
    } else {
      par(first-line-indent: 0pt, justify: false, leading: 2.8pt,
          text(font: title-font, size: 14pt, weight: 400,
               if d.opener == "2020" { smallcaps(title-content) } else { title-content }))
    }
  })
  v(23.4pt - desc(14pt) - asc(12pt) - 4.95pt)
} else {
// The first line is as tall as the raised number makes it.
let first-ascent = if numbered { calc.max(asc(18pt), number-raise + asc(number-size)) } else { asc(18pt) }
v(opener-fit.at("title", default: d.title-baseline) - first-ascent - d.top)
block(width: 100%, above: 0pt, below: 0pt, {
  set text(hyphenate: false, top-edge: 0.75em, bottom-edge: -0.25em)
  pad(left: 18pt, par(first-line-indent: 0pt, hanging-indent: 13.5pt, justify: false,
                      leading: 6pt, {
    if numbered { number-box }
    if d.opener == "2020" {
      text(font: title-font, size: 18pt, weight: 400, smallcaps((if numbered { [ ] }) + title-content))
    } else {
      text(font: title-font, size: 18pt, weight: 400, title-content)
    }
  }))
  $if(subtitle)$
  v(0.5em)
  pad(left: 31.5pt, text(font: title-font, size: 13pt, style: "italic", fill: ink-soft, [$subtitle$]))
  $endif$
})
}

// Byline. Pandoc's template language can join a list with a single separator,
// so its loop construct gives "A, B, C" but never "A, B, and C", which is
// what the series prints. The author tuple Python substitutes for the
// document metadata is reused here instead, so the serial "and" is built in
// Typst, where the length of the list is actually known.
//
// Do not write that loop construct literally in a comment: Pandoc does not
// know Typst comment syntax and expands the directive wherever it appears,
// which opens a block with no close and fails the render with nothing more
// useful than "unexpected end of input".
//
// One author substitutes as a bare string rather than a one-element array,
// which is valid for `document.author` but is not an array, so the type is
// normalised before anything indexes it.
#let author-raw = (GRAPHION_AUTHORS_PLACEHOLDER)
#let author-names = {
  let raw = if type(author-raw) == str { (author-raw,) } else { author-raw }
  raw.map(n => n.trim()).filter(n => n != "")
}
#let byline = if author-names.len() == 0 {
  []
} else if author-names.len() == 1 {
  author-names.at(0)
} else if author-names.len() == 2 {
  author-names.join(" and ")
} else {
  author-names.slice(0, -1).join(", ") + ", and " + author-names.last()
}

// The byline's baseline falls 41.4pt below the title's last (33.3pt in
// volumes 1 and 2), 22.5pt in from the text edge, set left. Back matter
// whose original prints its title alone has `byline: false` in `opener-fit`.
#if not teacher-part and opener-fit.at("byline", default: true) {
  v(opener-fit.at("byline-gap", default: if d.opener == "2020" { 41.4pt } else { 33.3pt })
    - desc(18pt) - asc(12pt))
  block(width: 100%, above: 0pt, below: 0pt, {
    set par(first-line-indent: 0pt, justify: false, leading: 3pt)
    pad(left: 22.5pt, text(size: 12pt, style: "italic", byline))
  })
}

// GRAPHION-LOCK-START (line_lock.py aligns the text below this line)
$if(abstract)$
// The Overview: its head 33.3pt below the byline (34.5pt in volume 7), the
// text from 24pt below that, then a centred rule 20.8pt under the text's
// last baseline (104.4pt long in volume 3, 142.4pt after). It is not an
// abstract page: the series never breaks between the Overview and the body.
// Volumes 1 and 2 print no Overview; a chapter there that carries one prints
// it as plain opening text.
#if d.opener == "2020" {
  v(opener-fit.at("overview-gap", default: d.overview-gap) - desc(12pt) - asc(d.overview-size))
  block(width: 100%, above: 0pt, below: 0pt,
    align(center, head-text((face: d.head-face, size: d.overview-size, weight: 600, italic: false, sc: true), [Overview])))
  v(24pt - desc(d.overview-size) - asc(11pt))
} else {
  v(27.6pt - desc(12pt) - asc(11pt))
}
#block(width: 100%, above: 0pt, below: 0pt, {
  set par(first-line-indent: 0pt, justify: true, leading: 2.2pt, spacing: 2.2pt)
  text(size: 11pt, [$abstract$])
})
#if d.opener == "2020" {
  v(d.rule-gap - desc(11pt))
  block(width: 100%, above: 0pt, below: 0pt,
    align(center, box(width: d.rule-width, if d.at("overview-hairlines", default: false) {
      // the second drawn in place: the pair takes no more room than one line
      line(length: 100%, stroke: 0.042pt + black)
      place(top + left, dy: 0.21pt, line(length: 100%, stroke: 0.042pt + black))
    } else {
      line(length: 100%, stroke: 0.5pt + d.grey)
    })))
  v(opener-fit.at("after-rule", default: d.after-rule) - asc(11pt))
} else {
  v(13.2pt - desc(11pt) - asc(11pt))
}
$else$
// No Overview: the body's first baseline falls 27.6pt below the byline's.
#if not teacher-part { v(27.6pt - desc(12pt) - asc(11pt)) }
$endif$

// Furniture starts with the body: the opening page keeps its folio in the
// footer and carries no running head or margin tab.
#body-started.update(true)

// ---------- Body ----------

$body$

$if(print-license)$
// Licence colophon. The series prints its terms as a footnote on the
// chapter's opening page, and ingest recovers that note from the published
// PDF, so most chapters carry their licence in the body already. Recovering
// it is not the same as guaranteeing it, though: a chapter whose note did
// not come through would otherwise be published stating no terms at all.
// conversion.should_print_license decides, and only sets `print-license`
// when the body says nothing, so no galley states its licence twice.
#block(width: 100%, above: 2.5em, below: 0pt, breakable: false, {
  set par(first-line-indent: 0pt, justify: false, leading: 0.25em)
  set text(hyphenate: false)
  line(length: 100%, stroke: 0.4pt + rule-color)
  v(0.7em)
  text(size: 8.5pt, fill: ink-soft, [$license$])
  $if(license-url)$
  linebreak()
  text(size: 8.5pt, fill: ink-soft, link("$license-url$")[$license-url$])
  $endif$
})
$endif$
