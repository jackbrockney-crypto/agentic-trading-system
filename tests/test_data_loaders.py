"""Offline tests for data parsers, the risk-free conversion, and cache fail-safe behaviour.
No network: live downloads are checked separately (tests/test_data_live.py, opt-in)."""

from datetime import timedelta

import numpy as np
import pandas as pd
import pytest

from src.data import cache
from src.data.cache import DataError, load_or_fetch, read_meta
from src.data.french import parse_french_csv
from src.data.fred import daily_rf, parse_fred_csv
from src.data.tiingo import parse_tiingo_json, total_returns, validate_prices

# --- Ken French -------------------------------------------------------------------

FRENCH_MONTHLY = """This file was created using the 202609 CRSP database.
The 1-month TBill return is from Ibbotson and Associates Inc.

,Mkt-RF,SMB,HML,RMW,CMA,RF
196307,   -0.39,   -0.48,   -0.81,    0.64,   -1.15,    0.27
196308,    5.07,   -0.80,    1.70,    0.40,   -0.38,    0.25

 Annual Factors: January-December
,Mkt-RF,SMB,HML,RMW,CMA,RF
1964,   12.0,   0.1,   1.0,   1.0,   1.0,   3.5
"""

FRENCH_MOM_DAILY = """Momentum factor daily
,Mom
19261103,   0.56
19261104,  -0.50
"""


def test_french_monthly_parses_first_table_only_and_converts_percent():
    df = parse_french_csv(FRENCH_MONTHLY, "monthly")
    assert list(df.columns) == ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "RF"]
    assert len(df) == 2  # annual table ignored
    assert df.index[0] == pd.Timestamp("1963-07-31")  # month-end
    assert df.loc["1963-08-31", "Mkt-RF"] == pytest.approx(0.0507)


def test_french_daily_parses_dates():
    df = parse_french_csv(FRENCH_MOM_DAILY, "daily")
    assert df.index[1] == pd.Timestamp("1926-11-04")
    assert df.iloc[0, 0] == pytest.approx(0.0056)


def test_french_rejects_missing_markers():
    with pytest.raises(DataError):
        parse_french_csv(FRENCH_MONTHLY.replace("0.64", "-99.99"), "monthly")


# --- FRED ---------------------------------------------------------------------------

FRED_CSV = """observation_date,DTB3
2024-07-01,5.25
2024-07-02,5.20
2024-07-03,5.10
2024-07-04,.
2024-07-05,5.00
"""


def test_fred_parse_drops_missing_dots():
    s = parse_fred_csv(FRED_CSV)
    assert len(s) == 4
    assert s.loc["2024-07-05"] == 5.00


def test_daily_rf_uses_prior_day_yield_no_lookahead():
    s = parse_fred_csv(FRED_CSV)
    trading = pd.DatetimeIndex(["2024-07-02", "2024-07-03", "2024-07-05", "2024-07-08"])
    rf = daily_rf(s, trading)
    # 07-02 earns the 07-01 yield; 07-05 earns 07-03's (07-04 holiday has no value).
    assert np.isnan(rf.loc["2024-07-02"])  # no trading date before it in this index
    assert rf.loc["2024-07-03"] == pytest.approx(1.0520 ** (1 / 252) - 1)
    assert rf.loc["2024-07-05"] == pytest.approx(1.0510 ** (1 / 252) - 1)
    assert rf.loc["2024-07-08"] == pytest.approx(1.0500 ** (1 / 252) - 1)


def test_daily_rf_ignores_a_future_yield_change():
    s = parse_fred_csv(FRED_CSV)
    trading = pd.DatetimeIndex(["2024-07-01", "2024-07-02", "2024-07-03"])
    before = daily_rf(s, trading)
    shocked = s.copy()
    shocked.loc["2024-07-03"] = 20.0  # change only the last day's yield
    after = daily_rf(shocked, trading)
    pd.testing.assert_series_equal(before, after)  # day t never sees day t's yield


def test_fred_rejects_implausible_units():
    with pytest.raises(DataError):
        parse_fred_csv("observation_date,DTB3\n2024-07-01,525\n")


# --- Tiingo -------------------------------------------------------------------------

def _rec(date, close, adj, div=0.0):
    return {"date": f"{date}T00:00:00.000Z", "open": close, "high": close, "low": close, "close": close,
            "volume": 1e6, "adjOpen": adj, "adjHigh": adj, "adjLow": adj, "adjClose": adj,
            "adjVolume": 1e6, "divCash": div, "splitFactor": 1.0}


def test_tiingo_parse_and_total_return_includes_dividend():
    # Price falls 100 -> 99 on a 1.00 ex-dividend day: price return -1%, total return 0%.
    recs = [_rec("2024-01-02", 100.0, 99.0), _rec("2024-01-03", 99.0, 99.0, div=1.0)]
    df = parse_tiingo_json(recs, "TEST")
    assert df.index[0] == pd.Timestamp("2024-01-02")
    assert df["close"].pct_change().iloc[-1] == pytest.approx(-0.01)
    assert total_returns(df).iloc[-1] == pytest.approx(0.0)


@pytest.mark.parametrize("bad", [
    [_rec("2024-01-03", 100, 100), _rec("2024-01-02", 100, 100)],  # unsorted
    [_rec("2024-01-02", 100, 100), _rec("2024-01-02", 100, 100)],  # duplicate
    [_rec("2024-01-02", 100, 100), _rec("2024-01-03", -1, -1)],    # negative
    [_rec("2024-01-02", 100, 100), _rec("2024-01-12", 100, 100)],  # 10-day gap
])
def test_tiingo_rejects_bad_data(bad):
    with pytest.raises(DataError):
        parse_tiingo_json(bad, "TEST")


def test_tiingo_rejects_empty():
    with pytest.raises(DataError):
        parse_tiingo_json([], "TEST")


# --- Cache fail-safe ----------------------------------------------------------------

def _frame():
    return pd.DataFrame({"x": [1.0, 2.0]}, index=pd.DatetimeIndex(["2024-01-02", "2024-01-03"], name="date"))


def test_cache_writes_meta_with_eastern_timestamp(tmp_path):
    load_or_fetch("t", "a", lambda: (_frame(), {"source": "unit"}), timedelta(days=1), cache_dir=tmp_path)
    meta = read_meta("t", "a", tmp_path)
    assert meta["source"] == "unit" and meta["rows"] == 2 and meta["last_date"] == "2024-01-03"
    assert meta["fetched_at"][-6:] in ("-05:00", "-04:00")  # US Eastern offset


def test_cache_serves_fresh_copy_without_fetching(tmp_path):
    load_or_fetch("t", "a", lambda: (_frame(), {}), timedelta(days=1), cache_dir=tmp_path)

    def must_not_fetch():
        raise AssertionError("fetched despite fresh cache")

    df = load_or_fetch("t", "a", must_not_fetch, timedelta(days=1), cache_dir=tmp_path)
    assert df["x"].tolist() == [1.0, 2.0]


def _fail():
    raise ConnectionError("network down")


def test_failed_fetch_with_stale_cache_raises_by_default(tmp_path):
    load_or_fetch("t", "a", lambda: (_frame(), {}), timedelta(days=1), cache_dir=tmp_path)
    with pytest.raises(DataError):  # max_age=0 makes the cache stale
        load_or_fetch("t", "a", _fail, timedelta(0), cache_dir=tmp_path)


def test_failed_fetch_serves_stale_only_when_opted_in(tmp_path):
    load_or_fetch("t", "a", lambda: (_frame(), {}), timedelta(days=1), cache_dir=tmp_path)
    df = load_or_fetch("t", "a", _fail, timedelta(0), allow_stale=True, cache_dir=tmp_path)
    assert len(df) == 2


def test_failed_fetch_with_no_cache_raises(tmp_path):
    with pytest.raises(DataError):
        load_or_fetch("t", "missing", _fail, timedelta(days=1), allow_stale=True, cache_dir=tmp_path)


def test_validation_failure_is_not_cached(tmp_path):
    def bad_fetch():
        df = pd.DataFrame({"close": [100.0, -1.0], "adjClose": [100.0, -1.0]},
                          index=pd.DatetimeIndex(["2024-01-02", "2024-01-03"]))
        validate_prices(df, "BAD")
        return df, {}

    with pytest.raises(DataError):
        load_or_fetch("t", "bad", bad_fetch, timedelta(days=1), cache_dir=tmp_path)
    assert cache.read_cached("t", "bad", tmp_path) is None
