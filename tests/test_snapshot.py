"""Snapshot validation: every failure means no orders (fail safe)."""

import pandas as pd

from src.execution.snapshot import Snapshot, validate
from tests.execution_fixtures import WHEN, quote, snapshot

REQ = {"SGOV", "QQQ"}


def test_clean_snapshot_passes():
    assert validate(snapshot(), WHEN, REQ) == []


def test_round_trip_json():
    s = snapshot()
    t = Snapshot.from_dict(__import__("json").loads(s.to_json()))
    assert t.equity == s.equity and t.quotes["QQQ"].ask == s.quotes["QQQ"].ask and t.taken_at == s.taken_at


def test_stale_snapshot():
    assert any("minutes old" in p for p in validate(snapshot(), WHEN + pd.Timedelta(minutes=16), REQ))
    assert validate(snapshot(), WHEN + pd.Timedelta(minutes=15), REQ) == []


def test_crossed_or_zero_quote():
    bad = snapshot(extra_quotes={"QQQ": quote("QQQ", 660)})
    bad.quotes["QQQ"].bid = bad.quotes["QQQ"].ask + 0.01
    assert any("invalid quote" in p for p in validate(bad, WHEN, REQ))
    zero = snapshot()
    zero.quotes["SGOV"].bid = 0.0
    assert any("SGOV: invalid quote" in p for p in validate(zero, WHEN, REQ))


def test_stale_quote():
    s = snapshot(extra_quotes={"QQQ": quote("QQQ", 660, minutes_old=6)})
    assert any("QQQ: quote is" in p for p in validate(s, WHEN, REQ))


def test_equity_must_reconcile():
    # equity 500 but cash 150 + positions 350 = 500; make equity 520 -> 3.8% gap
    assert any("differs from cash + positions" in p for p in validate(snapshot(equity=520.0), WHEN, REQ))
    assert validate(snapshot(equity=502.0), WHEN, REQ) == []        # 0.4% gap is within 0.5%


def test_held_symbol_must_be_quoted():
    s = snapshot()
    del s.quotes["QQQ"]
    probs = validate(s, WHEN, {"SGOV"})
    assert "QQQ: held but not quoted" in probs


def test_previous_close_cross_check_with_tiingo():
    s = snapshot(extra_quotes={"SGOV": quote("SGOV", 100.0, prev=100.05)})
    assert validate(s, WHEN, REQ, reference_closes={"SGOV": 100.04}) == []        # 0.01% apart
    assert any("disagrees with Tiingo" in p for p in validate(s, WHEN, REQ, reference_closes={"SGOV": 99.0}))
    s2 = snapshot()
    s2.quotes["SGOV"].previous_close = None
    assert any("no previous close" in p for p in validate(s2, WHEN, REQ, reference_closes={"SGOV": 100.0}))


def test_fractional_eligibility_must_be_known():
    s = snapshot()
    del s.fractional_ok["SGOV"]
    assert "SGOV: fractional eligibility unknown" in validate(s, WHEN, REQ)


# --- missing / malformed fields: a clean SnapshotError listing every problem, never a crash -------

import json

import pytest

from src.execution.snapshot import (POSITION_REQUIRED, QUOTE_REQUIRED, REQUIRED, SnapshotError,
                                    derive_previous_close_equity)


def raw():
    """Today's agent format: no previous_close_equity (Python derives it)."""
    d = json.loads(snapshot().to_json())
    d.pop("previous_close_equity")
    return d


def test_file_without_previous_close_equity_parses():
    s = Snapshot.from_dict(raw())
    assert s.previous_close_equity is None and s.equity == 500.0


def test_reported_previous_close_equity_is_ignored():
    d = raw()
    d["previous_close_equity"] = 123.0
    assert Snapshot.from_dict(d).previous_close_equity is None


@pytest.mark.parametrize("field", REQUIRED)
@pytest.mark.parametrize("how", ["absent", "null"])
def test_missing_top_level_field_is_rejected_cleanly(field, how):
    d = raw()
    if how == "absent":
        del d[field]
    else:
        d[field] = None
    with pytest.raises(SnapshotError) as e:
        Snapshot.from_dict(d)
    assert e.value.problems == [f"missing required field: {field}"]


@pytest.mark.parametrize("field", POSITION_REQUIRED)
def test_missing_position_field_is_rejected_cleanly(field):
    d = raw()
    i = next(i for i, p in enumerate(d["positions"]) if p["symbol"] == "QQQ")
    del d["positions"][i][field]
    with pytest.raises(SnapshotError) as e:
        Snapshot.from_dict(d)
    label = f"positions[{i}] (QQQ)" if field != "symbol" else f"positions[{i}]"
    assert e.value.problems == [f"{label}: missing required field: {field}"]


@pytest.mark.parametrize("field", QUOTE_REQUIRED)
def test_missing_quote_field_is_rejected_cleanly(field):
    d = raw()
    del d["quotes"]["SGOV"][field]
    with pytest.raises(SnapshotError) as e:
        Snapshot.from_dict(d)
    assert e.value.problems == [f"quotes[SGOV]: missing required field: {field}"]


def test_quote_previous_close_is_optional_at_parse_time():
    d = raw()
    del d["quotes"]["SGOV"]["previous_close"]
    assert Snapshot.from_dict(d).quotes["SGOV"].previous_close is None


def test_every_problem_is_reported_at_once():
    d = raw()
    del d["equity"], d["cash_settled"], d["quotes"]["QQQ"]["bid"]
    with pytest.raises(SnapshotError) as e:
        Snapshot.from_dict(d)
    assert set(e.value.problems) == {"missing required field: equity", "missing required field: cash_settled",
                                     "quotes[QQQ]: missing required field: bid"}


@pytest.mark.parametrize("field,value", [("equity", "n/a"), ("cash_settled", True), ("taken_at", "yesterday-ish"),
                                         ("positions", {"SGOV": 1}), ("quotes", [])])
def test_malformed_field_is_rejected_without_its_value(field, value):
    d = raw()
    d[field] = value
    with pytest.raises(SnapshotError) as e:
        Snapshot.from_dict(d)
    assert len(e.value.problems) == 1 and field in e.value.problems[0] and str(value) not in e.value.problems[0]


def test_unreadable_files(tmp_path):
    with pytest.raises(SnapshotError, match="not found"):
        Snapshot.load(tmp_path / "nope.json")
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    with pytest.raises(SnapshotError, match="not valid JSON"):
        Snapshot.load(tmp_path / "bad.json")
    (tmp_path / "list.json").write_text("[]", encoding="utf-8")
    with pytest.raises(SnapshotError, match="not a JSON object"):
        Snapshot.load(tmp_path / "list.json")


# --- derived previous-close equity (owner decision 2026-11-19) ------------------------------------

def test_previous_close_equity_is_cash_plus_quantity_times_previous_close():
    # settled 150 + unsettled 20 + SGOV 3 sh x 99.5 + QQQ 0.1 sh x 650 = 150 + 20 + 298.5 + 65 = 533.5
    s = snapshot(settled=150.0, unsettled=20.0, positions={})
    from src.execution.snapshot import Position
    s.positions = [Position("SGOV", 3.0, 300.0), Position("QQQ", 0.1, 66.0)]
    s.quotes["SGOV"] = quote("SGOV", 100.0, prev=99.5)
    s.quotes["QQQ"] = quote("QQQ", 660.0, prev=650.0)
    assert derive_previous_close_equity(s) == (pytest.approx(533.5), [])


def test_previous_close_equity_cash_only_account():
    s = snapshot(equity=100.0, settled=100.0, unsettled=0.0, positions={})
    assert derive_previous_close_equity(s) == (100.0, [])


def test_previous_close_falls_back_to_tiingo():
    s = snapshot(settled=150.0, positions={"SGOV": 300.0})                 # 3 shares
    s.quotes["SGOV"].previous_close = None
    assert derive_previous_close_equity(s, {"SGOV": 99.0}) == (pytest.approx(150.0 + 297.0), [])
    s.quotes["SGOV"].previous_close = 99.5                                  # Robinhood's wins when present
    assert derive_previous_close_equity(s, {"SGOV": 99.0}) == (pytest.approx(150.0 + 298.5), [])


def test_previous_close_missing_everywhere_is_a_problem():
    s = snapshot(positions={"SGOV": 300.0})
    s.quotes["SGOV"].previous_close = None
    value, probs = derive_previous_close_equity(s, {})
    assert value is None and probs and probs[0].startswith("SGOV: no previous close")
    del s.quotes["SGOV"]                                                    # held but not quoted, no Tiingo
    assert derive_previous_close_equity(s, {})[0] is None
