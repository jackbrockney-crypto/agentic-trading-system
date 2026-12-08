"""Ken French Data Library: Fama-French 5 factors (2x3) and momentum, daily and monthly.

Returns decimals (the library publishes percent). Columns:
    Mkt-RF, SMB, HML, RMW, CMA, RF, Mom
Daily data is indexed by trading date. Monthly data is indexed by month-end date.
The library updates roughly monthly with a lag of 1-2 months.
"""

import io
import zipfile

import pandas as pd
import requests

from src.config import cache_max_age
from src.data.cache import DataError, load_or_fetch

BASE = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
FILES = {
    ("ff5", "daily"): "F-F_Research_Data_5_Factors_2x3_daily_CSV.zip",
    ("ff5", "monthly"): "F-F_Research_Data_5_Factors_2x3_CSV.zip",
    ("mom", "daily"): "F-F_Momentum_Factor_daily_CSV.zip",
    ("mom", "monthly"): "F-F_Momentum_Factor_CSV.zip",
}
FF5_COLS = ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "RF"]


def parse_french_csv(text: str, freq: str) -> pd.DataFrame:
    """Parse the first data table in a Ken French CSV (monthly files also hold an annual
    table further down, which is ignored). Values are converted from percent to decimal."""
    date_len = 8 if freq == "daily" else 6
    lines = text.splitlines()
    header_idx = next(i for i, ln in enumerate(lines) if ln.startswith(",") and any(c.isalpha() for c in ln))
    columns = [c.strip() for c in lines[header_idx].split(",")[1:]]
    rows = []
    for ln in lines[header_idx + 1:]:
        parts = [p.strip() for p in ln.split(",")]
        if not parts[0].isdigit() or len(parts[0]) != date_len:
            if rows:
                break  # end of the first table
            continue
        rows.append(parts)
    if not rows:
        raise DataError("Ken French file contained no data rows")
    df = pd.DataFrame([r[1:] for r in rows], columns=columns, index=[r[0] for r in rows]).astype(float)
    if freq == "daily":
        df.index = pd.to_datetime(df.index, format="%Y%m%d")
    else:
        df.index = pd.to_datetime(df.index, format="%Y%m") + pd.offsets.MonthEnd(0)
    df.index.name = "date"
    if (df <= -99.0).any().any():  # the library uses -99.99 / -999 as missing markers
        raise DataError("Ken French file contains missing-value markers")
    return df / 100.0


def _fetch_zip(filename: str) -> str:
    resp = requests.get(BASE + filename, timeout=60)
    resp.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        return zf.read(zf.namelist()[0]).decode("latin-1")


def _validate(df: pd.DataFrame) -> None:
    if not df.index.is_monotonic_increasing or df.index.has_duplicates:
        raise DataError("factor dates not strictly increasing")
    if df.isna().any().any():
        raise DataError("factor data has missing values")
    if df.abs().max().max() > 0.5:  # a 50% factor return in one period means a parse error
        raise DataError("implausible factor value; check the percent-to-decimal conversion")


def load_factors(freq: str = "monthly", refresh: bool = False, allow_stale: bool = False) -> pd.DataFrame:
    """FF5 + momentum, joined on dates both files cover."""
    if freq not in ("daily", "monthly"):
        raise ValueError("freq must be 'daily' or 'monthly'")

    def fetch():
        ff5 = parse_french_csv(_fetch_zip(FILES[("ff5", freq)]), freq)
        mom = parse_french_csv(_fetch_zip(FILES[("mom", freq)]), freq)
        mom.columns = ["Mom"]  # header is "Mom" with stray spaces in some vintages
        missing = set(FF5_COLS) - set(ff5.columns)
        if missing:
            raise DataError(f"FF5 file missing columns {sorted(missing)}")
        df = ff5[FF5_COLS].join(mom, how="inner")
        _validate(df)
        return df, {"source": "Ken French Data Library", "files": [FILES[("ff5", freq)], FILES[("mom", freq)]],
                    "units": "decimal returns per period"}

    return load_or_fetch("french", f"ff5_mom_{freq}", fetch, cache_max_age("french"), refresh, allow_stale)
