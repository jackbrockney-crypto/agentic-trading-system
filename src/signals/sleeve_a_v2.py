"""Sleeve A v2: time-series momentum, fully invested (preregistration/sleeve_a_v2/prereg.md,
registered 2026-11-18; IPS v3.1 Section 6).

Same signal, volatility estimate, SH/PSQ rule and caps as v1 (src/signals/sleeve_a_trend.py). The
only change (pre-registration Section 5, steps 4-5): all capital not in SH or PSQ is spread across
the positive-trend assets in proportion to 1/sigma, with capital above the single-ETF cap spilling
to the other positive-trend assets until no cap binds. Cash only if P is empty or every member of P
is at its cap.
"""

from dataclasses import dataclass, field

from src.backtest.data import PointInTimeView
from src.config import limits, universe
from src.signals.sleeve_a_trend import ewma_vol, twelve_month_excess

EPS = 1e-12


def target_weights_v2(trends: dict[str, bool], vols: dict[str, float]) -> dict[str, float]:
    lim, u = limits(), universe()
    sleeve_share = lim["sleeves.sleeve_a_target"]
    inv_cap = lim["sleeves.a_inverse_etf_max"] / sleeve_share
    etf_cap = lim["positions.max_single_etf"] / sleeve_share
    half = lim["sleeves.a_inverse_etf_weight"]

    # Steps 1-2: base slots over all 9; SH/PSQ at half the parent's slot, capped as in v1.
    inv = {s: 1 / vols[s] for s in u.sleeve_a}
    total = sum(inv.values())
    base = {s: v / total for s, v in inv.items()}
    out: dict[str, float] = {}
    for parent, inverse in u.inverse_map.items():
        if not trends[parent]:
            out[inverse] = half * base[parent]
    inv_total = sum(out.values())
    if inv_total > inv_cap:
        for s in out:
            out[s] *= inv_cap / inv_total

    # Steps 3-5: everything else goes to the positive-trend set P, in proportion to 1/sigma,
    # with cap spillover ("water-filling") until no cap binds.
    remaining = 1.0 - sum(out.values())
    free = [s for s in u.sleeve_a if trends[s]]
    alloc: dict[str, float] = {}
    while free and remaining > EPS:
        tot = sum(inv[s] for s in free)
        share = {s: remaining * inv[s] / tot for s in free}
        over = [s for s in free if share[s] > etf_cap + EPS]
        if not over:
            alloc.update(share)
            remaining = 0.0
            break
        for s in over:                          # pin the over-cap names at the cap, respread the rest
            alloc[s] = etf_cap
            remaining -= etf_cap
            free.remove(s)
    out.update(alloc)
    return {s: w for s, w in out.items() if w > EPS}


@dataclass
class SleeveAV2:
    name: str = "sleeve_a_v2"
    universe: list = field(default_factory=lambda: list(universe().sleeve_a) + list(universe().inverse_map.values()))

    def decide(self, view: PointInTimeView) -> dict[str, float] | None:
        if not view.is_month_end():
            return None
        months = int(limits()["sleeves.a_lookback_months"])
        if not set(self.universe) <= set(view.available()):
            return {}                                   # same inception rule as v1
        rf = view.rf()
        trends, vols = {}, {}
        for s in universe().sleeve_a:
            ex = twelve_month_excess(view.total_return_index(s), rf, view.date, months)
            vol = ewma_vol(view.returns(s))
            if ex is None or vol is None:
                return {}
            trends[s], vols[s] = ex > 0, vol
        return target_weights_v2(trends, vols)
