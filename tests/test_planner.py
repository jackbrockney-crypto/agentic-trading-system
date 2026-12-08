"""Order planner on synthetic holdings: all-cash plan, Sleeve D reconciliation and flags, IPS order
splitting, settled cash, previews, breaker permissions, and the public / private plan files."""

import json

import pytest

from src.execution.planner import Holdings, build_plan, finalize, write_plan
from src.execution.privacy import scan_text
from tests.execution_fixtures import WHEN, breaker, snapshot


def plan_for(s, targets=None, br=None, **kw):
    h = Holdings.from_snapshot(s)
    p = build_plan(h, targets or {}, s.quotes, s.fractional_ok, br or breaker(), WHEN, **kw)
    return p, h


def test_reconciliation_tags_owner_positions_as_sleeve_d():
    h = Holdings.from_snapshot(snapshot())
    assert h.sleeve_of == {"SGOV": "cash", "QQQ": "D"}


def test_all_cash_plan_buys_sgov_with_settled_cash_and_leaves_d_alone():
    # equity 500: SGOV 300 (60%), QQQ 50 (10%, Sleeve D), cash 150 settled (30%)
    # target: SGOV = 100% - D's 10% = 90% -> buy 30% (exactly the settled cash)
    p, _ = plan_for(snapshot())
    assert p.targets == {"QQQ": pytest.approx(0.10), "SGOV": pytest.approx(0.90)}
    assert [(o.symbol, o.side) for o in p.orders] == [("SGOV", "buy"), ("SGOV", "buy")]   # 25% + 5%
    assert sum(o.pct_nav for o in p.orders) == pytest.approx(0.30)
    assert all(o.sleeve == "cash" for o in p.orders)
    assert all(o.status == "awaiting preview" for o in p.orders)                      # previews come later


def test_large_move_is_split_and_capped_by_daily_turnover():
    # all 500 in settled cash, nothing held: SGOV target 100% -> orders of 25% + 25% = 50% turnover cap;
    # the other 50% waits for the next run
    p, _ = plan_for(snapshot(settled=500.0, positions={}))
    assert [o.pct_nav for o in p.orders] == [pytest.approx(0.25), pytest.approx(0.25)]
    assert p.skipped[0]["reason"].startswith("daily turnover or order-count cap")
    assert p.skipped[0]["pct_nav"] == pytest.approx(0.50)


def test_buys_never_exceed_settled_cash():
    # 150 cash but only 50 settled (10%): buy capped at 10%
    p, _ = plan_for(snapshot(settled=50.0, unsettled=100.0))
    assert sum(o.pct_nav for o in p.orders) == pytest.approx(0.10)


def test_below_order_minimum_is_skipped():
    p, _ = plan_for(snapshot(equity=350.5, settled=0.5))
    assert p.orders == [] and p.skipped[0]["reason"] == "below order minimum" and p.no_trade


def test_sleeve_d_over_15_percent_is_flagged_not_sold():
    p, _ = plan_for(snapshot(positions={"SGOV": 270.0, "QQQ": 80.0}))      # QQQ 16%
    assert any("Sleeve D is 16.0% of NAV" in f for f in p.flags)
    assert all(o.symbol != "QQQ" for o in p.orders)


def test_sleeve_d_stock_over_cap_and_non_sp500_flagged():
    s = snapshot(positions={"SGOV": 290.0, "AAPL": 60.0})                 # AAPL 12% > 10% stock cap
    p, _ = plan_for(s, sp500=frozenset({"AAPL"}))
    assert any("AAPL is 12.0% of NAV, above the single-stock cap" in f for f in p.flags)
    p2, _ = plan_for(s, sp500=frozenset())
    assert any("neither a whitelisted ETF nor a current S&P 500 stock" in f for f in p2.flags)


def test_finalize_with_previews():
    s = snapshot()
    p, h = plan_for(s)
    ok = finalize(p, s.quotes, {p.orders[0].id: True, p.orders[1].id: True}, WHEN, h, breaker())
    assert [o.status for o in ok.orders] == ["approved for shadow"] * 2 and not ok.no_trade
    p2, h2 = plan_for(s)
    bad = finalize(p2, s.quotes, {p2.orders[0].id: False}, WHEN, h2, breaker())
    assert [o.status for o in bad.orders] == ["blocked", "blocked"]
    assert "no passing review_equity_order preview" in bad.orders[1].reason


def test_wide_spread_at_requote_blocks():
    s = snapshot()
    p, h = plan_for(s)
    wide = dict(s.quotes)
    wide["SGOV"] = type(s.quotes["SGOV"])("SGOV", 99.8, 100.2, 100.0, WHEN)   # 0.4% spread
    out = finalize(p, wide, {o.id: True for o in p.orders}, WHEN, h, breaker())
    assert all(o.status == "blocked" and "fractional spread" in o.reason for o in out.orders)


@pytest.mark.parametrize("allowed, n_ok", [("all", 2), ("reduce_only", 2), ("liquidate", 2), ("none", 0)])
def test_breaker_permissions_for_cash_etf_buys(allowed, n_ok):
    # buying the cash ETF reduces risk, so it is allowed in reduce_only and liquidate; never in "none"
    s = snapshot()
    p, h = plan_for(s, br=breaker(allowed))
    out = finalize(p, s.quotes, {o.id: True for o in p.orders}, WHEN, h, breaker(allowed))
    assert sum(o.status == "approved for shadow" for o in out.orders) == n_ok


def test_plumbing_ledger_targets():
    # test-only 60% SPY / 40% IEF from 500 in cash: turnover cap allows 50% today
    h = Holdings("plumbing", 500.0, 500.0, {}, {})
    s = snapshot(settled=500.0, positions={}, extra_quotes=None)
    from tests.execution_fixtures import quote
    q = {"SPY": quote("SPY", 733.0), "IEF": quote("IEF", 90.0), "SGOV": quote("SGOV", 100.0)}
    p = build_plan(h, {"P": {"SPY": 0.60, "IEF": 0.40}}, q, {k: True for k in q}, breaker(), WHEN)
    assert [(o.symbol, round(o.pct_nav, 4)) for o in p.orders] == [("SPY", 0.25), ("SPY", 0.25)]
    assert p.ledger == "plumbing"


def test_public_plan_is_percent_only_and_private_has_dollars(tmp_path):
    s = snapshot()
    p, h = plan_for(s)
    finalize(p, s.quotes, {o.id: True for o in p.orders}, WHEN, h, breaker())
    pub, priv = write_plan(p, tmp_path / "plans", tmp_path / "private")
    pub_text, priv_text = pub.read_text(encoding="utf-8"), priv.read_text(encoding="utf-8")
    assert scan_text(pub_text) == []                                    # nothing money-bearing
    assert "money-bearing field" in scan_text(priv_text)                # dollars live only here
    d = json.loads(pub_text)
    assert d["orders"][0]["pct_nav"] == pytest.approx(0.25) and "dollars" not in d["orders"][0]
    assert json.loads(priv_text)["orders"][0]["dollars"] == pytest.approx(125.0)
    assert pub.relative_to(tmp_path).as_posix() == "plans/2026-11-19.json"


def test_plan_records_fingerprints_and_every_check():
    p, _ = plan_for(snapshot())
    assert {"limits.yaml", "costs.yaml", "code_commit"} <= set(p.fingerprints)
    assert len(p.orders[0].checks) >= 12


def test_writing_real_plan_dirs_from_tests_is_refused():
    p, _ = plan_for(snapshot())
    with pytest.raises(RuntimeError, match="refusing"):
        write_plan(p)
