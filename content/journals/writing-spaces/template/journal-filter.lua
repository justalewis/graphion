-- LiCS Pandoc Lua filter.
--
-- Works in tandem with `--section-divs`. Pandoc auto-wraps each H1
-- section in `<section class="level1">`; this filter adds extra classes
-- and identifiers so the article.css selectors match the design:
--
--   * First H1 section gets class "opening" (retained for any per-journal
--     stylesheet that keys off it; the drop cap no longer needs it).
--   * Works Cited / References / Bibliography H1 gets:
--       - identifier "works-cited"
--       - class "references"
--
-- Drop cap: the first Para of the body proper carries the initial, whether
-- the body opens with prose or with a heading. Two output paths need it:
--   * Typst: the filter wraps the first character in a #dropcap[X] raw
--     inline. Pandoc's Typst writer does not propagate block classes, so
--     a `show` rule keyed on a class is not an option.
--   * HTML / EPUB: the filter wraps the first Para in a Div with class
--     "opening-para" so article.css can target `.opening-para > p::first-letter`
--     regardless of whether that paragraph sits before or inside a section.
--
-- Additional journal idioms (pull quotes, epigraphs, etc.) can be added
-- here as patterns surface.

local first_h1_seen = false

-- Convert ` | ` (space-pipe-space) tokens in an Inlines list into
-- LineBreak elements. This is the editorial convention for forcing a
-- line break in a title or heading — long titles like
-- "Facing What's Human: | From Dialogic Intertextuality | to Translingual Praxis"
-- get the breaks the editor specified rather than whatever Typst's
-- line-breaker decides on its own. Pandoc renders LineBreak natively
-- per format (Typst `\`, HTML `<br>`, JATS just collapses to space).
--
-- Pandoc tokenizes `## Foo | Bar` as [Str("Foo"), Space, Str("|"),
-- Space, Str("Bar")], so a pipe usually appears as its own Str node
-- bracketed by Space inlines. We drop the surrounding Spaces — one
-- by rewinding the output, one by skipping a Space whose immediate
-- predecessor in the output is a LineBreak — so the line doesn't
-- start or end with a stray space. We only inspect top-level Str
-- nodes; pipes nested inside Emph/Strong/Link are left alone.
local function split_pipes_to_linebreaks(inlines)
  local out = pandoc.Inlines({})
  for _, inl in ipairs(inlines) do
    if inl.t == "Space" and #out > 0 and out[#out].t == "LineBreak" then
      -- Drop the leading space that followed a forced break.
    elseif inl.t == "Str" and inl.text:find("|", 1, true) then
      local parts = {}
      local i = 1
      while true do
        local s, e = inl.text:find("|", i, true)
        if not s then
          table.insert(parts, inl.text:sub(i))
          break
        end
        table.insert(parts, inl.text:sub(i, s - 1))
        table.insert(parts, "|")
        i = e + 1
      end
      for _, p in ipairs(parts) do
        if p == "|" then
          while #out > 0 and out[#out].t == "Space" do
            out:remove(#out)
          end
          out:insert(pandoc.LineBreak())
        elseif p ~= "" then
          out:insert(pandoc.Str(p))
        end
      end
    else
      out:insert(inl)
    end
  end
  return out
end

local function is_references_heading(header)
  if header.classes and header.classes:includes("references") then
    return true
  end
  local txt = pandoc.utils.stringify(header):lower()
  -- "Work Cited" is how three chapters' print heads the list
  return txt:match("^works? cited") ~= nil
      or txt:match("^references") ~= nil
      or txt:match("^bibliography") ~= nil
end

local function _is_notes_text(header)
  local txt = pandoc.utils.stringify(header):lower()
  -- "Note" where a chapter has just the one
  return txt:match("^notes?%s*$") ~= nil or txt:match("^endnotes%s*$") ~= nil
end

-- Pipe-to-linebreak: split the inline content of every heading on
-- ` | ` tokens so editors can control where long headings wrap. The
-- transformation happens before the references/notes tagging below so
-- a `## Works Cited: | Primary Sources` would still get the
-- references treatment (we stringify before checking, which collapses
-- the LineBreak back to a space for the match).
function Header(el)
  el.content = split_pipes_to_linebreaks(el.content)
  -- Tag the references/works-cited heading regardless of source level.
  -- Some articles use `### Works Cited` (H3) — typed that way by an
  -- editor or by Claude per the style guide — others use `# Works Cited`
  -- (H1) depending on how the source DOCX styled it. We PROMOTE all of
  -- them to level 1 so they pick up the canonical section-heading
  -- treatment (Didot 13pt centered per the LiCS typography table),
  -- matching other section headings in the article body. Same for
  -- explicit Notes / Endnotes headings.
  if is_references_heading(el) then
    el.level = 1
    el.identifier = "works-cited"
    if not el.classes:includes("references") then
      table.insert(el.classes, "references")
    end
    return el
  end
  if _is_notes_text(el) then
    -- HTML and EPUB: Pandoc auto-emits a `<section id="footnotes">`
    -- with the actual numbered notes inside. The explicit `### Notes`
    -- heading from the markdown source would render as an empty
    -- orphan section right above it — visible to readers as a bare
    -- "Notes" line followed by a blank gap, then Pandoc's own `<hr>`
    -- and numbered list. Delete the orphan. The auto-generated
    -- section already gets a "Notes" label via the CSS rule
    -- `section.footnotes::before { content: "Notes"; ... }`.
    if FORMAT:match("^html") or FORMAT:match("^epub") then
      return {}
    end
    -- Typst (and any other format without Pandoc's auto-footnotes
    -- behavior): keep the heading. Our Pandoc() pass injects the
    -- collected note content under it.
    el.level = 1
    el.identifier = "notes-section"
    table.insert(el.classes, "notes")
    return el
  end
  if el.level == 1 then
    if not first_h1_seen then
      first_h1_seen = true
      table.insert(el.classes, "opening")
    end
    return el
  end
  return nil
end

-- Typst-only: wrap the first body Para in document order in #dropcap[...].
--
-- The rule is deliberately "first Para, wherever it sits" rather than
-- "first Para of the opening section." A body that opens with prose
-- above the first H1 — e.g., an introductory line the editor moved out
-- of the abstract — still gets its cap on that line, not on the first
-- paragraph that happens to follow a heading. Book reviews and short
-- articles with no H1s at all fall into the same rule for free.
--
-- The template's #dropcap takes the whole paragraph (it hands it to the
-- droplet package) so the text flows beside a two-line initial. Wrapping
-- only the first letter made the enlarged glyph inflate the first line's
-- height, leaving a visible gap between lines one and two.
local function inject_typst_dropcap(blocks)
  local function wrap_para(block)
    local first = nil
    for _, inline in ipairs(block.content) do
      if inline.t == "Str" and #inline.text > 0 then
        first = inline.text:sub(1, 1)
        break
      elseif inline.t ~= "Space" then
        return false
      end
    end
    -- Only ever cap a letter or digit; a paragraph opening with a quotation
    -- mark, bracket, or formatting is left as ordinary text.
    if not first or not first:match("[%w]") then return false end
    block.content:insert(1, pandoc.RawInline("typst", "#dropcap["))
    block.content:insert(pandoc.RawInline("typst", "]"))
    return true
  end

  for i, block in ipairs(blocks) do
    if block.t == "Para" then
      -- Typst indents a paragraph only when it follows another paragraph,
      -- and the drop-cap block is not one, so the paragraph after it would
      -- start flush left. Give it the body indent explicitly.
      if wrap_para(block) and blocks[i + 1] and blocks[i + 1].t == "Para" then
        blocks[i + 1].content:insert(1, pandoc.RawInline("typst", "#h(14.4pt)"))
      end
      break
    end
  end

  return blocks
end

-- HTML / EPUB: wrap the first body Para in a Div with class
-- "opening-para" so article.css can attach the drop cap by class rather
-- than by structural position. Same "first Para, wherever it sits"
-- rule as the Typst path above.
local function wrap_html_opening_para(blocks)
  for i, block in ipairs(blocks) do
    if block.t == "Para" then
      blocks[i] = pandoc.Div({block}, pandoc.Attr("", {"opening-para"}))
      break
    end
  end
  return blocks
end

-- Typst-only: after the Works Cited heading, inject a #set par(...) raw
-- block that turns OFF the global first-line indent and turns ON a
-- hanging indent. This is the standard hanging-indent treatment for
-- bibliography entries (first line at the margin; subsequent lines
-- indented). HTML output handles the same effect via CSS on
-- section.references; Typst needs an explicit setting because the
-- references heading doesn't carry classes through to the body.
local function is_notes_heading(header)
  local txt = pandoc.utils.stringify(header):lower()
  -- "Note" where a chapter has just the one
  return txt:match("^notes?%s*$") ~= nil or txt:match("^endnotes%s*$") ~= nil
end

-- Opening raw blocks for the two end sections. Each opens a Typst content
-- block and applies its paragraph settings *inside* it.
--
-- The previous version emitted a bare `#set par(...)` after the heading and
-- relied on it reaching the entries that followed. It never reached the
-- first one: entry 1 rendered with the body's first-line indent while every
-- later entry hung correctly. Scoping the settings inside a block that
-- physically contains the entries removes the ordering question.
--
-- `breakable: true` is deliberate; a bibliography must still flow across
-- pages. `hyphenate: true` is re-enabled here only. The body disables
-- hyphenation house-wide, but justified hanging-indent entries carrying
-- long URLs open up unreadable word gaps without it.
-- Both end sections hang to the same measure, stated absolutely rather than in
-- em. Notes set 9.5pt against the references' 10pt, so equal em values would
-- have produced visibly different indents; the two sections sit one after the
-- other and any difference reads as a mistake.
-- Measured off the printed series: entries at 10pt on 12pt baselines,
-- turn lines hanging 13.5pt, justified.
local HANGING_INDENT = "13.5pt"

local REFERENCES_OPEN = table.concat({
  "#block(width: 100%, breakable: true)[",
  "#set par(first-line-indent: 0pt, hanging-indent: " .. HANGING_INDENT .. ", justify: true, leading: 2pt, spacing: 2pt)",
  "#set text(size: 10pt, hyphenate: true)",
}, "\n")

local NOTES_OPEN = table.concat({
  "#block(width: 100%, breakable: true)[",
  "#set par(first-line-indent: 0pt, hanging-indent: " .. HANGING_INDENT .. ", leading: 2pt, spacing: 2pt, justify: true)",
  "#set text(size: 10pt, hyphenate: true)",
}, "\n")

local BLOCK_CLOSE = "]"

local function inject_typst_hanging_indent(blocks, is_review)
  -- (a) Wrap the entries under any references-style or Notes heading in a
  -- block carrying that section's paragraph settings. The heading itself
  -- stays outside the block so it keeps the normal heading style.
  -- (b) Start both sections on their own page, per the LiCS print
  -- convention for full articles. Book reviews (is_review) skip that
  -- forced break: a review's body + Works Cited are typically short
  -- enough to share a page, and forcing a new page pushed the review's
  -- short body onto a mostly empty page 1 with Works Cited alone on
  -- page 2. Natural pagination still splits them cleanly when the
  -- review is long enough to warrant it.
  -- Headings are matched at any level: some articles label Works Cited
  -- as H1, others as H3, depending on the DOCX styling.
  local out = {}
  local i, n = 1, #blocks
  while i <= n do
    local block = blocks[i]
    local opener = nil
    if block.t == "Header" and is_references_heading(block) then
      opener = REFERENCES_OPEN
    elseif block.t == "Header" and is_notes_heading(block) then
      opener = NOTES_OPEN
    end

    if opener then
      -- Writing Spaces runs its end matter on from the text: no forced page.
      table.insert(out, block)
      table.insert(out, pandoc.RawBlock("typst", opener))
      i = i + 1
      -- Everything up to the next heading belongs to this section.
      while i <= n and blocks[i].t ~= "Header" do
        table.insert(out, blocks[i])
        i = i + 1
      end
      table.insert(out, pandoc.RawBlock("typst", BLOCK_CLOSE))
    else
      table.insert(out, block)
      i = i + 1
    end
  end
  return out
end

-- Typst-only: convert footnotes to endnotes.
--
-- Pandoc's Typst writer emits each `[^N]` reference as a `#footnote[...]`
-- call, which Typst places at the bottom of the page where the reference
-- appears. That's standard book typography but most journal articles
-- (including LiCS) prefer an end-of-article "Notes" section. We replace
-- each Pandoc `Note` AST node with a numbered superscript marker, hold
-- the note content aside, then append a "Notes" H1 plus a numbered list
-- of contents at the document end.
local collected_notes = {}

local function has_explicit_notes_heading(blocks)
  -- Detect whether the document already has a "Notes" / "Endnotes"
  -- heading at any level. If so, our auto-injected one would be a
  -- duplicate. (Common when an editor — or Claude via Stylize — has
  -- added an explicit ### Notes section to the markdown.)
  for _, block in ipairs(blocks) do
    if block.t == "Header" then
      local txt = pandoc.utils.stringify(block):lower()
      if txt:match("^notes?%s*$") or txt:match("^endnotes%s*$") then
        return true
      end
    end
  end
  return false
end

local function typst_of(blocks)
  local out = pandoc.write(pandoc.Pandoc(blocks), "typst")
  return (out:gsub("%s+$", ""))
end

local function is_licence_note(content)
  local txt = pandoc.utils.stringify(content)
  return txt:match("^%s*This work is licen[cs]ed") ~= nil
end

-- Volumes 1 to 4 mark the licence note with an asterisk, outside the
-- numbered sequence; volumes 5 to 7 number it 1 like any other note.
local ASTERISK_DESIGNS = { ws1 = true, ws2 = true, ws3 = true, ws4 = true }

local function mark_licence_note(doc)
  local design = doc.meta.design and pandoc.utils.stringify(doc.meta.design) or ""
  if not ASTERISK_DESIGNS[design] then return doc end
  return doc:walk({
    Note = function(el)
      if is_licence_note(el.content) then
        return pandoc.RawInline("typst",
          '#footnote(numbering: "*")[' .. typst_of(el.content) .. ']'
          .. "#counter(footnote).update(n => n - 1)")
      end
    end,
  })
end

local function collect_typst_endnotes(doc)
  -- The series sets notes at the foot of the page. Only a chapter that
  -- printed its own Notes section gathers them there, and its licence note
  -- still foots the opening page.
  if not has_explicit_notes_heading(doc.blocks) then
    return doc
  end
  -- First pass: walk and rewrite Note inlines.
  local idx = 0
  doc = doc:walk({
    Note = function(el)
      if is_licence_note(el.content) then return nil end
      idx = idx + 1
      table.insert(collected_notes, el.content)
      -- Emit a Typst-native superscript so the marker matches the
      -- numbered list at the end. RawInline keeps the rendered form
      -- under our control rather than relying on Pandoc's default
      -- Superscript styling.
      return pandoc.RawInline("typst", "#super[" .. tostring(idx) .. "]")
    end,
  })

  -- Helper: build the list of blocks that emit the endnote content
  -- (numbered superscript marker + content for each note). We do NOT
  -- emit a #set par here when injecting after an explicit Notes
  -- heading — inject_typst_hanging_indent runs later in the same
  -- Pandoc(doc) pass and emits the right par/text settings right
  -- after the explicit Notes heading, so this helper would just
  -- duplicate them.
  local function emit_notes_blocks()
    local blocks = {}
    for i, content in ipairs(collected_notes) do
      local first = content[1]
      if first and first.t == "Para" then
        local inlines = pandoc.Inlines({})
        inlines:insert(pandoc.Superscript(pandoc.Str(tostring(i))))
        inlines:insert(pandoc.Space())
        for _, inl in ipairs(first.content) do inlines:insert(inl) end
        table.insert(blocks, pandoc.Para(inlines))
        for j = 2, #content do
          table.insert(blocks, content[j])
        end
      else
        for _, b in ipairs(content) do
          table.insert(blocks, b)
        end
      end
    end
    return blocks
  end

  if #collected_notes > 0 and has_explicit_notes_heading(doc.blocks) then
    -- Article has an explicit `### Notes` heading (Claude typically
    -- adds this during stylize). The heading is already in the right
    -- place; we just need to inject the stashed note content right
    -- after it. Pandoc consumed the original `[^N]:` definitions when
    -- parsing the markdown, so the heading was left orphan — that's
    -- why earlier renders showed "Notes" with nothing under it.
    local new_blocks = {}
    for _, block in ipairs(doc.blocks) do
      table.insert(new_blocks, block)
      if block.t == "Header" then
        local txt = pandoc.utils.stringify(block):lower()
        if txt:match("^notes?%s*$") or txt:match("^endnotes%s*$") then
          for _, b in ipairs(emit_notes_blocks()) do
            table.insert(new_blocks, b)
          end
        end
      end
    end
    doc.blocks = pandoc.Blocks(new_blocks)
    return doc
  end

  if #collected_notes > 0 then
    -- No explicit Notes heading — append one (LiCS print convention).
    -- The page break before it and the paragraph settings for the notes
    -- themselves are applied by inject_typst_hanging_indent, which runs
    -- after this and treats an appended Notes heading exactly like an
    -- authored one. Inserting them here as well produced a doubled page
    -- break and a stray `set` inside the wrapper.
    local notes_header = pandoc.Header(
      1,
      pandoc.Inlines({ pandoc.Str("Notes") }),
      pandoc.Attr("notes-section", { "notes-endnotes" })
    )
    -- Notes come before Works Cited (LiCS Checklist C, order of
    -- elements), so the section goes in ahead of the references heading
    -- when there is one, and at the end otherwise.
    local notes_blocks = { notes_header }
    for i, content in ipairs(collected_notes) do
      -- Content from `Note` is a list of Blocks; flatten the first
      -- block's inlines into a single paragraph prefixed with the
      -- numbered marker. Multi-paragraph notes are rare; if present,
      -- the trailing paragraphs come after.
      local first = content[1]
      local first_inlines = pandoc.Inlines({})
      if first and first.t == "Para" then
        first_inlines:insert(pandoc.Superscript(pandoc.Str(tostring(i))))
        first_inlines:insert(pandoc.Space())
        for _, inl in ipairs(first.content) do
          first_inlines:insert(inl)
        end
        table.insert(notes_blocks, pandoc.Para(first_inlines))
        -- Any additional paragraphs in the note.
        for j = 2, #content do
          table.insert(notes_blocks, content[j])
        end
      else
        -- Fallback: treat the whole content as separate blocks.
        for _, b in ipairs(content) do
          table.insert(notes_blocks, b)
        end
      end
    end
    local at = #doc.blocks + 1
    for k, block in ipairs(doc.blocks) do
      if block.t == "Header" and is_references_heading(block) then
        at = k
        break
      end
    end
    for k, b in ipairs(notes_blocks) do
      doc.blocks:insert(at + k - 1, b)
    end
  end
  return doc
end

-- Typst-only: adapt tables to the 6x9 book trim based on column count.
--
-- 6x9 with 0.75-inch side margins leaves only ~4.5 inches for content,
-- which is plenty for 2-3 column tables but cramped for 4+ column data
-- charts (each column gets ~1 inch — too narrow for prose cells). We
-- handle the two regimes differently:
--
--   * 4+ columns: wrap the table's #figure in `#page(flipped: true)`
--     so it gets its own landscape (9x6) page. That gives ~7.5 inches
--     of horizontal space — readable.
--   * 2-3 columns: leave on the portrait page but reduce the font size
--     to 8pt so column content fits without aggressive wrapping.
--   * 1 column: untouched (these are callout-boxes already styled as
--     blockquotes via the earlier cleanup pass).
local function adapt_typst_tables(blocks)
  local out = {}
  for _, block in ipairs(blocks) do
    if block.t == "Table" then
      local ncols = #block.colspecs
      if ncols >= 4 then
        table.insert(out, pandoc.RawBlock(
          "typst",
          "#page(flipped: true)[\n#set text(size: 9pt)"
        ))
        table.insert(out, block)
        table.insert(out, pandoc.RawBlock("typst", "]"))
      elseif ncols >= 2 then
        table.insert(out, pandoc.RawBlock(
          "typst",
          "#block[\n#set text(size: 8pt)"
        ))
        table.insert(out, block)
        table.insert(out, pandoc.RawBlock("typst", "]"))
      else
        table.insert(out, block)
      end
    elseif block.t == "Div" then
      -- Recurse into Divs so tables nested inside them also get
      -- adapted. Pandoc-emitted figures wrap the table in a Div.
      block.content = adapt_typst_tables(block.content)
      table.insert(out, block)
    else
      table.insert(out, block)
    end
  end
  return out
end

-- Apply the pipe-to-linebreak convention to title and subtitle in the
-- document metadata, so editors can write
--   title: "Facing What's Human: | From Dialogic Intertextuality | to Translingual Praxis"
-- in YAML and get a three-line title on the title page. Pandoc parses
-- title/subtitle as MetaInlines, which can hold LineBreak nodes; the
-- Typst writer renders them as `\`, the HTML writer as `<br>`.
local function split_pipes_in_meta(meta)
  for _, key in ipairs({ "title", "subtitle" }) do
    if meta[key] and meta[key].t == "MetaInlines" then
      meta[key] = pandoc.MetaInlines(split_pipes_to_linebreaks(meta[key]))
    end
  end
  return meta
end

-- A Works Cited entry that ends in its publication year ("…Press, 2005.")
-- can leave the year alone on the entry's last line. Bind the year to the
-- word before it with a no-break space.
local NBSP = "\u{00A0}"

local function bind_final_year(para)
  local c = para.content
  local n = #c
  if n >= 3 and c[n].t == "Str" and c[n].text:match("^%d%d%d%d%a?%.$")
      and c[n - 1].t == "Space" then
    c[n - 1] = pandoc.Str(NBSP)
  end
end

local function bind_years_in_references(blocks)
  local in_refs = false
  for _, block in ipairs(blocks) do
    if block.t == "Header" then
      in_refs = is_references_heading(block)
    elseif in_refs and block.t == "Para" then
      bind_final_year(block)
    end
  end
end

-- Long links break only after a slash or before a period. Typst gets each
-- run between break points as an unbreakable box, joined by zero-width
-- spaces; HTML gets <wbr> at the same points. A run longer than the
-- measure can carry (a slug like "nashua-german-american-returns-home-…"
-- or "Revolutionary_Scholarship_by_Any_…") may also break after a hyphen
-- or underscore, and a run with neither is split at MAX_RUN characters,
-- or it would run off the page.
local LONG_RUN = 20
local MAX_RUN = 30

local function url_segments(url)
  local segs, cur = {}, ""
  for ch in url:gmatch(utf8.charpattern) do
    if ch == "." and cur ~= "" then
      table.insert(segs, cur)
      cur = ch
    else
      cur = cur .. ch
      if ch == "/" or ((ch == "-" or ch == "_") and #cur > LONG_RUN)
          or #cur >= MAX_RUN then
        table.insert(segs, cur)
        cur = ""
      end
    end
  end
  if cur ~= "" then table.insert(segs, cur) end
  return segs
end

local function typst_string(s)
  return '"' .. s:gsub("\\", "\\\\"):gsub('"', '\\"') .. '"'
end

local function html_escape(s)
  return (s:gsub("&", "&amp;"):gsub("<", "&lt;"):gsub(">", "&gt;"))
end

local function is_url_text(s)
  return s:match("^https?://") or s:match("^www%.") or s:match("^doi%.org/")
end

local function breakable_url(text)
  local parts = {}
  if FORMAT == "typst" then
    for _, seg in ipairs(url_segments(text)) do
      -- baseline: a box sits its bottom on the baseline; lowering it by the
      -- text's depth keeps the URL on the line instead of 2.5pt above it.
      table.insert(parts, "#box(baseline: 0.25em, " .. typst_string(seg) .. ")")
    end
    return pandoc.RawInline("typst", table.concat(parts, "#sym.zws"))
  end
  for _, seg in ipairs(url_segments(text)) do
    table.insert(parts, html_escape(seg))
  end
  return pandoc.RawInline("html", table.concat(parts, "<wbr>"))
end

local url_filter = {
  Link = function(el)
    if #el.content == 1 and el.content[1].t == "Str" and is_url_text(el.content[1].text) then
      el.content = { breakable_url(el.content[1].text) }
      return el
    end
  end,
  Str = function(el)
    -- A URL typed as plain text ("www.gao.gov/assets/…") rather than a link.
    if #el.text > 20 and is_url_text(el.text) then
      local url, tail = el.text:match("^(.-)([%.,;:]?)$")
      local out = { breakable_url(url) }
      if tail ~= "" then table.insert(out, pandoc.Str(tail)) end
      return out
    end
  end,
}

-- A run the printed book sets in colour (`colour-filter.lua`, beside this
-- file, so the EPUB render can run it without the rest of this filter).
local colour_filter = dofile(pandoc.path.join({
  pandoc.path.directory(PANDOC_SCRIPT_FILE), "colour-filter.lua"}))[1]

-- The template's title block carries the document's only <h1>. Body heads
-- arrive from the Markdown at level 1, and the references head is promoted
-- to level 1 above, so without this a chapter ships a dozen competing h1s
-- and no single document heading. A heading outline is the main thing a
-- screen reader navigates a long chapter by, and the HTML5 outline algorithm
-- that would have made nested h1s equivalent was never implemented by any
-- browser or assistive technology. Demote one level for the tagged formats;
-- Typst builds its own structure and is left alone.
-- The series prints "A, B, C, and D". Pandoc's template language joins a
-- list with one separator, so a loop there gives "A, B, C" and can never
-- add the serial "and". Build the byline here, where the length of the list
-- is known. The Typst template does the same thing in Typst for the same
-- reason; neither can be done in the template language itself.
local function format_byline(authors)
  if not authors then return nil end
  local names = {}
  for _, a in ipairs(authors) do
    local name = a.name and pandoc.utils.stringify(a.name)
                 or pandoc.utils.stringify(a)
    name = name:gsub("^%s+", ""):gsub("%s+$", "")
    if name ~= "" then names[#names + 1] = name end
  end
  if #names == 0 then return nil end
  if #names == 1 then return names[1] end
  if #names == 2 then return names[1] .. " and " .. names[2] end
  return table.concat(names, ", ", 1, #names - 1) .. ", and " .. names[#names]
end

local function demote_headings(blocks)
  return pandoc.walk_block(pandoc.Div(blocks), {
    Header = function(h)
      h.level = math.min(h.level + 1, 6)
      return h
    end,
  }).content
end

local EM_DASH = "—"

local function typst_epigraphs(blocks)
  return pandoc.walk_block(pandoc.Div(blocks), {
    Div = function(el)
      if not el.classes:includes("epigraph") then return nil end
      local body, source = {}, nil
      for i, b in ipairs(el.content) do
        local txt = pandoc.utils.stringify(b)
        if i == #el.content and i > 1
            and (txt:find("^%s*" .. EM_DASH) or txt:match("^%s*%-%-%-")) then
          source = b
        else
          table.insert(body, b)
        end
      end
      local args = {}
      if el.attributes["align"] == "center" then table.insert(args, "centered: true") end
      if el.attributes["source-gap"] then
        table.insert(args, "source-gap: " .. el.attributes["source-gap"])
      end
      if source then table.insert(args, "source: [" .. typst_of({ source }) .. "]") end
      return pandoc.RawBlock("typst",
        "#epigraph(" .. table.concat(args, ", ") .. ")[" .. typst_of(body) .. "]")
    end,
  }).content
end

-- A boxed tip (::: {.tip}), as Technical Writing Spaces prints "Useful
-- tip:" boxes. Written as a call with its body in parentheses, so
-- table_lock.py finds it the way it finds a table and holds it to the
-- print's drawing.
local function typst_tips(blocks)
  return pandoc.walk_block(pandoc.Div(blocks), {
    Div = function(el)
      local kind = el.classes:includes("tip") and "tip"
        or el.classes:includes("callout") and "callout" or nil
      if not kind then return nil end
      -- a callout (a comment on a sample text) says so; a tip is the default
      local open = kind == "tip" and "#tip-box([" or '#tip-box(kind: "callout", ['
      return pandoc.RawBlock("typst", open .. typst_of(el.content) .. "])\n")
    end,
  }).content
end

-- An image set with its caption beneath it, as ingest writes it: the image,
-- a hard line break, then "Figure 3. ..." in the same paragraph. Typst gets
-- a figure with that caption, so the caption is set as the series sets it
-- (10pt, flush) and tagged as the figure's caption rather than as body text.
local function typst_captioned_images(blocks)
  local out = pandoc.List()
  for _, b in ipairs(blocks) do
    local c = b.t == "Para" and b.content or nil
    local ok = c and #c >= 3 and c[1].t == "Image"
    local brk
    if ok then
      brk = 2
      while c[brk] and (c[brk].t == "Space" or c[brk].t == "SoftBreak") do brk = brk + 1 end
      ok = c[brk] and c[brk].t == "LineBreak" and c[brk + 1] ~= nil
    end
    if ok then
      local caption = pandoc.List()
      for k = brk + 1, #c do caption:insert(c[k]) end
      while caption[1] and (caption[1].t == "Space" or caption[1].t == "SoftBreak") do
        caption:remove(1)
      end
      out:insert(pandoc.Figure({ pandoc.Plain({ c[1] }) },
        { long = { pandoc.Plain(caption) } }))
    else
      out:insert(b)
    end
  end
  return out
end

-- Typst indents a paragraph only when it follows another paragraph. The
-- series indents every body paragraph but the first after a head, so a
-- paragraph after a list, a quotation, a figure or a table takes the indent
-- explicitly. (line_lock's fitted layout corrects any the original sets
-- otherwise.)
local INDENT_AFTER = { BulletList = true, OrderedList = true, BlockQuote = true,
                       Figure = true, Table = true, DefinitionList = true }
local function is_caption_para(b)
  return b and b.t == "Para" and b.content[1] and b.content[1].t == "RawInline"
    and b.content[1].text == "#caption-para["
end
local function typst_indent_after_blocks(blocks)
  for i = 2, #blocks do
    if blocks[i].t == "Para" and not is_caption_para(blocks[i])
        and (INDENT_AFTER[blocks[i - 1].t] or is_caption_para(blocks[i - 1])
             or (blocks[i - 1].t == "Div" and (blocks[i - 1].classes:includes("tip")
                                                or blocks[i - 1].classes:includes("callout")))) then
      blocks[i].content:insert(1, pandoc.RawInline("typst", "#h(14.4pt)"))
    end
  end
  return blocks
end

-- A caption set apart from its picture or table ("Table 2. Transition words
-- and their functions.") is printed at 10pt, flush, like the captions under
-- pictures; it is a paragraph of its own in the source.
local function typst_caption_paras(blocks)
  for i, b in ipairs(blocks) do
    if b.t == "Para" then
      local txt = pandoc.utils.stringify(b)
      -- beside a table, a figure, or a box held to print's drawing
      local function held(x)
        return x and (x.t == "Table" or x.t == "Figure"
          or (x.t == "Div" and (x.classes:includes("tip") or x.classes:includes("callout"))))
      end
      local near = held(blocks[i - 1]) or held(blocks[i + 1])
      -- APA's form, "Table 1" with the title after it (on the next line in
      -- print) and no stop, is a caption only beside its table or figure
      if #txt < 400 and (txt:match("^Figure %d+[%.:]") or txt:match("^Table %d+[%.:]")
          or txt:match("^Figures %d+ and %d+[%.:]") or txt:match("^Tables %d+ and %d+[%.:]")
          or (near and (txt:match("^Table %d+$") or txt:match("^Figure %d+$")))
          or txt:match("^Image %d+[%.:]") or (near and txt:match("^Fig%. %d+"))
          or (near and (txt:match("^Table %d+%s") or txt:match("^Figure %d+%s")))) then
        -- a caption takes no body indent
        if b.content[1] and b.content[1].t == "RawInline" and b.content[1].text:match("^#h%(") then
          b.content:remove(1)
        end
        b.content:insert(1, pandoc.RawInline("typst", "#caption-para["))
        b.content:insert(pandoc.RawInline("typst", "]"))
      end
    end
  end
  return blocks
end

local DROP_CAP_DESIGNS = { ws3 = true, ws4 = true, ws5 = true, ws6 = true, ws7 = true }

function Pandoc(doc)
  doc.meta = split_pipes_in_meta(doc.meta)
  local kind_str = doc.meta.kind and pandoc.utils.stringify(doc.meta.kind) or ""
  local is_review = kind_str:lower() == "review"
  bind_years_in_references(doc.blocks)
  if FORMAT == "typst" or FORMAT:match("^html") then
    -- Only the body. The URL filter inserts soft break points into long
    -- URLs so a Works Cited entry cannot run off the measure, and walking
    -- the whole document applies that to metadata too: it put <wbr> tags
    -- through the licence URL, which then arrived broken in an href.
    doc.blocks = pandoc.walk_block(pandoc.Div(doc.blocks), url_filter).content
  end
  if FORMAT == "typst" or FORMAT:match("^html") or FORMAT:match("^epub") then
    doc.blocks = pandoc.walk_block(pandoc.Div(doc.blocks), colour_filter).content
  end
  -- Which half of a split chapter this render is. A dropped initial opens a
  -- chapter; the teacher material behind it is a separate document that the
  -- printed series sets plainly, with no cap.
  local part = doc.meta["graphion-part"]
      and pandoc.utils.stringify(doc.meta["graphion-part"]) or "chapter"
  if FORMAT == "typst" then
    local design = doc.meta.design and pandoc.utils.stringify(doc.meta.design) or ""
    doc = mark_licence_note(doc)
    doc = collect_typst_endnotes(doc)
    doc.blocks = typst_captioned_images(doc.blocks)
    -- Volumes 1 and 2 print no drop cap.
    if part ~= "teacher" and (design == "" or DROP_CAP_DESIGNS[design]) then
      doc.blocks = inject_typst_dropcap(doc.blocks)
    end
    doc.blocks = inject_typst_hanging_indent(doc.blocks, is_review)
    doc.blocks = typst_caption_paras(doc.blocks)
    doc.blocks = typst_indent_after_blocks(doc.blocks)
    doc.blocks = typst_epigraphs(doc.blocks)
    doc.blocks = typst_tips(doc.blocks)
    -- A body that opens with a head sets it on the opener's spacing.
    if doc.blocks[1] and doc.blocks[1].t == "Header" then
      doc.blocks:insert(1, pandoc.RawBlock("typst", "#first-head.update(true)"))
    end
    -- Tables stay on the page, upright, as the series prints them; the
    -- landscape and 8pt treatment adapt_typst_tables gives LiCS is not
    -- this series' design.
  elseif FORMAT:match("^html") or FORMAT:match("^epub") then
    if part ~= "teacher" then
      doc.blocks = wrap_html_opening_para(doc.blocks)
    end
    doc.blocks = demote_headings(doc.blocks)
    -- A meta description has to be plain text. Pandoc renders the abstract
    -- to HTML, so dropping it into an attribute puts markup where markup
    -- cannot go, and repeats every id inside it: the chapter's licence
    -- footnote reference ended up declared twice in one document, which
    -- breaks the back link and makes the page invalid. Flatten it here and
    -- let the template use this instead.
    if doc.meta.abstract and not doc.meta.description then
      -- Collapse the wrapping the YAML scalar carries, or the attribute
      -- arrives with line breaks inside it.
      local flat = pandoc.utils.stringify(doc.meta.abstract)
      flat = flat:gsub("%s+", " "):gsub("^%s+", ""):gsub("%s+$", "")
      doc.meta.description = pandoc.MetaString(flat)
    end
    if not doc.meta.byline then
      local byline = format_byline(doc.meta.author)
      if byline then doc.meta.byline = pandoc.MetaString(byline) end
    end
  end
  return doc
end
