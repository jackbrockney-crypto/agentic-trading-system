"""Shadow fills and ledgers, by hand, plus one production day end to end on synthetic data."""

import json

import pandas as pd
import pytest

from src.execution.decision_log import append, entries_for_plan, log_path
from src.execution.planner import Holdings, build_plan, finalize
from src.execution.privacy import scan_text
from src.execution.shadow import Ledger, after_plumbing_plan, plumbing_targets, simulate_fill
from tests.execution_fixtures import WHEN, breaker, quote, snapshot

MIDS = lambda s: {k: (q.bid + q.ask) / 2 for k, q in s.quotes.items()}  # noqa: E731


def approved_plan(s):
    h = Holdings.from_snapshot(s)
    p = build_plan(h, {}, s.quotes, s.fractional_ok, breaker(), WHEN)
    return finalize(p, s.quotes, {o.id: True for o in p.orders}, WHEN, h, breaker()), h


def test_buy_fills_at_ask_sell_at_bid():
    s = snapshot()
    p, h = approved_plan(s)
    o = p.orders[0]                                      # buy SGOV 25% = 125 dollars
    q = s.quotes["SGOV"]                                 # mid 100, spread 1 bp -> ask 100.005
    f = simulate_fill(o, q, WHEN, h.equity)
    assert f.price == pytest.approx(q.ask) and f.shares == pytest.approx(125 / q.ask)
    assert f.vs_mid_bp == pytest.approx(0.5, abs=1e-6)  # half the 1 bp spread
    assert f.model_bp == pytest.approx(5.0)              # SGOV floor 2 bp + slippage 3 bp
    assert f.fees == 0.0                                 # buys pay no SEC/TAF; CAT rounds to 0
    sell = type(o)(**{**o.__dict__, "side": "sell", "id": "x"})
    assert simulate_fill(sell, q, WHEN, h.equity).price == pytest.approx(q.bid)


def test_only_approved_orders_get_fills():
    s = snapshot()
    h = Holdings.from_snapshot(s)
    p = build_plan(h, {}, s.quotes, s.fractional_ok, breaker(), WHEN)        # not finalized: awaiting preview
    with pytest.raises(ValueError, match="only approved orders"):
        simulate_fill(p.orders[0], s.quotes["SGOV"], WHEN, h.equity)


def test_public_fill_record_is_percent_only():
    s = snapshot()
    p, h = approved_plan(s)
    rec = simulate_fill(p.orders[0], s.quotes["SGOV"], WHEN, h.equity).public()
    assert rec["pct_nav"] == pytest.approx(0.25, rel=1e-6) and scan_text(json.dumps(rec)) == []


def test_ledger_buy_sell_settlement():
    s = snapshot()
    led = Ledger.production_from_snapshot(s)
    assert led.settled == 150.0 and led.shares["SGOV"] == pytest.approx(3.0)
    p, h = approved_plan(s)
    f = simulate_fill(p.orders[0], s.quotes["SGOV"], WHEN, h.equity)
    led.apply(f, WHEN)
    assert led.settled == pytest.approx(150 - f.notional)
    sell = type(p.orders[0])(**{**p.orders[0].__dict__, "side": "sell", "id": "s1", "dollars": 50.0})
    fs = simulate_fill(sell, s.quotes["SGOV"], WHEN, h.equity)
    led.apply(fs, WHEN)                                   # Thu 19 Nov -> proceeds usable Fri 20 Nov
    assert led.pending == [["2026-11-20", pytest.approx(fs.notional)]]
    led.settle("2026-11-19")
    assert led.pending                                     # not yet
    led.settle("2026-11-20")
    assert not led.pending


def test_ledger_refuses_impossible_fills():
    s = snapshot(settled=10.0, unsettled=140.0)
    led = Ledger.production_from_snapshot(s)
    p, h = approved_plan(snapshot())
    big = simulate_fill(p.orders[0], s.quotes["SGOV"], WHEN, 500.0)       # 125 dollars > 10 settled
    with pytest.raises(ValueError, match="exceeds settled cash"):
        led.apply(big, WHEN)


def test_mark_returns_percentages():
    s = snapshot()
    led = Ledger.production_from_snapshot(s)
    m1 = led.mark("2026-11-19", MIDS(s))
    assert m1["daily_return_pct"] is None and m1["since_start_pct"] == 0.0
    up = {k: v * 1.01 for k, v in MIDS(s).items()}
    m2 = led.mark("2026-11-20", up)
    # positions 350 rise 1%, cash 150 flat: NAV 500 -> 503.5 = +0.7%
    assert m2["daily_return_pct"] == pytest.approx(0.7, abs=1e-4)
    assert scan_text(json.dumps(m2)) == []


def test_reconcile_owner_trades():
    s = snapshot()
    led = Ledger.production_from_snapshot(s)
    s2 = snapshot(positions={"SGOV": 300.0, "QQQ": 116.0, "AAPL": 23.0})    # owner bought QQQ and AAPL
    recs = led.reconcile_sleeve_d(s2)
    assert {r["symbol"] for r in recs} == {"QQQ", "AAPL"}
    q_mid = MIDS(s2)["QQQ"]
    expected_cash = 150.0 - (116.0 / 660.0 - 50.0 / 660.0) * q_mid - (23.0 / 230.0) * MIDS(s2)["AAPL"]
    assert led.settled == pytest.approx(expected_cash)
    # owner sold everything; the snapshot must still quote every symbol the shadow ledger holds
    s3 = snapshot(positions={"SGOV": 300.0}, extra_quotes={"QQQ": quote("QQQ", 660.0), "AAPL": quote("AAPL", 230.0)})
    led.reconcile_sleeve_d(s3)
    assert set(led.shares) == {"SGOV"}


def test_plumbing_targets_rebalance_monthly_and_carry_over():
    from src.execution.shadow import PLUMBING_TARGETS
    assert PLUMBING_TARGETS == {"SPY": 0.35, "QQQ": 0.25, "IEF": 0.35, "TLT": 0.05}   # owner-approved, IPS-compliant
    assert max(PLUMBING_TARGETS.values()) <= 0.35 and sum(PLUMBING_TARGETS.values()) == pytest.approx(1.0)
    led = Ledger.plumbing_new("2026-11-19")
    prices = {"SPY": 733.0, "QQQ": 660.0, "IEF": 90.0, "TLT": 80.0, "SGOV": 100.0}
    assert plumbing_targets(led, "2026-11-19", prices) == {"P": PLUMBING_TARGETS}
    h = led.holdings(prices)
    q = {k: quote(k, v) for k, v in prices.items()}
    p = build_plan(h, plumbing_targets(led, "2026-11-19", prices), q, {k: True for k in q}, breaker(), WHEN)
    after_plumbing_plan(led, p, "2026-11-19")
    assert led.carry_over                                  # the 50% turnover cap cut it short
    assert plumbing_targets(led, "2026-11-20", prices) == {"P": PLUMBING_TARGETS}
    led.carry_over = False
    led.shares = {"SPY": 0.4, "IEF": 2.2}
    led.settled = 500 - 0.4 * 733 - 2.2 * 90
    held = plumbing_targets(led, "2026-11-23", prices)["P"]
    assert held["SPY"] == pytest.approx(0.4 * 733 / 500)   # same month, done: hold current weights


def test_ledger_persistence_and_real_path_guard(tmp_path):
    led = Ledger.plumbing_new("2026-11-19")
    led.save(tmp_path)
    assert Ledger.load("plumbing", tmp_path).settled == 500.0
    with pytest.raises(RuntimeError, match="refusing"):
        led.save()


def test_one_production_day_end_to_end(tmp_path):
    s = snapshot()
    led = Ledger.production_from_snapshot(s)
    led.reconcile_sleeve_d(s)
    p, h = approved_plan(s)
    fills = [simulate_fill(o, s.quotes[o.symbol], WHEN, h.equity) for o in p.orders]
    for f in fills:
        led.apply(f, WHEN)
    mark = led.mark(WHEN, MIDS(s))
    path = log_path(p.date, p.ledger, tmp_path)
    append(entries_for_plan(p, "morning") + [{"kind": "shadow fill", "fill": f.public()} for f in fills]
           + [{"kind": "ledger mark", **mark}], path)
    text = path.read_text(encoding="utf-8")
    assert scan_text(text) == []
    assert led.settled == pytest.approx(150 - sum(f.notional for f in fills))
    assert mark["weights_pct"]["SGOV"] == pytest.approx(90.0, abs=0.01)    # 90% SGOV, 10% QQQ after the sweep
