

def test_inside_rules_drops_a_line_below_a_ruled_table():
    """A line of the paragraph after a table, its common words matched to
    the table's, is not the table's: print's rules end above it."""
    import table_lock as tl

    class W:
        def __init__(self, x0, top):
            self.x0, self.x1, self.top, self.bottom = x0, x0 + 30, top, top + 11

    table = [W(60 + 40 * (k % 7), 215 + 8 * (k // 7)) for k in range(140)]
    after = [W(60 + 40 * k, 397) for k in range(7)]
    rules = [(58.5, 210.0, 113.8, 210.0), (113.8, 210.0, 196.0, 210.0),
             (58.5, 390.25, 113.8, 390.25), (113.8, 390.25, 196.0, 390.25), (279.0, 390.25, 373.5, 390.25)]
    kept = tl._inside_rules(table + after, rules, (40, 50, 400, 600))
    assert len(kept) == 140
    head_only = [(58.5, 210.0, 373.5, 210.0), (58.5, 228.0, 373.5, 228.0)]
    assert len(tl._inside_rules(table + after, head_only, (40, 50, 400, 600))) == 147


def test_caption_gap_measures_from_the_caption_baseline():
    import table_lock as tl
    import visual_diff as vd

    def line(text, top, size=10.0, x0=58.5):
        words, x = [], x0
        for t in text.split():
            words.append(vd.Word(t, x, x + 5 * len(t), top, top + size, size, "AGaramondPro-Regular", top + 7.5))
            x += 5 * len(t) + 2.5
        return vd.Line(0, words)

    page = vd.Page(0, lines=[line("Table 4.1. A Mechanism Description (continued)", 58.25)])
    assert tl.caption_gap(page, (58.5, 72.12, 373.25, 589.12)) == 6.37
    page = vd.Page(0, lines=[line("Some note at ten points", 58.25)])
    assert tl.caption_gap(page, (58.5, 72.12, 373.25, 589.12)) is None
