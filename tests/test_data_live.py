"""Live download checks. Opt-in, since they need the network and the Tiingo key:

    .venv\\Scripts\\python.exe -m pytest -m network
"""

import pandas as pd
import pytest

from src.data.french import load_factors
from src.data.fred import load_dtb3
from src.data.tiingo import load_prices

pytestmark = pytest.mark.network


@pytest.mark.parametrize("freq", ["daily", "monthly"])
def test_french_live(freq):
    df = load_factors(freq, refresh=True)
    assert list(df.columns) == ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "RF", "Mom"]
    assert df.index.min() <= pd.Timestamp("1963-08-01")
    assert df.index.max() >= pd.Timestamp.now() - pd.Timedelta(days=150)


def test_fred_live():
    s = load_dtb3(refresh=True)
    assert s.index.max() >= pd.Timestamp.now() - pd.Timedelta(days=10)


@pytest.mark.parametrize("ticker", ["SPY", "AGG"])
def test_tiingo_live(ticker):
    df = load_prices(ticker, refresh=True)
    assert df.index.max() >= pd.Timestamp.now() - pd.Timedelta(days=7)
