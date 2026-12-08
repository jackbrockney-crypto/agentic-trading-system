"""The only entry points for backtests on real data.

- `run_research`: walk-forward over research data, with the lockbox enforced first. Every call
  is written to the variant log, together with a zero-cost replay of the same parameter choices
  (gross returns, for cost drag).
- `run_lockbox`: the single, owner-approved lockbox run and its IPS Section 7 verdict. Logged.
- `deflated_sharpe_for_run`: the IPS Section 7 deflated Sharpe ratio for a logged research run,
  against every trial logged for its family.

`tests/test_research_entry_points.py` checks that no other module in src/ calls the engine or
the walk-forward runner directly, so nothing reaches real data unlogged or past the lockbox.
"""

from typing import Callable

import pandas as pd

from src.analytics.dsr import DSRResult, deflated_sharpe
from src.backtest.data import MarketData
from src.backtest.engine import AccountSettings, BacktestResult, CostModel, Strategy, ZeroCost, run_backtest
from src.backtest.lockbox import (GitInfo, LockboxVerdict, Registration, authorize_lockbox, evaluate_lockbox,
                                  guard_research, ledger_path, record_opening)
from src.backtest.variants import VariantLog
from src.backtest.walkforward import WalkForwardResult, replay, walk_forward
from src.data.cache import now_et


def describe_costs(costs: CostModel | None) -> dict:
    if costs is None:
        return {"model": "ZeroCost"}
    d = {"model": type(costs).__name__}
    for attr in ("stress", "bps"):
        if hasattr(costs, attr):
            d[attr] = getattr(costs, attr)
    if hasattr(costs, "cfg"):
        from src.backtest.variants import config_sha256
        d["config_sha256"] = config_sha256(costs.cfg)
    return d


def describe_account(account: AccountSettings) -> dict:
    return {"nav0": account.nav0, "settlement_lag": account.settlement_lag, "min_order": account.min_order,
            "fill": account.fill, "whole_share_symbols": sorted(account.whole_share_symbols),
            "cash_drag_annual": account.cash_drag_annual}


def run_research(md: MarketData, reg: Registration, factory: Callable[[dict], Strategy], grid: list[dict],
                 start, end=None, costs: CostModel | None = None, account: AccountSettings | None = None,
                 mode: str = "research", parent: str | None = None, invalidates: str | None = None,
                 reason: str | None = None, log: VariantLog | None = None, **wf_kwargs) -> WalkForwardResult:
    if mode not in ("research", "sensitivity"):
        raise ValueError("run_research mode must be 'research' or 'sensitivity'")
    account = account or AccountSettings.from_config()
    log = log or VariantLog()
    end = end or reg.research_end
    md_r = guard_research(reg, md, start, end)
    wf = walk_forward(md_r, factory, grid, start, end, costs=costs, account=account, name=reg.strategy_id,
                      **wf_kwargs)
    gross = replay(md_r, factory, wf, account=account)
    rf = md_r.rf
    config = {
        "grid": grid,
        "selections": [{"test_start": str(s.test_start.date()), "params": s.params} for s in wf.selections],
        "walk_forward": wf.settings,
        "window": {"start": str(pd.Timestamp(start).date()), "end": str(pd.Timestamp(end).date())},
        "costs": describe_costs(costs),
        "account": describe_account(account),
        "factory": getattr(factory, "__qualname__", repr(factory)),
    }
    wf.record = log.log_run(strategy_id=reg.strategy_id, family=reg.family, mode=mode, prereg_source=reg.source,
                            config=config, returns=wf.oos.returns, rf=rf, trades=wf.oos.trades, nav=wf.oos.nav,
                            gross_returns=gross.returns, parent=parent, invalidates=invalidates, reason=reason,
                            timestamp=now_et().isoformat())
    wf.gross = gross
    return wf


def run_lockbox(md: MarketData, reg: Registration, factory: Callable[[dict], Strategy], params: dict,
                wf_sharpe: float, costs: CostModel | None = None, account: AccountSettings | None = None,
                level: str = "sleeve", git: GitInfo | None = None, ledger=None, prereg_dir=None,
                log: VariantLog | None = None) -> tuple[BacktestResult, LockboxVerdict]:
    account = account or AccountSettings.from_config()
    log = log or VariantLog()
    ledger = ledger or ledger_path()
    authorize_lockbox(reg, ledger, git=git, **({"prereg_dir": prereg_dir} if prereg_dir else {}))
    record_opening(reg, ledger, params, now_et().isoformat())
    md_l = md.truncate(reg.registered)          # nothing after the pre-registration date
    res = run_backtest(md_l, factory(params), reg.lockbox_start, reg.registered, costs=costs, account=account)
    rf = md_l.rf.reindex(res.returns.index).rename("rf")
    verdict = evaluate_lockbox(res.returns, rf, wf_sharpe, level=level)
    log.log_run(strategy_id=reg.strategy_id, family=reg.family, mode="lockbox", prereg_source=reg.source,
                config={"params": params, "window": {"start": str(reg.lockbox_start.date()),
                                                     "end": str(reg.registered.date())},
                        "costs": describe_costs(costs), "account": describe_account(account), "level": level,
                        "wf_sharpe": wf_sharpe, "passed": verdict.passed,
                        "needs_owner_review": verdict.needs_owner_review},
                returns=res.returns, rf=md_l.rf, trades=res.trades, nav=res.nav,
                timestamp=now_et().isoformat())
    return res, verdict


def deflated_sharpe_for_run(run_id: str, log: VariantLog | None = None) -> DSRResult:
    """DSR of a logged research run against every trial logged for its family (raw count)."""
    log = log or VariantLog()
    rec = log.get(run_id)
    if rec["mode"] != "research":
        raise ValueError("deflate a research run, not a sensitivity or lockbox run")
    trials = log.trials(rec["family"])
    if rec["trial_key"] not in {t["trial_key"] for t in trials}:
        raise RuntimeError("selected run is missing from its family's trials: log is inconsistent")
    series = {}
    for t in trials:
        try:
            series[t["run_id"]] = log.returns(t["run_id"])
        except FileNotFoundError:
            pass                                   # correlation (information only) uses what's local
    trial_returns = pd.DataFrame(series) if len(series) >= 2 else None
    st = rec["stats"]
    return deflated_sharpe(st["sr_per_period"], st["n_obs"], st["skew"], st["kurtosis"],
                           [t["stats"]["sr_per_period"] for t in trials], trial_returns)
