"""Synthetic snapshot and helpers for execution tests (no real account data)."""

import pandas as pd

from src.execution.snapshot import Position, Quote, Snapshot
from src.portfolio.breakers import BreakerState

WHEN = pd.Timestamp("2026-11-19 09:46", tz="America/New_York")


def quote(sym, mid, spread_bp=1.0, minutes_old=0.5, prev=None):
    half = mid * spread_bp / 2e4
    return Quote(sym, mid - half, mid + half, mid, WHEN - pd.Timedelta(minutes=minutes_old), prev)


def snapshot(equity=500.0, settled=150.0, unsettled=0.0, positions=None, extra_quotes=None, **kw):
    positions = positions if positions is not None else {"SGOV": 300.0, "QQQ": 50.0}
    syms = set(positions) | {"SGOV"} | set(extra_quotes or {})
    mids = {"SGOV": 100.0, "QQQ": 660.0, "SPY": 733.0, "IEF": 90.0, "TLT": 80.0, "AAPL": 230.0}
    quotes = {s: quote(s, mids.get(s, 50.0), prev=mids.get(s, 50.0)) for s in syms}   # unchanged since the close
    quotes.update(extra_quotes or {})
    base = dict(taken_at=WHEN, equity=equity, previous_close_equity=equity, cash_settled=settled,
                cash_unsettled=unsettled,
                positions=[Position(s, v / mids.get(s, 50.0), v) for s, v in positions.items()],
                quotes=quotes, fractional_ok={s: True for s in syms},
                source_tools=["get_portfolio", "get_equity_positions", "get_equity_quotes"], bank_transfers=[])
    base.update(kw)
    return Snapshot(**base)


def breaker(allowed="all", frozen=()):
    return BreakerState(WHEN, 0.0, WHEN, 0.0, False, False, False, False, False, 1, set(frozen), allowed, [], [])
