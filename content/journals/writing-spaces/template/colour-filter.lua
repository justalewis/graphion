-- A run the printed book sets in colour, for any writer: Typst fills it,
-- HTML and EPUB get an inline style. Its own file because the EPUB render
-- takes no journal filter (that one also demotes headings and wraps the
-- opening paragraph, which would re-cut every EPUB's chapters) and Pandoc
-- writes a bare `color` attribute through to EPUB's XHTML, where epubcheck
-- rejects it. `journal-filter.lua` loads this file and walks the body with
-- it; the EPUB render runs it on its own.

-- A run the printed book sets in colour: `[text]{color="#3474ba" cmyk="81 52
-- 0 0"}`, written by idml_styles.py from the book's InDesign layout (the
-- URLs of a reference list, a link in a caption). Typst fills the glyphs with
-- the layout's own process colour where it has one, so the PDF carries what
-- print does; HTML gets the sRGB. The span's text is untouched, so a screen
-- reader reads it as before; the colour only repeats what the text says.
local function typst_fill(attrs)
  local cmyk = attrs.cmyk
  if cmyk then
    local c, m, y, k = cmyk:match("^([%d.]+) ([%d.]+) ([%d.]+) ([%d.]+)$")
    if c then return string.format("cmyk(%s%%, %s%%, %s%%, %s%%)", c, m, y, k) end
  end
  local hex = attrs.color
  if hex and hex:match("^#%x%x%x%x%x%x$") then return 'rgb("' .. hex .. '")' end
end

-- WCAG 2's contrast ratio of an sRGB colour against white paper.
local function contrast_on_white(r, g, b)
  local function lin(v)
    v = v / 255
    if v <= 0.03928 then return v / 12.92 end
    return ((v + 0.055) / 1.055) ^ 2.4
  end
  return 1.05 / (0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b) + 0.05)
end

-- Print sets some text in a colour too faint to read on white: volume 5's
-- Miller marks a revision's insertions in orange (#e36c0a, 3.3:1) and its
-- comments in teal (#31849b, 4.3:1). Accessibility comes first: the colour is
-- kept, hue and all, and darkened only as far as WCAG's 4.5:1 for body text.
-- (The underline and strike-through print draws with it stay, so the colour
-- is never the only sign.) Returns the colour to use and whether it changed.
local function readable(hex)
  local r, g, b = tonumber(hex:sub(2, 3), 16), tonumber(hex:sub(4, 5), 16), tonumber(hex:sub(6, 7), 16)
  if contrast_on_white(r, g, b) >= 4.5 then return hex, false end
  for step = 99, 0, -1 do
    local f = step / 100
    local rr, gg, bb = math.floor(r * f + 0.5), math.floor(g * f + 0.5), math.floor(b * f + 0.5)
    if contrast_on_white(rr, gg, bb) >= 4.55 then
      return string.format("#%02x%02x%02x", rr, gg, bb), true
    end
  end
  return "#000000", true
end

local colour_filter = {
  Span = function(el)
    if not el.attributes.color then return nil end
    if el.attributes.color:match("^#%x%x%x%x%x%x$") then
      local hex, darker = readable(el.attributes.color)
      if darker then
        el.attributes.color = hex
        el.attributes.cmyk = nil      -- the process colour was the faint one
      end
    end
    local fill = typst_fill(el.attributes)
    if not fill then return nil end
    if FORMAT == "typst" then
      local out = { pandoc.RawInline("typst", "#text(fill: " .. fill .. ")[") }
      for _, x in ipairs(el.content) do table.insert(out, x) end
      table.insert(out, pandoc.RawInline("typst", "]"))
      return out
    end
    el.attributes.style = "color: " .. el.attributes.color
    el.attributes.color = nil
    el.attributes.cmyk = nil
    return el
  end,
}

return { colour_filter }
