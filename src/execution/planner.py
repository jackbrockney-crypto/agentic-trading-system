"""Order planner (docs/phase4-design.md, Section 4).

    plan = build_plan(holdings, targets, quotes, fractional_ok, breaker, when, ...)
    plan = finalize(plan, requotes, previews, when)          # after the agent re-quotes and previews
    write_plan(plan)                                          # plans/... (% of NAV) + logs/private/... (dollars)

Targets are per sleeve as fractions of NAV. Whatever no sleeve claims goes to the cash ETF (IPS
Section 6: "Cash: remainder: Treasury bill ETF"). Sells are planned before buys; buys are limited
to settled cash (IPS Section 2). Every order carries every check from src/portfolio/checks.py, and
a plan with no orders is still written: IPS Section 10 logs decisions not to trade too.

In BUILD (now), nothing is ever sent: orders end as "approved for shadow" or "blocked".
"""

import hashlib
import json
from dataclasses import dataclass, field
from math import floor
from pathlib import Path

import pandas as pd

from src.backtest.variants import git_state, refuse_real_paths_under_pytest
from src.config import ROOT, backtest_config, limits, risk_config, universe
from src.execution.snapshot import Quote, Snapshot
from src.portfolio.breakers import BreakerState
from src.portfolio.checks import Check, Context, Order, check_order

PREVIEW_RULE = "review_equity_order preview passed"
PREVIEW_EXEMPT = "preview not required: test ledger"


def _preview_exempt(ledger: str) -> bool:
    return ledger in risk_config().get("preview_exempt_ledgers", [])


def _exempt_preview(checks: list[Check]) -> list[Check]:
    """Test ledgers: the preview tool checks the REAL account, so it says nothing about a test ledger.
    The preview check is replaced by an explicit, recorded exemption (owner decision 2026-11-18)."""
    return [Check(PREVIEW_EXEMPT, None, "test ledger", "test ledger", True) if c.rule == PREVIEW_RULE else c
            for c in checks]


@dataclass
class Holdings:
    """What a ledger holds, in dollars (private). `sleeve_of` maps each held symbol to its sleeve."""
    ledger: str
    equity: float
    settled_cash: float
    positions: dict[str, float]            # symbol -> market value
    sleeve_of: dict[str, str]

    @classmethod
    def from_snapshot(cls, s: Snapshot) -> "Holdings":
        """Production ledger in BUILD: the system has sent no orders, so the cash ETF is system cash
        and every other position is the owner's (Sleeve D, reconciled; owner decision 2026-11-18)."""
        cash_etf = risk_config()["cash_etf"]
        pos = {p.symbol: p.market_value for p in s.positions if p.market_value}
        return cls("production", s.equity, s.cash_settled, pos,
                   {sym: ("cash" if sym == cash_etf else "D") for sym in pos})


@dataclass
class PlannedOrder:
    id: str
    sleeve: str
    symbol: str
    side: str
    pct_nav: float
    kind: str
    order_type: str
    checks: list[Check]
    status: str = "awaiting preview"          # -> "approved for shadow" | "blocked"
    reason: str = ""
    # private (dollars / shares) -- never in the public plan
    dollars: float = 0.0
    shares: float | None = None
    limit_price: float | None = None


@dataclass
class Plan:
    date: str
    ledger: str
    created_at: str
    breaker: dict
    targets: dict
    current: dict
    orders: list[PlannedOrder]
    skipped: list[dict] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    inputs: dict = field(default_factory=dict)
    fingerprints: dict = field(default_factory=dict)
    equity: float = 0.0                       # private
    finalized: bool = False
    label: str | None = None                  # file name if not the date (e.g. Sleeve D: 2026-11-19T1003)

    @property
    def no_trade(self) -> bool:
        return not any(o.status == "approved for shadow" for o in self.orders)

    def public_dict(self) -> dict:
        """Percentages of NAV only (owner decision 2026-11-18)."""
        return {
            "date": self.date, "label": self.label, "ledger": self.ledger, "created_at": self.created_at,
            "finalized": self.finalized,
            "breaker": self.breaker, "targets_pct_nav": self.targets, "current_pct_nav": self.current,
            "orders": [{"id": o.id, "sleeve": o.sleeve, "symbol": o.symbol, "side": o.side, "pct_nav": o.pct_nav,
                        "kind": o.kind, "order_type": o.order_type, "status": o.status, "reason": o.reason,
                        "checks": [_check_public(c) for c in o.checks]} for o in self.orders],
            "skipped": self.skipped, "flags": self.flags, "no_trade": self.no_trade,
            "inputs": self.inputs, "fingerprints": self.fingerprints,
        }

    def private_dict(self) -> dict:
        d = self.public_dict()
        d["equity_usd"] = self.equity
        for od, o in zip(d["orders"], self.orders):
            od.update({"dollars": o.dollars, "shares": o.shares, "limit_price": o.limit_price})
        return d


def _check_public(c: Check) -> dict:
    v = c.value
    if isinstance(v, tuple):                 # a (bid, ask) price pair is not shown publicly
        v = "quote present" if c.passed else "quote invalid"
    return {"rule": c.rule, "limits_key": c.key, "value": v, "threshold": c.threshold, "passed": c.passed}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def fingerprints() -> dict:
    cfg = ROOT / "config"
    return {**{f: _sha(cfg / f) for f in ("limits.yaml", "universe.yaml", "costs.yaml", "risk.yaml", "backtest.yaml")},
            "code_commit": git_state()["code_commit"]}


def _is_stock(sym: str, sp500: frozenset) -> bool:
    """Anything not on the ETF whitelist is treated as a stock request, which must then be a current
    S&P 500 member (checked separately). `sp500` is unused here but kept for call-site clarity."""
    return not universe().is_whitelisted_etf(sym)


def build_plan(h: Holdings, targets: dict[str, dict[str, float]], quotes: dict[str, Quote], fractional_ok: dict[str, bool],
               breaker: BreakerState, when: pd.Timestamp, sp500: frozenset = frozenset(),
               inputs: dict | None = None) -> Plan:
    lim = limits()
    cash_etf = risk_config()["cash_etf"]
    min_order = float(backtest_config()["account"]["min_order_dollars"])
    when = pd.Timestamp(when)
    hhmm = when.strftime("%H:%M")
    eq = h.equity
    current = {s: v / eq for s, v in h.positions.items()}

    # target weights: sleeves first, remainder to the cash ETF
    tgt: dict[str, float] = {}
    sleeve_of = dict(h.sleeve_of)
    for sleeve, sw in targets.items():
        for s, w in sw.items():
            tgt[s] = tgt.get(s, 0.0) + w
            sleeve_of.setdefault(s, sleeve)
    for s, w in current.items():                      # owner positions keep their weight unless D is targeted
        if h.sleeve_of.get(s) == "D" and "D" not in targets:
            tgt[s] = w
    claimed = sum(w for s, w in tgt.items() if s != cash_etf)
    tgt[cash_etf] = max(0.0, 1.0 - claimed)
    sleeve_of.setdefault(cash_etf, "cash")

    flags = []
    d_share = sum(w for s, w in current.items() if h.sleeve_of.get(s) == "D")
    if not lim.holds("sleeves.sleeve_d_max", d_share):
        flags.append(f"Sleeve D is {d_share:.1%} of NAV, above the {lim['sleeves.sleeve_d_max']:.0%} cap")
    for s, w in current.items():
        if h.sleeve_of.get(s) != "D":
            continue
        if not universe().is_whitelisted_etf(s) and s not in sp500:
            flags.append(f"Sleeve D: {s} is neither a whitelisted ETF nor a current S&P 500 stock")
        elif _is_stock(s, sp500) and not lim.holds("positions.max_single_stock", w):
            flags.append(f"Sleeve D: {s} is {w:.1%} of NAV, above the single-stock cap")
        elif universe().is_whitelisted_etf(s) and not lim.holds("positions.max_single_etf", w):
            flags.append(f"Sleeve D: {s} is {w:.1%} of NAV, above the single-ETF cap")

    # candidate orders: sells, then buys
    # Deterministic order (size, then symbol). Never rely on set order: string hashing is randomized
    # per process, and plan / finalize run in SEPARATE processes, so ties (e.g. SPY and IEF both at
    # 35%) must break the same way or order ids would point at different trades (bug found 2026-11-18).
    deltas = {s: tgt.get(s, 0.0) - current.get(s, 0.0) for s in sorted(set(tgt) | set(current))}
    sells = sorted((s for s, d in deltas.items() if d < 0), key=lambda s: (round(deltas[s], 12), s))
    buys = sorted((s for s, d in deltas.items() if d > 0), key=lambda s: (-round(deltas[s], 12), s))
    weights_after = dict(current)
    sleeve_after = {}
    for s, w in current.items():
        sleeve_after[h.sleeve_of.get(s, "cash")] = sleeve_after.get(h.sleeve_of.get(s, "cash"), 0.0) + w
    settled = h.settled_cash / eq
    turnover, n = 0.0, 0
    orders, skipped = [], []

    def add(sym, side, pct):
        nonlocal turnover, n
        q = quotes.get(sym)
        frac = fractional_ok.get(sym, False)
        sleeve = sleeve_of.get(sym, "cash")
        kind, otype, shares, limit_px = ("fractional", "market", None, None)
        dollars = pct * eq
        if not frac and q is not None:
            kind, otype = "whole", "limit"
            limit_px = q.ask if side == "buy" else q.bid
            shares = floor(dollars / limit_px + 1e-9)
            if side == "sell":
                shares = min(shares, floor(h.positions.get(sym, 0.0) / q.bid + 1e-9))
            dollars = shares * limit_px
            pct = dollars / eq
            if shares < 1:
                skipped.append({"symbol": sym, "side": side, "pct_nav": round(pct, 6), "reason": "less than one whole share"})
                return
        turnover += pct
        n += 1
        weights_after[sym] = weights_after.get(sym, 0.0) + (pct if side == "buy" else -pct)
        sleeve_after[sleeve] = sleeve_after.get(sleeve, 0.0) + (pct if side == "buy" else -pct)
        o = Order(sym, side, sleeve, pct, kind, otype, limit_px, q.bid if q else None, q.ask if q else None, hhmm,
                  None, _is_stock(sym, sp500))
        ctx = Context(dict(weights_after), dict(sleeve_after), dict(current), settled, turnover, n, sp500,
                      breaker.allowed, set(breaker.frozen_sleeves))
        checks = check_order(o, ctx)
        if _preview_exempt(h.ledger):
            checks = _exempt_preview(checks)
        po = PlannedOrder(f"{when.date()}-{h.ledger}-{n:02d}", sleeve, sym, side, round(pct, 8), kind, otype, checks,
                          dollars=dollars, shares=shares, limit_price=limit_px)
        _set_status(po)
        orders.append(po)

    max_order = lim["positions.max_single_order"]
    max_turn = lim["positions.max_daily_turnover"]
    max_n = int(lim["positions.max_orders_per_day"])

    def add_chunked(sym, side, pct):
        """Split into orders of at most 25% of NAV; stop at the 50% daily turnover or 10-order cap.
        Whatever is left waits for the next run (IPS Section 4)."""
        remaining = pct
        while remaining > 1e-12:
            room = max_turn - turnover
            if n >= max_n or room <= 1e-12:
                skipped.append({"symbol": sym, "side": side, "pct_nav": round(remaining, 6),
                                "reason": "daily turnover or order-count cap reached; the rest waits for the next run"})
                return
            chunk = min(remaining, max_order, room)
            if chunk * eq < min_order:
                skipped.append({"symbol": sym, "side": side, "pct_nav": round(remaining, 6),
                                "reason": "below order minimum"})
                return
            add(sym, side, chunk)
            remaining -= chunk

    for s in sells:
        pct = -deltas[s]
        if pct * eq < min_order and tgt.get(s, 0.0) > 0:
            skipped.append({"symbol": s, "side": "sell", "pct_nav": round(pct, 6), "reason": "below order minimum"})
            continue
        if h.sleeve_of.get(s) == "D" and "D" not in targets:
            continue                                   # owner positions are never sold by the system
        add_chunked(s, "sell", pct)
    for s in buys:
        pct = min(deltas[s], settled - sum(o.pct_nav for o in orders if o.side == "buy"))
        if pct * eq < min_order:
            skipped.append({"symbol": s, "side": "buy", "pct_nav": round(deltas[s], 6),
                            "reason": "below order minimum" if deltas[s] * eq < min_order else "no settled cash"})
            continue
        add_chunked(s, "buy", pct)

    return Plan(str(when.date()), h.ledger, when.isoformat(),
                {"allowed": breaker.allowed, "drawdown_pct": round(breaker.drawdown * 100, 4),
                 "reasons": list(breaker.reasons), "frozen_sleeves": sorted(breaker.frozen_sleeves)},
                {s: round(w, 6) for s, w in sorted(tgt.items()) if w > 0},
                {s: round(w, 6) for s, w in sorted(current.items())},
                orders, skipped, flags, inputs or {}, fingerprints(), equity=eq)


def _set_status(po: PlannedOrder) -> None:
    failed = [c.rule for c in po.checks if not c.passed]
    others = [r for r in failed if r != PREVIEW_RULE]
    if others:
        po.status, po.reason = "blocked", "; ".join(others)
    elif failed:
        po.status, po.reason = "awaiting preview", "needs review_equity_order preview"
    else:
        po.status, po.reason = "approved for shadow", "all checks passed (BUILD: shadow only, never sent)"


def finalize(plan: Plan, requotes: dict[str, Quote], previews: dict[str, bool], when: pd.Timestamp,
             holdings: Holdings, breaker: BreakerState, sp500: frozenset = frozenset()) -> Plan:
    """Re-run every check with the agent's fresh quotes and preview results, in order."""
    eq = holdings.equity
    current = {s: v / eq for s, v in holdings.positions.items()}
    weights_after, sleeve_after = dict(current), {}
    for s, w in current.items():
        k = holdings.sleeve_of.get(s, "cash")
        sleeve_after[k] = sleeve_after.get(k, 0.0) + w
    turnover, n = 0.0, 0
    hhmm = pd.Timestamp(when).strftime("%H:%M")
    for po in plan.orders:
        q = requotes.get(po.symbol)
        turnover += po.pct_nav
        n += 1
        sgn = 1 if po.side == "buy" else -1
        weights_after[po.symbol] = weights_after.get(po.symbol, 0.0) + sgn * po.pct_nav
        sleeve_after[po.sleeve] = sleeve_after.get(po.sleeve, 0.0) + sgn * po.pct_nav
        o = Order(po.symbol, po.side, po.sleeve, po.pct_nav, po.kind, po.order_type, po.limit_price,
                  q.bid if q else None, q.ask if q else None, hhmm,
                  previews.get(po.id) if po.kind == "fractional" else True, _is_stock(po.symbol, sp500))
        ctx = Context(dict(weights_after), dict(sleeve_after), dict(current), holdings.settled_cash / eq, turnover, n,
                      sp500, breaker.allowed, set(breaker.frozen_sleeves))
        po.checks = check_order(o, ctx)
        if _preview_exempt(holdings.ledger):
            po.checks = _exempt_preview(po.checks)
        _set_status(po)
        if po.status == "awaiting preview":
            po.status, po.reason = "blocked", "no passing review_equity_order preview"
    plan.finalized = True
    return plan


def write_plan(plan: Plan, public_root: Path | None = None, private_root: Path | None = None) -> tuple[Path, Path]:
    cfg = risk_config()["paths"]
    sub = "" if plan.ledger == "production" else plan.ledger
    name = plan.label or plan.date
    pub = (public_root or ROOT / cfg["plans"]) / sub / f"{name}.json"
    priv = (private_root or ROOT / cfg["private"]) / "plans" / plan.ledger / f"{name}.json"
    refuse_real_paths_under_pytest(pub, priv)
    for p, d in ((pub, plan.public_dict()), (priv, plan.private_dict())):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d, indent=2, sort_keys=True, default=str), encoding="utf-8")
    return pub, priv
