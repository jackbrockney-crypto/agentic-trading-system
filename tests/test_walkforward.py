"""Walk-forward runner: selection uses training data only, test periods tile the window,
the out-of-sample run is continuous, and nothing leaks from the future."""

from dataclasses import dataclass

import numpy as np
import pandas as pd
import pytest

from src.analytics.metrics import sharpe
from src.backtest.engine import AccountSettings, FlatBpsCost, run_backtest
from src.backtest.strategies.ma_filter import MovingAverageFilter
from src.backtest.walkforward import walk_forward
from tests.backtest_helpers import random_md, scramble_after

ACC = AccountSettings(nav0=500, settlement_lag=1, min_order=1.0)
COST = FlatBpsCost(5)
MD = random_md(n=1600, seed=11, cycle_days=300)
START, END = MD.calendar[0], MD.calendar[-1]
GRID = [{"window": 20}, {"window": 50}, {"window": 150}]


def ma(params):
    return MovingAverageFilter("SPY", params["window"])


@pytest.fixture(scope="module")
def wf():
    return walk_forward(MD, ma, GRID, START, END, costs=COST, account=ACC, test_months=12, min_train_years=2)


def test_test_periods_tile_the_window(wf):
    sels = wf.selections
    assert sels[0].test_start == MD.calendar[MD.calendar.searchsorted(START + pd.DateOffset(years=2))]
    for a, b in zip(sels, sels[1:]):
        assert a.test_end < b.test_start                                   # no overlap
        assert (b.test_start - a.test_end).days <= 4                       # no gap beyond a weekend/holiday
    assert all(s.train_end < s.test_start for s in sels)
    assert all(s.train_start == START for s in sels)                       # expanding window
    assert len(sels) >= 3


def test_selection_is_best_training_sharpe(wf):
    for s in wf.selections:
        # recompute every grid point's training Sharpe independently
        for p in GRID:
            r = run_backtest(MD, ma(p), START, s.train_end, costs=COST, account=ACC).returns
            assert s.scores[f"window={p['window']}"] == pytest.approx(sharpe(r, MD.rf.reindex(r.index), 252))
        best = max(s.scores.values())
        assert s.scores[f"window={s.params['window']}"] == best


def test_oos_starts_at_first_test_period(wf):
    assert wf.oos.nav.index[0] == wf.selections[0].test_start
    assert wf.oos.nav.index[-1] == END


def test_selection_ignores_data_after_training_end(wf):
    k = 1
    s = wf.selections[k]
    alt = walk_forward(scramble_after(MD, s.train_end), ma, GRID, START, END, costs=COST, account=ACC,
                       test_months=12, min_train_years=2)
    assert alt.selections[k].scores == pytest.approx(s.scores)
    assert alt.selections[k].params == s.params
    for a, b in zip(wf.selections[:k], alt.selections[:k]):
        assert a.params == b.params


def test_oos_has_no_lookahead(wf):
    for t in (wf.selections[1].test_start + pd.Timedelta(days=40), wf.selections[2].test_end):
        t = MD.calendar[MD.calendar.searchsorted(t)]
        alt = walk_forward(scramble_after(MD, t), ma, GRID, START, END, costs=COST, account=ACC,
                           test_months=12, min_train_years=2)
        assert {d: v for d, v in wf.oos.decisions.items() if d <= t} == \
               {d: v for d, v in alt.oos.decisions.items() if d <= t}
        assert np.allclose(wf.oos.nav.loc[:t], alt.oos.nav.loc[:t], rtol=0, atol=1e-9)


@dataclass
class Hold:
    symbol: str
    name: str = "hold"

    @property
    def universe(self):
        return [self.symbol]

    def decide(self, view):
        return {self.symbol: 1.0} if self.symbol in view.available() else None


def test_holdings_carry_across_period_boundaries():
    # GOOD rises steadily with low noise, BAD is pure noise: every period picks GOOD. The
    # stitched out-of-sample run must then equal one plain run holding GOOD from the first
    # test day, with no forced sale and rebuy at each boundary.
    rng = np.random.default_rng(5)
    idx = pd.bdate_range("2010-01-04", periods=1200)
    good = 100 * np.cumprod(1 + 0.0006 + rng.normal(0, 0.002, 1200))
    bad = 100 * np.cumprod(1 + rng.normal(0, 0.02, 1200))
    from src.backtest.data import MarketData
    px = pd.DataFrame({"GOOD": good, "BAD": bad}, index=idx)
    md = MarketData(px, px, px, px, pd.Series(0.0001, index=idx))
    grid = [{"symbol": "BAD"}, {"symbol": "GOOD"}]
    res = walk_forward(md, lambda p: Hold(p["symbol"]), grid, idx[0], idx[-1], costs=COST, account=ACC,
                       test_months=12, min_train_years=2)
    assert all(s.params == {"symbol": "GOOD"} for s in res.selections)
    plain = run_backtest(md, Hold("GOOD"), res.selections[0].test_start, idx[-1], costs=COST, account=ACC)
    pd.testing.assert_series_equal(res.oos.nav, plain.nav)
    assert (res.oos.trades.side == "sell").sum() == 0


def test_single_point_grid_is_one_plain_run():
    res = walk_forward(MD, ma, [{"window": 50}], START, END, costs=COST, account=ACC)
    plain = run_backtest(MD, ma({"window": 50}), START, END, costs=COST, account=ACC)
    pd.testing.assert_series_equal(res.oos.nav, plain.nav)
    assert res.selections[0].train_start is None


def test_zero_volatility_training_run_ranks_last():
    # A parameter that never invests (window longer than the data) has an undefined Sharpe.
    grid = [{"window": 5000}, {"window": 50}]
    res = walk_forward(MD, ma, grid, START, END, costs=COST, account=ACC, test_months=12, min_train_years=2)
    assert all(s.params == {"window": 50} for s in res.selections)


def test_window_too_short_raises():
    with pytest.raises(ValueError, match="too short"):
        walk_forward(MD, ma, GRID, START, MD.calendar[300], account=ACC, test_months=12, min_train_years=5)
