"""Sleeve A: time-series momentum (preregistration/sleeve_a_trend/prereg.md, registered 2026-11-18).

At each month-end close:
  - trend_i positive if 12-month total return minus compounded T-bill return over the same dates > 0
  - sigma_i = EWMA std of daily total returns, center of mass 60, annualized (>= 60 returns)
  - w_i = (1/sigma_i) / sum_j(1/sigma_j) over the 9 risk assets
  - positive trend: hold w_i; negative SPY/QQQ: SH/PSQ at half of w_SPY/w_QQQ; other negatives: cash
  - caps in sleeve terms: SH+PSQ <= a_inverse_etf_max / sleeve_a_target; any ETF <= max_single_etf / sleeve_a_target
Every number and ticker comes from config (limits.yaml, universe.yaml).
"""

from dataclasses import dataclass, field
from math import sqrt

import pandas as pd

from src.backtest.data import PointInTimeView
from src.config import limits, universe

VOL_CENTER_OF_MASS = 60      # pre-registered (Section 5), not an IPS number
VOL_MIN_RETURNS = 60         # pre-registered (Section 5)
DAILY = 252


def twelve_month_excess(tr: pd.Series, rf: pd.Series, date: pd.Timestamp, months: int) -> float | None:
    """12-month total return minus compounded T-bill return over the same dates, or None if
    the history doesn't reach back far enough."""
    anchor_date = date - pd.DateOffset(months=months)
    past = tr.loc[:anchor_date]
    if past.empty or tr.index[0] > anchor_date:
        return None
    d0 = past.index[-1]
    r = tr.loc[date] / past.iloc[-1] - 1
    rf_window = rf.loc[(rf.index > d0) & (rf.index <= date)]
    return float(r - ((1 + rf_window).prod() - 1))


def ewma_vol(returns: pd.Series) -> float | None:
    if len(returns) < VOL_MIN_RETURNS:
        return None
    return float(returns.ewm(com=VOL_CENTER_OF_MASS).std().iloc[-1]) * sqrt(DAILY)


def target_weights(trends: dict[str, bool], vols: dict[str, float]) -> dict[str, float]:
    """Pure construction step (Section 5), separated so it can be checked by hand."""
    lim, u = limits(), universe()
    sleeve_share = lim["sleeves.sleeve_a_target"]
    inv_cap = lim["sleeves.a_inverse_etf_max"] / sleeve_share
    etf_cap = lim["positions.max_single_etf"] / sleeve_share
    half = lim["sleeves.a_inverse_etf_weight"]
    inv = {s: 1 / vols[s] for s in u.sleeve_a}
    total = sum(inv.values())
    base = {s: v / total for s, v in inv.items()}
    out: dict[str, float] = {}
    for s in u.sleeve_a:
        if trends[s]:
            out[s] = base[s]
        elif s in u.inverse_map:
            out[u.inverse_map[s]] = half * base[s]
    inv_total = sum(out.get(s, 0.0) for s in u.inverse_map.values())
    if inv_total > inv_cap:
        for s in u.inverse_map.values():
            if s in out:
                out[s] *= inv_cap / inv_total
    return {s: min(w, etf_cap) for s, w in out.items() if w > 0}


@dataclass
class SleeveATrend:
    name: str = "sleeve_a_trend"
    universe: list = field(default_factory=lambda: list(universe().sleeve_a) + list(universe().inverse_map.values()))

    def decide(self, view: PointInTimeView) -> dict[str, float] | None:
        if not view.is_month_end():
            return None
        months = int(limits()["sleeves.a_lookback_months"])
        avail = set(view.available())
        if not set(self.universe) <= avail:
            return {}                                   # pre-registration: no partial universe
        rf = view.rf()
        trends, vols = {}, {}
        for s in universe().sleeve_a:
            tr = view.total_return_index(s)
            ex = twelve_month_excess(tr, rf, view.date, months)
            vol = ewma_vol(view.returns(s))
            if ex is None or vol is None:
                return {}
            trends[s], vols[s] = ex > 0, vol
        return target_weights(trends, vols)


def first_start(md) -> pd.Timestamp:
    """Pre-registration Section 9: first month-end on which every risk asset and both inverse
    ETFs have at least 12 months of prices."""
    syms = list(universe().sleeve_a) + list(universe().inverse_map.values())
    months = int(limits()["sleeves.a_lookback_months"])
    latest_first = max(md.adj_close[s].first_valid_index() for s in syms)
    earliest = latest_first + pd.DateOffset(months=months)
    cal = md.calendar
    ends = cal[(cal >= earliest)]
    for i, d in enumerate(ends[:-1]):
        if d.month != ends[i + 1].month:
            return d
    raise ValueError("data too short for the Sleeve A start rule")
