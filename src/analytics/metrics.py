"""Performance and risk metrics (IPS Section 8).

Conventions (owner-approved 2026-11-18):
- Inputs are simple (not log) returns per period, as pandas Series on the same index.
- `ppy` = periods per year: 252 for daily, 12 for monthly. Means are annualized by x ppy,
  volatilities by x sqrt(ppy) (arithmetic convention, as in most textbooks).
- The risk-free rate is a per-period return series (FRED DTB3, see src/data/fred.py).
- Sortino measures downside below the risk-free rate, over all N observations.
- Drawdown, VaR and ES are reported as positive loss fractions (0.19 = a 19% loss), which
  matches how the IPS words its limits ("NAV down 10%").

Fail safe: every function raises ValueError on misaligned indexes, missing values, or too
few observations, instead of silently dropping data. Use `align()` to line series up
explicitly; it reports what it dropped.
"""

from dataclasses import dataclass, field
from math import ceil, sqrt

import numpy as np
import pandas as pd
import statsmodels.api as sm

from src.config import limits

FF6_COLS = ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "Mom"]


# --- input checks --------------------------------------------------------------------

def _check(*series: pd.Series, min_obs: int = 2) -> None:
    first = series[0]
    for s in series:
        if not isinstance(s, pd.Series):
            raise TypeError("metrics take pandas Series")
        if s.isna().any():
            raise ValueError(f"series {s.name!r} has missing values")
        if not s.index.equals(first.index):
            raise ValueError(f"series {s.name!r} is not aligned with {first.name!r}; use align() first")
    if len(first) < min_obs:
        raise ValueError(f"need at least {min_obs} observations, got {len(first)}")


def align(*series: pd.Series | pd.DataFrame, how: str = "inner") -> tuple[list, dict]:
    """Inner-join series/frames on dates. Returns (aligned list, report of rows dropped)."""
    joined = pd.concat(series, axis=1, join=how).dropna()
    out, i = [], 0
    for s in series:
        width = 1 if isinstance(s, pd.Series) else s.shape[1]
        part = joined.iloc[:, i:i + width]
        out.append(part.iloc[:, 0].rename(s.name) if isinstance(s, pd.Series) else part)
        i += width
    report = {
        "rows": len(joined),
        "start": joined.index.min(),
        "end": joined.index.max(),
        "dropped": {str(getattr(s, "name", None) or f"arg{k}"): int(len(s) - len(joined))
                    for k, s in enumerate(series)},
    }
    return out, report


# --- return and risk -----------------------------------------------------------------

def annualized_return(r: pd.Series, ppy: int) -> float:
    """Geometric (compound) annual growth rate."""
    _check(r, min_obs=1)
    growth = float((1 + r).prod())
    return growth ** (ppy / len(r)) - 1


def annualized_vol(r: pd.Series, ppy: int) -> float:
    _check(r)
    return float(r.std(ddof=1)) * sqrt(ppy)


def sharpe(r: pd.Series, rf: pd.Series, ppy: int) -> float:
    """Annualized Sharpe ratio: mean excess return / std of excess return."""
    _check(r, rf)
    ex = r - rf
    sd = float(ex.std(ddof=1))
    if sd < 1e-14:
        return float("nan")   # zero volatility: undefined, never +/- infinity (would win a selection)
    return float(ex.mean()) / sd * sqrt(ppy)


def sortino(r: pd.Series, rf: pd.Series, ppy: int) -> float:
    """Annualized Sortino ratio. Downside deviation = sqrt(mean(min(excess, 0)^2)) over all N."""
    _check(r, rf)
    ex = r - rf
    dd = sqrt(float((np.minimum(ex, 0.0) ** 2).mean()))
    if dd == 0:
        return float("inf")
    return float(ex.mean()) / dd * sqrt(ppy)


@dataclass
class Drawdown:
    max_drawdown: float               # positive fraction
    peak: pd.Timestamp | None         # date of the high before the worst drop (None = start)
    trough: pd.Timestamp
    recovery: pd.Timestamp | None     # first date back at the peak; None if not yet recovered


def drawdown_series(r: pd.Series) -> pd.Series:
    """Drawdown at each date as a positive fraction below the running peak (starts at wealth 1)."""
    _check(r, min_obs=1)
    wealth = (1 + r).cumprod()
    peak = np.maximum(wealth.cummax(), 1.0)  # initial capital counts as a peak
    return 1 - wealth / peak


def max_drawdown(r: pd.Series) -> Drawdown:
    dd = drawdown_series(r)
    trough = dd.idxmax()
    wealth = (1 + r).cumprod()
    before = wealth.loc[:trough]
    if before.max() < 1.0:
        peak_date, peak_level = None, 1.0
    else:
        peak_date, peak_level = before.idxmax(), before.max()
    after = wealth.loc[trough:]
    recovered = after[after >= peak_level]
    return Drawdown(float(dd.max()), peak_date, trough, recovered.index[0] if len(recovered) else None)


def var_es(r: pd.Series, level: float | None = None) -> tuple[float, float]:
    """Historical VaR and Expected Shortfall at `level` (default: IPS Section 8, 95%).

    The tail is the worst k = ceil(N * (1 - level)) returns. VaR is the smallest loss in the
    tail, and ES is the average loss in the tail. Both are positive loss fractions for one
    period of `r` (a one-day horizon for daily returns).
    """
    _check(r)
    if level is None:
        level = limits()["measurement.var_confidence"]
    k = ceil(round(len(r) * (1 - level), 9))  # round first: 100 * 0.05 is 5.000000000000004 in floats
    k = max(k, 1)
    tail = np.sort(r.to_numpy())[:k]
    return float(-tail.max()), float(-tail.mean())


# --- benchmark-relative --------------------------------------------------------------

def tracking_error(r: pd.Series, b: pd.Series, ppy: int) -> float:
    _check(r, b)
    return float((r - b).std(ddof=1)) * sqrt(ppy)


def information_ratio(r: pd.Series, b: pd.Series, ppy: int) -> float:
    """Annualized mean active return / tracking error."""
    _check(r, b)
    active = r - b
    return float(active.mean() * ppy) / tracking_error(r, b, ppy)


def m_squared(r: pd.Series, b: pd.Series, rf: pd.Series, ppy: int) -> float:
    """Modigliani M-squared: the portfolio's return if levered or delevered to the benchmark's
    volatility. M2 = mean(rf) * ppy + Sharpe_p * vol(benchmark excess).
    Comparing it to the benchmark's own return: M2 - Rb = (Sharpe_p - Sharpe_b) * vol_b."""
    _check(r, b, rf)
    vol_b = float((b - rf).std(ddof=1)) * sqrt(ppy)
    return float(rf.mean() * ppy) + sharpe(r, rf, ppy) * vol_b


# --- regressions ---------------------------------------------------------------------

@dataclass
class RegressionResult:
    alpha: float                    # per period
    alpha_annual: float             # alpha * ppy
    alpha_t: float
    alpha_p: float
    betas: dict = field(default_factory=dict)
    beta_t: dict = field(default_factory=dict)
    r2: float = float("nan")
    n: int = 0
    cov_type: str = "nonrobust"

    @property
    def alpha_significant(self) -> bool:
        """IPS Section 8: never call an alpha real unless t is above 2."""
        return limits().holds("measurement.alpha_t_stat_threshold", self.alpha_t)


def _ols(y: pd.Series, X: pd.DataFrame, ppy: int, cov_type: str, hac_lags: int | None) -> RegressionResult:
    Xc = sm.add_constant(X, has_constant="add")
    if cov_type == "HAC":
        lags = hac_lags if hac_lags is not None else int(4 * (len(y) / 100) ** (2 / 9))  # Newey-West rule of thumb
        fit = sm.OLS(y, Xc).fit(cov_type="HAC", cov_kwds={"maxlags": lags})
    elif cov_type == "nonrobust":
        fit = sm.OLS(y, Xc).fit()
    else:
        raise ValueError("cov_type must be 'nonrobust' or 'HAC'")
    cols = list(X.columns)
    return RegressionResult(
        alpha=float(fit.params["const"]),
        alpha_annual=float(fit.params["const"]) * ppy,
        alpha_t=float(fit.tvalues["const"]),
        alpha_p=float(fit.pvalues["const"]),
        betas={c: float(fit.params[c]) for c in cols},
        beta_t={c: float(fit.tvalues[c]) for c in cols},
        r2=float(fit.rsquared),
        n=int(fit.nobs),
        cov_type=cov_type,
    )


def capm(r: pd.Series, mkt: pd.Series, rf: pd.Series, ppy: int,
         cov_type: str = "nonrobust", hac_lags: int | None = None) -> RegressionResult:
    """Regress portfolio excess return on market excess return: r - rf = a + b (m - rf) + e."""
    _check(r, mkt, rf, min_obs=3)
    y = (r - rf).rename("excess")
    X = (mkt - rf).rename("MKT").to_frame()
    return _ols(y, X, ppy, cov_type, hac_lags)


def factor_regression(r: pd.Series, rf: pd.Series, factors: pd.DataFrame, ppy: int,
                      cols: list[str] | None = None, cov_type: str = "nonrobust",
                      hac_lags: int | None = None) -> RegressionResult:
    """Fama-French 5 + momentum: r - rf = a + sum(b_i * factor_i) + e.
    Factors are already excess/long-short returns (Ken French library), so they are not
    adjusted by rf. The portfolio's excess return uses DTB3 (IPS Section 3)."""
    cols = cols or FF6_COLS
    missing = set(cols) - set(factors.columns)
    if missing:
        raise ValueError(f"factors missing columns {sorted(missing)}")
    X = factors[cols]
    _check(r, rf, min_obs=len(cols) + 2)
    if not X.index.equals(r.index) or X.isna().any().any():
        raise ValueError("factors must be aligned with returns and complete; use align() first")
    y = (r - rf).rename("excess")
    return _ols(y, X, ppy, cov_type, hac_lags)


def treynor(r: pd.Series, mkt: pd.Series, rf: pd.Series, ppy: int) -> float:
    """Annualized mean excess return divided by CAPM beta."""
    beta = capm(r, mkt, rf, ppy).betas["MKT"]
    return float((r - rf).mean() * ppy) / beta


# --- trading activity (Phase 2) ---------------------------------------------------------

def turnover(trades: pd.DataFrame, nav: pd.Series, ppy: int) -> float:
    """Annualized one-way turnover: (buys + sells) / 2 / average NAV / years.

    Replacing the whole portfolio once a year (sell everything, buy something else) is 100%.
    `trades` needs a `notional` column (dollars); `nav` is the daily NAV the trades came from.
    """
    _check(nav)
    years = (len(nav) - 1) / ppy
    traded = float(trades["notional"].abs().sum()) if len(trades) else 0.0
    return traded / 2 / float(nav.mean()) / years


@dataclass
class CostDrag:
    gross_annual: float     # geometric annual return with zero costs
    net_annual: float       # geometric annual return after costs
    drag: float             # gross - net, per year
    share_of_gross: float   # drag / gross (NaN when gross <= 0)


def cost_drag(gross: pd.Series, net: pd.Series, ppy: int) -> CostDrag:
    """How much return trading costs took, per year. `gross` is the same strategy run with
    zero costs on the same dates."""
    _check(gross, net)
    g, n = annualized_return(gross, ppy), annualized_return(net, ppy)
    return CostDrag(g, n, g - n, (g - n) / g if g > 0 else float("nan"))


# --- Sharpe ratio standard error (lockbox test; also used by the deflated Sharpe ratio) ---

def sharpe_se_from_moments(sr: float, skew: float, kurtosis: float, n: int) -> float:
    """Standard error of a per-period Sharpe ratio estimate (Mertens 2002; reduces to Lo 2002
    for normal returns). `kurtosis` is raw, not excess (normal = 3). Negative skew and fat
    tails widen it."""
    if n < 2:
        raise ValueError("need at least 2 observations")
    var = (1 - skew * sr + (kurtosis - 1) / 4 * sr ** 2) / (n - 1)
    return sqrt(max(var, 0.0))


def sharpe_with_se(r: pd.Series, rf: pd.Series, ppy: int) -> tuple[float, float]:
    """(annualized Sharpe, annualized standard error), fat-tail adjusted. Uses population
    skew and kurtosis of excess returns, as in Mertens (2002)."""
    sr, skew, kurt, n = excess_moments(r, rf)
    return sr * sqrt(ppy), sharpe_se_from_moments(sr, skew, kurt, n) * sqrt(ppy)


def excess_moments(r: pd.Series, rf: pd.Series) -> tuple[float, float, float, int]:
    """(per-period Sharpe, population skew, raw kurtosis, n) of excess returns, the inputs to
    the Sharpe standard error and the deflated Sharpe ratio. Raw kurtosis: normal = 3."""
    _check(r, rf, min_obs=3)
    ex = (r - rf).to_numpy()
    mu, sd = ex.mean(), ex.std(ddof=1)
    if sd < 1e-14:
        raise ValueError("zero volatility: Sharpe ratio and its moments are undefined")
    c = ex - mu
    m2 = (c ** 2).mean()
    return float(mu / sd), float((c ** 3).mean() / m2 ** 1.5), float((c ** 4).mean() / m2 ** 2), len(ex)
