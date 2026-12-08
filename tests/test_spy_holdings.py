"""State Street SPY holdings parser, on a synthetic file with the real layout (checked 2026-11-18)."""

import io
import itertools

import openpyxl
import pandas as pd
import pytest

from src.data.cache import DataError
from src.data.spy_holdings import parse_holdings, sp500_members


def make_xlsx(n_stocks=500, asof="As of 17-Nov-2026", extra=()):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Fund Name:", "SPDR S&P 500 ETF Trust"])
    ws.append(["Ticker Symbol:", "SPY"])
    ws.append(["Holdings:", asof])
    ws.append([])
    ws.append(["Name", "Ticker", "Identifier", "SEDOL", "Weight", "Sector", "Shares Held", "Local Currency"])
    letters = ("".join(t) for t in itertools.product("ABCDEFGHIJKLMNOPQRSTUVWXYZ", repeat=3))
    for _ in range(n_stocks):
        t = next(letters)
        ws.append([f"{t} CORP", t, "000000000", "0000000", 0.19, "-", 1000, "USD"])
    ws.append(["BERKSHIRE HATHAWAY INC CL B", "BRK.B", "084670702", "2073390", 1.6, "-", 1000, "USD"])
    ws.append(["US DOLLAR", "-", "-", "-", 0.12, "-", 1, "USD"])                 # cash line
    ws.append(["CONTRA HOLOGIC INCORPO", "2602335D", "-", "-", 0.000003, "-", 1, "USD"])  # leftover contra line
    for row in extra:
        ws.append(row)
    ws.append([])
    ws.append(["Before investing in a fund, consider its investment objectives..."])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_parses_members_and_as_of_date():
    df, asof = parse_holdings(make_xlsx())
    assert asof == pd.Timestamp("2026-11-17")
    assert len(df) == 501                                   # 500 + BRK.B; cash and contra lines dropped
    assert "BRK.B" in set(df["ticker"]) and "-" not in set(df["ticker"]) and "2602335D" not in set(df["ticker"])


@pytest.mark.parametrize("n", [480, 520])
def test_member_count_out_of_range_rejected(n):
    with pytest.raises(DataError, match="stock lines"):
        parse_holdings(make_xlsx(n_stocks=n))


def test_missing_as_of_rejected():
    with pytest.raises(DataError, match="As of"):
        parse_holdings(make_xlsx(asof="unknown date"))


def test_duplicates_rejected():
    with pytest.raises(DataError, match="duplicate"):
        parse_holdings(make_xlsx(n_stocks=499, extra=[["DUPE", "AAA", "", "", 0.1, "-", 1, "USD"]]))


def test_staleness_rule_five_trading_days():
    df, asof = parse_holdings(make_xlsx())
    # as of Tue 17 Nov: Tue 24 Nov is 5 trading days later (ok); Wed 25 Nov is 6 (refused)
    assert "AAA" in sp500_members("2026-11-24", df, asof)
    with pytest.raises(DataError, match="stock instructions refused"):
        sp500_members("2026-11-25", df, asof)


@pytest.mark.network
def test_live_file_parses():
    from src.data.spy_holdings import load_holdings
    df = load_holdings(refresh=True)
    assert 495 <= len(df) <= 510 and "AAPL" in set(df["ticker"])
