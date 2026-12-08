"""Daily backtest engine for a cash account (docs/backtest-design.md, Sections 2-5).

Timeline for each trading day i:
  1. Morning: sale proceeds whose settlement date has arrived become settled cash.
  2. Fills (at day i's adjusted open by default, or close for the sensitivity case):
     queued sells first, then queued buys, paid only from SETTLED cash (IPS Section 2).
     Buys that cash can't cover yet carry to the next day; leftovers below the order
     minimum are dropped and logged.
  3. Close: cash earns the day's risk-free return; the portfolio is marked to market.
  4. Decision: the strategy sees a point-in-time view ending at day i's close and may return
     new target weights. Orders are sized on day i's NAV and fill from day i+1 on.

Accounting is in dollars from an assumed starting NAV (config/backtest.yaml), so order
minimums and whole-share rounding behave as they would in the real account. Results are
reported as returns.
"""

from dataclasses import dataclass, field
from math import floor, isfinite
from typing import Callable, Protocol

import numpy as np
import pandas as pd

from src.backtest.data import MarketData, PointInTimeView
from src.config import backtest_config

EPS = 1e-9


class Strategy(Protocol):
    name: str
    universe: list[str]

    def decide(self, view: PointInTimeView) -> dict[str, float] | None:
        """Target weights (fractions of NAV, >= 0, summing to <= 1; the rest is cash), or
        None to keep the previous targets and trade nothing."""


class CostModel(Protocol):
    def cost(self, symbol: str, side: str, notional: float, date: pd.Timestamp, raw_price: float) -> float:
        """Dollar cost of an order of `notional` dollars ('buy' or 'sell'); raw_price is the
        as-traded share price at the fill (for tick floors and per-share fees)."""


class ZeroCost:
    def cost(self, symbol, side, notional, date, raw_price=None):
        return 0.0


@dataclass
class FlatBpsCost:
    """Same cost in basis points on every order. Used for tests; the configured model
    arrives in step 3."""
    bps: float

    def cost(self, symbol, side, notional, date, raw_price=None):
        return notional * self.bps / 1e4


@dataclass
class AccountSettings:
    nav0: float
    settlement_lag: int
    min_order: float
    fill: str = "open"
    whole_share_symbols: frozenset = frozenset()
    cash_drag_annual: float = 0.0

    @classmethod
    def from_config(cls, nav: float | None = None, fill: str | None = None,
                    settlement_lag: int | None = None) -> "AccountSettings":
        cfg = backtest_config()
        acc = cfg["account"]
        return cls(nav0=float(nav if nav is not None else acc["nav_base"]),
                   settlement_lag=int(settlement_lag if settlement_lag is not None else acc["settlement_lag_days"]),
                   min_order=float(acc["min_order_dollars"]),
                   fill=fill or cfg["fills"]["base"],
                   whole_share_symbols=frozenset(cfg.get("fractional_ineligible") or []),
                   cash_drag_annual=float(acc["cash_drag_annual"]))

    def __post_init__(self):
        if self.fill not in ("open", "close"):
            raise ValueError("fill must be 'open' or 'close'")
        if self.nav0 <= 0 or self.settlement_lag < 0 or self.min_order < 0:
            raise ValueError("invalid account settings")


@dataclass
class BacktestResult:
    strategy: str
    nav: pd.Series                 # dollars, end of day (internal; reports use returns)
    returns: pd.Series             # daily net returns
    weights: pd.DataFrame          # end-of-day weights (cash = 1 - sum)
    trades: pd.DataFrame
    skipped: pd.DataFrame          # orders not executed, with reasons (fail-safe log)
    decisions: dict = field(default_factory=dict)   # date -> targets the strategy returned
    settings: AccountSettings | None = None

    @property
    def total_cost(self) -> float:
        return float(self.trades["cost"].sum()) if len(self.trades) else 0.0


class StrategyError(ValueError):
    """The strategy returned targets that break the engine's rules."""


def _validate_targets(targets: dict, strategy: Strategy, view: PointInTimeView) -> dict[str, float]:
    if not isinstance(targets, dict):
        raise StrategyError(f"{strategy.name}: targets must be a dict or None")
    avail = set(view.available())
    out = {}
    for sym, w in targets.items():
        w = float(w)
        if not isfinite(w) or w < -EPS:
            raise StrategyError(f"{strategy.name}: weight for {sym} must be finite and >= 0 (no shorting), got {w}")
        if sym not in strategy.universe:
            raise StrategyError(f"{strategy.name}: {sym} is not in the strategy's universe")
        if w > EPS and sym not in avail:
            raise StrategyError(f"{strategy.name}: {sym} has no price on {view.date.date()}")
        if w > EPS:
            out[sym] = w
    if sum(out.values()) > 1 + 1e-9:
        raise StrategyError(f"{strategy.name}: weights sum to {sum(out.values()):.6f} > 1 (no leverage)")
    return out


def run_backtest(md: MarketData, strategy: Strategy, start=None, end=None,
                 costs: CostModel | None = None, account: AccountSettings | None = None,
                 constraints: Callable[[dict, PointInTimeView], dict] | None = None) -> BacktestResult:
    costs = costs or ZeroCost()
    account = account or AccountSettings.from_config()
    missing = set(strategy.universe) - set(md.symbols)
    if missing:
        raise ValueError(f"market data lacks {sorted(missing)}")
    cal = md.calendar
    i0 = 0 if start is None else int(cal.searchsorted(pd.Timestamp(start)))
    i1 = len(cal) - 1 if end is None else int(cal.searchsorted(pd.Timestamp(end), side="right")) - 1
    if i1 <= i0:
        raise ValueError("backtest window needs at least two trading days")
    if md.rf.iloc[i0 + 1:i1 + 1].isna().any():
        raise ValueError("risk-free rate missing inside the backtest window")

    fill_px = md.adj_open if account.fill == "open" else md.adj_close
    fill_raw = md.raw_open if account.fill == "open" else md.raw_close
    drag = account.cash_drag_annual / 252

    shares: dict[str, float] = {}           # adjusted-price units
    settled = account.nav0
    pending: list[list] = []                # [index when usable, amount]
    sell_q: dict[str, float] = {}           # symbol -> shares to sell
    buy_q: dict[str, float] = {}            # symbol -> dollars to buy
    trades, skipped, decisions = [], [], {}
    nav_hist, w_hist = [], []

    for i in range(i0, i1 + 1):
        date = cal[i]
        if i > i0:
            # 1. settlement
            for p in pending:
                if p[0] <= i:
                    settled += p[1]
            pending = [p for p in pending if p[0] > i]
            # 2a. sells
            for sym, q in sell_q.items():
                px, raw = fill_px.at[date, sym], fill_raw.at[date, sym]
                if np.isnan(px):
                    skipped.append((date, sym, "sell", q, "no price"))
                    continue
                q = min(q, shares.get(sym, 0.0))
                notional = q * px
                c = costs.cost(sym, "sell", notional, date, raw)
                shares[sym] = shares.get(sym, 0.0) - q
                if shares[sym] <= EPS:
                    shares.pop(sym)
                pending.append([i + account.settlement_lag, notional - c])
                trades.append((date, sym, "sell", q, px, notional, c))
            sell_q = {}
            if account.settlement_lag == 0:
                settled += sum(p[1] for p in pending)
                pending = []
            # 2b. buys, pro rata if settled cash can't cover them all
            want = sum(buy_q.values())
            scale = min(1.0, settled / want) if want > 0 else 0.0
            carry = {}
            for sym, amount in sorted(buy_q.items()):
                px, raw = fill_px.at[date, sym], fill_raw.at[date, sym]
                if np.isnan(px):
                    skipped.append((date, sym, "buy", amount, "no price"))
                    continue
                alloc = amount * scale                    # dollars settled cash allows today
                if alloc >= account.min_order - EPS and alloc > EPS:
                    if sym in account.whole_share_symbols:
                        n_real = floor((alloc - costs.cost(sym, "buy", alloc, date, raw)) / raw)
                        if n_real < 1:
                            skipped.append((date, sym, "buy", alloc, "less than one whole share"))
                        else:
                            notional = n_real * raw
                            c = costs.cost(sym, "buy", notional, date, raw)
                            q = notional / px             # whole real shares, in adjusted units
                            shares[sym] = shares.get(sym, 0.0) + q
                            settled -= notional + c
                            trades.append((date, sym, "buy", q, px, notional, c))
                            if alloc - notional - c > EPS:
                                skipped.append((date, sym, "buy", alloc - notional - c,
                                                "whole-share remainder held as cash"))
                    else:
                        c = costs.cost(sym, "buy", alloc, date, raw)
                        q = (alloc - c) / px
                        shares[sym] = shares.get(sym, 0.0) + q
                        settled -= alloc
                        trades.append((date, sym, "buy", q, px, alloc - c, c))
                    unfilled = amount - alloc
                else:
                    unfilled = amount
                if unfilled > EPS:
                    if unfilled >= account.min_order - EPS:
                        carry[sym] = unfilled             # waiting for settlement
                    else:
                        skipped.append((date, sym, "buy", unfilled, "below order minimum"))
            buy_q = carry
            if settled < -1e-6:
                raise RuntimeError(f"settled cash went negative on {date.date()}: engine bug")

        # 3. close: cash interest, mark to market
        if i > i0:
            growth = 1 + md.rf.iloc[i] - drag
            settled *= growth
            for p in pending:
                p[1] *= growth
        closes = md.adj_close.iloc[i]
        values = {s: q * closes[s] for s, q in shares.items()}
        if any(np.isnan(v) for v in values.values()):
            raise ValueError(f"cannot value holdings on {date.date()}: missing close")
        cash = settled + sum(p[1] for p in pending)
        nav = cash + sum(values.values())
        nav_hist.append(nav)
        w_hist.append({s: v / nav for s, v in values.items()})

        # 4. decision
        if i < i1:
            view = PointInTimeView(md, i)
            targets = strategy.decide(view)
            if targets is not None:
                if constraints is not None:
                    targets = constraints(targets, view)
                targets = _validate_targets(targets, strategy, view)
                decisions[date] = dict(targets)
                sell_q, buy_q = {}, {}
                for sym in set(targets) | set(shares):
                    current = values.get(sym, 0.0)
                    diff = targets.get(sym, 0.0) * nav - current
                    if sym in shares and targets.get(sym, 0.0) <= EPS:
                        sell_q[sym] = shares[sym]                      # full exit
                    elif diff <= -account.min_order:
                        sell_q[sym] = -diff / closes[sym]
                    elif diff >= account.min_order:
                        buy_q[sym] = diff
                    elif abs(diff) > EPS:
                        skipped.append((date, sym, "buy" if diff > 0 else "sell", abs(diff), "below order minimum"))

    idx = cal[i0:i1 + 1]
    nav_s = pd.Series(nav_hist, index=idx, name="nav")
    return BacktestResult(
        strategy=strategy.name,
        nav=nav_s,
        returns=nav_s.pct_change().iloc[1:].rename(strategy.name),
        weights=pd.DataFrame(w_hist, index=idx).fillna(0.0),
        trades=pd.DataFrame(trades, columns=["date", "symbol", "side", "shares", "price", "notional", "cost"]),
        skipped=pd.DataFrame(skipped, columns=["date", "symbol", "side", "amount", "reason"]),
        decisions=decisions,
        settings=account,
    )
