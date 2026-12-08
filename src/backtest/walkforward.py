"""Walk-forward runner (docs/backtest-design.md, Section 7; IPS Section 7).

Expanding window: for each test period, every pre-registered grid point is backtested on all
training data before the period, the pre-registered selection rule picks one, and that choice
trades the test period unchanged. Only test periods count. The out-of-sample result is ONE
continuous backtest whose parameters switch at period boundaries, so holdings carry across
boundaries instead of restarting from cash.

No lookahead: the choice for a test period starting on day T uses training data that ends on
the last trading day before T. It governs decisions from the close of day T onward.

Do not call this directly on real data. Use src/backtest/research.py, which enforces the
lockbox first.
"""

from dataclasses import dataclass, field
from typing import Callable

import pandas as pd

from src.analytics.metrics import sharpe
from src.backtest.data import MarketData, PointInTimeView
from src.backtest.engine import AccountSettings, BacktestResult, CostModel, Strategy, run_backtest
from src.config import backtest_config

DAILY = 252


@dataclass
class Selection:
    test_start: pd.Timestamp
    test_end: pd.Timestamp
    train_start: pd.Timestamp | None
    train_end: pd.Timestamp | None
    params: dict
    scores: dict = field(default_factory=dict)   # grid-point label -> training Sharpe (net)


@dataclass
class WalkForwardResult:
    oos: BacktestResult
    selections: list[Selection]
    grid: list[dict]
    settings: dict
    record: dict | None = None       # variant-log record (set by research.py)
    gross: BacktestResult | None = None


class _Scheduled:
    """Delegates each decision to the strategy chosen for the period containing that date."""

    def __init__(self, schedule: list[tuple[pd.Timestamp, Strategy]], name: str):
        self.schedule = sorted(schedule, key=lambda t: t[0])
        self.name = name
        self.universe = sorted({s for _, strat in schedule for s in strat.universe})

    def decide(self, view: PointInTimeView):
        active = [strat for start, strat in self.schedule if start <= view.date]
        return active[-1].decide(view) if active else None


def _label(params: dict) -> str:
    return ",".join(f"{k}={v}" for k, v in sorted(params.items()))


def walk_forward(md: MarketData, factory: Callable[[dict], Strategy], grid: list[dict], start, end,
                 costs: CostModel | None = None, account: AccountSettings | None = None,
                 test_months: int | None = None, min_train_years: int | None = None,
                 name: str | None = None) -> WalkForwardResult:
    if not grid:
        raise ValueError("grid must contain at least one parameter set")
    wf_cfg = backtest_config()["walk_forward"]
    test_months = test_months or wf_cfg["test_months"]
    min_train_years = min_train_years or wf_cfg["min_train_years"]
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    cal = md.calendar
    name = name or factory(grid[0]).name

    if len(grid) == 1:
        # Nothing to fit: the rule simply runs over the whole window.
        sched = _Scheduled([(start, factory(grid[0]))], name)
        oos = run_backtest(md, sched, start, end, costs=costs, account=account)
        sel = [Selection(oos.nav.index[0], oos.nav.index[-1], None, None, dict(grid[0]))]
        return WalkForwardResult(oos, sel, list(grid), {"test_months": None, "min_train_years": None})

    schedule, selections = [], []
    T = start + pd.DateOffset(years=min_train_years)
    while T <= end:
        t0 = cal[cal.searchsorted(T)] if cal.searchsorted(T) < len(cal) else None
        if t0 is None or t0 > end:
            break
        train_end = cal[cal.searchsorted(t0) - 1]
        test_end = min(t0 + pd.DateOffset(months=test_months) - pd.Timedelta(days=1), end)
        scores = {}
        for params in grid:
            r = run_backtest(md, factory(params), start, train_end, costs=costs, account=account).returns
            s = sharpe(r, md.rf.reindex(r.index).rename("rf"), DAILY)
            scores[_label(params)] = s if s == s else float("-inf")   # undefined (zero-vol) ranks last
        best = max(grid, key=lambda p: scores[_label(p)])   # ties: first in pre-registered order
        schedule.append((t0, factory(best)))
        selections.append(Selection(t0, test_end, start, train_end, dict(best), scores))
        T = t0 + pd.DateOffset(months=test_months)
    if not selections:
        raise ValueError("window too short for the training period plus one test period")
    oos = run_backtest(md, _Scheduled(schedule, name), selections[0].test_start, end, costs=costs, account=account)
    return WalkForwardResult(oos, selections, list(grid),
                             {"test_months": test_months, "min_train_years": min_train_years})


def replay(md: MarketData, factory: Callable[[dict], Strategy], wf: WalkForwardResult,
           costs: CostModel | None = None, account: AccountSettings | None = None) -> BacktestResult:
    """Rerun a walk-forward's exact parameter choices with different costs (default zero):
    the gross-of-costs version of the same strategy, for cost drag. Nothing is re-selected."""
    sched = _Scheduled([(s.test_start, factory(s.params)) for s in wf.selections], wf.oos.strategy)
    return run_backtest(md, sched, wf.oos.nav.index[0], wf.oos.nav.index[-1], costs=costs, account=account)
