"""Lookahead suite (docs/backtest-design.md, Section 3.4).

The core check is the FUTURE SCRAMBLE: replace everything after day t with unrelated random
data and rerun. A strategy and engine without lookahead must produce identical decisions
and identical NAV on every day up to t. Two "teeth" tests prove the check catches cheating.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd
import pytest

from src.backtest.data import LookaheadError, MarketData, PointInTimeView
from src.backtest.engine import AccountSettings, FlatBpsCost, run_backtest
from src.backtest.strategies.ma_filter import MovingAverageFilter
from tests.backtest_helpers import Scripted, make_md, random_md, scramble_after

ACC = AccountSettings(nav0=500, settlement_lag=1, min_order=1.0)


@dataclass
class MonthlyMomentum:
    """Toy rotation: at each month-end hold whichever asset had the higher 60-day return."""
    name: str = "toy_momentum"
    universe: tuple = ("SPY", "AGG")

    def decide(self, view: PointInTimeView):
        if not view.is_month_end():
            return None
        rets = {s: view.total_return_index(s, 61) for s in self.universe}
        if any(len(r) < 61 for r in rets.values()):
            return {}
        best = max(self.universe, key=lambda s: rets[s].iloc[-1] / rets[s].iloc[0])
        return {best: 1.0}


@dataclass
class Sneaky:
    """Cheats through a private attribute: reads tomorrow's total-return index."""
    name: str = "sneaky"
    universe: tuple = ("SPY",)

    def decide(self, view):
        i = view._i
        tr = view._md.tr["SPY"]
        if i + 1 >= len(tr):
            return {}
        return {"SPY": 1.0} if tr.iloc[i + 1] > tr.iloc[i] else {}


@dataclass
class Peeking:
    """Cheats through the public API: asks for tomorrow's value."""
    name: str = "peeking"
    universe: tuple = ("SPY",)

    def decide(self, view):
        nxt = view._md.calendar[min(view._i + 1, len(view._md.calendar) - 1)]
        view.value_at("SPY", nxt)
        return {}


def lookahead_breaks(strategy, md: MarketData, cuts) -> list:
    """Dates t where scrambling data after t changed any decision or NAV up to t."""
    base = run_backtest(md, strategy, costs=FlatBpsCost(5), account=ACC)
    broken = []
    for t in cuts:
        alt = run_backtest(scramble_after(md, t), strategy, costs=FlatBpsCost(5), account=ACC)
        same_dec = {d: v for d, v in base.decisions.items() if d <= t} == {d: v for d, v in alt.decisions.items() if d <= t}
        same_nav = np.allclose(base.nav.loc[:t].to_numpy(), alt.nav.loc[:t].to_numpy(), rtol=0, atol=1e-9)
        if not (same_dec and same_nav):
            broken.append(t)
    return broken


MD = random_md(n=800, seed=3)
CUTS = [MD.calendar[k] for k in (120, 210, 260, 333, 420, 555, 690, 798)]
HONEST = [MovingAverageFilter("SPY", 200), MovingAverageFilter("SPY", 50), MonthlyMomentum()]


@pytest.mark.parametrize("strategy", HONEST, ids=lambda s: s.name)
def test_future_scramble_changes_nothing_up_to_t(strategy):
    assert lookahead_breaks(strategy, MD, CUTS) == []


@pytest.mark.parametrize("strategy", HONEST, ids=lambda s: s.name)
def test_strategies_actually_trade(strategy):
    # A scramble test on a strategy that never trades would prove nothing: require several
    # entries AND exits, so the cut dates fall around real switches.
    t = run_backtest(MD, strategy, account=ACC).trades
    assert (t.side == "buy").sum() >= 3 and (t.side == "sell").sum() >= 2


def test_teeth_sneaky_cheater_is_caught_by_scramble():
    assert lookahead_breaks(Sneaky(), MD, CUTS) != []


def test_teeth_peeking_cheater_raises():
    with pytest.raises(LookaheadError):
        run_backtest(MD, Peeking(), account=ACC)


def test_spike_on_decision_day_earns_nothing():
    # SPY flat at 100, jumps +10% at the close of d2, flat after. A strategy that buys on the
    # jump decides at d2's close and fills at d3's open (110): it never earns the jump.
    md = make_md({"SPY": [100, 100, 100, 110, 110]}, {"SPY": [100, 100, 110, 110, 110]})

    @dataclass
    class BuyTheJump:
        name: str = "buy_the_jump"
        universe: tuple = ("SPY",)

        def decide(self, view):
            r = view.returns("SPY")
            return {"SPY": 1.0} if len(r) and r.iloc[-1] > 0.05 else None

    res = run_backtest(md, BuyTheJump(), account=ACC)
    assert res.trades.iloc[0].date == md.calendar[3]
    assert res.returns.abs().max() == pytest.approx(0.0, abs=1e-12)


def test_view_never_returns_future_rows():
    for k in (0, 57, 250, 799):
        v = PointInTimeView(MD, k)
        assert v.total_return_index("SPY").index.max() == MD.calendar[k]
        for s in (v.returns("AGG"), v.rf()):
            assert s.empty or s.index.max() <= MD.calendar[k]
    assert PointInTimeView(MD, 0).returns("SPY").empty   # no return exists on day one


def test_total_return_index_ignores_back_adjustment_for_future_dividend():
    # Tiingo rescales every earlier adjusted price when a dividend is paid. Simulate a 2%
    # dividend going ex on day 6: all adjusted prices before day 6 shrink by 2%. The
    # forward-built index on days 0-5 must not change.
    closes = [100, 101, 102, 101, 103, 104, 102, 103]
    md_before = make_md({"X": closes}, {"X": closes})
    back_adj = [c * 0.98 for c in closes[:6]] + closes[6:]
    md_after = make_md({"X": back_adj}, {"X": back_adj})
    a = PointInTimeView(md_before, 5).total_return_index("X")
    b = PointInTimeView(md_after, 5).total_return_index("X")
    pd.testing.assert_series_equal(a, b)


def test_month_end_flag_uses_calendar_not_prices():
    v = PointInTimeView(MD, 0)
    alt = PointInTimeView(scramble_after(MD, MD.calendar[0]), 0)
    assert v.is_month_end() == alt.is_month_end()
    # last day in the data falls back to the business-day calendar
    md = make_md({"A": [1.0] * 3}, {"A": [1.0] * 3}, start="2024-01-29")   # Jan 29, 30, 31
    assert PointInTimeView(md, 2).is_month_end() is True
    md2 = make_md({"A": [1.0] * 3}, {"A": [1.0] * 3}, start="2024-01-24")  # ends Jan 26
    assert PointInTimeView(md2, 2).is_month_end() is False
