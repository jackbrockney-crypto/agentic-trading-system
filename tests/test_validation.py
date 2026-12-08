"""The independent pandas implementation agrees with the engine (synthetic data, temp logs),
and the cost-recompute check catches a wrong cost."""

import pandas as pd
import pytest

from src.backtest.costs import ConfiguredCost
from src.backtest.engine import AccountSettings
from src.backtest.lockbox import Registration
from src.backtest.research import run_research
from src.backtest.strategies.ma_filter import MovingAverageFilter
from src.backtest.validation import independent_check, ma_filter_vectorized
from tests.backtest_helpers import random_md

MD = random_md(symbols=("SPY",), n=1500, seed=21, start="2012-01-03", cycle_days=200)
REG = Registration("ma50_spy", "engine_validation", pd.Timestamp("2030-01-01"), "test")


@pytest.fixture(scope="module")
def base():
    acc = AccountSettings(nav0=500, settlement_lag=1, min_order=1.0, cash_drag_annual=0.0009)
    return run_research(MD, REG, lambda p: MovingAverageFilter("SPY", p["window"]), [{"window": 50}],
                        MD.calendar[50], costs=ConfiguredCost(), account=acc)


def test_vectorized_matches_engine_zero_cost(base):
    chk = independent_check(MD, base, window=50)
    assert chk["passed"], chk
    assert chk["max_abs_diff"] < 1e-12 and chk["trades"] >= 10


def test_net_run_costs_recompute_exactly(base):
    chk = independent_check(MD, base, window=50)
    assert chk["same_trades"] and chk["cost_identity"], chk


def test_check_catches_a_wrong_cost(base):
    base.oos.trades.loc[3, "cost"] += 0.01
    try:
        assert not independent_check(MD, base, window=50)["cost_identity"]
    finally:
        base.oos.trades.loc[3, "cost"] -= 0.01


def test_vectorized_differs_if_engine_had_lookahead(base):
    # Sanity: shifting the vectorized signal one day earlier (lookahead) must NOT match.
    g = base.gross
    honest = ma_filter_vectorized(MD.adj_open["SPY"], MD.adj_close["SPY"], MD.rf, g.nav.index[0], g.nav.index[-1], 50,
                                  g.settings.cash_drag_annual)
    cheat_close = MD.adj_close["SPY"].copy()
    cheat = ma_filter_vectorized(MD.adj_open["SPY"], cheat_close.shift(-1).ffill(), MD.rf, g.nav.index[0],
                                 g.nav.index[-1], 50, g.settings.cash_drag_annual)
    assert (honest - g.returns.reindex(honest.index)).abs().max() < 1e-12
    assert (cheat - honest).abs().max() > 1e-3


def test_tearsheet_renders_and_is_public_safe(base, tmp_path):
    import numpy as np
    from src.analytics.metrics import FF6_COLS
    from src.backtest.validation import build_tearsheet
    from tests.test_public_outputs import FORBIDDEN
    rng = np.random.default_rng(3)
    idx = MD.calendar
    ff_d = pd.DataFrame(rng.normal(0, 0.004, (len(idx), 6)), idx, columns=FF6_COLS)
    ff_m = (1 + ff_d).resample("ME").prod() - 1
    path = build_tearsheet(MD, {"base": base}, pd.Timestamp("2026-11-18"), ff_d, ff_m, out_dir=tmp_path)
    text = path.read_text(encoding="utf-8")
    for heading in ("Sharpe ratio", "Fama-French", "t-stat, HAC (headline)", "M-squared", "Expected Shortfall"):
        assert heading in text
    for label, pattern in FORBIDDEN.items():
        assert not pattern.search(text), label
