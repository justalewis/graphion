"""CLI for running the alt-text pipeline across a WACC book.

The batch runner is §7.5 of SESSION_HANDOFF.md. Two modes:

* `--dry-run` exercises §7.1 (context), §7.2 (format bridge) and
  cost estimation end-to-end without any API call. Use it to verify
  that every figure in a book resolves to an openable image and that
  the projected cost matches expectations, before spending a dollar.

* Live mode (default) is **gated** on the prompt-design checkpoint
  — `alt_text.describe_figure` raises NotImplementedError until that
  landing lands. So for right now, `--dry-run` is the only mode that
  does anything; the CLI still exercises every piece around the
  (stubbed) call.

Resume behavior: figures that already have a proposal sitting in
`_proposed_alt_text/` are skipped. A rerun after a partial batch
picks up where the prior one left off without regenerating what's
already there.

Usage:
    python -m batch_alt_text --book path/to/book-dir [--limit 5] [--dry-run]
                             [--model claude-sonnet-4-5]
                             [--report path/to/report.md]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Iterable, List, Optional

import alt_text
import describe


# ---------- Book / article discovery --------------------------------

def discover_articles(book_dir: Path) -> List[dict]:
    """Find every article under `book_dir` by looking for `article.md`
    files. Returns article dicts shaped for `describe.build()`:
    `id`, `slug`, `title`, `project_path`, plus `issue_label` as the
    book directory's name for display.

    The `id` is the 1-indexed walk order — the batch runner only
    needs it as a dedupe key inside the queue. Production callers
    that go through the Graphion DB will pass real article rows and
    skip this function.
    """
    book_dir = Path(book_dir)
    if not book_dir.is_dir():
        return []

    articles: List[dict] = []
    for idx, article_md in enumerate(sorted(book_dir.rglob("article.md")), 1):
        article_dir = article_md.parent
        slug = article_dir.name
        title = _read_title(article_md) or slug
        articles.append({
            "id": idx,
            "slug": slug,
            "title": title,
            "project_path": str(article_dir),
            "issue_id": None,
            "issue_label": book_dir.name,
        })
    return articles


def _read_title(article_md: Path) -> str:
    """Pull the `title:` field out of article.md front-matter, if
    present. Keeps the dependency narrow — no need for a full YAML
    parser just to populate a display string."""
    try:
        text = article_md.read_text(encoding="utf-8")
    except Exception:
        return ""
    if not text.startswith("---\n"):
        return ""
    end = text.find("\n---", 4)
    if end == -1:
        return ""
    for line in text[4:end].splitlines():
        if line.startswith("title:"):
            return line.split(":", 1)[1].strip().strip('"').strip("'")
    return ""


# ---------- Run --------------------------------------------------

def run_book(book_dir: Path,
             *,
             limit: Optional[int] = None,
             dry_run: bool = False,
             model: str = "claude-sonnet-4-5") -> dict:
    """Walk every figure in a book and run it through the pipeline.

    Returns a summary dict:
        {
            "book_dir": "...",
            "mode": "dry-run" | "live",
            "model": "...",
            "figures_examined": int,
            "figures_skipped_already_proposed": int,
            "figures_run": int,
            "figures_errored": int,
            "estimated_cost_cents": float,
            "results": [DescribeResult, ...],
        }
    """
    articles = discover_articles(book_dir)
    queue = describe.build(articles)
    examined = 0
    skipped = 0
    errored = 0
    results: List[alt_text.DescribeResult] = []
    total_cents = 0.0

    for figure in queue.owed:
        examined += 1
        if limit is not None and len(results) >= limit:
            break
        if describe.has_proposed(Path(figure.project_path), figure.name):
            skipped += 1
            continue
        result = alt_text.describe_figure(
            figure,
            book_dir=book_dir,
            model=model,
            dry_run=dry_run,
        )
        if result.status == "error":
            errored += 1
        results.append(result)
        total_cents += result.estimated_cost_cents

    return {
        "book_dir": str(book_dir),
        "mode": "dry-run" if dry_run else "live",
        "model": model,
        "figures_examined": examined,
        "figures_skipped_already_proposed": skipped,
        "figures_run": len(results),
        "figures_errored": errored,
        "estimated_cost_cents": total_cents,
        "results": results,
    }


# ---------- Report formatting --------------------------------------

def format_report(summary: dict) -> str:
    """Render a run summary as plain-text Markdown — suitable for
    `--report` output or printing to stdout at the end of a run.

    Shows per-figure status + estimated cost, plus the book-level
    roll-up: how much the full live run would cost, which figures
    failed to resolve, which were skipped for resume reasons."""
    book_dir = summary["book_dir"]
    mode = summary["mode"]
    model = summary["model"]
    cents = summary["estimated_cost_cents"]
    lines = [
        f"# Alt-text batch run",
        f"",
        f"**Book:** {book_dir}  ",
        f"**Mode:** {mode}  ",
        f"**Model:** {model}  ",
        f"**Figures examined:** {summary['figures_examined']}  ",
        f"**Figures skipped (already proposed):** "
        f"{summary['figures_skipped_already_proposed']}  ",
        f"**Figures run:** {summary['figures_run']}  ",
        f"**Figures errored:** {summary['figures_errored']}  ",
        f"**Estimated cost:** ${cents / 100:,.2f}  ",
        f"",
        f"## Per figure",
        f"",
        f"| Article | Figure | Status | Image tokens | Est. cost |",
        f"|---|---|---|---|---|",
    ]
    for r in summary["results"]:
        cost = f"${r.estimated_cost_cents / 100:.4f}"
        note = ""
        if r.status == "error":
            note = f" — {r.error}"
        lines.append(
            f"| {r.article_slug} | {r.figure_name} | {r.status}{note} | "
            f"{r.image_tokens:,} | {cost} |"
        )
    return "\n".join(lines) + "\n"


# ---------- CLI ---------------------------------------------------

def _main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the alt-text pipeline across a WACC book.",
    )
    parser.add_argument(
        "--book", required=True,
        help="Path to the book directory (walked for article.md files).",
    )
    parser.add_argument(
        "--limit", type=int, default=None,
        help="Stop after N figures. Useful for fixture runs.",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Resolve images + gather context + estimate cost, "
             "but don't call the API. The only mode that works "
             "right now; live mode is gated on PROMPT_DESIGN.md.",
    )
    parser.add_argument(
        "--model", default="claude-sonnet-4-5",
        help="Model name for cost-estimation purposes (and, when "
             "live mode lands, the actual API call).",
    )
    parser.add_argument(
        "--report", default=None,
        help="Write the Markdown summary to this path "
             "instead of stdout.",
    )
    args = parser.parse_args(argv)

    book_dir = Path(args.book)
    if not book_dir.is_dir():
        print(f"error: --book path does not exist: {book_dir}",
              file=sys.stderr)
        return 2

    summary = run_book(
        book_dir,
        limit=args.limit,
        dry_run=args.dry_run,
        model=args.model,
    )
    report = format_report(summary)
    if args.report:
        Path(args.report).write_text(report, encoding="utf-8")
        print(f"Report written to {args.report}")
    else:
        print(report)
    return 0 if summary["figures_errored"] == 0 else 1


__all__ = [
    "discover_articles",
    "run_book",
    "format_report",
]


if __name__ == "__main__":
    raise SystemExit(_main())
