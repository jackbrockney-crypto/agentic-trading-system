"""Owner cash flows and flow-adjusted (time-weighted) returns (owner requirement 2026-11-18):
a withdrawal can never look like a drawdown and trip a breaker; a deposit can never mask a real one."""

import json

import pandas as pd
import pytest

from src.portfolio.breakers import evaluate
from src.portfolio.events import Event, EventLog, OwnerOnlyError
from src.portfolio.flows import load_flows, record_cash_flow, twr_index, twr_returns

IDX = pd.bdate_range("2026-11-02", periods=6)          # Mon 2 Nov .. Mon 9 Nov


def ts(d):
    return pd.Timestamp(d).tz_localize("America/New_York")


REVIEWED = [Event(ts("2026-11-02"), "OWNER_REVIEW", {}), Event(ts("2026-11-09"), "OWNER_REVIEW", {})]


def nav(*v):
    return pd.Series(v, index=IDX[: len(v)], dtype=float)


def flows(**by_date):
    return pd.Series(list(by_date.values()), index=pd.DatetimeIndex(list(by_date.keys())), dtype=float)


# --- time-weighted returns, by hand ------------------------------------------------------------

def test_twr_removes_flows():
    # 1000 -> 1010 (+1%), then a 200 withdrawal and no market move: 1010 -> 810 is a 0% day
    n = nav(1000, 1010, 810)
    r = twr_returns(n, flows(**{"2026-11-04": -200.0}))
    assert r.iloc[0] == pytest.approx(0.01) and r.iloc[1] == pytest.approx(0.0)
    assert twr_index(n, flows(**{"2026-11-04": -200.0})).tolist() == pytest.approx([1000, 1010, 1010])


def test_weekend_flow_lands_on_next_trading_day():
    n = pd.Series([1000.0, 1100.0], index=pd.DatetimeIndex(["2026-11-06", "2026-11-09"]))   # Fri, Mon
    r = twr_returns(n, flows(**{"2026-11-07": 100.0}))                                     # Saturday deposit
    assert r.iloc[0] == pytest.approx(0.0)


# --- case 1: a withdrawal is not a drawdown --------------------------------------------------

def test_withdrawal_does_not_trip_breakers():
    # owner withdraws 200 of 1000; markets flat
    n = nav(1000, 1000, 800)
    raw = evaluate(n, IDX[2], REVIEWED[:1])
    assert raw.shutdown and raw.day_halt                       # raw NAV would wrongly read -20%
    adj = evaluate(n, IDX[2], REVIEWED[:1], flows=flows(**{"2026-11-04": -200.0}))
    assert adj.drawdown == pytest.approx(0.0) and adj.day_change == pytest.approx(0.0)
    assert not (adj.paused or adj.shutdown or adj.day_halt) and adj.allowed == "all"
    assert adj.new_trips == []


def test_intraday_withdrawal_today_is_not_a_day_halt():
    # previous close 1000; the owner withdrew 30 this morning; markets flat -> intraday 970
    n = nav(1000, 1000)
    raw = evaluate(n, IDX[2], REVIEWED[:1], intraday_nav=970.0)
    assert raw.day_halt                                        # raw: -3% -> day halt
    adj = evaluate(n, IDX[2], REVIEWED[:1], intraday_nav=970.0, flows=flows(**{"2026-11-04": -30.0}))
    assert not adj.day_halt and adj.day_change == pytest.approx(0.0)


# --- case 2: a deposit does not mask a real drawdown -----------------------------------------

def test_deposit_does_not_mask_a_real_drawdown():
    # markets fall 15% (1000 -> 850); then the owner deposits 300 -> NAV 1150, above the old peak
    n = nav(1000, 950, 900, 850, 1150)
    raw = evaluate(n, IDX[4], REVIEWED[:1])
    assert raw.drawdown == pytest.approx(0.0) and not raw.paused   # raw NAV hides the loss
    adj = evaluate(n, IDX[4], REVIEWED[:1], flows=flows(**{"2026-11-06": 300.0}))
    assert adj.drawdown == pytest.approx(0.15) and adj.paused      # flow-adjusted: still 15% down
    assert adj.allowed == "reduce_only"
    assert adj.day_change == pytest.approx(0.0)                    # the deposit day is not a +35% gain


def test_intraday_deposit_does_not_mask_a_day_loss():
    # previous close 1000; markets down 4% this morning (960) but the owner deposited 50 -> intraday 1010
    adj = evaluate(nav(1000, 1000), IDX[2], REVIEWED[:1], intraday_nav=1010.0, flows=flows(**{"2026-11-04": 50.0}))
    assert adj.day_halt and adj.day_change == pytest.approx(-0.04)


# --- ledger marks and performance metrics --------------------------------------------------

def test_ledger_mark_is_time_weighted():
    from src.execution.shadow import Ledger
    led = Ledger("production", "2026-11-02", {}, 500.0)
    led.mark("2026-11-02", {})
    led.apply_cash_flow(100.0, "2026-11-03")                    # deposit, markets flat
    m = led.mark("2026-11-03", {}, flow=100.0)
    assert m["daily_return_pct"] == pytest.approx(0.0) and m["since_start_pct"] == pytest.approx(0.0)
    assert led.pending and led.pending[0][0] == "2026-11-10"   # deposit unsettled for 5 business days
    led.apply_cash_flow(-50.0, "2026-11-04")
    assert led.mark("2026-11-04", {}, flow=-50.0)["daily_return_pct"] == pytest.approx(0.0)
    with pytest.raises(ValueError, match="exceeds"):
        led.apply_cash_flow(-10_000.0, "2026-11-05")


def test_performance_metrics_on_twr_returns_ignore_flows():
    from src.analytics.metrics import max_drawdown
    n = nav(1000, 1010, 810, 818.1)                            # -200 withdrawal on day 3, +1% day 4
    r = twr_returns(n, flows(**{"2026-11-04": -200.0}))
    assert max_drawdown(r).max_drawdown == pytest.approx(0.0)  # raw NAV returns would show -19.8%


# --- recording a cash flow ------------------------------------------------------------------

def test_record_cash_flow_private_dollars_public_percent(tmp_path, monkeypatch):
    monkeypatch.delenv("TRADING_HEADLESS", raising=False)
    ev = record_cash_flow(-200.0, "2026-11-04", 1000.0, root=tmp_path)
    assert ev.detail == {"date": "2026-11-04", "direction": "withdrawal", "pct_nav": 20.0}
    priv = (tmp_path / "logs/private/cash_flows.jsonl").read_text(encoding="utf-8")
    pub = (tmp_path / "logs/events/cash_flows.jsonl").read_text(encoding="utf-8")
    assert json.loads(priv) == {"date": "2026-11-04", "amount": -200.0}
    assert '"amount"' not in pub and '"pct_nav": 20.0' in pub
    from src.execution.privacy import scan_text
    assert scan_text(pub) == []
    assert load_flows(tmp_path / "logs/private/cash_flows.jsonl").iloc[0] == -200.0


def test_headless_cannot_record_cash_flows(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADING_HEADLESS", "1")
    with pytest.raises(OwnerOnlyError):
        record_cash_flow(100.0, "2026-11-04", 1000.0, root=tmp_path)
    with pytest.raises(OwnerOnlyError):
        EventLog(tmp_path / "e.jsonl").append(Event(ts("2026-11-04"), "CASH_FLOW", {"pct_nav": 1.0}))


def test_owner_cli_refused_headless(monkeypatch):
    from src.portfolio import owner
    monkeypatch.setenv("TRADING_HEADLESS", "1")
    with pytest.raises(OwnerOnlyError):
        owner.main(["review"])


def test_real_cash_flow_logs_protected_from_tests(monkeypatch):
    monkeypatch.delenv("TRADING_HEADLESS", raising=False)
    with pytest.raises(RuntimeError, match="refusing"):
        record_cash_flow(100.0, "2026-11-04", 1000.0)
