"""Alt-text generation entry point for the WACC batch runner.

Builds the prompt from the §7.1 context + §7.2 vision-ready image,
calls the Anthropic vision API, writes the proposal to the §7.4
review queue, and logs the cost via §7.6.

Live mode (`dry_run=False`) is **gated**: the API call stub raises
NotImplementedError pointing at `wacc-handoff/PROMPT_DESIGN.md`
until Justin signs off on the prompt design. That gate is deliberate
— §11 step 5 of SESSION_HANDOFF.md explicitly asks for a prompt-
design round-trip before the first dollar leaves the account.

Dry-run mode, by contrast, exercises every piece of the pipeline
except the model call: resolves the image, converts to PNG, gathers
context, estimates token spend at the current pricing table, and
reports what the live call would cost. Use it to verify the full
flow against Radical Frameworks before any dollars are spent.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import cost_log
import describe
import describe_context
import image_normalize


# A rough token estimate used by dry-run mode. Realistic enough that
# the per-book cost projection is in the right neighborhood; not so
# precise that we lie to Justin about how close to the invoice line
# the dry-run number will be. A live call tracks the real count and
# logs it; the dry-run number is a planning aid only.
SYSTEM_PROMPT_TOKENS = 800        # the cached portion; see PROMPT_DESIGN.md §3
CONTEXT_OVERHEAD_TOKENS = 100     # XML wrappers + message framing
AVG_OUTPUT_TOKENS = 200           # short description + optional long + schema


# Anthropic's vision tokens are (approximately) width*height/750. For
# a 1500×1500 figure that's 3000 tokens; for a 2500×2000 figure it's
# ~6667. We compute from the actual converted PNG where we have one,
# and fall back to this when we can't measure.
FALLBACK_IMAGE_TOKENS = 3000


@dataclass
class DescribeResult:
    """What one figure's run produced, whether live or dry.

    `status` mirrors cost_log's status column: 'ok' / 'error' /
    'dry-run'. `proposal_path` is set when live mode wrote to the
    queue; None in dry-run. `estimated_cost_cents` is what the call
    would have cost; the real number lands in the cost log when live.
    """
    figure_name: str
    article_slug: str
    status: str
    model: str
    description: str = ""
    long_description: str = ""
    confidence: str = ""
    image_tokens: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_cents: float = 0.0
    proposal_path: Optional[Path] = None
    cost_log_id: Optional[int] = None
    error: str = ""
    skipped_reason: str = ""


def _image_tokens_for(path: Path) -> int:
    """Estimate Claude's vision-token count for one image. The
    formula is `width * height / 750`, which is what the cost
    estimator in PROMPT_DESIGN.md §6.7 assumes. Falls back to a
    constant when PIL can't open the image (which should not happen
    after §7.2 has already converted it, but we guard anyway)."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            w, h = im.size
        return max(100, int(w * h / 750))
    except Exception:
        return FALLBACK_IMAGE_TOKENS


def _resolve_image(figure: describe.Figure,
                   book_dir: Optional[Path] = None) -> Optional[Path]:
    """Where the raw figure lives on disk, before format bridging.

    Prefers an InDesign Links-folder original (TIFF/PSD/EPS) if
    `book_dir` is given and the file is there — those are the real
    source images, placed at their original resolution. Falls back
    to the PDF-crop raster in the article's own assets/ directory,
    which is what the current described-queue page already renders.

    Returns None where neither path exists; the batch runner then
    skips the figure with status 'error' and a reason.
    """
    article_path = Path(figure.project_path) if figure.project_path else None
    name = Path(figure.name).name

    if book_dir is not None:
        links_dir = Path(book_dir) / "Links"
        if links_dir.is_dir():
            # Match by basename, since InDesign Links can carry any
            # extension (.tif, .psd, .eps) while `figure.name` is
            # the PNG the PDF-crop path produced.
            stem = Path(name).stem
            for candidate in links_dir.iterdir():
                if candidate.stem == stem and candidate.is_file():
                    return candidate

    if article_path is not None and figure.src:
        candidate = article_path / figure.src
        if candidate.exists():
            return candidate
    return None


def describe_figure(figure: describe.Figure,
                    *,
                    book_dir: Optional[Path] = None,
                    model: str = "claude-sonnet-4-5",
                    cache_dir: Optional[Path] = None,
                    dry_run: bool = False) -> DescribeResult:
    """Run the full §7 pipeline for one figure. In dry-run mode
    everything happens except the API call and the write to the
    review queue; in live mode the call is made and the proposal
    is written.

    Returns a DescribeResult that captures what happened — used by
    the batch runner to build a per-book summary report."""
    cache_dir = cache_dir or (Path(figure.project_path) / "_image_cache")
    article_slug = figure.article_slug or ""

    # Resolve the source image.
    source = _resolve_image(figure, book_dir=book_dir)
    if source is None:
        return DescribeResult(
            figure_name=figure.name,
            article_slug=article_slug,
            status="error",
            model=model,
            error="No source image: neither Links/ nor assets/ carries it.",
        )

    # §7.2 format bridge.
    png_path = image_normalize.to_vision_ready(source, cache_dir)
    if png_path is None:
        return DescribeResult(
            figure_name=figure.name,
            article_slug=article_slug,
            status="error",
            model=model,
            error=f"Format bridge failed to open {source.suffix or '(no ext)'}: "
                  f"Pillow missing, unsupported variant, or corrupt bytes.",
        )

    # §7.1 context assembly.
    context = describe_context.gather(figure, book_dir=book_dir)

    # Token / cost estimate — used for both dry-run reporting and
    # the pre-call sanity check in live mode.
    image_tokens = _image_tokens_for(png_path)
    context_tokens = (
        SYSTEM_PROMPT_TOKENS + CONTEXT_OVERHEAD_TOKENS
        + _estimate_text_tokens(context)
    )
    total_input = context_tokens + image_tokens
    cents = cost_log.cost_cents(
        model,
        input_tokens=total_input,
        output_tokens=AVG_OUTPUT_TOKENS,
    )

    if dry_run:
        return DescribeResult(
            figure_name=figure.name,
            article_slug=article_slug,
            status="dry-run",
            model=model,
            image_tokens=image_tokens,
            input_tokens=total_input,
            output_tokens=AVG_OUTPUT_TOKENS,
            estimated_cost_cents=cents,
        )

    # --- Live mode gate -------------------------------------------
    #
    # The live call is not implemented yet; it's blocked until the
    # prompt design in wacc-handoff/PROMPT_DESIGN.md is settled with
    # Justin. The dry-run path above proves the rest of the pipeline
    # works without spending a dollar.
    raise NotImplementedError(
        "Live-mode alt-text generation is gated on the prompt-design "
        "checkpoint. Read wacc-handoff/PROMPT_DESIGN.md, answer the open "
        "questions in §6, then wire the Anthropic call here. Until "
        "then, use dry_run=True."
    )


def _estimate_text_tokens(context: Dict[str, Any]) -> int:
    """Rough tokens-from-chars estimate: 4 chars per token is close
    enough for English, and this is a dry-run planning number."""
    def _text_of(value) -> str:
        if isinstance(value, str):
            return value
        if isinstance(value, list):
            return " ".join(_text_of(v) for v in value)
        if value is None:
            return ""
        return str(value)

    joined = " ".join(_text_of(v) for v in context.values())
    return max(0, len(joined) // 4)


__all__ = [
    "DescribeResult",
    "describe_figure",
]
