"""Market data for the backtest engine, and the point-in-time view strategies see.

Strategies never receive a DataFrame. They get a `PointInTimeView` bound to one decision
date. Every public method returns data up to and including that date only, and any request
for a later date raises `LookaheadError`. The view prevents accidental lookahead. The
future-scramble test (tests/test_backtest_lookahead.py) catches anything subtler.

Strategies see a total-return index built FORWARD from daily returns, never price levels.
Tiingo's adjusted levels are rescaled backwards when dividends are paid, so an old adjusted
level reflects later dividends; returns built forward contain only information up to the
day they describe. See docs/backtest-design.md, Section 3.
"""

from dataclasses import dataclass, field

import numpy as np
import pandas as pd


class LookaheadError(RuntimeError):
    """A strategy asked for data after its decision date."""


@dataclass
class MarketData:
    """Prices on one master calendar (columns = symbols, NaN before a symbol exists).

    adj_open / adj_close: split- and dividend-adjusted (used for P&L, so dividends are
    reinvested at the ex-date close). raw_open / raw_close: as traded (used for whole-share
    rounding). rf: per-day risk-free return on each calendar date (prior-day yield).
    """

    adj_open: pd.DataFrame
    adj_close: pd.DataFrame
    raw_open: pd.DataFrame
    raw_close: pd.DataFrame
    rf: pd.Series
    tr: pd.DataFrame = field(init=False)

    def __post_init__(self):
        frames = (self.adj_open, self.adj_close, self.raw_open, self.raw_close)
        cal = self.adj_close.index
        for f in frames:
            if not f.index.equals(cal) or list(f.columns) != list(self.adj_close.columns):
                raise ValueError("all price frames must share one calendar and symbol order")
        if not cal.is_monotonic_increasing or cal.has_duplicates:
            raise ValueError("calendar must be strictly increasing")
        self.rf = self.rf.reindex(cal)
        for sym in self.symbols:
            live = self.adj_close[sym].first_valid_index()
            if live is None:
                raise ValueError(f"{sym}: no prices")
            for f in frames:
                seg = f.loc[live:, sym]
                if seg.isna().any():
                    raise ValueError(f"{sym}: missing prices after its first trading day")
                if (seg <= 0).any():
                    raise ValueError(f"{sym}: non-positive prices")
        # Total-return index, built forward from returns, 1.0 on each symbol's first day.
        rets = self.adj_close.pct_change(fill_method=None)
        tr = (1 + rets).cumprod()
        for sym in self.symbols:
            first = self.adj_close[sym].first_valid_index()
            tr.loc[first, sym] = 1.0
            tr.loc[first:, sym] = (1 + rets.loc[first:, sym].fillna(0.0)).cumprod()
        self.tr = tr

    def truncate(self, end) -> "MarketData":
        """A copy holding only dates on or before `end`. Used to make lockbox data physically
        absent from research runs, not merely off-limits."""
        end = pd.Timestamp(end)
        keep = self.calendar <= end
        if not keep.any():
            raise ValueError(f"no data on or before {end.date()}")
        cut = lambda f: f.loc[keep].copy()  # noqa: E731
        md = MarketData(cut(self.adj_open), cut(self.adj_close), cut(self.raw_open), cut(self.raw_close),
                        self.rf.loc[keep].copy())
        live = [s for s in md.symbols if md.adj_close[s].notna().any()]
        if len(live) < len(md.symbols):  # symbols that only exist after `end` are dropped
            md = MarketData(*(f[live] for f in (md.adj_open, md.adj_close, md.raw_open, md.raw_close)), md.rf)
        return md

    @property
    def calendar(self) -> pd.DatetimeIndex:
        return self.adj_close.index

    @property
    def symbols(self) -> list[str]:
        return list(self.adj_close.columns)

    @classmethod
    def from_tiingo(cls, frames: dict[str, pd.DataFrame], rf: pd.Series, calendar_symbol: str = "SPY") -> "MarketData":
        """Build from src.data.tiingo frames. The calendar is `calendar_symbol`'s trading days."""
        cal = frames[calendar_symbol].index
        def panel(col):
            return pd.DataFrame({s: f[col].reindex(cal) for s, f in frames.items()})
        return cls(panel("adjOpen"), panel("adjClose"), panel("open"), panel("close"), rf)


class PointInTimeView:
    """What a strategy may see at the close of one decision date."""

    def __init__(self, md: MarketData, i: int):
        self._md = md
        self._i = i

    @property
    def date(self) -> pd.Timestamp:
        return self._md.calendar[self._i]

    def available(self) -> list[str]:
        """Symbols with a price on the decision date."""
        row = self._md.adj_close.iloc[self._i]
        return [s for s in self._md.symbols if not np.isnan(row[s])]

    def total_return_index(self, symbol: str, lookback: int | None = None) -> pd.Series:
        """Forward-built total-return index up to and including the decision date."""
        s = self._md.tr[symbol].iloc[: self._i + 1].dropna()
        return (s if lookback is None else s.iloc[-lookback:]).copy()

    def returns(self, symbol: str, lookback: int | None = None) -> pd.Series:
        r = self._md.tr[symbol].iloc[: self._i + 1].pct_change(fill_method=None).dropna()
        return (r if lookback is None else r.iloc[-lookback:]).copy()

    def rf(self, lookback: int | None = None) -> pd.Series:
        s = self._md.rf.iloc[: self._i + 1].dropna()
        return (s if lookback is None else s.iloc[-lookback:]).copy()

    def value_at(self, symbol: str, date) -> float:
        """Total-return index on a specific date. Raises for any date after the decision date."""
        date = pd.Timestamp(date)
        if date > self.date:
            raise LookaheadError(f"requested {symbol} on {date.date()} at decision date {self.date.date()}")
        return float(self._md.tr[symbol].loc[date])

    def is_month_end(self) -> bool:
        """True on the last trading day of the month. Uses the exchange calendar, which is
        known in advance, not future prices."""
        cal = self._md.calendar
        if self._i < len(cal) - 1:
            return cal[self._i].month != cal[self._i + 1].month
        # Last date in the data (e.g. today, in shadow mode): fall back to the business-day
        # calendar. It ignores exchange holidays, so a month ending on a holiday is missed
        # here; the next run's data corrects it.
        d = cal[self._i]
        return d == pd.offsets.BMonthEnd().rollforward(d)
