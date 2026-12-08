"""Sleeve A v2 construction (pre-registration Section 5) against hand-computed weights, plus the
lookahead suite. Same vols as tests/test_sleeve_a.py:
SPY .20 QQQ .25 IWM .25 EFA .20 EEM .25 TLT .15 IEF .05 GLD .15 DBC .20
1/vol: 5, 4, 4, 5, 4, 6.6667, 20, 6.6667, 5 (sum 60.3333)."""

import pytest

from src.signals.sleeve_a_trend import target_weights
from src.signals.sleeve_a_v2 import SleeveAV2, target_weights_v2
from tests.test_backtest_lookahead import lookahead_breaks
from tests.test_sleeve_a import ACC, MD, U9, VOLS
from src.backtest.engine import run_backtest

S = 5 + 4 + 4 + 5 + 4 + 20 / 3 + 20 + 20 / 3 + 5
CAP = 0.35 / 0.60


def test_all_positive_is_identical_to_v1():
    t = {s: True for s in U9}
    assert target_weights_v2(t, VOLS) == pytest.approx(target_weights(t, VOLS))


def test_negative_capital_is_redistributed_not_cash():
    # SPY, QQQ, DBC negative. SH = 0.5 x 5/S, PSQ = 0.5 x 4/S (as v1).
    # Remaining 1 - 4.5/S spread over P = IWM 4, EFA 5, EEM 4, TLT 6.667, IEF 20, GLD 6.667 (sum 46.333)
    trends = {s: s not in ("SPY", "QQQ", "DBC") for s in U9}
    w = target_weights_v2(trends, VOLS)
    assert w["SH"] == pytest.approx(0.5 * 5 / S) and w["PSQ"] == pytest.approx(0.5 * 4 / S)
    rem = 1 - 4.5 / S
    p_sum = 4 + 5 + 4 + 20 / 3 + 20 + 20 / 3
    assert w["IEF"] == pytest.approx(rem * 20 / p_sum)
    assert w["IWM"] == pytest.approx(rem * 4 / p_sum)
    assert sum(w.values()) == pytest.approx(1.0)                      # fully invested
    assert "SPY" not in w and "QQQ" not in w and "DBC" not in w


def test_held_assets_keep_equal_volatility():
    trends = {s: s in ("TLT", "IEF", "GLD") for s in U9}
    w = target_weights_v2(trends, VOLS)
    assert w["TLT"] * VOLS["TLT"] == pytest.approx(w["GLD"] * VOLS["GLD"])


def test_cap_spillover():
    # Only IEF and GLD positive (no SH/PSQ: SPY and QQQ negative -> SH, PSQ held). Use vols where
    # IEF would exceed the cap: IEF .05 (inv 20), GLD .15 (inv 6.667).
    # SH = 0.5 x 5/S, PSQ = 0.5 x 4/S; rem = 1 - 4.5/S = 0.925414
    # IEF share = rem x 20/26.667 = 0.694 > cap 0.5833 -> IEF pinned at cap; GLD gets rem - cap
    trends = {s: s in ("IEF", "GLD") for s in U9}
    w = target_weights_v2(trends, VOLS)
    rem = 1 - 4.5 / S
    assert w["IEF"] == pytest.approx(CAP)
    assert w["GLD"] == pytest.approx(rem - CAP)
    assert sum(w.values()) == pytest.approx(1.0)


def test_single_positive_asset_holds_cap_rest_cash():
    trends = {s: s == "IEF" for s in U9}
    w = target_weights_v2(trends, VOLS)
    assert w["IEF"] == pytest.approx(CAP)
    cash = 1 - sum(w.values())
    assert cash == pytest.approx(1 - CAP - 4.5 / S)                   # cap binds, remainder is cash


def test_no_positive_assets_only_inverse_plus_cash():
    w = target_weights_v2({s: False for s in U9}, VOLS)
    assert set(w) == {"SH", "PSQ"}
    assert w["SH"] == pytest.approx(0.5 * 5 / S)


def test_inverse_cap_freed_capital_goes_to_p():
    # SPY/QQQ dominate: SH + PSQ capped at 1/3; the capital freed by that cap is not in SH/PSQ,
    # so it goes to P (here: all other 7 assets, equal vol 1.0 -> equal weights).
    vols = {s: (0.01 if s in ("SPY", "QQQ") else 1.0) for s in U9}
    w = target_weights_v2({s: s not in ("SPY", "QQQ") for s in U9}, vols)
    assert w["SH"] + w["PSQ"] == pytest.approx(1 / 3)
    assert w["IEF"] == pytest.approx((2 / 3) / 7)
    assert sum(w.values()) == pytest.approx(1.0)


def test_never_above_100_percent_and_never_above_cap():
    import itertools
    for bits in itertools.islice(itertools.product([True, False], repeat=9), 0, 512, 7):
        w = target_weights_v2(dict(zip(U9, bits)), VOLS)
        assert sum(w.values()) <= 1 + 1e-9 and max(w.values(), default=0) <= CAP + 1e-9


def test_strategy_trades_and_has_no_lookahead():
    res = run_backtest(MD, SleeveAV2(), account=ACC)
    assert (res.trades.side == "buy").sum() >= 10 and (res.trades.side == "sell").sum() >= 5
    cuts = [MD.calendar[k] for k in (300, 450, 640, 800, 1000)]
    assert lookahead_breaks(SleeveAV2(), MD, cuts) == []
