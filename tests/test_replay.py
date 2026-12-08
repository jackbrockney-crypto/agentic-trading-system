"""Breaker replay: the state machine's trip dates must match an independent drawdown calculation."""

import numpy as np
import pandas as pd
import pytest

from src.config import limits
from src.portfolio.replay import build_report, independent_crossings, replay
from tests.test_public_outputs import FORBIDDEN


def path_nav():
    # Two underwater episodes: -25% then recover; later -12% then recover. Small daily steps
    # (under 3%) except one deliberate -4% day, so day halts are countable.
    steps = ([0.01] * 20 + [-0.02] * 14 + [0.02] * 25 + [0.005] * 10 +
             [-0.04] + [-0.02] * 4 + [0.015] * 15 + [0.0] * 5)
    idx = pd.bdate_range("2010-01-04", periods=len(steps) + 1)
    return pd.Series(100 * np.cumprod([1.0] + [1 + s for s in steps]), index=idx)


def test_state_machine_matches_independent_calculation():
    nav = path_nav()
    _, events = replay(nav)
    lim = limits()
    sm = lambda t: [e.ts.tz_localize(None).normalize() for e in events if e.type == t]  # noqa: E731
    assert sm("TRIP_PAUSE") == independent_crossings(nav, lim["breakers.drawdown_pause"])
    assert sm("TRIP_SHUTDOWN") == independent_crossings(nav, lim["breakers.drawdown_shutdown"])
    assert len(sm("TRIP_PAUSE")) == 2 and len(sm("TRIP_SHUTDOWN")) == 1


def test_owner_simulation_clears_after_recovery_and_never_trips_dead_man():
    _, events = replay(path_nav())
    types = [e.type for e in events]
    assert types.count("CLEAR_PAUSE") == 2 and types.count("CLEAR_SHUTDOWN") == 1
    assert "TRIP_CLOSE_ONLY" not in types


def test_day_halt_counted():
    _, events = replay(path_nav())
    assert sum(e.type == "TRIP_DAY_HALT" for e in events) == 1     # the single -4% day


def test_report_is_public_safe(tmp_path):
    nav = path_nav()
    tl, ev = replay(nav)
    text = build_report(nav, tl, ev, pd.Timestamp("2026-11-18"), label="synthetic", out_dir=tmp_path).read_text(encoding="utf-8")
    assert "| YES |" in text and "| NO |" not in text
    for label, pattern in FORBIDDEN.items():
        assert not pattern.search(text), label


def test_real_60_40_replay_trips_in_2008():
    """Real data (skipped if the Tiingo cache is empty): the 60/40 benchmark trips the pause and
    then the shutdown during 2008, and the two methods agree."""
    from src.data.cache import read_cached
    from src.analytics.benchmarks import rebalanced_portfolio, target_6040
    from tests.conftest import REAL_CACHE_DIR          # read-only use of the real cache
    spy = read_cached("tiingo", "SPY", REAL_CACHE_DIR)
    agg = read_cached("tiingo", "AGG", REAL_CACHE_DIR)
    if spy is None or agg is None:
        pytest.skip("no cached prices")
    rets = pd.concat([spy["adjClose"].pct_change().rename("SPY"), agg["adjClose"].pct_change().rename("AGG")],
                     axis=1, join="inner").dropna().loc[:"2023-11-17"]
    nav = (1 + rebalanced_portfolio(rets, target_6040())).cumprod()
    _, events = replay(nav)
    pauses = [e.ts.date() for e in events if e.type == "TRIP_PAUSE"]
    shuts = [e.ts.date() for e in events if e.type == "TRIP_SHUTDOWN"]
    assert any(d.year == 2008 for d in pauses) and any(d.year == 2008 for d in shuts)
    lim = limits()
    assert [pd.Timestamp(d) for d in pauses] == independent_crossings(nav, lim["breakers.drawdown_pause"])
    assert [pd.Timestamp(d) for d in shuts] == independent_crossings(nav, lim["breakers.drawdown_shutdown"])
