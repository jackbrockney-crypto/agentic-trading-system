"""Shadow mode: simulated fills and the two shadow ledgers (docs/phase4-design.md, Section 5).

Fills are simulated at decision time from the agent's verification re-quote, never back-filled:
buys at the ask, sells at the bid, plus Robinhood's regulatory fees (no extra slippage; this IS the
decision-time quote). Each fill is also compared with what config/costs.yaml would have charged,
which calibrates the backtest cost model against real quotes.

Ledgers (dollars, private: logs/private/ledgers/<name>.json):
- production: starts from the real account snapshot. The system part (cash and SGOV) is simulated;
  the owner's Sleeve D positions are reconciled from each morning's snapshot, because the owner
  places those trades by hand (owner decision 2026-11-18).
- plumbing: TEST ONLY, 35% SPY / 25% QQQ / 35% IEF / 5% TLT, rebalanced monthly from the base account
  size. Never a strategy, never reported as performance. Its orders need no real-account preview
  ("preview not required: test ledger"): the preview tool checks the real account, not this ledger.

Committed records (percentages only) go to the decision log: shadow fills and daily ledger marks.
"""

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pandas as pd

from src.backtest.costs import ConfiguredCost
from src.backtest.variants import refuse_real_paths_under_pytest
from src.config import ROOT, backtest_config, risk_config
from src.execution.planner import Holdings, Plan, PlannedOrder
from src.execution.snapshot import Quote, Snapshot

# Test-only plumbing portfolio (owner decision 2026-11-18): a 60/40 stand-in that respects the IPS 35%
# single-ETF cap (the first mix, 60% SPY / 40% IEF, could never be built under that cap).
PLUMBING_TARGETS = {"SPY": 0.35, "QQQ": 0.25, "IEF": 0.35, "TLT": 0.05}


@dataclass
class Fill:
    order_id: str
    symbol: str
    side: str
    price: float            # private
    shares: float           # private
    notional: float         # private
    fees: float             # private
    ts: str
    pct_nav: float
    vs_mid_bp: float        # actual cost of crossing the spread, in bp of notional
    model_bp: float         # what config/costs.yaml would have charged (spread floor + tick + slippage)

    def public(self) -> dict:
        return {"order_id": self.order_id, "symbol": self.symbol, "side": self.side, "pct_nav": self.pct_nav,
                "ts": self.ts, "cost_vs_mid_bp": round(self.vs_mid_bp, 3),
                "fees_bp": round(self.fees / self.notional * 1e4, 3) if self.notional else 0.0,
                "model_cost_bp": round(self.model_bp, 3)}


def simulate_fill(o: PlannedOrder, q: Quote, when: pd.Timestamp, nav: float,
                  costs: ConfiguredCost | None = None) -> Fill:
    if o.status != "approved for shadow":
        raise ValueError(f"order {o.id} is {o.status!r}; only approved orders get shadow fills")
    costs = costs or ConfiguredCost()
    when = pd.Timestamp(when)
    price = q.ask if o.side == "buy" else q.bid
    mid = (q.ask + q.bid) / 2
    shares = o.shares if o.kind == "whole" else o.dollars / price
    notional = shares * price
    fees = costs.fees(o.side, notional, when.tz_localize(None) if when.tzinfo else when, price)
    model_bp = costs.half_spread_bp(o.symbol, when.tz_localize(None) if when.tzinfo else when, price) + \
        costs.cfg["timing_slippage_bp"]
    return Fill(o.id, o.symbol, o.side, price, shares, notional, fees, when.isoformat(),
                round(notional / nav, 8), abs(price / mid - 1) * 1e4, model_bp)


def _next_bday(d: pd.Timestamp, n: int) -> str:
    return str((pd.Timestamp(d).normalize() + pd.offsets.BDay(n)).date())


@dataclass
class Ledger:
    name: str
    start_date: str
    shares: dict = field(default_factory=dict)
    settled: float = 0.0
    pending: list = field(default_factory=list)         # [[usable_on "YYYY-MM-DD", amount], ...]
    marks: list = field(default_factory=list)           # [{"date", "nav", "index"}]; index = flow-adjusted
    last_rebalance_month: str | None = None
    carry_over: bool = False

    # --- persistence (private) --------------------------------------------------------------------

    @staticmethod
    def path(name: str, root: Path | None = None) -> Path:
        return (root or ROOT / risk_config()["paths"]["private"]) / "ledgers" / f"{name}.json"

    @classmethod
    def load(cls, name: str, root: Path | None = None) -> "Ledger | None":
        p = cls.path(name, root)
        return cls(**json.loads(p.read_text(encoding="utf-8"))) if p.exists() else None

    def save(self, root: Path | None = None) -> Path:
        p = self.path(self.name, root)
        refuse_real_paths_under_pytest(p)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(asdict(self), indent=2, sort_keys=True), encoding="utf-8")
        return p

    # --- construction -----------------------------------------------------------------------------

    @classmethod
    def production_from_snapshot(cls, s: Snapshot) -> "Ledger":
        lag = int(backtest_config()["account"]["settlement_lag_days"])
        led = cls("production", str(s.taken_at.date()), {p.symbol: p.quantity for p in s.positions if p.quantity},
                  s.cash_settled, [[_next_bday(s.taken_at, lag), s.cash_unsettled]] if s.cash_unsettled else [])
        return led

    @classmethod
    def plumbing_new(cls, date) -> "Ledger":
        return cls("plumbing", str(pd.Timestamp(date).date()), {}, float(backtest_config()["account"]["nav_base"]))

    # --- accounting -------------------------------------------------------------------------------

    def settle(self, today) -> None:
        t = str(pd.Timestamp(today).date())
        self.settled += sum(a for d, a in self.pending if d <= t)
        self.pending = [[d, a] for d, a in self.pending if d > t]

    def nav(self, prices: dict[str, float]) -> float:
        missing = [s for s, n in self.shares.items() if n and s not in prices]
        if missing:
            raise ValueError(f"cannot value the {self.name} ledger: no price for {missing}")
        return self.settled + sum(a for _, a in self.pending) + sum(n * prices[s] for s, n in self.shares.items())

    def holdings(self, prices: dict[str, float]) -> Holdings:
        cash_etf = risk_config()["cash_etf"]
        pos = {s: n * prices[s] for s, n in self.shares.items() if n}
        if self.name == "production":
            sleeve_of = {s: ("cash" if s == cash_etf else "D") for s in pos}
        else:
            sleeve_of = {s: ("cash" if s == cash_etf else "P") for s in pos}
        return Holdings(self.name, self.nav(prices), self.settled, pos, sleeve_of)

    def apply(self, f: Fill, today) -> None:
        lag = int(backtest_config()["account"]["settlement_lag_days"])
        if f.side == "buy":
            cost = f.notional + f.fees
            if cost > self.settled + 1e-9:
                raise ValueError(f"shadow buy {f.order_id} exceeds settled cash: planner bug")
            self.settled -= cost
            self.shares[f.symbol] = self.shares.get(f.symbol, 0.0) + f.shares
        else:
            held = self.shares.get(f.symbol, 0.0)
            if f.shares > held + 1e-9:
                raise ValueError(f"shadow sell {f.order_id} exceeds holdings: planner bug")
            self.shares[f.symbol] = held - f.shares
            if self.shares[f.symbol] <= 1e-12:
                self.shares.pop(f.symbol)
            self.pending.append([_next_bday(today, lag), f.notional - f.fees])

    def reconcile_sleeve_d(self, s: Snapshot) -> list[dict]:
        """Production only: mirror the owner's Sleeve D positions from the real account. A change in
        quantity is an owner trade; the shadow cash moves by quantity x mid. Returns % records."""
        if self.name != "production":
            return []
        cash_etf = risk_config()["cash_etf"]
        real = {p.symbol: p.quantity for p in s.positions if p.symbol != cash_etf and p.quantity}
        mine = {k: v for k, v in self.shares.items() if k != cash_etf}
        nav_before = self.nav({k: (q.bid + q.ask) / 2 for k, q in s.quotes.items()})
        out = []
        for sym in sorted(set(real) | set(mine)):
            dq = real.get(sym, 0.0) - mine.get(sym, 0.0)
            if abs(dq) < 1e-9:
                continue
            q = s.quotes[sym]
            mid = (q.bid + q.ask) / 2
            self.settled -= dq * mid
            if real.get(sym, 0.0):
                self.shares[sym] = real[sym]
            else:
                self.shares.pop(sym, None)
            out.append({"symbol": sym, "change_pct_nav": round(dq * mid / nav_before, 8), "source": "owner trade (Sleeve D)"})
        return out

    def apply_cash_flow(self, amount: float, date) -> None:
        """Owner deposit (+) or withdrawal (-). Deposits stay unsettled for the configured number of
        business days; withdrawals come out of settled cash (and fail if there isn't enough)."""
        if amount > 0:
            days = int(risk_config()["cash_flows"]["deposit_settlement_business_days"])
            self.pending.append([_next_bday(date, days), amount])
        else:
            if -amount > self.settled + 1e-9:
                raise ValueError("withdrawal exceeds the ledger's settled cash")
            self.settled += amount

    def mark(self, date, prices: dict[str, float], flow: float = 0.0) -> dict:
        """Mark to market. `flow` = owner cash flow since the last mark (already applied): the daily
        return is time-weighted, (NAV - flow) / previous NAV - 1, so flows are never returns."""
        nav = self.nav(prices)
        prev = self.marks[-1] if self.marks else None
        r = None if prev is None else (nav - flow) / prev["nav"] - 1
        index = 1.0 if prev is None else prev.get("index", 1.0) * (1 + r)
        self.marks.append({"date": str(pd.Timestamp(date).date()), "nav": nav, "index": index})
        return {"ledger": self.name, "date": str(pd.Timestamp(date).date()),
                "daily_return_pct": None if r is None else round(r * 100, 6),
                "since_start_pct": round((index - 1) * 100, 6),
                "weights_pct": {s: round(n * prices[s] / nav * 100, 4) for s, n in self.shares.items() if n},
                "cash_pct": round((self.settled + sum(a for _, a in self.pending)) / nav * 100, 4)}


def plumbing_targets(led: Ledger, today, prices: dict[str, float]) -> dict[str, dict[str, float]]:
    """Rebalance to PLUMBING_TARGETS at the first run of each month, and keep going until fully rebalanced if
    the turnover cap cut it short; otherwise hold current weights (no trades)."""
    month = str(pd.Timestamp(today))[:7]
    if led.last_rebalance_month != month or led.carry_over:
        return {"P": dict(PLUMBING_TARGETS)}
    h = led.holdings(prices)
    return {"P": {s: v / h.equity for s, v in h.positions.items() if s in PLUMBING_TARGETS}}


def after_plumbing_plan(led: Ledger, plan: Plan, today) -> None:
    led.last_rebalance_month = str(pd.Timestamp(today))[:7]
    led.carry_over = any("turnover or order-count cap" in s["reason"] for s in plan.skipped)
