"""Tests for cost_log.py — the SQLite-backed receipt trail for
alt-text API calls. Every test uses an isolated DB path under tmp_path
so nothing touches the real cost log."""
from __future__ import annotations

from pathlib import Path

import pytest

import cost_log as cl


# ---------- Pricing math --------------------------------------------

def test_cost_cents_sonnet_input_only():
    """1M Sonnet input tokens = $3 = 300 cents."""
    cents = cl.cost_cents("claude-sonnet-4-5", input_tokens=1_000_000)
    assert cents == pytest.approx(300.0)


def test_cost_cents_sonnet_output_matches_rate_card():
    """1M Sonnet output tokens = $15 = 1500 cents."""
    cents = cl.cost_cents("claude-sonnet-4-5", output_tokens=1_000_000)
    assert cents == pytest.approx(1500.0)


def test_cost_cents_cache_read_cheaper_than_input():
    """A cache read is 1/10 the price of raw input — confirms the
    rate-card entry is actually used."""
    cents_input = cl.cost_cents("claude-sonnet-4-5", input_tokens=10_000)
    cents_cache = cl.cost_cents("claude-sonnet-4-5", cached_tokens=10_000)
    assert cents_cache == pytest.approx(cents_input / 10)


def test_cost_cents_combined_call():
    """Realistic call shape: 500 input, 1500 cached, 150 output on Sonnet.
    Expected = 500*(3/1M) + 1500*(0.30/1M) + 150*(15/1M) dollars = 100 cents
    """
    cents = cl.cost_cents(
        "claude-sonnet-4-5",
        input_tokens=500,
        cached_tokens=1500,
        output_tokens=150,
    )
    expected_dollars = (
        500 * 3 / 1_000_000
        + 1500 * 0.30 / 1_000_000
        + 150 * 15 / 1_000_000
    )
    assert cents == pytest.approx(expected_dollars * 100)


def test_cost_cents_unknown_model_returns_zero():
    """An unknown model should give 0 — a zero entry an auditor can
    spot is louder than a crash buried in a batch run."""
    assert cl.cost_cents("imaginary-model-7", input_tokens=10_000) == 0.0


def test_pricing_haiku_cheaper_than_sonnet_cheaper_than_opus():
    for field in ("input", "output", "cache_read"):
        h = cl.PRICING_PER_MTOKEN["claude-haiku-4-5"][field]
        s = cl.PRICING_PER_MTOKEN["claude-sonnet-4-5"][field]
        o = cl.PRICING_PER_MTOKEN["claude-opus-4-5"][field]
        assert h < s < o, f"ordering violated on {field}"


# ---------- Logging / reporting -------------------------------------

def test_log_call_writes_row_and_returns_id(tmp_path):
    db = tmp_path / "log.sqlite"
    rid = cl.log_call(
        "claude-sonnet-4-5",
        figure_key="perspectives/book-a/figure-1",
        input_tokens=500,
        output_tokens=150,
        db_path=db,
    )
    assert isinstance(rid, int) and rid > 0
    rows = cl.recent(db_path=db)
    assert len(rows) == 1
    assert rows[0]["figure_key"] == "perspectives/book-a/figure-1"
    assert rows[0]["input_tokens"] == 500
    assert rows[0]["output_tokens"] == 150
    assert rows[0]["cost_cents"] > 0


def test_log_call_timestamp_is_iso_utc(tmp_path):
    db = tmp_path / "log.sqlite"
    cl.log_call(
        "claude-sonnet-4-5",
        figure_key="k",
        input_tokens=10,
        db_path=db,
    )
    row = cl.recent(db_path=db)[0]
    # "YYYY-MM-DDTHH:MM:SSZ" shape; trailing Z is the UTC marker.
    assert row["timestamp"].endswith("Z")
    assert len(row["timestamp"]) == 20


def test_log_call_defaults_status_ok(tmp_path):
    db = tmp_path / "log.sqlite"
    cl.log_call("claude-sonnet-4-5", "k", input_tokens=1, db_path=db)
    assert cl.recent(db_path=db)[0]["status"] == "ok"


def test_log_call_accepts_status_and_note(tmp_path):
    db = tmp_path / "log.sqlite"
    cl.log_call(
        "claude-sonnet-4-5", "k", input_tokens=1,
        status="error", note="model refused",
        db_path=db,
    )
    row = cl.recent(db_path=db)[0]
    assert row["status"] == "error"
    assert row["note"] == "model refused"


def test_total_sums_all_rows(tmp_path):
    db = tmp_path / "log.sqlite"
    for _ in range(3):
        cl.log_call("claude-sonnet-4-5", "k",
                    input_tokens=500, output_tokens=150, db_path=db)
    summary = cl.total(db_path=db)
    assert summary.calls == 3
    assert summary.input_tokens == 1500
    assert summary.output_tokens == 450
    assert summary.cost_cents > 0


def test_report_month_filters_by_year_month(tmp_path, monkeypatch):
    db = tmp_path / "log.sqlite"
    # Write one entry; freeze its timestamp by patching datetime.
    import datetime as _dt
    original = _dt.datetime

    class FrozenDatetime(_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            # Deliberately in November 2026.
            return original(2026, 11, 15, 12, 0, 0, tzinfo=tz)

    monkeypatch.setattr("cost_log.datetime", FrozenDatetime)
    cl.log_call("claude-sonnet-4-5", "k",
                input_tokens=500, output_tokens=150, db_path=db)

    nov = cl.report_month(2026, 11, db_path=db)
    assert nov.calls == 1
    dec = cl.report_month(2026, 12, db_path=db)
    assert dec.calls == 0


def test_report_by_model_groups_each_model(tmp_path):
    db = tmp_path / "log.sqlite"
    cl.log_call("claude-haiku-4-5", "k1", input_tokens=10, db_path=db)
    cl.log_call("claude-sonnet-4-5", "k2", input_tokens=10, db_path=db)
    cl.log_call("claude-sonnet-4-5", "k3", input_tokens=10, db_path=db)
    out = cl.report_by_model(db_path=db)
    assert set(out.keys()) == {"claude-haiku-4-5", "claude-sonnet-4-5"}
    assert out["claude-haiku-4-5"].calls == 1
    assert out["claude-sonnet-4-5"].calls == 2


def test_recent_orders_newest_first(tmp_path):
    db = tmp_path / "log.sqlite"
    ids = []
    for key in ("first", "second", "third"):
        ids.append(cl.log_call("claude-sonnet-4-5", key,
                               input_tokens=1, db_path=db))
    rows = cl.recent(db_path=db)
    assert [r["figure_key"] for r in rows] == ["third", "second", "first"]


def test_recent_limit_respected(tmp_path):
    db = tmp_path / "log.sqlite"
    for i in range(5):
        cl.log_call("claude-sonnet-4-5", f"k{i}", input_tokens=1, db_path=db)
    assert len(cl.recent(limit=3, db_path=db)) == 3


# ---------- CostSummary properties ----------------------------------

def test_cost_summary_formats_dollars():
    s = cl.CostSummary(calls=1, cost_cents=12345.67)
    assert s.cost_dollars == pytest.approx(123.4567)
    assert s.dollars_formatted == "$123.46"


def test_cost_summary_empty_is_zero_dollars():
    assert cl.CostSummary().dollars_formatted == "$0.00"
