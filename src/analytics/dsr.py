"""Deflated Sharpe ratio (Bailey and Lopez de Prado, 2014; IPS Section 7).

    SR0 = sqrt(V) x [(1 - g) x Z^-1(1 - 1/N) + g x Z^-1(1 - 1/(N e))]      expected best SR from luck
    PSR(SR*) = Z[ (SR - SR*) x sqrt(T - 1) / sqrt(1 - skew x SR + (kurt - 1)/4 x SR^2) ]
    DSR = PSR(SR0)

All Sharpe ratios are PER PERIOD (daily), not annualized. V is the variance of the trials'
per-period Sharpe ratios, N the number of trials, T the selected strategy's number of
observations, and kurt its RAW kurtosis (normal = 3). g is the Euler-Mascheroni constant.

Verified against the paper's numerical example (tests/test_dsr.py): annualized SR 2.5 over
T = 1250 daily observations, N = 100, annualized V = 1/2, skew -3, kurtosis 10 gives
SR0 = 0.1132 per period and DSR = 0.9004; N = 46 gives 0.9505.

IPS Section 7: pass requires DSR >= 0.95 on the RAW trial count (owner decision). A
correlation-adjusted "effective" count, N_eff = r + (1 - r) x N (r = average pairwise
correlation of trial returns; the paper's Appendix A.3 discusses implied independent trials),
is reported for information only.
"""

from dataclasses import dataclass
from math import e, sqrt

import numpy as np
import pandas as pd
from scipy.stats import norm

from src.config import limits

EULER_MASCHERONI = 0.5772156649015329


def expected_max_sharpe(var_sr: float, n_trials: float) -> float:
    """Expected maximum per-period Sharpe ratio among n_trials when the true SR is zero."""
    if n_trials <= 1:
        return 0.0
    if var_sr < 0:
        raise ValueError("variance cannot be negative")
    g = EULER_MASCHERONI
    z = (1 - g) * norm.ppf(1 - 1 / n_trials) + g * norm.ppf(1 - 1 / (n_trials * e))
    return sqrt(var_sr) * z


def probabilistic_sharpe(sr: float, sr_star: float, n_obs: int, skew: float, kurt: float) -> float:
    """Probability that the true per-period Sharpe exceeds sr_star, given the estimate sr."""
    if n_obs < 2:
        raise ValueError("need at least 2 observations")
    denom = 1 - skew * sr + (kurt - 1) / 4 * sr ** 2
    if denom <= 0:
        raise ValueError("non-positive variance term; check skew and kurtosis inputs")
    return float(norm.cdf((sr - sr_star) * sqrt(n_obs - 1) / sqrt(denom)))


def effective_trials(n_trials: int, avg_corr: float) -> float:
    rho = min(max(avg_corr, 0.0), 1.0)
    return rho + (1 - rho) * n_trials


def average_pairwise_correlation(trial_returns: pd.DataFrame) -> float:
    """Mean off-diagonal correlation of trial return series on their common dates."""
    common = trial_returns.dropna()
    k = common.shape[1]
    if k < 2 or len(common) < 3:
        return float("nan")
    c = np.corrcoef(common.to_numpy().T)
    return float((c.sum() - k) / (k * (k - 1)))


@dataclass
class DSRResult:
    dsr: float                 # probability, raw trial count (the IPS decision number)
    passed: bool               # dsr >= 0.95 (limits.yaml: lifecycle.min_deflated_sharpe)
    sr: float                  # selected strategy, per period
    sr_annual: float
    sr0: float                 # expected max SR from luck, per period
    sr0_annual: float
    n_trials: int
    var_sr: float              # variance of trial SRs, per period
    n_obs: int
    skew: float
    kurt: float
    avg_corr: float            # information only
    n_eff: float               # information only
    dsr_eff: float             # information only


def deflated_sharpe(sr: float, n_obs: int, skew: float, kurt: float, trial_srs: list[float],
                    trial_returns: pd.DataFrame | None = None, ppy: int = 252) -> DSRResult:
    """DSR for a selected strategy (per-period sr, n_obs, skew, raw kurt) given ALL trials'
    per-period Sharpe ratios (including the selected one)."""
    n = len(trial_srs)
    if n < 1:
        raise ValueError("at least one trial (the selected strategy itself) is required")
    var = float(np.var(trial_srs, ddof=1)) if n > 1 else 0.0
    sr0 = expected_max_sharpe(var, n)
    d = probabilistic_sharpe(sr, sr0, n_obs, skew, kurt)
    rho = average_pairwise_correlation(trial_returns) if trial_returns is not None else float("nan")
    if rho == rho:
        n_eff = effective_trials(n, rho)
        d_eff = probabilistic_sharpe(sr, expected_max_sharpe(var, n_eff), n_obs, skew, kurt)
    else:
        n_eff, d_eff = float("nan"), float("nan")
    return DSRResult(d, limits().holds("lifecycle.min_deflated_sharpe", d), sr, sr * sqrt(ppy), sr0,
                     sr0 * sqrt(ppy), n, var, n_obs, skew, kurt, rho, n_eff, d_eff)
