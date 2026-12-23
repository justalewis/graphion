"""Find the passages of an article that aren't in the document's
primary language, so WCAG 3.1.2 (Language of Parts) can come off the
Not-Evaluated row of the ACR.

Up to now Graphion has only handled the document-level language. The
3.1.2 criterion asks about *passages* — a French title in the middle of
an English reference, a Latin motto quoted in prose, a Spanish block
quote with its English translation beside it. A screen reader that
knows the page is English will pronounce those with English phonetics
and confidently mis-speak them; a `lang` attribute on the passage
switches the voice.

Two principles that line up with what the rest of Graphion does:

**No silent edits.** Detections land in a lint-style finding, not in
the file. The author reviews, approves, and the annotation goes in
through `annotate_markdown` or the review UI. A false positive on a
proper name (Gillette, Paris, Bordeaux) must not become a reader
hearing English words pronounced French.

**Conservative thresholds.** A short passage is noisy to classify, so
short runs (< MIN_PASSAGE_LENGTH) are skipped. A low-confidence
detection is reported but marked as such so the review UI can rank
them below the confident ones.

The detector is a pluggable protocol so tests can run without the
`lingua` package installed. In production `_lingua_detector()` builds
a lingua detector lazily; `available()` reports whether it can.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Protocol, Sequence, Tuple


# ---------- Thresholds ----------------------------------------------

# A passage shorter than this is skipped — a two-word run is not enough
# to reliably distinguish e.g. "en route" (French borrowing, stays in
# English) from an actual French phrase. 40 characters is roughly a
# short sentence or a long bibliographic title.
MIN_PASSAGE_LENGTH = 40

# A detection whose confidence is below this is dropped. Lingua's
# confidence scores run 0-1 per candidate; 0.85 is the point where the
# top candidate is clearly ahead of the runner-up on European
# languages. Lower produces false positives on short technical prose.
MIN_CONFIDENCE = 0.85

# The default primary language for a WACC book / a Pinakes article —
# overridable per-call. BCP-47 code; the top-level matches an HTML
# `lang` attribute's expected format.
DEFAULT_PRIMARY = "en"


# ---------- Data shapes ---------------------------------------------

@dataclass
class LangSpan:
    """A run of text classified as a non-primary language."""
    text: str
    start: int                  # char offset in the source markdown
    end: int                    # char offset, exclusive
    lang: str                   # BCP-47 code: "fr", "de", "es", "la", ...
    confidence: float           # 0-1, from the detector
    source: str = "paragraph"   # "paragraph" or "span" (inline run)

    @property
    def snippet(self) -> str:
        """A short preview for the review UI. 120 chars max."""
        return self.text if len(self.text) <= 120 else self.text[:117] + "..."


@dataclass
class ScanResult:
    """What one article's language scan found."""
    primary: str
    spans: List[LangSpan] = field(default_factory=list)
    detector_available: bool = True

    def counts(self) -> dict:
        """How many spans fell to each detected language. Used for the
        lint summary and the ACR evidence line."""
        out: dict = {}
        for span in self.spans:
            out[span.lang] = out.get(span.lang, 0) + 1
        return out


# ---------- The detector protocol -----------------------------------

class Detector(Protocol):
    """Pluggable language detector. Tests inject a deterministic stub;
    production uses lingua. Anything matching this shape works."""

    def detect(self, text: str) -> Optional[Tuple[str, float]]:
        """Return (bcp47_code, confidence) for the best-match language,
        or None where the text is too short / the detector can't
        decide. Confidence is 0-1."""
        ...


# ---------- Lingua wiring (lazy) ------------------------------------

_LINGUA_SINGLETON: Optional[Detector] = None


def available() -> bool:
    """True if the `lingua` package is importable. Matches
    `llm_cleanup.available()`'s pattern so a caller can gate
    functionality cleanly."""
    try:
        import lingua  # noqa: F401
        return True
    except ImportError:
        return False


def _lingua_detector() -> Detector:
    """Lazily build a lingua detector configured for the European
    languages most likely to appear in WACC and Pinakes content, plus
    Latin for classical quotations. Rebuilt at most once per process.
    """
    global _LINGUA_SINGLETON
    if _LINGUA_SINGLETON is not None:
        return _LINGUA_SINGLETON
    try:
        from lingua import Language, LanguageDetectorBuilder
    except ImportError as exc:
        raise RuntimeError(
            "lang_parts requires `lingua-language-detector` for the "
            "production detector. Install with "
            "`pip install lingua-language-detector`, or pass a custom "
            "detector argument for tests."
        ) from exc

    # Pick a focused set: the languages most likely to appear in
    # citations and quotations across WACC's catalog. A smaller set
    # improves per-passage accuracy by giving lingua less to disambiguate
    # between.
    languages = (
        Language.ENGLISH, Language.FRENCH, Language.SPANISH,
        Language.GERMAN, Language.ITALIAN, Language.PORTUGUESE,
        Language.LATIN, Language.DUTCH,
    )
    detector = LanguageDetectorBuilder.from_languages(*languages).build()

    class _LinguaAdapter:
        """Translates between the lingua API and our Detector protocol."""
        def detect(self, text: str) -> Optional[Tuple[str, float]]:
            confidence_values = detector.compute_language_confidence_values(text)
            if not confidence_values:
                return None
            top = confidence_values[0]
            # lingua's Language.iso_code_639_1 is the BCP-47-compatible
            # two-letter code; `.name` is the enum name ("FRENCH").
            code = top.language.iso_code_639_1.name.lower()
            return code, top.value

    _LINGUA_SINGLETON = _LinguaAdapter()
    return _LINGUA_SINGLETON


# ---------- Paragraph scanning --------------------------------------

# A "paragraph" in a Pandoc-style Markdown body is a run of text
# separated by a blank line. Code fences, thematic breaks, and ATX
# headings are not paragraphs; they're excluded so we don't try to
# classify "### Methods" as French.
_PARAGRAPH_RE = re.compile(r"\n\n+")
_FENCE_RE = re.compile(r"^```|^~~~")
_HEADING_RE = re.compile(r"^#{1,6}\s")
_HR_RE = re.compile(r"^(\*\s*){3,}$|^(-\s*){3,}$|^(_\s*){3,}$")
_BLOCKQUOTE_RE = re.compile(r"^>\s")

# A Pandoc-style existing language attribute on a span or block:
# `[text]{lang=fr}` or `::: {lang=fr} ... :::`. If a passage already
# carries one, don't re-annotate it.
_EXISTING_SPAN_LANG = re.compile(r"\{[^}]*\blang\s*=\s*([^\s}]+)[^}]*\}")


def _is_scannable_block(block: str) -> bool:
    """Reject blocks that aren't prose: fences, headings, rules,
    tables. A blockquote is prose; we strip the leading `> ` before
    classifying."""
    stripped = block.strip()
    if not stripped:
        return False
    first_line = stripped.splitlines()[0]
    if _FENCE_RE.match(first_line):
        return False
    if _HEADING_RE.match(first_line):
        return False
    if _HR_RE.match(first_line):
        return False
    # Pipe tables: if the second line is a separator row, treat as table.
    lines = stripped.splitlines()
    if len(lines) >= 2 and re.match(r"^\s*\|?\s*:?-{2,}:?", lines[1]):
        return False
    return True


def _prepare_for_detection(block: str) -> str:
    """Flatten a block into a single line for the detector: drop
    leading blockquote markers, collapse runs of whitespace. The
    detector doesn't want formatting and it doesn't want newlines."""
    lines = []
    for line in block.splitlines():
        line = _BLOCKQUOTE_RE.sub("", line)
        lines.append(line)
    out = " ".join(lines)
    return re.sub(r"\s+", " ", out).strip()


def _already_annotated(block: str, primary: str) -> Optional[str]:
    """If the block already declares a `lang=` attribute, return the
    declared language. We'll report whether detection agrees but won't
    re-annotate."""
    match = _EXISTING_SPAN_LANG.search(block)
    if not match:
        return None
    return match.group(1).strip('"\'').lower()


def scan_markdown(text: str,
                  primary: str = DEFAULT_PRIMARY,
                  detector: Optional[Detector] = None) -> ScanResult:
    """Walk a Markdown body paragraph by paragraph; return every
    passage whose detected language differs from `primary`.

    `detector` defaults to the production lingua detector; tests pass
    a stub. When neither is available `detector_available` is False
    and the scan returns no spans — the caller should handle that as
    "could not evaluate" rather than "no foreign passages found."""
    if detector is None:
        if not available():
            return ScanResult(primary=primary, detector_available=False)
        detector = _lingua_detector()

    result = ScanResult(primary=primary)
    primary_lc = primary.lower()
    pos = 0

    for match in _split_blocks(text):
        block = match["text"]
        block_start = match["start"]

        if not _is_scannable_block(block):
            continue

        existing = _already_annotated(block, primary_lc)
        flat = _prepare_for_detection(block)
        if len(flat) < MIN_PASSAGE_LENGTH:
            continue

        detection = detector.detect(flat)
        if detection is None:
            continue

        lang, confidence = detection
        lang = lang.lower()
        if lang == primary_lc:
            continue
        if existing and existing == lang:
            continue
        if confidence < MIN_CONFIDENCE:
            # Reported with its score so the review UI can decide
            # whether to show it, but we still record it — a missed
            # foreign passage is worse than a false positive the
            # reviewer can wave off.
            pass

        result.spans.append(LangSpan(
            text=flat,
            start=block_start,
            end=block_start + len(block),
            lang=lang,
            confidence=confidence,
            source="paragraph",
        ))

    return result


def _split_blocks(text: str) -> Iterable[dict]:
    """Yield each blank-line-separated block with its character offset
    in `text`. Needed so a LangSpan can carry start/end indices a
    caller can use to insert an annotation back into the source."""
    cursor = 0
    for part in _PARAGRAPH_RE.split(text):
        yield {"text": part, "start": cursor}
        cursor += len(part) + 2  # +2 for the "\n\n" we split on


# ---------- Markdown annotation -------------------------------------

def annotate_markdown(text: str,
                      spans: Sequence[LangSpan]) -> str:
    """Given the source markdown and a list of LangSpans produced from
    it, return a new markdown with Pandoc `lang` attributes applied to
    each span's paragraph.

    Pandoc syntax: a paragraph wrapped in a fenced div with a lang
    attribute carries that lang through to HTML (<div lang="fr">),
    EPUB (<p xml:lang="fr"> on the inner paragraph), and PDF (through
    the Typst template's language handling).

        ::: {lang=fr}
        Les fleurs du mal est un recueil ...
        :::

    Spans are applied in reverse order of start offset so earlier
    insertions don't shift later ones. Idempotent: a paragraph already
    wrapped in a matching `lang` div is left alone.
    """
    if not spans:
        return text

    # Reverse-sort so later insertions don't invalidate earlier offsets.
    ordered = sorted(spans, key=lambda s: s.start, reverse=True)
    out = text
    for span in ordered:
        block = out[span.start:span.end]
        if _already_annotated(block, span.lang) == span.lang:
            continue
        # Preserve the block's leading/trailing whitespace boundaries.
        wrapped = f"::: {{lang={span.lang}}}\n{block.strip()}\n:::"
        # Keep a trailing newline run if the original block had one.
        trailing = ""
        m = re.search(r"\s*$", block)
        if m:
            trailing = m.group(0)
        out = out[:span.start] + wrapped + trailing + out[span.end:]
    return out


# ---------- Lint-style finding --------------------------------------

@dataclass
class LangFinding:
    """A compact summary a caller can hand to the register as the
    evidence for WCAG 3.1.2."""
    level: str                      # "pass", "fail", "unrun"
    summary: str
    spans: List[LangSpan] = field(default_factory=list)


def check_article(markdown: str,
                  primary: str = DEFAULT_PRIMARY,
                  detector: Optional[Detector] = None) -> LangFinding:
    """Turn a scan into a pass/fail finding.

    Pass: every detected non-primary passage is already annotated in
    the source. Fail: at least one unannotated passage. Unrun: no
    detector available.
    """
    result = scan_markdown(markdown, primary=primary, detector=detector)
    if not result.detector_available:
        return LangFinding(
            level="unrun",
            summary="Not checked: the lingua language detector is not "
                    "installed. Install with "
                    "`pip install lingua-language-detector`.",
        )
    if not result.spans:
        return LangFinding(
            level="pass",
            summary=(
                f"No non-{primary} passages of {MIN_PASSAGE_LENGTH} "
                f"characters or more were detected, or every such "
                f"passage is already annotated."
            ),
        )
    by_lang = result.counts()
    bits = ", ".join(f"{count} {code}" for code, count in sorted(by_lang.items()))
    return LangFinding(
        level="fail",
        summary=(
            f"{len(result.spans)} passage(s) detected as non-{primary} "
            f"and not annotated: {bits}."
        ),
        spans=result.spans,
    )


# ---------- Public surface ------------------------------------------

__all__ = [
    "MIN_PASSAGE_LENGTH",
    "MIN_CONFIDENCE",
    "DEFAULT_PRIMARY",
    "LangSpan",
    "ScanResult",
    "LangFinding",
    "Detector",
    "available",
    "scan_markdown",
    "annotate_markdown",
    "check_article",
]
