"""IPS Section 4 circuit breakers as a state machine rebuilt from events (docs/phase4-design.md 3.1).

    state = evaluate(nav, as_of, events, ...)

`nav` is the daily NAV history (closes) up to `as_of`. Every threshold comes from limits.yaml via
holds(), so each trips exactly at its IPS boundary. `evaluate` never writes anything: it returns
the state plus any NEW trip events, which the caller appends.

What each state allows (strictest wins):
    HALT (event or HALT file) -> "none"
    Shutdown (>= 20% from peak) -> "liquidate": sell everything to the cash ETF, nothing else
    Day halt (>= 3% down vs the previous close) -> "none" for the rest of that day
    Paused (>= 10% from peak) -> "reduce_only": risk-reducing sells, and buys of the cash ETF
    Close-only (>= 10 days since the owner's last review, or no review yet) -> "reduce_only"
    otherwise -> "all"
A sleeve down >= 25% from its own peak is frozen (moved to shadow) until the owner clears it.

Reference peak: the highest NAV since the last owner clearance (CLEAR_PAUSE or CLEAR_SHUTDOWN),
or since the start. The IPS doesn't say whether the peak resets on clearance; without a reset a
pause could never be cleared until NAV fully recovered. Owner decision (2026-11-18): the peak resets.

Shutdown and a day halt on the same day: the stricter rule wins (no orders that day; liquidation
the next morning). Owner decision (2026-11-18).
"""

from dataclasses import dataclass, field

import pandas as pd

from src.config import limits
from src.portfolio.events import Event

ORDER = ["none", "liquidate", "reduce_only", "all"]   # strictest first


@dataclass
class BreakerState:
    as_of: pd.Timestamp
    drawdown: float                      # positive fraction below the reference peak
    peak_date: pd.Timestamp
    day_change: float | None             # vs the previous close (intraday if given)
    halted: bool
    shutdown: bool
    paused: bool
    day_halt: bool
    close_only: bool
    days_since_review: int | None
    frozen_sleeves: set = field(default_factory=set)
    allowed: str = "all"
    reasons: list = field(default_factory=list)
    new_trips: list = field(default_factory=list)


def _last(events, types, before=None):
    hits = [e for e in events if e.type in types and (before is None or e.ts <= before)]
    return max(hits, key=lambda e: e.ts) if hits else None


def _active(events, trip, clear, as_of, key=None):
    """True if the last `trip` (for `key`) is later than the last `clear` (for `key`)."""
    sel = (lambda e: e.detail.get("sleeve") == key) if key else (lambda e: True)
    t = _last([e for e in events if sel(e)], {trip}, as_of)
    c = _last([e for e in events if sel(e)], {clear}, as_of)
    return t is not None and (c is None or t.ts > c.ts)


def evaluate(nav: pd.Series, as_of, events: list[Event], intraday_nav: float | None = None,
             sleeve_navs: dict[str, pd.Series] | None = None, halt_file: bool = False,
             flows: pd.Series | None = None) -> BreakerState:
    """`flows`: owner deposits (+) and withdrawals (-) in dollars by date. When given, every
    drawdown and daily change is measured on the flow-adjusted (time-weighted) index, so a
    withdrawal can't trip a breaker and a deposit can't hide a real loss."""
    from src.portfolio.flows import _flows_on, adjusted_intraday, twr_index
    lim = limits()
    as_of = pd.Timestamp(as_of)
    nav = nav.loc[:as_of].dropna()
    if nav.empty:
        raise ValueError("no NAV history up to as_of: fail safe")
    if flows is not None and len(flows):
        flows = flows.copy()
        flows.index = pd.DatetimeIndex(flows.index)
        last = nav.index[-1]
        today_flows = flows[(flows.index > last) & (flows.index <= as_of)]
        index = twr_index(nav, flows[flows.index <= last])
        if intraday_nav is not None:
            intraday_nav = adjusted_intraday(float(index.iloc[-1]), float(nav.iloc[-1]), intraday_nav,
                                             float(today_flows.sum()))
        nav = index
    stamp = as_of if as_of.tzinfo else as_of.tz_localize("America/New_York")
    ev = sorted(events, key=lambda e: e.ts)

    # reference peak: since the last owner clearance of a drawdown breaker
    clear = _last(ev, {"CLEAR_PAUSE", "CLEAR_SHUTDOWN"}, stamp)
    ref = nav.loc[clear.ts.tz_localize(None).normalize():] if clear else nav
    ref = ref if not ref.empty else nav.iloc[-1:]
    current = intraday_nav if intraday_nav is not None else float(nav.iloc[-1])
    peak = max(float(ref.max()), current)
    peak_date = ref.idxmax() if float(ref.max()) >= current else as_of
    dd = round(1 - current / peak, 12)          # round: 1 - 90/100 is 0.09999999999999998 in floats

    if intraday_nav is not None:
        day_change = round(intraday_nav / float(nav.iloc[-1]) - 1, 12)
    else:
        day_change = round(float(nav.iloc[-1] / nav.iloc[-2] - 1), 12) if len(nav) > 1 else None

    new, reasons = [], []

    def trip(kind, **detail):
        new.append(Event(stamp, kind, {"drawdown_pct": round(dd * 100, 4), **detail}))

    paused = _active(ev, "TRIP_PAUSE", "CLEAR_PAUSE", stamp)
    if not paused and lim.holds("breakers.drawdown_pause", dd):
        paused = True
        trip("TRIP_PAUSE")
    shutdown = _active(ev, "TRIP_SHUTDOWN", "CLEAR_SHUTDOWN", stamp)
    if not shutdown and lim.holds("breakers.drawdown_shutdown", dd):
        shutdown = True
        trip("TRIP_SHUTDOWN")

    day_halt = any(e.type == "TRIP_DAY_HALT" and e.ts.date() == stamp.date() for e in ev)
    if not day_halt and day_change is not None and lim.holds("breakers.daily_loss_halt", -day_change):
        day_halt = True
        trip("TRIP_DAY_HALT", day_change_pct=round(day_change * 100, 4))

    review = _last(ev, {"OWNER_REVIEW"}, stamp)
    days_since = (stamp.normalize() - review.ts.normalize()).days if review else None
    close_only = days_since is None or lim.holds("breakers.dead_man_days", days_since)
    if close_only:
        last_trip = _last(ev, {"TRIP_CLOSE_ONLY"}, stamp)
        if last_trip is None or (review is not None and last_trip.ts < review.ts):
            trip("TRIP_CLOSE_ONLY", days_since_review=days_since)

    frozen = set()
    for sleeve, s_nav in (sleeve_navs or {}).items():
        s_nav = s_nav.loc[:as_of].dropna()
        if s_nav.empty:
            continue
        s_dd = round(1 - float(s_nav.iloc[-1]) / float(s_nav.max()), 12)
        if _active(ev, "TRIP_SLEEVE_FREEZE", "CLEAR_SLEEVE_FREEZE", stamp, key=sleeve):
            frozen.add(sleeve)
        elif lim.holds("breakers.sleeve_drawdown_freeze", s_dd):
            frozen.add(sleeve)
            new.append(Event(stamp, "TRIP_SLEEVE_FREEZE", {"sleeve": sleeve, "drawdown_pct": round(s_dd * 100, 4)}))

    halted = halt_file or _active(ev, "HALT", "RESUME", stamp)

    allowed = "all"
    def restrict(level, why):
        nonlocal allowed
        if ORDER.index(level) < ORDER.index(allowed):
            allowed = level
        reasons.append(why)
    if close_only:
        restrict("reduce_only", "close-only: no owner review in 10+ days" if review else "close-only: no owner review yet")
    if paused:
        restrict("reduce_only", f"paused: NAV {dd:.1%} below peak")
    if day_halt:
        restrict("none", f"day halt: {day_change:.1%} vs previous close")
    if shutdown:
        restrict("liquidate", f"shutdown: NAV {dd:.1%} below peak")
    if halted:
        restrict("none", "HALT file present" if halt_file else "owner HALT")
    return BreakerState(as_of, dd, peak_date, day_change, halted, shutdown, paused, day_halt, close_only,
                        days_since, frozen, allowed, reasons, new)
