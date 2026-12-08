"""Volatility overlay (IPS Section 6), hand-computed."""

from math import sqrt

import numpy as np
import pandas as pd
import pytest

from src.portfolio.overlay import apply_overlay, realized_vol

IDX = pd.bdate_range("2024-01-01", periods=25)


def rets(**cols):
    return pd.DataFrame(cols, index=IDX)


# X alternates +2% / -2%: sample std over 20 days = 0.02 x sqrt(20/19) = 0.020520
# annualized: 0.020520 x sqrt(252) = 0.325742
ALT = [0.02 if i % 2 == 0 else -0.02 for i in range(25)]
VOL_X = 0.02 * sqrt(20 / 19) * sqrt(252)


def test_realized_vol_hand_value():
    assert realized_vol({"X": 1.0}, rets(X=ALT)) == pytest.approx(VOL_X)


def test_scale_down_a_only_and_cash_topup():
    # Sleeve A 50% in X (portfolio vol 0.5 x 0.325742 = 0.162871); target 12% -> scale 0.736776
    r = rets(X=ALT, Y=[0.0] * 25, SGOV=[0.0] * 25)
    w, scale, vol = apply_overlay({"A": {"X": 0.5}, "D": {"Y": 0.10}}, r)
    assert vol == pytest.approx(0.5 * VOL_X)
    assert scale == pytest.approx(0.12 / (0.5 * VOL_X))
    assert w["X"] == pytest.approx(0.5 * scale)
    assert w["Y"] == pytest.approx(0.10)                      # Sleeve D never scaled
    assert sum(w.values()) == pytest.approx(1.0)              # remainder in the cash ETF
    assert w["SGOV"] == pytest.approx(1 - 0.5 * scale - 0.10)


def test_below_target_is_not_scaled_up():
    r = rets(X=[0.001 if i % 2 else -0.001 for i in range(25)])
    w, scale, _ = apply_overlay({"A": {"X": 0.6}}, r)
    assert scale == 1.0 and w["X"] == pytest.approx(0.6)       # never levers up


def test_all_cash_plan_is_untouched():
    w, scale, vol = apply_overlay({"A": {}, "B": {}}, rets(SGOV=[0.0] * 25))
    assert w == {"SGOV": pytest.approx(1.0)} and scale == 1.0 and vol == 0.0


def test_needs_a_full_window():
    short = pd.DataFrame({"X": [0.01] * 10}, index=pd.bdate_range("2024-01-01", periods=10))
    with pytest.raises(ValueError, match="20 complete days"):
        realized_vol({"X": 1.0}, short)
    gap = rets(X=ALT)
    gap.iloc[-3, 0] = np.nan
    with pytest.raises(ValueError):
        realized_vol({"X": 1.0}, gap)
