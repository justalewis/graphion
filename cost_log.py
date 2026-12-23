"""Record what the alt-text generator spent, call by call, so the
monthly Anthropic invoice can be cross-footed and WAC's reimbursement
has receipts.

Each entry lands in a dedicated SQLite file (not the main Graphion DB)
so the log can be rotated, archived, shared with an auditor, or wiped
without touching the publication database. One `calls` table; nothing
clever. The pricing table is baked in rather than fetched from the
Anthropic API because a receipt needs a date-of-record price, and the
API's "current pricing" would quietly re-price old entries when the
rate card moves.

The three helper queries (`total`, `report_month`, `report_by_model`)
cover the shapes reimbursement reports take: a single bottom line, a
one-month slice to match an invoice, and a per-model breakdown for
sanity-checking the Haiku-vs-Sonnet mix.

Pricing as of November 2026. Update `PRICING_PER_MTOKEN` when the
rate card changes; past entries are stored at the price they were
logged at (`cost_cents` is a column, not a view), so a pricing update
only affects new calls.
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple


# ---------- Pricing table -------------------------------------------

# USD per million tokens, by Anthropic model. Cache-read is the price
# of a cached input token on a prompt-caching hit; cache_write is the
# premium over base input for writing to the cache (usually 1.25x
# base). Numbers here are the rate card as of November 2026; keep
# them in sync with console.anthropic.com/settings/billing/pricing.
PRICING_PER_MTOKEN: Dict[str, Dict[str, float]] = {
    "claude-haiku-4-5": {
        "input": 0.80,
        "cache_write": 1.00,   # 1.25x input
        "cache_read": 0.08,    # 10% of input
        "output": 4.00,
    },
    "claude-sonnet-4-5": {
        "input": 3.00,
        "cache_write": 3.75,   # 1.25x input
        "cache_read": 0.30,    # 10% of input
        "output": 15.00,
    },
    "claude-opus-4-5": {
        "input": 15.00,
        "cache_write": 18.75,  # 1.25x input
        "cache_read": 1.50,    # 10% of input
        "output": 75.00,
    },
    # Prior-generation models that may show up in a replayed log. Kept
    # so an older entry still totals correctly.
    "claude-haiku-4": {
        "input": 1.00, "cache_write": 1.25, "cache_read": 0.10, "output": 5.00,
    },
    "claude-sonnet-4": {
        "input": 3.00, "cache_write": 3.75, "cache_read": 0.30, "output": 15.00,
    },
}


def cost_cents(model: str,
               input_tokens: int = 0,
               cached_tokens: int = 0,
               cache_write_tokens: int = 0,
               output_tokens: int = 0) -> float:
    """Compute the USD cost in cents of a call, from the rate card.

    `cached_tokens` are tokens served from the cache (cache-read
    price). `cache_write_tokens` are the portion of the input that
    primed the cache on this call (cache-write premium). `input_tokens`
    is the remaining uncached input portion, priced at base.

    Returns 0.0 for an unknown model rather than raising; the cost log
    then shows the call but with a zero cost that an auditor can spot
    and ask about, which is louder than a crash buried in a batch run.
    """
    if model not in PRICING_PER_MTOKEN:
        return 0.0
    r = PRICING_PER_MTOKEN[model]
    dollars_per_token = {
        "input": r["input"] / 1_000_000,
        "cache_write": r["cache_write"] / 1_000_000,
        "cache_read": r["cache_read"] / 1_000_000,
        "output": r["output"] / 1_000_000,
    }
    dollars = (
        input_tokens * dollars_per_token["input"]
        + cached_tokens * dollars_per_token["cache_read"]
        + cache_write_tokens * dollars_per_token["cache_write"]
        + output_tokens * dollars_per_token["output"]
    )
    return dollars * 100  # cents


# ---------- Storage -------------------------------------------------

DEFAULT_DB_NAME = "alt_text_cost_log.sqlite"


def _default_db_path() -> Path:
    """Where the cost log lives by default. Env override takes
    precedence so a test or a one-off run can keep its own file."""
    override = os.environ.get("GRAPHION_COST_LOG_PATH")
    if override:
        return Path(override)
    # Sit beside the main Graphion DB if we can find it; else the
    # current directory.
    try:
        from config import DB_PATH as _MAIN
        return Path(_MAIN).parent / DEFAULT_DB_NAME
    except Exception:
        return Path.cwd() / DEFAULT_DB_NAME


_SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY,
    timestamp TEXT NOT NULL,         -- ISO 8601 UTC, "YYYY-MM-DDTHH:MM:SSZ"
    model TEXT NOT NULL,             -- e.g. claude-sonnet-4-5
    figure_key TEXT NOT NULL,        -- stable id, e.g. perspectives/radical-frameworks/figure-3-2
    book TEXT,
    article TEXT,
    figure_name TEXT,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost_cents REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'ok',    -- ok, error, cached
    note TEXT
);
CREATE INDEX IF NOT EXISTS idx_calls_timestamp ON calls(timestamp);
CREATE INDEX IF NOT EXISTS idx_calls_model ON calls(model);
CREATE INDEX IF NOT EXISTS idx_calls_figure_key ON calls(figure_key);
"""


@contextmanager
def _connect(db_path: Optional[Path] = None) -> Iterator[sqlite3.Connection]:
    path = db_path or _default_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    try:
        con.executescript(_SCHEMA)
        yield con
        con.commit()
    finally:
        con.close()


# ---------- Logging -------------------------------------------------

def log_call(model: str,
             figure_key: str,
             input_tokens: int = 0,
             cached_tokens: int = 0,
             cache_write_tokens: int = 0,
             output_tokens: int = 0,
             *,
             book: str = "",
             article: str = "",
             figure_name: str = "",
             status: str = "ok",
             note: str = "",
             db_path: Optional[Path] = None) -> int:
    """Record one API call. Computes `cost_cents` from the token
    counts at the current pricing table. Returns the inserted row id.
    """
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cents = cost_cents(model, input_tokens, cached_tokens,
                       cache_write_tokens, output_tokens)
    with _connect(db_path) as con:
        cur = con.execute(
            """
            INSERT INTO calls (
                timestamp, model, figure_key, book, article, figure_name,
                input_tokens, cached_tokens, cache_write_tokens,
                output_tokens, cost_cents, status, note
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (stamp, model, figure_key, book, article, figure_name,
             input_tokens, cached_tokens, cache_write_tokens,
             output_tokens, cents, status, note),
        )
        return cur.lastrowid


# ---------- Reporting -----------------------------------------------

@dataclass
class CostSummary:
    calls: int = 0
    input_tokens: int = 0
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    cost_cents: float = 0.0

    @property
    def cost_dollars(self) -> float:
        return self.cost_cents / 100.0

    @property
    def dollars_formatted(self) -> str:
        return f"${self.cost_dollars:,.2f}"


def _row_to_summary(row) -> CostSummary:
    return CostSummary(
        calls=row["calls"],
        input_tokens=row["in_tok"] or 0,
        cached_tokens=row["cached"] or 0,
        cache_write_tokens=row["cwrite"] or 0,
        output_tokens=row["out_tok"] or 0,
        cost_cents=row["cents"] or 0.0,
    )


_SUMMARY_SELECT = """
SELECT
    COUNT(*) AS calls,
    COALESCE(SUM(input_tokens), 0) AS in_tok,
    COALESCE(SUM(cached_tokens), 0) AS cached,
    COALESCE(SUM(cache_write_tokens), 0) AS cwrite,
    COALESCE(SUM(output_tokens), 0) AS out_tok,
    COALESCE(SUM(cost_cents), 0.0) AS cents
FROM calls
"""


def total(db_path: Optional[Path] = None) -> CostSummary:
    """The lifetime total — everything the log has seen."""
    with _connect(db_path) as con:
        row = con.execute(_SUMMARY_SELECT).fetchone()
        return _row_to_summary(row)


def report_month(year: int, month: int,
                 db_path: Optional[Path] = None) -> CostSummary:
    """One month's slice — matches the shape of an Anthropic invoice.
    `year` and `month` are the calendar month in UTC, since every
    log entry's timestamp is UTC."""
    prefix = f"{year:04d}-{month:02d}-"
    with _connect(db_path) as con:
        row = con.execute(
            _SUMMARY_SELECT + " WHERE timestamp LIKE ?",
            (prefix + "%",),
        ).fetchone()
        return _row_to_summary(row)


def report_by_model(db_path: Optional[Path] = None) -> Dict[str, CostSummary]:
    """Lifetime totals, per model. Lets a reviewer spot-check the
    Haiku-vs-Sonnet mix a batch run produced."""
    with _connect(db_path) as con:
        rows = con.execute(
            _SUMMARY_SELECT + " GROUP BY model ORDER BY model"
        ).fetchall()
        # The GROUP BY needs the model column in the SELECT too.
        rows = con.execute(
            """
            SELECT model, COUNT(*) AS calls,
                   COALESCE(SUM(input_tokens), 0) AS in_tok,
                   COALESCE(SUM(cached_tokens), 0) AS cached,
                   COALESCE(SUM(cache_write_tokens), 0) AS cwrite,
                   COALESCE(SUM(output_tokens), 0) AS out_tok,
                   COALESCE(SUM(cost_cents), 0.0) AS cents
            FROM calls
            GROUP BY model
            ORDER BY model
            """
        ).fetchall()
    return {row["model"]: _row_to_summary(row) for row in rows}


def recent(limit: int = 50,
           db_path: Optional[Path] = None) -> List[dict]:
    """The most recent N entries, newest first, as plain dicts. Used
    by the review UI's cost-log page and the one-off `python -m
    cost_log tail` CLI."""
    with _connect(db_path) as con:
        rows = con.execute(
            "SELECT * FROM calls ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(row) for row in rows]


# ---------- CLI -----------------------------------------------------

def _main(argv: Optional[List[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="Inspect the alt-text API cost log."
    )
    sub = parser.add_subparsers(dest="cmd")

    p_total = sub.add_parser("total", help="Lifetime total across all calls.")
    p_month = sub.add_parser("month", help="One calendar month's slice.")
    p_month.add_argument("--year", type=int, required=True)
    p_month.add_argument("--month", type=int, required=True)
    p_by_model = sub.add_parser("by-model", help="Lifetime totals per model.")
    p_tail = sub.add_parser("tail", help="Most recent entries.")
    p_tail.add_argument("--limit", type=int, default=20)

    args = parser.parse_args(argv)

    if args.cmd == "total" or args.cmd is None:
        s = total()
        print(f"calls:  {s.calls:,}")
        print(f"tokens: {s.input_tokens + s.cached_tokens + s.cache_write_tokens:,} in, "
              f"{s.output_tokens:,} out "
              f"({s.cached_tokens:,} from cache)")
        print(f"cost:   {s.dollars_formatted}")
    elif args.cmd == "month":
        s = report_month(args.year, args.month)
        print(f"{args.year:04d}-{args.month:02d}: {s.calls:,} calls, {s.dollars_formatted}")
    elif args.cmd == "by-model":
        for model, s in report_by_model().items():
            print(f"{model:<30} {s.calls:>6,} calls  {s.dollars_formatted}")
    elif args.cmd == "tail":
        for row in recent(args.limit):
            print(f"{row['timestamp']}  {row['model']:<24} "
                  f"{row['figure_key'][:40]:<40} "
                  f"${row['cost_cents'] / 100:.4f}")
    return 0


__all__ = [
    "PRICING_PER_MTOKEN",
    "DEFAULT_DB_NAME",
    "CostSummary",
    "cost_cents",
    "log_call",
    "total",
    "report_month",
    "report_by_model",
    "recent",
]


if __name__ == "__main__":
    raise SystemExit(_main())
