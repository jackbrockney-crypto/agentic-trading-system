"""Variant log: every research run is logged, trials are counted correctly, the log is
append-only, and it feeds the deflated Sharpe ratio."""

import json
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from src.backtest.engine import AccountSettings, FlatBpsCost
from src.backtest.lockbox import Registration, engine_validation_registration
from src.backtest.research import deflated_sharpe_for_run, run_research
from src.backtest.strategies.ma_filter import MovingAverageFilter
from src.backtest.variants import VariantLog, returns_sha256
from tests.backtest_helpers import random_md

ROOT = Path(__file__).resolve().parents[1]
ACC = AccountSettings(nav0=500, settlement_lag=1, min_order=1.0)
MD = random_md(n=1400, seed=8, start="2015-01-01")
REG = Registration("toy_trend", "toy", pd.Timestamp("2023-06-01"), "test")   # research ends 2020-05-31
ma = lambda p: MovingAverageFilter("SPY", p["window"])  # noqa: E731


def run(log, window=50, **kw):
    return run_research(MD, REG, ma, [{"window": window}], start="2015-01-01", costs=FlatBpsCost(5),
                        account=ACC, log=log, **kw)


@pytest.fixture
def log(tmp_path):
    return VariantLog(tmp_path / "v.jsonl", tmp_path / "ret")


def test_every_research_run_is_logged(log):
    wf = run(log)
    recs = log.records()
    assert len(recs) == 1 and recs[0]["run_id"] == wf.record["run_id"]
    r = recs[0]
    assert r["strategy_id"] == "toy_trend" and r["family"] == "toy" and r["mode"] == "research"
    assert r["config"]["costs"] == {"model": "FlatBpsCost", "bps": 5}
    assert r["config"]["account"]["nav0"] == 500
    assert r["returns_sha256"] == returns_sha256(wf.oos.returns)
    assert r["stats"]["end"] <= "2020-05-31"
    assert r["code_commit"] is not None


def test_default_log_is_used_when_none_given():
    wf = run_research(MD, REG, ma, [{"window": 50}], start="2015-01-01", account=ACC)
    assert VariantLog().get(wf.record["run_id"])            # conftest points the default at a temp file


def test_gross_replay_has_higher_return_than_net(log):
    wf = run(log)
    st = wf.record["stats"]
    assert st["gross_total_return"] > st["total_return"]
    assert len(wf.gross.trades) == len(wf.oos.trades)        # same decisions, only costs differ


def test_returns_saved_locally_not_in_log(log):
    wf = run(log)
    saved = log.returns(wf.record["run_id"])
    assert saved.to_numpy() == pytest.approx(wf.oos.returns.to_numpy())
    # the committed log holds summary statistics only, never a return series
    def longest_list(x):
        if isinstance(x, dict):
            return max([longest_list(v) for v in x.values()] or [0])
        if isinstance(x, list):
            return max([len(x)] + [longest_list(v) for v in x])
        return 0
    rec = json.loads(log.path.read_text(encoding='utf-8').splitlines()[0])
    assert longest_list(rec) < 50 and len(json.dumps(rec)) < 10_000


def test_identical_rerun_is_not_a_new_trial(log):
    run(log)
    run(log)
    assert len(log.records()) == 2 and len(log.trials("toy")) == 1


def test_different_parameter_is_a_new_trial(log):
    run(log, 50)
    run(log, 100)
    assert len(log.trials("toy")) == 2


def test_bug_fix_rerun_counts_and_needs_a_reason(log):
    first = run(log, 50).record["run_id"]
    with pytest.raises(ValueError, match="reason"):
        run(log, 50, invalidates=first)
    # a "fixed" run with different results (here: different costs) is a new trial; the old one still counts
    run_research(MD, REG, ma, [{"window": 50}], start="2015-01-01", costs=FlatBpsCost(8), account=ACC, log=log,
                 invalidates=first, reason="cost bug fixed")
    assert len(log.trials("toy")) == 2
    assert log.records()[-1]["invalidates"] == first


def test_sensitivity_runs_are_not_trials_and_need_a_parent(log):
    parent = run(log).record["run_id"]
    with pytest.raises(ValueError, match="parent"):
        run(log, mode="sensitivity")
    run_research(MD, REG, ma, [{"window": 50}], start="2015-01-01", costs=FlatBpsCost(10), account=ACC, log=log,
                 mode="sensitivity", parent=parent)
    assert len(log.records()) == 2 and len(log.trials("toy")) == 1


def test_families_never_mix(log):
    run(log)
    ev = engine_validation_registration("ma50_spy")
    md_old = random_md(n=1400, seed=8, start="2015-01-01")
    run_research(md_old, ev, ma, [{"window": 50}], start="2015-01-01", account=ACC, log=log)
    assert len(log.trials("toy")) == 1 and len(log.trials("engine_validation")) == 1


def test_log_is_append_only(log):
    run(log, 50)
    before = log.path.read_bytes()
    run(log, 100)
    assert log.path.read_bytes().startswith(before)


def test_deflated_sharpe_from_log(log):
    ids = [run(log, w).record["run_id"] for w in (20, 50, 100, 150)]
    res = deflated_sharpe_for_run(ids[1], log)
    srs = [log.get(i)["stats"]["sr_per_period"] for i in ids]
    assert res.n_trials == 4
    assert res.sr == pytest.approx(srs[1])
    assert res.var_sr == pytest.approx(pd.Series(srs).var(ddof=1))
    assert res.avg_corr == res.avg_corr                       # computed from the saved returns


def test_deflating_a_sensitivity_run_is_refused(log):
    parent = run(log).record["run_id"]
    sens = run_research(MD, REG, ma, [{"window": 50}], start="2015-01-01", costs=FlatBpsCost(10), account=ACC,
                        log=log, mode="sensitivity", parent=parent).record["run_id"]
    with pytest.raises(ValueError, match="research run"):
        deflated_sharpe_for_run(sens, log)


def test_committed_log_is_a_prefix_of_the_working_log():
    """The real log in git must only ever grow: HEAD's version is a prefix of the working file."""
    rel = "logs/backtests/variants.jsonl"
    head = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=ROOT, capture_output=True)
    if head.returncode != 0:
        pytest.skip("variant log not committed yet")
    working = (ROOT / rel).read_bytes().replace(b"\r\n", b"\n")
    assert working.startswith(head.stdout.replace(b"\r\n", b"\n"))
    for line in working.decode("utf-8").splitlines():
        if line.strip():
            json.loads(line)


def test_tests_cannot_write_the_real_log():
    from src.backtest.variants import real_paths
    real_log = next(p for p in real_paths() if p.name == "variants.jsonl")
    with pytest.raises(RuntimeError, match="refusing to write the real log"):
        run(VariantLog(real_log, real_log.parent / "unused"))


def test_tests_cannot_write_the_real_lockbox_ledger():
    from src.backtest.lockbox import record_opening
    from src.backtest.variants import real_paths
    real = next(p for p in real_paths() if p.name == "lockbox.jsonl")
    with pytest.raises(RuntimeError, match="refusing"):
        record_opening(REG, real, {}, "2026-01-01T00:00:00-05:00")


def test_git_state_parses_first_porcelain_line(monkeypatch):
    import src.backtest.variants as v

    class P:
        def __init__(self, out):
            self.stdout = out

    outs = iter(["abc123\n", " M logs/backtests/variants.jsonl\n?? reports/backtests/\n M src/x.py\n"])
    monkeypatch.setattr(v.subprocess, "run", lambda *a, **k: P(next(outs)))
    st = v.git_state()
    assert st["code_commit"] == "abc123"
    assert st["dirty_paths"] == ["src/x.py"] and st["dirty"] is True
