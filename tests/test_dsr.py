"""Deflated Sharpe ratio: reproduces the paper's numerical example, plus hand-computed cases.

Bailey and Lopez de Prado (2014), "A numerical example": annualized SR 2.5 over a daily
sample of 5 years (T = 1250, 250 observations a year), N = 100 trials, annualized variance of
trial SRs 1/2, skew -3, kurtosis 10. The paper prints SR0 = 0.1132 (non-annualized) and says
there is "only a 90% chance" the true SR exceeds zero (DSR 0.9004). With N = 46 it prints
0.9505. With Normal returns (skew 0, kurtosis 3) DSR reaches 0.95 "after N=88".
"""

from math import sqrt

import numpy as np
import pandas as pd
import pytest

from src.analytics.dsr import (average_pairwise_correlation, deflated_sharpe, effective_trials,
                               expected_max_sharpe, probabilistic_sharpe)

PPY = 250
SR = 2.5 / sqrt(PPY)
V = 0.5 / PPY
T = 1250


def test_paper_example_sr0():
    assert expected_max_sharpe(V, 100) == pytest.approx(0.1132, abs=5e-5)


def test_paper_example_dsr():
    assert probabilistic_sharpe(SR, expected_max_sharpe(V, 100), T, -3, 10) == pytest.approx(0.9004, abs=5e-5)


def test_paper_example_46_trials():
    assert probabilistic_sharpe(SR, expected_max_sharpe(V, 46), T, -3, 10) == pytest.approx(0.9505, abs=5e-5)


def test_paper_example_normal_returns_cross_095_at_88():
    at = lambda n: probabilistic_sharpe(SR, expected_max_sharpe(V, n), T, 0, 3)  # noqa: E731
    assert at(88) >= 0.95 > at(89)


def test_one_trial_has_zero_hurdle():
    assert expected_max_sharpe(0.01, 1) == 0.0


def test_psr_at_its_own_benchmark_is_one_half():
    assert probabilistic_sharpe(0.1, 0.1, 500, -1, 6) == pytest.approx(0.5)


def test_psr_normal_hand_value():
    # SR 0.1, benchmark 0, T 101, Normal: z = 0.1 x 10 / sqrt(1 + 0.01/2) = 0.997509
    # Z(0.997509) = Z(1) - 0.002491 x phi(1) = 0.841345 - 0.002491 x 0.241971 = 0.840742
    assert probabilistic_sharpe(0.1, 0.0, 101, 0, 3) == pytest.approx(0.840742, abs=2e-6)


def test_expected_max_matches_simulated_max_of_normals():
    # The formula approximates E[max of N standard normals]. It runs slightly HIGH (about +2%
    # at N=10, +0.3% at N=1000), which is conservative: a higher luck hurdle. Within 3%, never below.
    rng = np.random.default_rng(0)
    for n in (10, 46, 100, 1000):
        sim = rng.standard_normal((20000, n)).max(axis=1).mean()
        f = expected_max_sharpe(1.0, n)
        assert sim <= f <= sim * 1.03


def test_more_trials_lower_dsr_at_fixed_variance():
    # More trials raise the luck hurdle only if their spread stays the same. (Adding identical
    # trials shrinks the variance and LOWERS the hurdle, so variance is held fixed here.)
    dsrs = [probabilistic_sharpe(SR, expected_max_sharpe(V, n), T, -3, 10) for n in (2, 10, 46, 100, 1000)]
    assert all(a > b for a, b in zip(dsrs, dsrs[1:]))


def test_deflated_sharpe_uses_trial_variance_and_pass_flag():
    trials = [0.10, 0.12, 0.08, SR]
    res = deflated_sharpe(SR, T, -3, 10, trials, ppy=PPY)
    assert res.var_sr == pytest.approx(np.var(trials, ddof=1))
    assert res.sr0 == pytest.approx(expected_max_sharpe(np.var(trials, ddof=1), 4))
    assert res.n_trials == 4 and res.passed == (res.dsr >= 0.95)
    assert res.sr_annual == pytest.approx(2.5)


def test_effective_trials():
    assert effective_trials(10, 0.0) == 10
    assert effective_trials(10, 1.0) == 1
    assert effective_trials(10, 0.5) == pytest.approx(5.5)


def test_average_pairwise_correlation_hand_case():
    # x, 2x (corr 1) and -x (corr -1 with both): mean off-diagonal = (1 - 1 - 1) / 3 = -1/3
    x = np.array([0.01, -0.02, 0.03, 0.0, 0.01])
    df = pd.DataFrame({"a": x, "b": 2 * x, "c": -x})
    assert average_pairwise_correlation(df) == pytest.approx(-1 / 3)


def test_effective_count_is_information_only():
    rng = np.random.default_rng(1)
    base = rng.normal(0, 0.01, 500)
    trials = pd.DataFrame({k: base + rng.normal(0, 0.001, 500) for k in "abcd"})   # highly correlated
    res = deflated_sharpe(0.08, 500, 0, 3, [0.08, 0.07, 0.075, 0.072], trials)
    assert res.avg_corr > 0.9 and res.n_eff < res.n_trials
    assert res.dsr_eff > res.dsr                        # fewer effective trials, lower hurdle...
    assert res.passed == (res.dsr >= 0.95)              # ...but pass/fail uses the raw count
