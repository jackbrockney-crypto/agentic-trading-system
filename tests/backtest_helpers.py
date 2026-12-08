"""Shared helpers for backtest tests: synthetic market data and scripted strategies."""

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from src.backtest.data import MarketData


def make_md(opens: dict, closes: dict, start="2024-01-02", rf=0.0, raw_scale: dict | None = None) -> MarketData:
    """Market data from per-symbol lists. Adjusted = raw unless raw_scale gives raw/adjusted."""
    n = len(next(iter(closes.values())))
    idx = pd.bdate_range(start, periods=n)
    ao = pd.DataFrame(opens, index=idx, dtype=float)
    ac = pd.DataFrame(closes, index=idx, dtype=float)
    scale = pd.Series(raw_scale or {}, dtype=float).reindex(ac.columns).fillna(1.0)
    rf_s = pd.Series(rf, index=idx, dtype=float) if np.isscalar(rf) else pd.Series(rf, index=idx, dtype=float)
    return MarketData(ao, ac, ao * scale, ac * scale, rf_s)


def random_md(symbols=("SPY", "AGG"), n=400, seed=0, start="2010-01-04", cycle_days=260) -> MarketData:
    """Random prices plus a slow cycle, so trend and rotation rules switch several times."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(start, periods=n)
    closes, opens = {}, {}
    t = np.arange(n)
    for k, s in enumerate(symbols):
        r = rng.normal(0.0, 0.008 + 0.004 * k, n)
        cycle = 0.25 * np.sin(2 * np.pi * t / cycle_days + k * np.pi / 2)
        c = 100 * np.exp(np.cumsum(r) + cycle)
        gap = rng.normal(0, 0.003, n)
        opens[s] = np.r_[c[0], c[:-1] * (1 + gap[1:])]
        closes[s] = c
    ao, ac = pd.DataFrame(opens, index=idx), pd.DataFrame(closes, index=idx)
    return MarketData(ao, ac, ao.copy(), ac.copy(), pd.Series(0.0001, index=idx))


def scramble_after(md: MarketData, t: pd.Timestamp, seed: int = 99) -> MarketData:
    """Copy of md with every price and rate AFTER date t replaced by unrelated random data."""
    rng = np.random.default_rng(seed)
    after = md.calendar > t
    k = int(after.sum())
    frames = []
    for f in (md.adj_open, md.adj_close, md.raw_open, md.raw_close):
        g = f.copy()
        for s in g.columns:
            if g[s].loc[after].notna().any():
                g.loc[after, s] = 50 * np.exp(np.cumsum(rng.normal(0, 0.05, k)))
        frames.append(g)
    rf = md.rf.copy()
    rf.loc[after] = rng.uniform(0, 0.001, k)
    return MarketData(*frames, rf)


@dataclass
class Scripted:
    """Returns pre-set targets on given dates (by position in the calendar), else None."""
    script: dict
    universe: list
    name: str = "scripted"

    def decide(self, view):
        return self.script.get(view.date)
