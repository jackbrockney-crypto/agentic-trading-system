"""IPS Section 2 and 4 order and position checks (docs/phase4-design.md, Section 3.2).

Each check is a small pure function returning a Check (rule, limits key, value, threshold, passed),
and the plan records every one. Thresholds come from limits.yaml via holds(), so each check fails
exactly at its IPS boundary. Weights are fractions of total NAV, AFTER the proposed order.
"""

from dataclasses import dataclass, field

from src.config import limits, risk_config, universe


@dataclass(frozen=True)
class Check:
    rule: str
    key: str | None
    value: object
    threshold: object
    passed: bool


@dataclass
class Order:
    symbol: str
    side: str                       # "buy" | "sell"
    sleeve: str                     # "A" | "B" | "D" | "cash"
    pct_nav: float                  # order size as a fraction of NAV (> 0)
    kind: str = "fractional"        # "fractional" (dollar, market) | "whole" (limit)
    order_type: str = "market"
    limit_price: float | None = None
    bid: float | None = None
    ask: float | None = None
    time_et: str | None = None      # "HH:MM" at placement
    preview_passed: bool | None = None
    is_stock: bool = False


@dataclass
class Context:
    """The portfolio as it would be after this order."""
    weights_after: dict              # symbol -> fraction of NAV
    sleeve_weights_after: dict       # sleeve -> fraction of NAV
    held_before: dict                # symbol -> fraction of NAV before the order
    settled_cash: float              # fraction of NAV available for buys
    turnover_today: float            # fraction of NAV traded today, including this order
    orders_today: int                # including this order
    sp500_members: frozenset = frozenset()
    allowed: str = "all"             # from the breaker state
    frozen_sleeves: set = field(default_factory=set)


def _c(rule, key, value, threshold, passed):
    return Check(rule, key, value, threshold, bool(passed))


def check_order(o: Order, ctx: Context) -> list[Check]:
    lim, u = limits(), universe()
    cash_etf = risk_config()["cash_etf"]
    out: list[Check] = []

    # --- breaker permission ----------------------------------------------------------------
    reduce = o.side == "sell" or o.symbol == cash_etf
    perm = {"all": True, "reduce_only": reduce, "liquidate": reduce, "none": False}[ctx.allowed]
    out.append(_c("breaker state allows this order", None, ctx.allowed, "see breakers", perm))
    out.append(_c("sleeve not frozen", None, o.sleeve, sorted(ctx.frozen_sleeves), o.sleeve not in ctx.frozen_sleeves))

    # --- instrument (IPS Section 2, Section 6 whitelist) -------------------------------------
    if o.is_stock:
        ok = o.symbol in ctx.sp500_members and o.sleeve in ("B", "D")
        out.append(_c("S&P 500 common stock, Sleeve B or D only", None, o.symbol, "S&P 500 member", ok))
    else:
        ok = u.is_whitelisted_etf(o.symbol)
        if o.symbol in u.inverse_map.values():
            ok = ok and o.sleeve == "A"            # SH/PSQ: Sleeve A only
        out.append(_c("whitelisted ETF (SH/PSQ: Sleeve A only)", None, o.symbol, "universe.yaml", ok))

    # --- size and concentration (Section 4) --------------------------------------------------
    w = ctx.weights_after.get(o.symbol, 0.0)
    if o.is_stock:
        out.append(_c("single stock", "positions.max_single_stock", w, lim["positions.max_single_stock"],
                      lim.holds("positions.max_single_stock", w)))
    elif o.symbol != cash_etf:
        out.append(_c("single ETF", "positions.max_single_etf", w, lim["positions.max_single_etf"],
                      lim.holds("positions.max_single_etf", w)))
    out.append(_c("single order", "positions.max_single_order", o.pct_nav, lim["positions.max_single_order"],
                  lim.holds("positions.max_single_order", o.pct_nav)))
    out.append(_c("daily turnover", "positions.max_daily_turnover", ctx.turnover_today,
                  lim["positions.max_daily_turnover"], lim.holds("positions.max_daily_turnover", ctx.turnover_today)))
    out.append(_c("orders per day", "positions.max_orders_per_day", ctx.orders_today,
                  lim["positions.max_orders_per_day"], lim.holds("positions.max_orders_per_day", ctx.orders_today)))
    inv = sum(ctx.weights_after.get(s, 0.0) for s in u.inverse_map.values())
    if o.symbol in u.inverse_map.values():
        out.append(_c("SH + PSQ combined", "sleeves.a_inverse_etf_max", inv, lim["sleeves.a_inverse_etf_max"],
                      lim.holds("sleeves.a_inverse_etf_max", inv)))
    if o.sleeve == "D":
        d = ctx.sleeve_weights_after.get("D", 0.0)
        out.append(_c("Sleeve D share", "sleeves.sleeve_d_max", d, lim["sleeves.sleeve_d_max"],
                      lim.holds("sleeves.sleeve_d_max", d)))

    # --- no shorting, no leverage, settled cash (Sections 2 and 4) -----------------------------
    if o.side == "sell":
        held = ctx.held_before.get(o.symbol, 0.0)
        out.append(_c("no shorting: sell at most what is held", None, o.pct_nav, held, o.pct_nav <= held + 1e-12))
    invested = sum(v for s, v in ctx.weights_after.items() if v > 0)
    out.append(_c("no leverage: at most 100% invested", "vol_overlay.max_invested", invested,
                  lim["vol_overlay.max_invested"], lim.holds("vol_overlay.max_invested", invested)))
    if o.side == "buy":
        out.append(_c("settled cash covers the buy", None, o.pct_nav, ctx.settled_cash, o.pct_nav <= ctx.settled_cash + 1e-12))

    # --- order-type rules (Sections 2 and 4) ---------------------------------------------------
    t = o.time_et
    out.append(_c("no earlier than 9:45 ET", "account.earliest_order_time_et", t, lim["account.earliest_order_time_et"],
                  t is not None and lim.holds("account.earliest_order_time_et", t)))
    quoted = o.bid is not None and o.ask is not None and 0 < o.bid < o.ask
    out.append(_c("valid two-sided quote", None, (o.bid, o.ask), "0 < bid < ask", quoted))
    if o.kind == "fractional":
        out.append(_c("fractional orders are market orders", None, o.order_type, "market", o.order_type == "market"))
        out.append(_c("fractional only after 9:45 ET", "positions.fractional_earliest_time_et", t,
                      lim["positions.fractional_earliest_time_et"],
                      t is not None and lim.holds("positions.fractional_earliest_time_et", t)))
        spread = (o.ask - o.bid) / ((o.ask + o.bid) / 2) if quoted else None
        out.append(_c("fractional spread", "positions.fractional_max_spread", spread, lim["positions.fractional_max_spread"],
                      spread is not None and lim.holds("positions.fractional_max_spread", spread)))
        out.append(_c("review_equity_order preview passed", None, o.preview_passed, True, o.preview_passed is True))
    else:
        ref = o.ask if o.side == "buy" else o.bid
        dev = abs(o.limit_price / ref - 1) if (quoted and o.limit_price) else None
        out.append(_c("whole shares are limit orders", None, o.order_type, "limit", o.order_type == "limit"))
        out.append(_c("limit price within 0.5% of quote", "positions.limit_price_band", dev, lim["positions.limit_price_band"],
                      dev is not None and lim.holds("positions.limit_price_band", dev)))
    return out


def passes(checks: list[Check]) -> bool:
    return all(c.passed for c in checks)
