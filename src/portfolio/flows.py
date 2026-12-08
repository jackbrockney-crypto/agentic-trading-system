"""Owner cash flows and flow-adjusted (time-weighted) returns (owner decision 2026-11-18).

A deposit or withdrawal changes NAV without being a gain or a loss. Every breaker and every
performance metric uses TIME-WEIGHTED returns, which remove the flow:

    r_t = (NAV_t - F_t) / NAV_{t-1} - 1        F_t = net owner flow that landed during day t

so a withdrawal can never look like a drawdown (and trip a breaker), and a deposit can never mask
a real one. `twr_index` chains these returns into an index starting at the first NAV, which the
breaker state machine uses in place of raw NAV.

Flows are recorded only in live sessions (`src/portfolio/owner.py cash-flow`): the dollar amount
goes to the private log; the committed event carries the amount as a percentage of NAV only.
"""

import json
from pathlib import Path

import pandas as pd

from src.backtest.variants import refuse_real_paths_under_pytest
from src.config import ROOT, risk_config
from src.portfolio.events import Event, EventLog, OwnerOnlyError, is_headless


def load_flows(path: Path | None = None) -> pd.Series:
    """Net owner flows in dollars by date (+ deposit, - withdrawal). Private."""
    path = path or ROOT / risk_config()["cash_flows"]["private_log"]
    if not Path(path).exists():
        return pd.Series(dtype=float)
    rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        return pd.Series(dtype=float)
    s = pd.Series([r["amount"] for r in rows], index=pd.DatetimeIndex([r["date"] for r in rows]), dtype=float)
    return s.groupby(level=0).sum().sort_index()


def _flows_on(nav_index: pd.DatetimeIndex, flows: pd.Series) -> pd.Series:
    """Assign each flow to the first NAV date on or after it (a weekend deposit lands Monday)."""
    out = pd.Series(0.0, index=nav_index)
    for d, amt in flows.items():
        pos = nav_index.searchsorted(pd.Timestamp(d))
        if pos < len(nav_index):
            out.iloc[pos] += amt
    return out


def twr_returns(nav: pd.Series, flows: pd.Series | None = None) -> pd.Series:
    nav = nav.dropna().astype(float)
    f = _flows_on(nav.index, flows if flows is not None else pd.Series(dtype=float))
    r = (nav - f) / nav.shift(1) - 1
    return r.iloc[1:]


def twr_index(nav: pd.Series, flows: pd.Series | None = None) -> pd.Series:
    """Flow-adjusted NAV index, starting at the first NAV value."""
    nav = nav.dropna().astype(float)
    if nav.empty:
        return nav
    r = twr_returns(nav, flows)
    return pd.concat([nav.iloc[:1], nav.iloc[0] * (1 + r).cumprod()])


def adjusted_intraday(index_last: float, nav_last: float, intraday_nav: float, flow_today: float) -> float:
    """Today's intraday NAV on the flow-adjusted index scale."""
    return index_last * (intraday_nav - flow_today) / nav_last


def record_cash_flow(amount: float, date, nav_before: float, root: Path | None = None) -> Event:
    """Owner-only, live session: write the dollar amount privately and a %-of-NAV event publicly."""
    if is_headless():
        raise OwnerOnlyError("cash flows are recorded only by the owner in a live session")
    if amount == 0 or nav_before <= 0:
        raise ValueError("amount must be non-zero and NAV positive")
    rc = risk_config()["cash_flows"]
    base = root or ROOT
    priv = base / rc["private_log"]
    refuse_real_paths_under_pytest(priv)
    priv.parent.mkdir(parents=True, exist_ok=True)
    d = str(pd.Timestamp(date).date())
    with priv.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"date": d, "amount": float(amount)}) + "\n")
    ev = Event(pd.Timestamp.now(tz="America/New_York"), "CASH_FLOW",
               {"date": d, "direction": "deposit" if amount > 0 else "withdrawal",
                "pct_nav": round(abs(amount) / nav_before * 100, 4)})
    EventLog(base / rc["committed_log"]).append(ev, root=base)
    return ev
