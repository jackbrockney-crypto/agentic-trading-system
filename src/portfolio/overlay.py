"""Volatility overlay (IPS Section 6; docs/phase4-design.md 3.3).

"Target 12% annualized portfolio volatility. When 20-day realized volatility runs above target,
scale Sleeves A and B down proportionally, never above 100% invested."

    scale = min(1, target / realized_vol)

Sleeves A and B weights are multiplied by `scale`; the freed weight goes to the cash ETF. Sleeve D
(owner-directed) and the cash ETF are never scaled. The overlay only ever reduces exposure.

Estimator (owner decision 2026-11-18; the IPS says "20-day realized volatility" without saying
of what): the realized volatility of the PROPOSED portfolio's daily returns over the
last 20 trading days, i.e. today's target weights applied to each asset's last 20 daily returns.
Using the account's own NAV history instead would lag (it reflects yesterday's holdings) and would
be diluted by cash.
"""

from math import sqrt

import pandas as pd

from src.config import limits, risk_config

DAILY = 252


def realized_vol(weights: dict[str, float], asset_returns: pd.DataFrame) -> float:
    """Annualized std of sum_i w_i r_i over the last `window` days. Needs a full window: fail safe."""
    n = int(limits()["vol_overlay.realized_window_days"])
    syms = [s for s, w in weights.items() if w > 0]
    tail = asset_returns[syms].tail(n) if syms else asset_returns.tail(n).iloc[:, :0]
    if not syms:
        return 0.0
    if len(tail) < n or tail.isna().any().any():
        raise ValueError(f"need {n} complete days of returns for the volatility overlay")
    port = tail.mul(pd.Series({s: weights[s] for s in syms})).sum(axis=1)
    return float(port.std(ddof=1)) * sqrt(DAILY)


def apply_overlay(sleeve_weights: dict[str, dict[str, float]], asset_returns: pd.DataFrame) -> tuple[dict, float, float]:
    """sleeve_weights: {"A": {sym: w}, "B": {...}, "D": {...}} as fractions of NAV.
    Returns (scaled weights incl. the cash ETF, scale, realized vol before scaling)."""
    lim = limits()
    target = lim["vol_overlay.target_vol"]
    cash = risk_config()["cash_etf"]
    total: dict[str, float] = {}
    for sw in sleeve_weights.values():
        for s, w in sw.items():
            total[s] = total.get(s, 0.0) + w
    vol = realized_vol(total, asset_returns)
    scale = min(1.0, target / vol) if vol > 0 else 1.0
    out: dict[str, float] = {}
    for sleeve, sw in sleeve_weights.items():
        k = scale if sleeve in ("A", "B") else 1.0
        for s, w in sw.items():
            out[s] = out.get(s, 0.0) + w * k
    invested_ex_cash = sum(w for s, w in out.items() if s != cash)
    if invested_ex_cash > lim["vol_overlay.max_invested"] + 1e-12:
        raise ValueError("weights exceed 100% invested before the cash top-up")
    out[cash] = out.get(cash, 0.0) + (1.0 - sum(out.values()))
    return {s: w for s, w in out.items() if w > 1e-12}, scale, vol
