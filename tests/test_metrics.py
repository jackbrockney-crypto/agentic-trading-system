"""Metrics against hand-computed values (CLAUDE.md: test metrics against hand-computed values).

Each expected number is derived in the comments from the toy inputs below, using simple
arithmetic you can check with a calculator. ppy=1 means "per period, no annualization".
"""

from math import sqrt

import numpy as np
import pandas as pd
import pytest

from src.analytics import metrics as m

IDX5 = pd.date_range("2024-01-31", periods=5, freq="ME")


def s(values, name="r", idx=None):
    return pd.Series(values, index=idx if idx is not None else IDX5[: len(values)], name=name, dtype=float)


# Portfolio:  r = [2%, -1%, 3%, -2%, 1%]
#   mean = 0.03 / 5 = 0.006
#   deviations = .014, -.016, .024, -.026, .004; squares sum to 0.00172
#   sample variance = 0.00172 / 4 = 0.00043, so sd = sqrt(0.00043) = 0.0207364
R = s([0.02, -0.01, 0.03, -0.02, 0.01])
ZERO = s([0.0] * 5, "rf")
RF1 = s([0.001] * 5, "rf")
# Market / benchmark: [1%, -2%, 3%, 0%, 2%]
#   mean = 0.008; deviations .002, -.028, .022, -.008, .012; squares sum to 0.00148
#   sample variance = 0.00037, sd = 0.0192354
MKT = s([0.01, -0.02, 0.03, 0.00, 0.02], "mkt")


# --- Sharpe ------------------------------------------------------------------------

def test_sharpe_per_period():
    # 0.006 / 0.0207364 = 0.289346
    assert m.sharpe(R, ZERO, ppy=1) == pytest.approx(0.289346, abs=1e-6)


def test_sharpe_subtracts_rf():
    # (0.006 - 0.001) / 0.0207364 = 0.241121 (a constant rf leaves the sd unchanged)
    assert m.sharpe(R, RF1, ppy=1) == pytest.approx(0.241121, abs=1e-6)


def test_sharpe_zero_volatility_is_undefined_not_infinite():
    # constant positive excess return: mean / 0 must not become +infinity
    assert np.isnan(m.sharpe(s([0.01] * 5), ZERO, ppy=1))


def test_sharpe_annualizes_by_sqrt_ppy():
    # monthly: 0.289346 * sqrt(12) = 1.002323
    assert m.sharpe(R, ZERO, ppy=12) == pytest.approx(0.289346 * sqrt(12), abs=1e-5)


# --- Sortino -----------------------------------------------------------------------

def test_sortino_per_period():
    # downside parts: 0, -.01, 0, -.02, 0 -> squares .0001 + .0004 = .0005
    # mean over all N=5: .0001 -> downside deviation = .01
    # Sortino = 0.006 / 0.01 = 0.6
    assert m.sortino(R, ZERO, ppy=1) == pytest.approx(0.6)


def test_sortino_no_downside_is_infinite():
    assert m.sortino(s([0.01, 0.02, 0.03]), s([0.0] * 3, "rf"), ppy=1) == float("inf")


# --- Max drawdown ------------------------------------------------------------------

def test_max_drawdown_spanning_several_periods():
    # r = +10%, -10%, -10%, +5%, +30% -> wealth 1.10, 0.99, 0.891, 0.93555, 1.216215
    # peak 1.10 (period 1), trough 0.891 (period 3): 0.891 / 1.10 - 1 = -19%
    # recovers above 1.10 in period 5
    dd = m.max_drawdown(s([0.10, -0.10, -0.10, 0.05, 0.30]))
    assert dd.max_drawdown == pytest.approx(0.19)
    assert dd.peak == IDX5[0] and dd.trough == IDX5[2] and dd.recovery == IDX5[4]


def test_max_drawdown_counts_a_first_period_loss():
    # starting capital 1.0 is the peak; -5% on day one is a 5% drawdown, never recovered
    dd = m.max_drawdown(s([-0.05, 0.01]))
    assert dd.max_drawdown == pytest.approx(0.05)
    assert dd.peak is None and dd.recovery is None


def test_annualized_return_geometric():
    # five periods = one year (ppy=5): growth 1.216215 -> 21.6215%
    assert m.annualized_return(s([0.10, -0.10, -0.10, 0.05, 0.30]), ppy=5) == pytest.approx(0.216215)


def test_annualized_vol():
    # 0.0207364 * sqrt(12) = 0.0718330
    assert m.annualized_vol(R, ppy=12) == pytest.approx(sqrt(0.00043) * sqrt(12))


# --- CAPM --------------------------------------------------------------------------
# Built so OLS recovers alpha and beta exactly:
#   portfolio excess y = 0.001 + 1.5 * mkt + e,  e = [.002, .001, 0, -.003, 0]
#   e sums to 0 and e . mkt = .00002 - .00002 + 0 + 0 + 0 = 0, so e is orthogonal to [1, mkt]
#   y = [.018, -.028, .046, -.002, .031]
# Standard errors (n=5, k=2, df=3):
#   residual SS = .000001 * (4 + 1 + 0 + 9 + 0) = 1.4e-5;  s^2 = 1.4e-5 / 3 = 4.6667e-6
#   Sxx = 0.00148 (from MKT above), mean(mkt) = 0.008
#   SE(beta)  = sqrt(4.6667e-6 / 0.00148)                       = 0.0561530 -> t = 26.7128
#   SE(alpha) = sqrt(4.6667e-6 * (1/5 + 0.008^2 / 0.00148))      = 0.0010654 -> t = 0.938591
Y = s([0.018, -0.028, 0.046, -0.002, 0.031])


def test_capm_recovers_alpha_beta_and_t_stats():
    res = m.capm(Y, MKT, ZERO, ppy=1)
    assert res.alpha == pytest.approx(0.001, abs=1e-12)
    assert res.betas["MKT"] == pytest.approx(1.5)
    assert res.beta_t["MKT"] == pytest.approx(26.7128, abs=1e-3)
    assert res.alpha_t == pytest.approx(0.938591, abs=1e-5)
    assert res.n == 5


def test_capm_alpha_annualized_and_not_significant():
    res = m.capm(Y, MKT, ZERO, ppy=12)
    assert res.alpha_annual == pytest.approx(0.012)   # 0.001 * 12
    assert res.alpha_significant is False             # t = 0.94, IPS needs t > 2


def test_capm_subtracts_rf_from_both_sides():
    # Raw returns = excess + rf. capm() must subtract rf from both sides, giving back
    # (y + rf) - rf = 0.001 + 1.5 * ((mkt + rf) - rf) + e, the identical regression.
    # A bug that skipped either subtraction would shift alpha by rf or rf * beta.
    rf = s([0.002] * 5, "rf")
    res = m.capm(Y + rf, MKT + rf, rf, ppy=1)
    assert res.alpha == pytest.approx(0.001) and res.betas["MKT"] == pytest.approx(1.5)


def test_hac_changes_only_standard_errors():
    rng = np.random.default_rng(0)
    idx = pd.bdate_range("2020-01-01", periods=300)
    mk = pd.Series(rng.normal(0, 0.01, 300), idx, name="mkt")
    y = 0.0002 + 0.8 * mk + pd.Series(rng.normal(0, 0.005, 300), idx)
    rf = pd.Series(0.0, idx, name="rf")
    a, b = m.capm(y, mk, rf, 252), m.capm(y, mk, rf, 252, cov_type="HAC")
    assert a.alpha == pytest.approx(b.alpha) and a.betas == pytest.approx(b.betas)
    assert a.alpha_t != pytest.approx(b.alpha_t)


# --- Treynor -----------------------------------------------------------------------

def test_treynor():
    # mean excess = 0.065 / 5 = 0.013 (= 0.001 + 1.5 * 0.008); Treynor = 0.013 / 1.5 = 0.0086667
    assert m.treynor(Y, MKT, ZERO, ppy=1) == pytest.approx(0.013 / 1.5)


# --- Fama-French 5 + momentum ------------------------------------------------------

def test_factor_regression_with_market_only_matches_capm_hand_values():
    factors = pd.DataFrame({"Mkt-RF": MKT.values}, index=IDX5)
    res = m.factor_regression(Y, ZERO, factors, ppy=1, cols=["Mkt-RF"])
    assert res.alpha == pytest.approx(0.001) and res.alpha_t == pytest.approx(0.938591, abs=1e-5)


def test_factor_regression_six_factors_recovers_known_loadings():
    # y = alpha + F b + e with e made orthogonal to [1, F] (projection), so OLS must return
    # exactly alpha and b. Checks wiring of all six columns.
    rng = np.random.default_rng(42)
    idx = pd.date_range("2010-01-31", periods=60, freq="ME")
    F = pd.DataFrame(rng.normal(0, 0.03, (60, 6)), index=idx, columns=m.FF6_COLS)
    true_b = np.array([1.0, 0.3, -0.2, 0.1, 0.05, 0.4])
    X = np.column_stack([np.ones(60), F.values])
    noise = rng.normal(0, 0.01, 60)
    e = noise - X @ np.linalg.lstsq(X, noise, rcond=None)[0]
    y = pd.Series(0.002 + F.values @ true_b + e, idx, name="r")
    res = m.factor_regression(y, pd.Series(0.0, idx, name="rf"), F, ppy=12)
    assert res.alpha == pytest.approx(0.002, abs=1e-12)
    assert [res.betas[c] for c in m.FF6_COLS] == pytest.approx(list(true_b), abs=1e-12)
    assert res.alpha_annual == pytest.approx(0.024)


def test_factor_regression_rejects_missing_columns():
    with pytest.raises(ValueError):
        m.factor_regression(Y, ZERO, pd.DataFrame({"Mkt-RF": MKT.values}, index=IDX5), ppy=1)


# --- Tracking error, information ratio ---------------------------------------------

def test_tracking_error_and_information_ratio():
    # active = R - MKT = [.01, .01, 0, -.02, -.01]; mean = -0.002
    # deviations .012, .012, .002, -.018, -.008; squares sum to 0.00068; var = 0.00017
    # TE = sqrt(0.00017) = 0.0130384; IR = -0.002 / 0.0130384 = -0.153393
    assert m.tracking_error(R, MKT, ppy=1) == pytest.approx(0.0130384, abs=1e-7)
    assert m.information_ratio(R, MKT, ppy=1) == pytest.approx(-0.153393, abs=1e-6)
    assert m.information_ratio(R, MKT, ppy=12) == pytest.approx(-0.153393 * sqrt(12), abs=1e-5)


# --- M-squared ---------------------------------------------------------------------

def test_m_squared():
    # rf = 0: M2 = Sharpe_p * sd_b = 0.289346 * 0.0192354 = 0.0055657
    assert m.m_squared(R, MKT, ZERO, ppy=1) == pytest.approx(0.0055657, abs=1e-7)


def test_m_squared_identity():
    # M2 - mean(b) = (Sharpe_p - Sharpe_b) * sd_b = (0.289346 - 0.415900) * 0.0192354 = -0.0024343
    sharpe_b = m.sharpe(MKT, ZERO, 1)
    lhs = m.m_squared(R, MKT, ZERO, 1) - MKT.mean()
    assert lhs == pytest.approx((m.sharpe(R, ZERO, 1) - sharpe_b) * MKT.std(ddof=1))
    assert lhs == pytest.approx(-0.0024343, abs=1e-7)


# --- VaR and Expected Shortfall ----------------------------------------------------

def test_var_es_40_obs():
    # tail = ceil(40 * 0.05) = 2 worst: -5%, -4% -> VaR 4%, ES 4.5%
    vals = [0.01] * 38 + [-0.05, -0.04]
    r = pd.Series(vals[::-1], index=pd.bdate_range("2024-01-01", periods=40))
    var, es = m.var_es(r, level=0.95)
    assert var == pytest.approx(0.04) and es == pytest.approx(0.045)


def test_var_es_100_obs_float_trap():
    # 100 * (1 - 0.95) is 5.000000000000004 in floats; the tail must still be 5, not 6.
    # worst five: -10, -9, -8, -7, -6 (%) -> VaR 6%, ES 8%; the 6th worst (-5%) is excluded
    vals = [-0.10, -0.09, -0.08, -0.07, -0.06, -0.05] + [0.01] * 94
    r = pd.Series(vals, index=pd.bdate_range("2024-01-01", periods=100))
    var, es = m.var_es(r)  # default level read from limits.yaml (95%)
    assert var == pytest.approx(0.06) and es == pytest.approx(0.08)


# --- Fail-safe input checks --------------------------------------------------------

def test_misaligned_inputs_raise():
    shifted = s(R.values, idx=IDX5 + pd.offsets.MonthEnd(1))
    with pytest.raises(ValueError, match="align"):
        m.sharpe(shifted, ZERO, 1)


def test_missing_values_raise():
    with pytest.raises(ValueError, match="missing"):
        m.sharpe(s([0.01, np.nan, 0.02, 0.0, 0.01]), ZERO, 1)


def test_align_reports_dropped_rows():
    a = s([0.01, 0.02, 0.03], "a")
    b = s([0.01, 0.02, 0.03], "b", idx=IDX5[1:4])
    (a2, b2), rep = m.align(a, b)
    assert len(a2) == 2 and a2.index.equals(b2.index)
    assert rep["dropped"] == {"a": 1, "b": 1}


# --- Turnover and cost drag ---------------------------------------------------------

def test_turnover():
    # NAV flat at 100 for 5 days (4 periods); ppy=4 -> 1 year.
    # Trades: buy 100, sell 100, buy 100 = 300 traded; one-way = 150 / 100 / 1 = 150%
    nav = pd.Series([100.0] * 5, index=pd.bdate_range("2024-01-01", periods=5))
    trades = pd.DataFrame({"notional": [100.0, 100.0, 100.0]})
    assert m.turnover(trades, nav, ppy=4) == pytest.approx(1.5)


def test_turnover_no_trades():
    nav = pd.Series([100.0] * 3, index=pd.bdate_range("2024-01-01", periods=3))
    assert m.turnover(pd.DataFrame({"notional": []}), nav, ppy=252) == 0.0


def test_cost_drag():
    # gross +10%, +10% over one year (ppy=2): 1.21 -> 21%; net +9%, +9%: 1.1881 -> 18.81%
    # drag = 2.19 percentage points; share of gross = 0.0219 / 0.21 = 10.43%
    idx = pd.bdate_range("2024-01-01", periods=2)
    d = m.cost_drag(pd.Series([0.10, 0.10], idx), pd.Series([0.09, 0.09], idx), ppy=2)
    assert d.gross_annual == pytest.approx(0.21) and d.net_annual == pytest.approx(0.1881)
    assert d.drag == pytest.approx(0.0219) and d.share_of_gross == pytest.approx(0.0219 / 0.21)
