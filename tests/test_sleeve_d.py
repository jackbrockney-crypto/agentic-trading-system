"""Sleeve D live-session flow: confirm back, check, preview, never sent in BUILD."""

import pytest

from src.execution.planner import write_plan
from src.execution.shadow import simulate_fill
from src.execution.sleeve_d import (STATUS_PREVIEWED, Instruction, confirmation_text, plan_owner_order,
                                    record_preview)
from src.portfolio.events import OwnerOnlyError
from tests.execution_fixtures import WHEN, breaker, quote, snapshot

SP = frozenset({"AAPL", "MSFT"})


def s_with(**kw):
    return snapshot(extra_quotes={"AAPL": quote("AAPL", 230.0), "TQQQ": quote("TQQQ", 80.0)}, **kw)


def test_confirmation_text_restates_everything():
    t = confirmation_text(Instruction("QQQ", "buy", 20.0), 500.0, True)
    assert "BUY 20.00 dollars of QQQ" in t and "4.0% of NAV" in t and "fractional market" in t and "Sleeve D" in t


def test_must_be_confirmed_and_live():
    s = s_with()
    with pytest.raises(ValueError, match="confirm"):
        plan_owner_order(Instruction("QQQ", "buy", 20.0), s, breaker(), WHEN, SP, confirmed=False)


def test_headless_refused(monkeypatch):
    monkeypatch.setenv("TRADING_HEADLESS", "1")
    with pytest.raises(OwnerOnlyError):
        plan_owner_order(Instruction("QQQ", "buy", 20.0), s_with(), breaker(), WHEN, SP, confirmed=True)


def test_small_buy_passes_after_preview():
    s = s_with()
    p = plan_owner_order(Instruction("QQQ", "buy", 20.0), s, breaker(), WHEN, SP, confirmed=True)
    assert p.orders[0].status == "awaiting preview" and p.orders[0].sleeve == "D"
    out = record_preview(p, True, s.quotes["QQQ"], WHEN, s, breaker(), SP)
    assert out.orders[0].status == STATUS_PREVIEWED


def test_failed_preview_blocks():
    s = s_with()
    p = plan_owner_order(Instruction("QQQ", "buy", 20.0), s, breaker(), WHEN, SP, confirmed=True)
    assert record_preview(p, False, s.quotes["QQQ"], WHEN, s, breaker(), SP).orders[0].status == "blocked"


def test_sleeve_d_cap_blocks():
    # QQQ already 10% (50 of 500); buying 30 more takes Sleeve D to 16%
    s = s_with()
    p = plan_owner_order(Instruction("QQQ", "buy", 30.0), s, breaker(), WHEN, SP, confirmed=True)
    assert p.orders[0].status == "blocked" and "Sleeve D share" in p.orders[0].reason


def test_stock_must_be_sp500_and_under_10_percent():
    s = s_with()
    ok = plan_owner_order(Instruction("AAPL", "buy", 25.0), s, breaker(), WHEN, SP, confirmed=True)
    assert ok.orders[0].status == "awaiting preview"
    not_member = plan_owner_order(Instruction("AAPL", "buy", 25.0), s, breaker(), WHEN, frozenset(), confirmed=True)
    assert "S&P 500 common stock" in not_member.orders[0].reason
    lev = plan_owner_order(Instruction("TQQQ", "buy", 10.0), s, breaker(), WHEN, SP, confirmed=True)
    assert lev.orders[0].status == "blocked"                      # leveraged ETF: not whitelisted, not a stock


def test_breaker_blocks_owner_buys():
    s = s_with()
    p = plan_owner_order(Instruction("QQQ", "buy", 20.0), s, breaker("reduce_only"), WHEN, SP, confirmed=True)
    assert "breaker state allows this order" in p.orders[0].reason


def test_owner_order_never_gets_a_shadow_fill():
    s = s_with()
    p = record_preview(plan_owner_order(Instruction("QQQ", "buy", 20.0), s, breaker(), WHEN, SP, confirmed=True),
                       True, s.quotes["QQQ"], WHEN, s, breaker(), SP)
    with pytest.raises(ValueError, match="only approved orders"):
        simulate_fill(p.orders[0], s.quotes["QQQ"], WHEN, 500.0)


def test_plan_files_are_labelled_and_separate(tmp_path):
    s = s_with()
    p = plan_owner_order(Instruction("QQQ", "buy", 20.0), s, breaker(), WHEN, SP, confirmed=True)
    pub, priv = write_plan(p, tmp_path / "plans", tmp_path / "private")
    assert pub.relative_to(tmp_path).as_posix() == "plans/sleeve_d/2026-11-19T0946.json"
    assert p.orders[0].id == "2026-11-19T0946-sleeve_d-01"
