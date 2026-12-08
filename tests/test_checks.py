"""Order and position checks (IPS Sections 2 and 4), each at its boundary."""

import pytest

from src.portfolio.checks import Context, Order, check_order, passes


def ctx(**kw):
    base = dict(weights_after={"SPY": 0.20}, sleeve_weights_after={"A": 0.20}, held_before={},
                settled_cash=1.0, turnover_today=0.20, orders_today=1, sp500_members=frozenset({"AAPL"}))
    base.update(kw)
    return Context(**base)


def order(**kw):
    base = dict(symbol="SPY", side="buy", sleeve="A", pct_nav=0.20, bid=100.00, ask=100.01, time_et="09:46",
                preview_passed=True)
    base.update(kw)
    return Order(**base)


def failed(checks):
    return {c.rule for c in checks if not c.passed}


def test_clean_order_passes():
    assert passes(check_order(order(), ctx()))


@pytest.mark.parametrize("w, ok", [(0.35, True), (0.3501, False)])
def test_single_etf_cap(w, ok):
    assert passes(check_order(order(pct_nav=0.10), ctx(weights_after={"SPY": w}))) is ok


@pytest.mark.parametrize("w, ok", [(0.10, True), (0.1001, False)])
def test_single_stock_cap(w, ok):
    o = order(symbol="AAPL", sleeve="D", is_stock=True, pct_nav=0.05)
    c = ctx(weights_after={"AAPL": w}, sleeve_weights_after={"D": w})
    assert passes(check_order(o, c)) is ok


@pytest.mark.parametrize("size, ok", [(0.25, True), (0.2501, False)])
def test_single_order_cap(size, ok):
    assert passes(check_order(order(pct_nav=size), ctx(weights_after={"SPY": size}))) is ok


@pytest.mark.parametrize("turn, ok", [(0.50, True), (0.5001, False)])
def test_daily_turnover(turn, ok):
    assert passes(check_order(order(pct_nav=0.05), ctx(turnover_today=turn))) is ok


@pytest.mark.parametrize("n, ok", [(10, True), (11, False)])
def test_orders_per_day(n, ok):
    assert passes(check_order(order(pct_nav=0.05), ctx(orders_today=n))) is ok


@pytest.mark.parametrize("d, ok", [(0.15, True), (0.1501, False)])
def test_sleeve_d_cap(d, ok):
    o = order(symbol="QQQ", sleeve="D", pct_nav=0.05)
    assert passes(check_order(o, ctx(weights_after={"QQQ": d}, sleeve_weights_after={"D": d}))) is ok


def test_sh_psq_cap_and_sleeve_a_only():
    o = order(symbol="SH", pct_nav=0.05)
    assert passes(check_order(o, ctx(weights_after={"SH": 0.12, "PSQ": 0.08})))           # 20% combined
    assert not passes(check_order(o, ctx(weights_after={"SH": 0.12, "PSQ": 0.0801})))
    assert "whitelisted ETF (SH/PSQ: Sleeve A only)" in failed(check_order(order(symbol="SH", sleeve="D"), ctx()))


def test_non_whitelisted_and_non_sp500_rejected():
    assert "whitelisted ETF (SH/PSQ: Sleeve A only)" in failed(check_order(order(symbol="TQQQ"), ctx()))
    assert "whitelisted ETF (SH/PSQ: Sleeve A only)" in failed(check_order(order(symbol="AGG"), ctx()))
    stock = order(symbol="GME", sleeve="D", is_stock=True, pct_nav=0.01)
    assert "S&P 500 common stock, Sleeve B or D only" in failed(check_order(stock, ctx(weights_after={"GME": 0.01})))
    a_stock = order(symbol="AAPL", sleeve="A", is_stock=True, pct_nav=0.01)
    assert "S&P 500 common stock, Sleeve B or D only" in failed(check_order(a_stock, ctx(weights_after={"AAPL": 0.01})))


def test_no_shorting():
    s = order(side="sell", pct_nav=0.10)
    assert passes(check_order(s, ctx(held_before={"SPY": 0.10}, weights_after={"SPY": 0.0})))
    assert "no shorting: sell at most what is held" in failed(
        check_order(s, ctx(held_before={"SPY": 0.0999}, weights_after={"SPY": 0.0})))


def test_no_leverage_and_settled_cash():
    over = ctx(weights_after={"SPY": 0.35, "QQQ": 0.35, "IEF": 0.31})
    assert "no leverage: at most 100% invested" in failed(check_order(order(pct_nav=0.05), over))
    assert "settled cash covers the buy" in failed(check_order(order(pct_nav=0.20), ctx(settled_cash=0.19)))


@pytest.mark.parametrize("t, ok", [("09:45", False), ("09:46", True)])
def test_fractional_strictly_after_945(t, ok):
    # Section 2 allows 9:45 ("no earlier than"), Section 4 fractional needs strictly after (owner-confirmed)
    assert passes(check_order(order(time_et=t), ctx())) is ok


def test_whole_share_limit_order_may_go_at_945():
    o = order(kind="whole", order_type="limit", limit_price=100.01, time_et="09:45")
    assert passes(check_order(o, ctx()))


@pytest.mark.parametrize("ask, ok", [(100.199, True), (100.21, False)])
def test_fractional_spread_under_02_percent(ask, ok):
    # spread / mid: (100.199 - 100) / 100.0995 = 0.1988% passes; 100.21 -> 0.2098% fails
    assert passes(check_order(order(ask=ask), ctx())) is ok


def test_fractional_needs_market_order_and_preview():
    assert "fractional orders are market orders" in failed(check_order(order(order_type="limit"), ctx()))
    assert "review_equity_order preview passed" in failed(check_order(order(preview_passed=None), ctx()))
    assert "review_equity_order preview passed" in failed(check_order(order(preview_passed=False), ctx()))


@pytest.mark.parametrize("limit, ok", [(100.51, True), (100.52, False)])
def test_whole_share_limit_within_half_percent(limit, ok):
    # buy reference = ask 100.01: 100.51 / 100.01 - 1 = 0.49995%; 100.52 -> 0.50995%
    o = order(kind="whole", order_type="limit", limit_price=limit)
    assert passes(check_order(o, ctx())) is ok


def test_bad_quote_fails():
    assert "valid two-sided quote" in failed(check_order(order(bid=0.0), ctx()))
    assert "valid two-sided quote" in failed(check_order(order(bid=100.02, ask=100.01), ctx()))


@pytest.mark.parametrize("allowed, side, symbol, ok", [
    ("all", "buy", "SPY", True),
    ("reduce_only", "buy", "SPY", False),
    ("reduce_only", "sell", "SPY", True),
    ("reduce_only", "buy", "SGOV", True),          # moving to the cash ETF reduces risk
    ("liquidate", "buy", "SPY", False),
    ("none", "sell", "SPY", False),
])
def test_breaker_permission(allowed, side, symbol, ok):
    o = order(side=side, symbol=symbol, pct_nav=0.05)
    c = ctx(allowed=allowed, held_before={symbol: 0.5}, weights_after={symbol: 0.30})
    assert ("breaker state allows this order" not in failed(check_order(o, c))) is ok


def test_frozen_sleeve_blocked():
    assert "sleeve not frozen" in failed(check_order(order(), ctx(frozen_sleeves={"A"})))
