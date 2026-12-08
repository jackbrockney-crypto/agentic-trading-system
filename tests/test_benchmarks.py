"""60/40 benchmark construction, checked by hand."""

import numpy as np
import pandas as pd
import pytest

from src.analytics.benchmarks import full_months, month_end_flags, rebalanced_portfolio, target_6040, to_monthly

W = {"SPY": 0.6, "AGG": 0.4}


def test_weights_and_tickers_come_from_config():
    assert target_6040() == {"SPY": 0.60, "AGG": 0.40}


def test_rebalance_at_month_end_vs_drift_within_month():
    # Start 60/40 at the close of 2024-01-30.
    # 01-31: SPY +10%, AGG 0 -> rp = 0.6 * 0.10 = 6%. Month-end: reset to 60/40.
    # 02-01: SPY +10% again -> rp = 6% exactly (without the reset, SPY's weight would be
    #        0.66 / 1.06 = 0.622642 and rp = 6.2264%).
    # 02-02: SPY -10%. No reset since 01-31, so weights drifted: SPY 0.66 / 1.06 = 0.622642
    #        -> rp = -6.22642%.
    idx = pd.DatetimeIndex(["2024-01-31", "2024-02-01", "2024-02-02"])
    R = pd.DataFrame({"SPY": [0.10, 0.10, -0.10], "AGG": [0.0, 0.0, 0.0]}, index=idx)
    p = rebalanced_portfolio(R, W)
    assert p.iloc[0] == pytest.approx(0.06)
    assert p.iloc[1] == pytest.approx(0.06)
    assert p.iloc[2] == pytest.approx(-0.6 * 1.1 / 1.06 * 0.10)


def test_month_end_detected_when_month_ends_on_a_holiday():
    # 2024-03-29 was Good Friday (market closed): 03-28 is March's last trading day.
    idx = pd.DatetimeIndex(["2024-03-27", "2024-03-28", "2024-04-01", "2024-04-02"])
    assert month_end_flags(idx).tolist() == [False, True, False, False]


def test_no_lookahead_future_return_does_not_change_past():
    idx = pd.bdate_range("2024-01-02", periods=40)
    rng = np.random.default_rng(1)
    R = pd.DataFrame(rng.normal(0, 0.01, (40, 2)), index=idx, columns=["SPY", "AGG"])
    base = rebalanced_portfolio(R, W)
    R2 = R.copy()
    R2.iloc[30:] = 0.5  # change only the future
    pd.testing.assert_series_equal(base.iloc[:30], rebalanced_portfolio(R2, W).iloc[:30])


def test_missing_returns_raise():
    R = pd.DataFrame({"SPY": [0.01, np.nan], "AGG": [0.0, 0.0]}, index=pd.bdate_range("2024-01-02", periods=2))
    with pytest.raises(ValueError):
        rebalanced_portfolio(R, W)


def test_to_monthly_compounds():
    # Jan: +10% then -10% -> 1.1 * 0.9 - 1 = -1%; Feb: +5%
    r = pd.Series([0.10, -0.10, 0.05], index=pd.DatetimeIndex(["2024-01-30", "2024-01-31", "2024-02-01"]))
    mon = to_monthly(r)
    assert mon.loc["2024-01-31"] == pytest.approx(-0.01)
    assert mon.loc["2024-02-29"] == pytest.approx(0.05)


def test_full_months_drops_partial_first_and_last():
    idx = pd.bdate_range("2024-01-15", "2024-04-10")  # starts mid-Jan, ends mid-Apr
    r = pd.Series(0.001, index=idx)
    mon = full_months(r, start_close=pd.Timestamp("2024-01-12"))
    assert list(mon.index.strftime("%Y-%m")) == ["2024-02", "2024-03"]


def test_full_months_keeps_complete_edges():
    idx = pd.bdate_range("2024-02-01", "2024-03-29")  # 03-29 is March's last business day
    r = pd.Series(0.001, index=idx)
    mon = full_months(r, start_close=pd.Timestamp("2024-01-31"))
    assert list(mon.index.strftime("%Y-%m")) == ["2024-02", "2024-03"]
