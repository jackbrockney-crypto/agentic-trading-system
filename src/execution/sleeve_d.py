"""Sleeve D: owner-directed trades in a live session (IPS Section 5; docs/phase4-design.md, Section 7).

Flow:
  1. The owner gives an instruction in a live session.
  2. `confirmation_text` restates it; nothing proceeds until the owner confirms (IPS Section 5).
  3. `plan_owner_order(..., confirmed=True)` runs every IPS check. Headless runs are refused:
     Sleeve D instructions exist only in live sessions.
  4. The agent previews the order with review_equity_order; `record_preview` re-checks with the
     fresh quote.
  5. BUILD stage: the order is never sent. The owner places it manually in the Robinhood app, and
     the next morning's snapshot reconciles it as Sleeve D (no shadow fill, so nothing is counted twice).
"""

from dataclasses import dataclass

import pandas as pd

from src.config import universe
from src.execution.planner import Holdings, Plan, PlannedOrder, _is_stock, _set_status, fingerprints
from src.execution.snapshot import Quote, Snapshot
from src.portfolio.breakers import BreakerState
from src.portfolio.checks import Context, Order, check_order
from src.portfolio.events import OwnerOnlyError, is_headless

STATUS_PREVIEWED = "preview passed; not sent (BUILD): the owner places it manually"


@dataclass
class Instruction:
    symbol: str
    side: str                  # "buy" | "sell"
    dollars: float             # private; shown to the owner in the live session only
    order_type: str = "market"


def confirmation_text(i: Instruction, equity: float, fractional_ok: bool) -> str:
    kind = "fractional market" if fractional_ok else "whole-share limit"
    return (f"Please confirm: {i.side.upper()} {i.dollars:,.2f} dollars of {i.symbol} "
            f"(about {i.dollars / equity:.1%} of NAV) as a {kind} order, Sleeve D (owner-directed). "
            "While the system is in BUILD it will only be previewed and logged; you place it in the app.")


def plan_owner_order(i: Instruction, s: Snapshot, breaker: BreakerState, when: pd.Timestamp, sp500: frozenset,
                     confirmed: bool, turnover_so_far: float = 0.0, orders_so_far: int = 0) -> Plan:
    if is_headless():
        raise OwnerOnlyError("Sleeve D instructions are live-session only")
    if not confirmed:
        raise ValueError("confirm the instruction back to the owner first (IPS Section 5)")
    when = pd.Timestamp(when)
    h = Holdings.from_snapshot(s)
    eq = h.equity
    pct = i.dollars / eq
    current = {k: v / eq for k, v in h.positions.items()}
    sgn = 1 if i.side == "buy" else -1
    after = dict(current)
    after[i.symbol] = after.get(i.symbol, 0.0) + sgn * pct
    d_after = sum(w for k, w in after.items() if h.sleeve_of.get(k, "D" if k == i.symbol else "cash") == "D")
    q = s.quotes.get(i.symbol)
    frac = s.fractional_ok.get(i.symbol, False)
    kind, otype = ("fractional", "market") if frac else ("whole", "limit")
    limit_px = None if frac or q is None else (q.ask if i.side == "buy" else q.bid)
    o = Order(i.symbol, i.side, "D", pct, kind, otype, limit_px, q.bid if q else None, q.ask if q else None,
              when.strftime("%H:%M"), None, _is_stock(i.symbol, sp500))
    ctx = Context(after, {"D": d_after}, current, h.settled_cash / eq, turnover_so_far + pct, orders_so_far + 1,
                  sp500, breaker.allowed, set(breaker.frozen_sleeves))
    label = f"{when.date()}T{when.strftime('%H%M')}"
    po = PlannedOrder(f"{label}-sleeve_d-01", "D", i.symbol, i.side, round(pct, 8), kind, otype, check_order(o, ctx),
                      dollars=i.dollars, limit_price=limit_px)
    _set_status(po)
    plan = Plan(str(when.date()), "sleeve_d", when.isoformat(),
                {"allowed": breaker.allowed, "drawdown_pct": round(breaker.drawdown * 100, 4),
                 "reasons": list(breaker.reasons), "frozen_sleeves": sorted(breaker.frozen_sleeves)},
                {i.symbol: round(after[i.symbol], 6)}, {k: round(v, 6) for k, v in current.items()}, [po],
                inputs={"snapshot": s.taken_at.isoformat(), "instruction": "owner, live session, confirmed back"},
                fingerprints=fingerprints(), equity=eq)
    plan.label = label
    return plan


def record_preview(plan: Plan, preview_passed: bool, requote: Quote, when: pd.Timestamp, s: Snapshot,
                   breaker: BreakerState, sp500: frozenset, turnover_so_far: float = 0.0, orders_so_far: int = 0) -> Plan:
    po = plan.orders[0]
    h = Holdings.from_snapshot(s)
    eq = h.equity
    current = {k: v / eq for k, v in h.positions.items()}
    sgn = 1 if po.side == "buy" else -1
    after = dict(current)
    after[po.symbol] = after.get(po.symbol, 0.0) + sgn * po.pct_nav
    d_after = sum(w for k, w in after.items() if h.sleeve_of.get(k, "D" if k == po.symbol else "cash") == "D")
    o = Order(po.symbol, po.side, "D", po.pct_nav, po.kind, po.order_type, po.limit_price, requote.bid, requote.ask,
              pd.Timestamp(when).strftime("%H:%M"), preview_passed if po.kind == "fractional" else True,
              _is_stock(po.symbol, sp500))
    ctx = Context(after, {"D": d_after}, current, h.settled_cash / eq, turnover_so_far + po.pct_nav, orders_so_far + 1,
                  sp500, breaker.allowed, set(breaker.frozen_sleeves))
    po.checks = check_order(o, ctx)
    _set_status(po)
    if po.status == "approved for shadow":
        po.status, po.reason = STATUS_PREVIEWED, "all checks passed"
    elif po.status == "awaiting preview":
        po.status, po.reason = "blocked", "no passing review_equity_order preview"
    plan.finalized = True
    return plan


def is_owner_symbol_allowed(symbol: str, sp500: frozenset) -> bool:
    """Sleeve D may trade any whitelisted ETF or any S&P 500 common stock (IPS v3.1 Section 6)."""
    return universe().is_whitelisted_etf(symbol) or symbol in sp500
