"""Engine mechanics against hand-computed values: fills, costs, settlement, minimums,
whole shares, cash interest, and fail-safe validation."""

import numpy as np
import pandas as pd
import pytest

from src.backtest.engine import AccountSettings, FlatBpsCost, StrategyError, run_backtest
from tests.backtest_helpers import Scripted, make_md

ACC = AccountSettings(nav0=1000, settlement_lag=1, min_order=1.0, fill="open")

# Two assets over six days (2024-01-02 .. 2024-01-09), rf = 0, cost 10 bps on every order.
#        d0      d1      d2      d3      d4      d5
# A  o/c 10/10   11/12   12/12   12/13   13/13   13/13
# B  o/c 20/20   20/20   20/20   20/21   21/21   21/22
HAND = make_md(opens={"A": [10, 11, 12, 12, 13, 13], "B": [20, 20, 20, 20, 21, 21]},
               closes={"A": [10, 12, 12, 13, 13, 13], "B": [20, 20, 20, 21, 21, 22]})
D = HAND.calendar


def hand_run():
    strat = Scripted({D[0]: {"A": 1.0}, D[1]: {"A": 0.5, "B": 0.5}}, ["A", "B"])
    return run_backtest(HAND, strat, costs=FlatBpsCost(10), account=ACC)


def test_hand_case_nav_each_day():
    # d0: all cash, NAV 1000. Decision: 100% A.
    # d1: buy A for 1000 at open 11, cost 1.00 -> 999 / 11 = 90.818182 shares; NAV = x12 = 1089.818182
    #     Decision 50/50: sell A worth 544.909091 (= 45.409091 shares at the d1 close of 12); buy B 544.909091
    # d2: sell 45.409091 A at open 12: 544.909091 - cost 0.544909 = 544.364182, settles d3.
    #     B can't be bought (no settled cash). NAV = 45.409091 x 12 + 544.364182 = 1089.273273
    # d3: proceeds settle; buy B with all 544.364182: cost 0.544364 -> 543.819818 / 20 = 27.190991 B
    #     the 0.544909 still wanted is below the 1-dollar minimum, so it is dropped.
    #     NAV = 45.409091 x 13 + 27.190991 x 21 = 1161.328990
    # d4: unchanged prices -> 1161.328990.   d5: B to 22 -> 1188.519981
    res = hand_run()
    expected = [1000, 1089.818182, 1089.273273, 1161.328990, 1161.328990, 1188.519981]
    assert res.nav.tolist() == pytest.approx(expected, abs=1e-5)
    assert res.total_cost == pytest.approx(1.0 + 0.544909 + 0.544364, abs=1e-6)


def test_hand_case_trades_and_settlement_delay():
    t = hand_run().trades
    assert list(zip(t.date, t.symbol, t.side)) == [(D[1], "A", "buy"), (D[2], "A", "sell"), (D[3], "B", "buy")]
    assert t.shares.tolist() == pytest.approx([90.818182, 45.409091, 27.190991], abs=1e-6)


def test_hand_case_logs_dropped_remainder():
    s = hand_run().skipped
    row = s[s.reason == "below order minimum"].iloc[0]
    assert row.date == D[3] and row.symbol == "B" and row.amount == pytest.approx(0.544909, abs=1e-6)


def test_same_day_buy_with_zero_settlement_lag():
    # With lag 0, d2's sale proceeds are usable at once and B fills on d2, not d3.
    strat = Scripted({D[0]: {"A": 1.0}, D[1]: {"A": 0.5, "B": 0.5}}, ["A", "B"])
    acc = AccountSettings(nav0=1000, settlement_lag=0, min_order=1.0)
    t = run_backtest(HAND, strat, costs=FlatBpsCost(10), account=acc).trades
    assert (t[t.symbol == "B"].date == D[2]).all()


def test_close_fill_sensitivity():
    # fill='close': the d0 decision fills at d1's close (12): 1000 / 12 shares; NAV d1 = 1000
    strat = Scripted({D[0]: {"A": 1.0}}, ["A"])
    res = run_backtest(HAND, strat, account=AccountSettings(1000, 1, 1.0, fill="close"))
    assert res.nav.iloc[1] == pytest.approx(1000)
    assert res.nav.iloc[3] == pytest.approx(1000 / 12 * 13)


def test_cash_earns_risk_free_rate():
    md = make_md({"A": [10] * 4}, {"A": [10] * 4}, rf=0.001)
    res = run_backtest(md, Scripted({}, ["A"]), account=ACC)
    assert res.nav.tolist() == pytest.approx([1000, 1001, 1002.001, 1003.003001])


def test_order_below_minimum_is_skipped_and_logged():
    acc = AccountSettings(nav0=50, settlement_lag=1, min_order=1.0)
    strat = Scripted({D[0]: {"A": 0.01}}, ["A"])            # 0.50 dollars < 1-dollar minimum
    res = run_backtest(HAND, strat, account=acc)
    assert res.trades.empty
    assert res.skipped.iloc[0].reason == "below order minimum"


def test_whole_shares_and_remainder_in_cash():
    # A not fractional-eligible: 1000 dollars at open 11 buys 90 shares (990), 10 stays cash.
    acc = AccountSettings(nav0=1000, settlement_lag=1, min_order=1.0, whole_share_symbols=frozenset({"A"}))
    res = run_backtest(HAND, Scripted({D[0]: {"A": 1.0}}, ["A"]), account=acc)
    assert res.trades.iloc[0].notional == pytest.approx(990)
    assert res.nav.iloc[1] == pytest.approx(90 * 12 + 10)
    assert "whole-share remainder held as cash" in set(res.skipped.reason)


def test_whole_shares_use_raw_prices_when_adjusted_differ():
    # Raw price is 2x the adjusted price: 1000 buys floor(1000 / 22) = 45 real shares (990).
    md = make_md({"A": [10, 11, 11]}, {"A": [10, 11, 11]}, raw_scale={"A": 2.0})
    acc = AccountSettings(nav0=1000, settlement_lag=1, min_order=1.0, whole_share_symbols=frozenset({"A"}))
    res = run_backtest(md, Scripted({md.calendar[0]: {"A": 1.0}}, ["A"]), account=acc)
    assert res.trades.iloc[0].notional == pytest.approx(990)
    assert res.nav.iloc[1] == pytest.approx(1000)              # 990 in A at the fill price + 10 cash


@pytest.mark.parametrize("targets, msg", [
    ({"A": -0.1}, "no shorting"),
    ({"A": 0.7, "B": 0.6}, "no leverage"),
    ({"C": 0.5}, "universe"),
    ({"A": float("nan")}, "finite"),
])
def test_invalid_targets_raise(targets, msg):
    with pytest.raises(StrategyError, match=msg):
        run_backtest(HAND, Scripted({D[0]: targets}, ["A", "B"]), account=ACC)


def test_target_on_symbol_without_price_raises():
    md = make_md({"A": [10] * 3, "B": [np.nan, 20, 20]}, {"A": [10] * 3, "B": [np.nan, 20, 20]})
    with pytest.raises(StrategyError, match="no price"):
        run_backtest(md, Scripted({md.calendar[0]: {"B": 1.0}}, ["A", "B"]), account=ACC)


def test_missing_rf_raises():
    md = make_md({"A": [10] * 3}, {"A": [10] * 3}, rf=[0.0, np.nan, 0.0])
    with pytest.raises(ValueError, match="risk-free"):
        run_backtest(md, Scripted({}, ["A"]), account=ACC)


def test_settings_come_from_config():
    acc = AccountSettings.from_config()
    assert acc.nav0 == 500 and acc.fill == "open" and acc.settlement_lag == 1
    assert AccountSettings.from_config(nav=25000, fill="close").nav0 == 25000


def test_returns_match_nav():
    res = hand_run()
    assert res.returns.iloc[0] == pytest.approx(1089.818182 / 1000 - 1, abs=1e-8)
    assert len(res.returns) == len(res.nav) - 1
