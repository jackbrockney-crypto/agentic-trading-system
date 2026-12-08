"""Tiingo end-of-day prices (main price source, owner decision 2026-11-18).

`adjClose` is adjusted for splits AND dividends, so its percent change is the total
return. That matters for bond ETFs like AGG, whose return is mostly income.

The API key comes from TIINGO_API_KEY in .env and is sent in the Authorization header,
never in the URL, so it cannot leak into logs or error messages.
"""

import os

import pandas as pd
import requests
from dotenv import load_dotenv

from src.config import cache_max_age
from src.data.cache import ROOT, DataError, load_or_fetch

URL = "https://api.tiingo.com/tiingo/daily/{ticker}/prices"
DEFAULT_START = "1990-01-01"
COLUMNS = ["open", "high", "low", "close", "volume", "adjOpen", "adjHigh", "adjLow", "adjClose",
           "adjVolume", "divCash", "splitFactor"]


def _api_key() -> str:
    load_dotenv(ROOT / ".env")
    key = os.environ.get("TIINGO_API_KEY", "").strip()
    if not key:
        raise DataError("TIINGO_API_KEY is not set in .env")
    return key


def parse_tiingo_json(records: list[dict], ticker: str) -> pd.DataFrame:
    if not records:
        raise DataError(f"Tiingo returned no rows for {ticker}")
    df = pd.DataFrame(records)
    missing = set(COLUMNS) - set(df.columns)
    if missing:
        raise DataError(f"Tiingo {ticker} response missing {sorted(missing)}")
    df.index = pd.to_datetime(df["date"].str[:10])  # "2024-01-02T00:00:00.000Z" -> trading date
    df.index.name = "date"
    df = df[COLUMNS].astype(float)
    validate_prices(df, ticker)
    return df


def validate_prices(df: pd.DataFrame, ticker: str) -> None:
    if df.index.has_duplicates or not df.index.is_monotonic_increasing:
        raise DataError(f"{ticker}: dates not strictly increasing")
    if df[["close", "adjClose"]].isna().any().any():
        raise DataError(f"{ticker}: missing closes")
    if (df[["close", "adjClose"]] <= 0).any().any():
        raise DataError(f"{ticker}: non-positive prices")
    gaps = df.index.to_series().diff().dt.days
    if (gaps > 7).any():  # longest normal closure is ~4 days; 9/11 was 6
        worst = gaps.idxmax()
        raise DataError(f"{ticker}: {int(gaps.max())}-day gap in prices ending {worst.date()}")


def load_prices(ticker: str, start: str = DEFAULT_START, refresh: bool = False,
                allow_stale: bool = False) -> pd.DataFrame:
    """Daily OHLCV, adjusted OHLCV, dividends and split factors for one ticker."""
    ticker = ticker.upper()

    def fetch():
        resp = requests.get(
            URL.format(ticker=ticker),
            params={"startDate": start, "format": "json"},
            headers={"Authorization": f"Token {_api_key()}", "Content-Type": "application/json"},
            timeout=60,
        )
        if resp.status_code != 200:
            raise DataError(f"Tiingo {ticker}: HTTP {resp.status_code}")  # body omitted on purpose
        df = parse_tiingo_json(resp.json(), ticker)
        return df, {"source": "Tiingo EOD", "ticker": ticker, "start_requested": start,
                    "adjustment": "adjClose = split- and dividend-adjusted (total return)"}

    return load_or_fetch("tiingo", ticker, fetch, cache_max_age("tiingo"), refresh, allow_stale)


def total_returns(prices: pd.DataFrame) -> pd.Series:
    """Daily total return from adjusted closes. The first day has no return and is dropped."""
    r = prices["adjClose"].pct_change().dropna()
    r.name = "ret"
    return r
