"""Tearsheet end to end on synthetic data (offline): files exist, numbers flow through,
and the output passes the public-output guard."""

import numpy as np
import pandas as pd
import pytest

from src.analytics import tearsheet as ts
from tests.test_public_outputs import FORBIDDEN


@pytest.fixture(scope="module")
def inputs():
    rng = np.random.default_rng(7)
    idx = pd.bdate_range("2012-01-03", "2024-06-28")
    n = len(idx)
    mkt = rng.normal(0.0004, 0.011, n)
    spy = pd.Series(mkt + rng.normal(0, 0.001, n), idx)
    agg = pd.Series(rng.normal(0.0001, 0.003, n), idx)
    rf = pd.Series(0.00008, idx)
    ff_d = pd.DataFrame(rng.normal(0, 0.004, (n, 6)), idx, columns=ts.m.FF6_COLS)
    ff_d["Mkt-RF"] = mkt - 0.00008
    ff_m = (1 + ff_d).resample("ME").prod() - 1
    return ts.Inputs(spy=spy, agg=agg, rf_daily=rf, ff_daily=ff_d, ff_monthly=ff_m,
                     start_close=pd.Timestamp("2011-12-30"), as_of=pd.Timestamp("2024-07-01"))


@pytest.fixture(scope="module")
def output(inputs, tmp_path_factory):
    out = tmp_path_factory.mktemp("tearsheets")
    return ts.write_tearsheet(inputs, out), out


def test_files_written(output):
    md, out = output
    assert md.name == "benchmark_60_40_2024-07-01.md"
    for key in ("growth", "drawdown", "rolling_sharpe"):
        png = out / "img" / f"benchmark_60_40_2024-07-01_{key}.png"
        assert png.exists() and png.stat().st_size > 10_000
        assert f"img/{png.name}" in md.read_text(encoding="utf-8")


def test_sections_present(output):
    text = output[0].read_text(encoding="utf-8")
    for heading in ("## Key points", "### Full history", "### Last 10 years", "## Calendar-year total returns",
                    "## Method and data", "t-stat, HAC (headline)", "t-stat, OLS"):
        assert heading in text


def test_numbers_match_metrics(inputs, output):
    res = ts.build(inputs)
    w = res["windows"]["full"]
    text = output[0].read_text(encoding="utf-8")
    assert f"**{ts.num(w['60/40']['sharpe'])}**" in text
    assert ts.pct(w["te"], 2) in text


def test_output_passes_public_guard(output):
    text = output[0].read_text(encoding="utf-8")
    for label, pattern in FORBIDDEN.items():
        assert not pattern.search(text), label


def test_missing_rf_raises(inputs):
    broken = ts.Inputs(**{**inputs.__dict__, "rf_daily": inputs.rf_daily.iloc[10:]})
    with pytest.raises(ValueError, match="risk-free"):
        ts.build(broken)
