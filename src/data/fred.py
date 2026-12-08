"""FRED DTB3: 3-month Treasury bill secondary market rate (IPS Section 3 risk-free rate).

DTB3 is an annualized yield in percent, quoted on a discount basis, published for each
business day. We convert it to a per-trading-day return:

    rf_daily = (1 + DTB3 / 100) ** (1 / 252) - 1

No lookahead: the yield observed at the close of day t-1 is the rate earned over day t,
so `daily_rf` shifts the series by one trading day. Holidays where FRED has no value are
forward-filled from the last observed yield (the rate in force), never back-filled.

The discount-basis vs. bond-equivalent difference is about 0.05-0.1 percentage points a
year at today's rates. It is documented and ignored, as is common practice.
"""

import io

import pandas as pd
import requests

from src.config import cache_max_age
from src.data.cache import DataError, load_or_fetch

URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DTB3"
TRADING_DAYS = 252


def parse_fred_csv(text: str) -> pd.Series:
    df = pd.read_csv(io.StringIO(text))
    date_col = df.columns[0]  # "observation_date" (older vintages: "DATE")
    s = pd.to_numeric(df["DTB3"], errors="coerce")  # FRED marks missing days with "."
    s.index = pd.to_datetime(df[date_col])
    s.index.name = "date"
    s.name = "DTB3"
    s = s.dropna()
    if s.empty:
        raise DataError("DTB3 file has no observations")
    if (s < -1).any() or (s > 25).any():
        raise DataError("implausible DTB3 yield (expected percent units)")
    return s


def load_dtb3(refresh: bool = False, allow_stale: bool = False) -> pd.Series:
    """Annualized DTB3 yield in percent, one value per FRED observation date."""

    def fetch():
        resp = requests.get(URL, timeout=60)
        resp.raise_for_status()
        s = parse_fred_csv(resp.text)
        return s.to_frame(), {"source": "FRED", "series": "DTB3", "url": URL, "units": "percent, annualized, discount basis"}

    return load_or_fetch("fred", "DTB3", fetch, cache_max_age("fred"), refresh, allow_stale)["DTB3"]


def daily_rf(dtb3_percent: pd.Series, trading_dates: pd.DatetimeIndex) -> pd.Series:
    """Per-day risk-free return for each trading date, using the prior day's yield."""
    if not trading_dates.is_monotonic_increasing:
        raise ValueError("trading_dates must be sorted")
    # Yield in force at each trading date's close (forward-fill over holidays only).
    combined = dtb3_percent.reindex(dtb3_percent.index.union(trading_dates)).ffill()
    at_close = combined.reindex(trading_dates)
    prior = at_close.shift(1)  # rate known at the start of day t
    rf = (1 + prior / 100.0) ** (1 / TRADING_DAYS) - 1
    rf.name = "rf"
    return rf
