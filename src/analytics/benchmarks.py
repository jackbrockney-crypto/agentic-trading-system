"""Benchmark return series (IPS Section 3).

- SPY: daily total return from Tiingo adjusted closes.
- 60/40: 60% SPY / 40% AGG (weights from limits.yaml, tickers from universe.yaml),
  rebalanced to target at the close of the last trading day of each month. Between
  rebalances the weights drift with prices. Frictionless: no costs or taxes (a benchmark).

No lookahead: day t's portfolio return uses weights set at the close of day t-1. The
rebalance flag for day t only needs to know whether day t+1 is in a new month, which is
known from the calendar in advance.
"""

import numpy as np
import pandas as pd

from src.config import limits, universe


def target_6040() -> dict[str, float]:
    spy, agg = universe().benchmark_tickers
    lim = limits()
    w = {spy: lim["objectives.benchmark_spy_weight"], agg: lim["objectives.benchmark_agg_weight"]}
    if abs(sum(w.values()) - 1.0) > 1e-12:
        raise ValueError(f"benchmark weights must sum to 1: {w}")
    return w


def month_end_flags(index: pd.DatetimeIndex) -> np.ndarray:
    """True on the last trading day of each month present in `index` (the next trading day
    is in a different month). The final date is False: nothing follows it to rebalance for."""
    months = index.to_period("M")
    flags = np.zeros(len(index), dtype=bool)
    flags[:-1] = months[:-1] != months[1:]
    return flags


def rebalanced_portfolio(returns: pd.DataFrame, weights: dict[str, float]) -> pd.Series:
    """Daily returns of a portfolio that starts at `weights` at the close before the first
    row, drifts with returns, and resets to `weights` at each month-end close."""
    cols = list(weights)
    missing = set(cols) - set(returns.columns)
    if missing:
        raise ValueError(f"returns missing {sorted(missing)}")
    R = returns[cols]
    if R.isna().any().any():
        raise ValueError("returns contain missing values; align the inputs first")
    target = np.array([weights[c] for c in cols], dtype=float)
    flags = month_end_flags(R.index)
    w = target.copy()
    out = np.empty(len(R))
    for t, row in enumerate(R.to_numpy()):
        rp = float(w @ row)
        out[t] = rp
        w = w * (1 + row) / (1 + rp)      # drift to end-of-day weights
        if flags[t]:
            w = target.copy()             # rebalance at the month-end close
    return pd.Series(out, index=R.index, name="60/40")


def to_monthly(daily: pd.Series) -> pd.Series:
    """Compound daily returns into calendar-month returns, labelled at month-end."""
    return (1 + daily).resample("ME").prod() - 1


def full_months(daily: pd.Series, start_close: pd.Timestamp) -> pd.Series:
    """Monthly returns, keeping only complete months.

    The first month is dropped if the portfolio started mid-month (start_close falls in the
    same month as the first return). The last month is dropped if the data ends before that
    month's last business day.
    """
    monthly = to_monthly(daily)
    first, last = daily.index[0], daily.index[-1]
    if start_close.to_period("M") == first.to_period("M"):
        monthly = monthly.iloc[1:]
    if last < pd.offsets.BMonthEnd().rollforward(last):
        monthly = monthly.iloc[:-1]
    return monthly
