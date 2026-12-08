"""Configured trading cost model (config/costs.yaml; docs/cost-calibration.md).

    cost = notional x (half-spread + timing slippage) x stress + regulatory fees

The half-spread is the larger of a per-symbol floor and half the minimum price step divided
by the RAW share price on the fill date (both known at fill time, so this is not lookahead).
Stress multiplies spread and slippage, never fees. Fees follow Robinhood's pass-through
rules: SEC fee on sells over 500 dollars (rounded up to the cent), FINRA TAF on sells over 50
shares (nearest cent, capped, paused periods excluded), and CAT on all orders (zero below one
cent).
"""

from dataclasses import dataclass, field
from math import ceil, floor

import pandas as pd

from src.config import costs_config


def _round_cents(x: float, mode: str) -> float:
    cents = x * 100
    if mode == "up":
        return ceil(cents - 1e-9) / 100
    if mode == "nearest":
        return floor(cents + 0.5 + 1e-12) / 100
    raise ValueError(f"unknown rounding mode {mode!r}")


@dataclass
class ConfiguredCost:
    stress: float = 1.0
    cfg: dict = field(default_factory=costs_config)

    def __post_init__(self):
        self._ticks = [(pd.Timestamp(t["before"]) if t["before"] else None, float(t["tick"]))
                       for t in self.cfg["tick_schedule"]]
        self._taf_paused = [(pd.Timestamp(p["from"]), pd.Timestamp(p["to"]))
                            for p in self.cfg["fees"]["finra_taf"].get("paused", [])]

    # --- components -------------------------------------------------------------------

    def tick(self, date: pd.Timestamp) -> float:
        for before, tick in self._ticks:
            if before is None or date < before:
                return tick
        raise ValueError("tick_schedule must end with an open-ended entry")

    def half_spread_bp(self, symbol: str, date: pd.Timestamp, raw_price: float) -> float:
        floor_bp = self.cfg["half_spread_floor_bp"].get(symbol, self.cfg["stock_half_spread_floor_bp"])
        return max(float(floor_bp), 0.5 * self.tick(date) / raw_price * 1e4)

    def fees(self, side: str, notional: float, date: pd.Timestamp, raw_price: float) -> float:
        f = self.cfg["fees"]
        shares = notional / raw_price
        total = 0.0
        sec = f["sec_section_31"]
        if side == "sell" and notional > sec["exempt_notional_at_or_below"]:
            total += _round_cents(notional * sec["rate_per_dollar"], sec["rounding"])
        taf = f["finra_taf"]
        paused = any(a <= date <= b for a, b in self._taf_paused)
        if side == "sell" and shares > taf["exempt_shares_at_or_below"] and not paused:
            total += _round_cents(min(shares * taf["rate_per_share"], taf["max_per_trade"]), taf["rounding"])
        cat = f["cat"]
        amount = shares * cat["rate_per_share"]
        if amount >= cat["zero_below"]:
            total += _round_cents(amount, cat["rounding"])
        return total

    # --- engine interface -------------------------------------------------------------

    def cost(self, symbol: str, side: str, notional: float, date: pd.Timestamp, raw_price: float) -> float:
        if notional <= 0:
            return 0.0
        bp = (self.half_spread_bp(symbol, date, raw_price) + self.cfg["timing_slippage_bp"]) * self.stress
        return notional * bp / 1e4 + self.fees(side, notional, date, raw_price)
