"""Current S&P 500 members from State Street's daily SPY holdings file (owner decision 2026-11-18).

Used only for live Sleeve D stock checks (current membership). It does NOT give point-in-time
history, so it does not close Sleeve B's survivorship gap (docs/sleeve-b-data-options.md).

File layout (checked 2026-11-18): header rows with "Holdings: As of DD-Mon-YYYY", a table whose
heading row contains "Ticker", then disclaimers. Rows that aren't stock tickers (the "US DOLLAR"
cash line with ticker "-", leftover "contra" lines such as "2602335D") are dropped. The member count
must fall in the configured range, or the file is rejected (fail safe).
"""

import io
import re
from datetime import timedelta

import pandas as pd
import requests

from src.config import cache_max_age, data_config
from src.data.cache import DataError, load_or_fetch, read_meta

TICKER = re.compile(r"[A-Z]{1,5}(\.[A-Z])?")
ASOF = re.compile(r"As of\s+(\d{1,2}-[A-Za-z]{3}-\d{4})")


def parse_holdings(xlsx: bytes) -> tuple[pd.DataFrame, pd.Timestamp]:
    raw = pd.read_excel(io.BytesIO(xlsx), header=None, engine="openpyxl")
    asof = None
    for v in raw.iloc[:10].values.ravel():
        if not isinstance(v, str):          # blank cells come back as NaN
            continue
        m = ASOF.search(v)
        if m:
            asof = pd.Timestamp(pd.to_datetime(m.group(1), format="%d-%b-%Y"))
            break
    if asof is None:
        raise DataError("SPY holdings: no 'As of' date in the header")
    hdr_rows = raw.index[raw.apply(lambda r: r.astype(str).str.strip().eq("Ticker").any(), axis=1)]
    if len(hdr_rows) == 0:
        raise DataError("SPY holdings: no 'Ticker' heading row")
    df = pd.read_excel(io.BytesIO(xlsx), header=int(hdr_rows[0]), engine="openpyxl")
    df = df[df["Ticker"].notna()].copy()
    df["Ticker"] = df["Ticker"].astype(str).str.strip()
    df = df[df["Ticker"].str.fullmatch(TICKER.pattern)]
    lo, hi = data_config()["spy_holdings"]["expected_members"]
    if not lo <= len(df) <= hi:
        raise DataError(f"SPY holdings: {len(df)} stock lines, expected {lo}-{hi}")
    if df["Ticker"].duplicated().any():
        raise DataError("SPY holdings: duplicate tickers")
    out = df[["Ticker", "Name", "Weight"]].rename(columns={"Ticker": "ticker", "Name": "name", "Weight": "weight_pct"})
    out.index = pd.RangeIndex(len(out))
    out.index.name = "row"
    return out, asof


def load_holdings(refresh: bool = False, allow_stale: bool = False) -> pd.DataFrame:
    url = data_config()["spy_holdings"]["url"]

    def fetch():
        r = requests.get(url, timeout=60, headers={"User-Agent": "Mozilla/5.0 (compatible; personal research)"})
        if r.status_code != 200:
            raise DataError(f"SPY holdings: HTTP {r.status_code}")
        df, asof = parse_holdings(r.content)
        df.index = pd.DatetimeIndex([asof] * len(df), name="as_of")
        return df, {"source": "State Street SPY daily holdings", "url": url, "as_of": str(asof.date())}

    return load_or_fetch("spy_holdings", "SPY", fetch, cache_max_age("spy_holdings"), refresh, allow_stale)


def sp500_members(today, holdings: pd.DataFrame | None = None, as_of=None) -> frozenset[str]:
    """Current members, refusing a file older than the configured number of trading days."""
    if holdings is None:
        holdings = load_holdings()
        as_of = read_meta("spy_holdings", "SPY")["as_of"]
    as_of = pd.Timestamp(as_of)
    limit = data_config()["spy_holdings"]["max_staleness_trading_days"]
    age = len(pd.bdate_range(as_of, pd.Timestamp(today))) - 1
    if age > limit:
        raise DataError(f"SPY holdings are {age} trading days old (limit {limit}): stock instructions refused")
    return frozenset(holdings["ticker"])
