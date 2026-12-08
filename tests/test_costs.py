"""Cost model against hand-computed values (config/costs.yaml, docs/cost-calibration.md)."""

import pandas as pd
import pytest

from src.backtest.costs import ConfiguredCost, _round_cents
from src.backtest.engine import AccountSettings, run_backtest
from src.config import costs_config, universe
from tests.backtest_helpers import Scripted, make_md

C = ConfiguredCost()
NOV = pd.Timestamp("2026-11-18")   # TAF paused (Oct 1 - Dec 31, 2026)
MAY = pd.Timestamp("2026-05-01")   # TAF in force


def test_every_whitelisted_etf_has_a_spread_floor():
    floors = costs_config()["half_spread_floor_bp"]
    assert set(universe().etf_whitelist) <= set(floors)


def test_small_spy_buy_today():
    # 400 buy of SPY at 733.20: half-spread = max(2 bp floor, 0.5 x 0.01 / 733.20 = 0.07 bp) = 2 bp
    # + 3 bp slippage = 5 bp -> 400 x 0.0005 = 0.20. CAT on 0.55 shares rounds to 0.
    assert C.cost("SPY", "buy", 400, NOV, 733.20) == pytest.approx(0.20)


def test_small_sale_is_fee_exempt():
    # Sale of 400 (<= 500): no SEC fee; 0.55 shares (<= 50): no TAF -> spread + slippage only
    assert C.cost("SPY", "sell", 400, MAY, 733.20) == pytest.approx(0.20)


def test_large_spy_sale_pays_sec_fee_rounded_up():
    # 5,000 sale: 5 bp -> 2.50. SEC: 5,000 x 0.0000206 = 0.103 -> rounded UP to 0.11.
    # 6.82 shares: no TAF. CAT 0.00002 -> 0. Total 2.61
    assert C.fees("sell", 5000, MAY, 733.20) == pytest.approx(0.11)
    assert C.cost("SPY", "sell", 5000, MAY, 733.20) == pytest.approx(2.61)


def test_large_dbc_sale_pays_taf_when_not_paused():
    # 8,000 sale of DBC at 29.55: half-spread max(3, 0.5 x 0.01 / 29.55 = 1.69 bp) = 3 -> 6 bp -> 4.80
    # SEC: 8,000 x 0.0000206 = 0.1648 -> 0.17 (up)
    # TAF: 270.73 shares > 50: x 0.000195 = 0.05279 -> 0.05 (nearest). CAT: 0.0008 -> 0
    assert C.cost("DBC", "sell", 8000, MAY, 29.55) == pytest.approx(4.80 + 0.17 + 0.05)


def test_taf_paused_period():
    # Same sale on 2026-11-18: TAF paused -> 4.80 + 0.17
    assert C.cost("DBC", "sell", 8000, NOV, 29.55) == pytest.approx(4.97)


def test_buys_pay_no_sec_or_taf():
    assert C.fees("buy", 8000, MAY, 29.55) == 0.0


def test_taf_cap():
    # 100,000 shares x 0.000195 = 19.50 -> capped at 9.79 (plus SEC on 1,000,000: 20.60; CAT 0.30)
    fees = C.fees("sell", 1_000_000, MAY, 10.0)
    assert fees == pytest.approx(20.60 + 9.79 + 0.30)


def test_cat_rounds_down_below_one_cent():
    # 3,000 shares x 0.000003 = 0.009 -> 0; 5,000 shares -> 0.015 -> 0.02 (nearest)
    assert C.fees("buy", 3000 * 10.0, MAY, 10.0) == 0.0
    assert C.fees("buy", 5000 * 10.0, MAY, 10.0) == pytest.approx(0.02)


@pytest.mark.parametrize("date, tick", [("1993-06-01", 0.125), ("1999-03-01", 0.0625), ("2001-06-01", 0.01)])
def test_tick_schedule(date, tick):
    assert C.tick(pd.Timestamp(date)) == tick


def test_historical_tick_floor_dominates_in_1993():
    # SPY at 45 in 1993: half tick = 0.5 x 0.125 / 45 = 13.889 bp > 2 bp floor.
    # 1,000 buy: (13.889 + 3) bp = 1.6889
    assert C.half_spread_bp("SPY", pd.Timestamp("1993-06-01"), 45.0) == pytest.approx(13.8889, abs=1e-4)
    assert C.cost("SPY", "buy", 1000, pd.Timestamp("1993-06-01"), 45.0) == pytest.approx(1.68889, abs=1e-5)


def test_stress_multiplies_spread_and_slippage_not_fees():
    # 2x on the 5,000 SPY sale: 2 x 2.50 + 0.11 = 5.11
    assert ConfiguredCost(stress=2).cost("SPY", "sell", 5000, MAY, 733.20) == pytest.approx(5.11)


def test_unknown_symbol_uses_stock_floor():
    # A stock at 150: max(5 bp, 0.5 x 0.01 / 150 = 0.33 bp) = 5 bp
    assert C.half_spread_bp("AAPL", MAY, 150.0) == 5.0


@pytest.mark.parametrize("x, mode, expected", [
    (0.103, "up", 0.11), (0.11, "up", 0.11), (0.05279, "nearest", 0.05), (0.015, "nearest", 0.02),
])
def test_cent_rounding(x, mode, expected):
    assert _round_cents(x, mode) == pytest.approx(expected)


def test_engine_charges_configured_costs():
    # Symbol A at 10 (2024): stock floor 5 bp vs half tick 0.5 x 0.01 / 10 = 5 bp -> 5 bp + 3 = 8 bp.
    # 1,000 buy at the d1 open of 11: half tick 4.545 bp < 5 -> 8 bp x 1,000 = 0.80
    md = make_md({"A": [10, 11, 11]}, {"A": [10, 11, 11]})
    res = run_backtest(md, Scripted({md.calendar[0]: {"A": 1.0}}, ["A"]), costs=ConfiguredCost(),
                       account=AccountSettings(1000, 1, 1.0))
    assert res.trades.iloc[0].cost == pytest.approx(0.80)
