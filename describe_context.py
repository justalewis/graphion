"""Build the context an alt-text generator needs before it opens its
mouth.

A figure sitting on its own is nearly impossible to describe well: a
chart of unlabeled bars is a chart of unlabeled bars until you know the
chapter is about student retention rates, 2010-2020, by Pell-eligibility
status. The single-image stub in `llm_cleanup.generate_alt_text` takes
500 characters of "surrounding text" and that's where its quality
ceiling sits.

`gather(figure, book_dir)` pulls the richer context — book title,
chapter title, caption (with the figure number parsed out), the
paragraph that introduces the figure, and the paragraphs on either side
of it — so the generator has everything a human alt-text writer would
glance at. Everything here is read from files that already exist
(front-matter YAML, article.md); no network calls, no external
dependencies.

Returned as a plain dict rather than a dataclass so a caller can
json.dumps() it straight into a prompt without a serialiser.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import conversion


# ---------- Figure-number parsing -----------------------------------

# Matches the start of a caption that opens with a figure number:
#   "Figure 3.2. The relative frequency ..."
#   "Fig. 2 Data flow ..."
#   "Figure 1.  Overview ..."
# Pulls the number itself ("3.2", "2", "1") and nothing else — the
# caption's prose starts after it.
_FIGURE_NUMBER_RE = re.compile(
    r"^\s*(?:Figure|Fig\.?|Table|Plate)\s+([\d]+(?:\.[\d]+)?)[.\s:]",
    re.IGNORECASE,
)


def figure_number(caption: str) -> Optional[str]:
    """Pull the figure number out of a caption, where there is one.
    Returns None for captions that don't open with a figure label,
    which is fine — the prompt just says "the figure" instead."""
    if not caption:
        return None
    match = _FIGURE_NUMBER_RE.match(caption)
    return match.group(1) if match else None


# ---------- Markdown paragraph walking ------------------------------

_PARAGRAPH_SEP = re.compile(r"\n\n+")
_H1_RE = re.compile(r"^#\s+(.+?)\s*$", re.MULTILINE)
_H2_RE = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)


def _paragraphs_with_offsets(body: str) -> List[Dict[str, Any]]:
    """Split a Markdown body into paragraphs with their byte offsets.

    Each paragraph is a dict:
        {"text": str, "start": int, "end": int}

    Where "text" is the paragraph as-is (no trailing newlines trimmed
    — callers that want them stripped do so themselves)."""
    out = []
    cursor = 0
    for part in _PARAGRAPH_SEP.split(body):
        if not part:
            cursor += 2
            continue
        start = cursor
        end = cursor + len(part)
        out.append({"text": part, "start": start, "end": end})
        cursor = end + 2  # +2 for the "\n\n" separator we split on
    return out


def _paragraph_index_containing(paragraphs: List[Dict[str, Any]],
                                needle: str) -> Optional[int]:
    """Index of the first paragraph whose text contains `needle`, or
    None where no paragraph does."""
    for i, para in enumerate(paragraphs):
        if needle in para["text"]:
            return i
    return None


# ---------- Heading above a position --------------------------------

def _heading_above(body: str, position: int,
                   pattern: re.Pattern) -> Optional[str]:
    """The nearest preceding heading match in `body` before offset
    `position`. Returns the heading's text content, or None where
    there is no earlier heading matching the pattern."""
    best: Optional[str] = None
    for match in pattern.finditer(body):
        if match.start() > position:
            break
        best = match.group(1).strip()
    return best


# ---------- Table detection -----------------------------------------

_PIPE_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$",
                              re.MULTILINE)


def _is_inside_pipe_table(body: str, position: int) -> bool:
    """Whether `position` falls inside a pipe table.

    Heuristic: a position is inside a pipe table when the nearest
    blank line before and after both bracket a block that contains a
    separator row. Works for the standard Markdown pipe tables Pandoc
    emits; a nested or malformed table will read as "not in a table,"
    which is the safer default (a figure in a table that we miss is a
    shorter alt text, not a wrong one).
    """
    before_blank = body.rfind("\n\n", 0, position)
    if before_blank == -1:
        before_blank = 0
    after_blank = body.find("\n\n", position)
    if after_blank == -1:
        after_blank = len(body)
    block = body[before_blank:after_blank]
    return bool(_PIPE_TABLE_SEP.search(block))


# ---------- Book/article title resolution ---------------------------

def _book_title(book_dir: Optional[Path], article_fm: Dict[str, Any]) -> str:
    """The book's title, if this article is a chapter of a WACC book.

    Prefers the chapter's `journal` or `book` front-matter key; falls
    back to a `book.yaml` or `book.md` front-matter at `book_dir`;
    falls back to the directory name. Returns an empty string where
    nothing could be read.
    """
    for key in ("book", "collection", "journal"):
        value = article_fm.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    if book_dir is None:
        return ""
    for name in ("book.yaml", "book.yml", "collection.yaml"):
        candidate = book_dir / name
        if candidate.exists():
            try:
                import yaml
                data = yaml.safe_load(candidate.read_text(encoding="utf-8")) or {}
                title = data.get("title") or data.get("name") or ""
                if isinstance(title, str) and title.strip():
                    return title.strip()
            except Exception:
                pass
    book_md = book_dir / "book.md"
    if book_md.exists():
        try:
            fm, _ = _read_front_matter(book_md)
            title = fm.get("title") or ""
            if isinstance(title, str) and title.strip():
                return title.strip()
        except Exception:
            pass
    return ""


def _read_front_matter(path: Path) -> tuple:
    """Lightweight (fm, body) reader that doesn't require a specific
    article.md path layout. Used only by `_book_title` as a
    conversion.read_article_metadata-shaped helper for alternate
    filenames."""
    import yaml
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---", 4)
    if end == -1:
        return {}, text
    raw = text[4:end]
    try:
        return yaml.safe_load(raw) or {}, text[end + 4:]
    except Exception:
        return {}, text[end + 4:]


# ---------- Public gather() -----------------------------------------

def gather(figure: Any, book_dir: Optional[Path] = None,
           *, surrounding: int = 2) -> Dict[str, Any]:
    """Build the context dict for one figure.

    `figure` is a `describe.Figure` (anything with `project_path`,
    `name`, `caption`, and `article_title` attributes works — we
    duck-type it for testability). `book_dir` is the directory that
    owns the book's own front-matter; pass None for standalone
    articles. `surrounding` is the number of paragraphs before and
    after the intro paragraph to include in `surrounding_paragraphs`.

    Returns a dict with:
        book_title, chapter_title, caption, figure_number,
        intro_paragraph, surrounding_paragraphs, is_in_table

    Every field has a sensible default where the input doesn't carry
    it (empty string, None, empty list), so the caller never has to
    guard against KeyError.
    """
    article_path = Path(figure.project_path)
    fm, body = conversion.read_article_metadata(article_path)

    chapter_title = str(
        fm.get("title") or getattr(figure, "article_title", "")
        or ""
    ).strip()
    book_title = _book_title(book_dir, fm)
    caption = str(getattr(figure, "caption", "") or "").strip()
    number = figure_number(caption)

    paragraphs = _paragraphs_with_offsets(body)
    # The figure's name is the image filename on disk; the body
    # references it in a Markdown `![alt](path/to/name)` form.
    needle = getattr(figure, "name", "") or ""
    intro_idx = _paragraph_index_containing(paragraphs, needle) if needle else None

    intro_paragraph = ""
    surrounding_paragraphs: List[str] = []
    is_in_table = False
    if intro_idx is not None:
        intro_paragraph = paragraphs[intro_idx]["text"].strip()
        lo = max(0, intro_idx - surrounding)
        hi = min(len(paragraphs), intro_idx + surrounding + 1)
        surrounding_paragraphs = [
            paragraphs[i]["text"].strip()
            for i in range(lo, hi)
            if i != intro_idx
        ]
        is_in_table = _is_inside_pipe_table(
            body, paragraphs[intro_idx]["start"])

    return {
        "book_title": book_title,
        "chapter_title": chapter_title,
        "caption": caption,
        "figure_number": number,
        "intro_paragraph": intro_paragraph,
        "surrounding_paragraphs": surrounding_paragraphs,
        "is_in_table": is_in_table,
    }


__all__ = [
    "figure_number",
    "gather",
]
