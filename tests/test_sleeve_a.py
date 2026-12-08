"""Sleeve A rule (preregistration/sleeve_a_trend/prereg.md): hand-computed construction,
independent EWMA check, 12-month excess return, start rule, and the lookahead suite."""

import numpy as np
import pandas as pd
import pytest

from src.backtest.data import MarketData, PointInTimeView
from src.backtest.engine import AccountSettings, run_backtest
from src.config import universe
from src.signals.sleeve_a_trend import (SleeveATrend, ewma_vol, first_start, target_weights,
                                        twelve_month_excess)
from tests.backtest_helpers import random_md
from tests.test_backtest_lookahead import lookahead_breaks

U9 = ["SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "IEF", "GLD", "DBC"]
ALL11 = U9 + ["SH", "PSQ"]


def test_universe_comes_from_config():
    assert list(universe().sleeve_a) == U9
    assert sorted(SleeveATrend().universe) == sorted(ALL11)


# --- construction, by hand ---------------------------------------------------------------
# vols: SPY .20 QQQ .25 IWM .25 EFA .20 EEM .25 TLT .15 IEF .05 GLD .15 DBC .20
# 1/vol: 5, 4, 4, 5, 4, 6.6667, 20, 6.6667, 5  -> sum 60.3333
# w: SPY 0.082873, QQQ 0.066298, IEF 0.331492, ...
VOLS = dict(zip(U9, [0.20, 0.25, 0.25, 0.20, 0.25, 0.15, 0.05, 0.15, 0.20]))
S = 5 + 4 + 4 + 5 + 4 + 20 / 3 + 20 + 20 / 3 + 5


def test_all_positive_equal_vol_weights_sum_to_one():
    w = target_weights({s: True for s in U9}, VOLS)
    assert sum(w.values()) == pytest.approx(1.0)
    assert w["SPY"] == pytest.approx(5 / S) and w["IEF"] == pytest.approx(20 / S)
    assert w["SPY"] * VOLS["SPY"] == pytest.approx(w["DBC"] * VOLS["DBC"])   # equal volatility


def test_negative_spy_qqq_go_to_half_weight_inverse_and_others_to_cash():
    trends = {s: s not in ("SPY", "QQQ", "DBC") for s in U9}
    w = target_weights(trends, VOLS)
    assert "SPY" not in w and "QQQ" not in w and "DBC" not in w
    assert w["SH"] == pytest.approx(0.5 * 5 / S)          # half of SPY's slot
    assert w["PSQ"] == pytest.approx(0.5 * 4 / S)         # half of QQQ's slot
    cash = 1 - sum(w.values())
    assert cash == pytest.approx((5 + 4) / S * 0.5 + 5 / S)   # half slots + DBC's whole slot


def test_inverse_cap_in_sleeve_terms():
    # SPY and QQQ dominate (vol 0.01 vs 1.0): slots 100/207 each -> SH, PSQ 0.241546 each = 0.483092
    # cap: 20% of NAV / 60% sleeve = 1/3 -> scaled pro rata to 1/6 each
    vols = {s: (0.01 if s in ("SPY", "QQQ") else 1.0) for s in U9}
    w = target_weights({s: s not in ("SPY", "QQQ") for s in U9}, vols)
    assert w["SH"] + w["PSQ"] == pytest.approx(1 / 3)
    assert w["SH"] == pytest.approx(1 / 6)


def test_single_etf_cap_in_sleeve_terms():
    # IEF at vol 0.001 would take ~99% of the sleeve; cap = 35% of NAV / 60% = 58.33%
    vols = {s: (0.001 if s == "IEF" else 1.0) for s in U9}
    w = target_weights({s: True for s in U9}, vols)
    assert w["IEF"] == pytest.approx(0.35 / 0.60)


# --- signal pieces ------------------------------------------------------------------------

def test_twelve_month_excess_hand_case():
    idx = pd.bdate_range("2020-01-01", "2021-03-31")
    tr = pd.Series(np.linspace(1.0, 1.5, len(idx)), idx)
    rf = pd.Series(0.0001, idx)
    date = idx[-1]                                      # 2021-03-31
    d0 = tr.loc[:"2020-03-31"].index[-1]                # 2020-03-31 (a Tuesday)
    n_days = int(((idx > d0) & (idx <= date)).sum())
    expected = tr.iloc[-1] / tr.loc[d0] - 1 - ((1.0001 ** n_days) - 1)
    assert twelve_month_excess(tr, rf, date, 12) == pytest.approx(expected)


def test_twelve_month_excess_needs_full_history():
    idx = pd.bdate_range("2020-06-01", "2021-03-31")
    assert twelve_month_excess(pd.Series(1.0, idx), pd.Series(0.0, idx), idx[-1], 12) is None


def test_ewma_vol_matches_independent_formula():
    # pandas ewm(com=60).std(): weights (1 - a)^i with a = 1/61, bias-corrected weighted variance
    rng = np.random.default_rng(0)
    r = pd.Series(rng.normal(0, 0.01, 300))
    a = 1 / 61
    x = r.to_numpy()[::-1]                               # newest first
    wts = (1 - a) ** np.arange(len(x))
    mean = (wts * x).sum() / wts.sum()
    var = (wts * (x - mean) ** 2).sum() / wts.sum()
    var *= wts.sum() ** 2 / (wts.sum() ** 2 - (wts ** 2).sum())
    assert ewma_vol(r) == pytest.approx(np.sqrt(var) * np.sqrt(252), rel=1e-10)


def test_ewma_vol_needs_60_returns():
    assert ewma_vol(pd.Series([0.01, -0.01] * 29)) is None
    assert ewma_vol(pd.Series([0.01, -0.01] * 30)) is not None


# --- strategy behaviour ------------------------------------------------------------------

MD = random_md(symbols=tuple(ALL11), n=1100, seed=13, start="2010-01-04", cycle_days=240)
ACC = AccountSettings(nav0=500, settlement_lag=1, min_order=1.0)


def test_decides_only_at_month_end():
    strat = SleeveATrend()
    mid = PointInTimeView(MD, 600)
    assert not mid.is_month_end() and strat.decide(mid) is None


def test_cash_until_full_history():
    v = PointInTimeView(MD, 30)
    while not v.is_month_end():
        v = PointInTimeView(MD, v._i + 1)
    assert SleeveATrend().decide(v) == {}


def test_targets_are_valid_and_trade():
    res = run_backtest(MD, SleeveATrend(), account=ACC)
    assert (res.trades.side == "buy").sum() >= 10 and (res.trades.side == "sell").sum() >= 5
    for targets in res.decisions.values():
        assert sum(targets.values()) <= 1 + 1e-9 and all(w > 0 for w in targets.values())
        assert not ({"SPY", "SH"} <= set(targets)) and not ({"QQQ", "PSQ"} <= set(targets))


def test_no_lookahead_future_scramble():
    cuts = [MD.calendar[k] for k in (300, 450, 640, 800, 1000)]
    assert lookahead_breaks(SleeveATrend(), MD, cuts) == []


def test_start_rule():
    # DBC starts 300 days late: start = first month-end at least 12 months after its first price
    md = random_md(symbols=tuple(ALL11), n=900, seed=2, start="2010-01-04")
    frames = [f.copy() for f in (md.adj_open, md.adj_close, md.raw_open, md.raw_close)]
    for f in frames:
        f.loc[f.index[:300], "DBC"] = np.nan
    md2 = MarketData(*frames, md.rf)
    first_dbc = md2.adj_close["DBC"].first_valid_index()
    s = first_start(md2)
    assert s >= first_dbc + pd.DateOffset(months=12)
    assert PointInTimeView(md2, md2.calendar.get_loc(s)).is_month_end()
    prev_month_ends = [d for d in md2.calendar if d < s and PointInTimeView(md2, md2.calendar.get_loc(d)).is_month_end()]
    assert not prev_month_ends or prev_month_ends[-1] < first_dbc + pd.DateOffset(months=12)
