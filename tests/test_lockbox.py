"""Lockbox enforcement and the IPS Section 7 lockbox pass rule."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.analytics.metrics import sharpe_se_from_moments, sharpe_with_se
from src.backtest.engine import AccountSettings
from src.backtest.lockbox import (LockboxError, Registration, authorize_lockbox, engine_validation_registration,
                                  evaluate_lockbox, guard_research, load_registration, lockbox_opened)
from src.backtest.research import run_lockbox, run_research
from src.backtest.strategies.ma_filter import MovingAverageFilter
from tests.backtest_helpers import random_md

ACC = AccountSettings(nav0=500, settlement_lag=1, min_order=1.0)


class StubGit:
    def __init__(self, clean=(), first=None):
        self.clean = {Path(p).name for p in clean}
        self.first = first or {}

    def is_committed_clean(self, path):
        return Path(path).name in self.clean

    def first_commit_date(self, path):
        d = self.first.get(Path(path).name)
        return pd.Timestamp(d) if d else None


def write_prereg(tmp_path, registered="2025-06-01", family="sleeve_a", sid="sleeve_a_trend"):
    d = tmp_path / sid
    d.mkdir(parents=True, exist_ok=True)
    p = d / "prereg.md"
    p.write_text(f"---\nstrategy_id: {sid}\nfamily: {family}\nregistered: {registered}\n---\n\n# Hypothesis\n",
                 encoding="utf-8")
    return p


# --- boundary --------------------------------------------------------------------------------

def test_engine_validation_boundary_matches_design_note():
    reg = engine_validation_registration("ma200_spy")
    assert reg.lockbox_start == pd.Timestamp("2023-11-18")
    assert reg.research_end == pd.Timestamp("2023-11-17")


def test_boundary_is_three_years_from_limits():
    reg = Registration("x", "sleeve_a", pd.Timestamp("2027-03-15"), "test")
    assert reg.lockbox_start == pd.Timestamp("2024-03-15")


MD = random_md(n=1300, seed=2, start="2020-01-01")     # runs to early 2025
REG = Registration("toy", "sleeve_a", pd.Timestamp("2026-01-15"), "test")   # lockbox from 2023-01-15


def test_guard_refuses_research_into_lockbox():
    with pytest.raises(LockboxError, match="research must end by 2023-01-14"):
        guard_research(REG, MD, "2020-01-01", "2023-06-30")


def test_guard_truncates_data_so_lockbox_is_absent():
    md_r = guard_research(REG, MD, "2020-01-01", "2022-12-30")
    assert md_r.calendar.max() <= REG.research_end
    assert md_r.rf.index.max() <= REG.research_end


def test_run_research_defaults_to_research_end():
    res = run_research(MD, REG, lambda p: MovingAverageFilter("SPY", p["window"]), [{"window": 50}],
                       start="2020-01-01", account=ACC)
    assert res.oos.nav.index.max() <= REG.research_end


# --- pre-registration --------------------------------------------------------------------------

def test_prereg_must_be_committed(tmp_path):
    p = write_prereg(tmp_path)
    with pytest.raises(LockboxError, match="committed"):
        load_registration(p, git=StubGit())


def test_prereg_cannot_be_post_dated(tmp_path):
    p = write_prereg(tmp_path, registered="2025-06-10")
    with pytest.raises(LockboxError, match="later than the file's first commit"):
        load_registration(p, git=StubGit(clean=[p], first={p.name: "2025-06-01"}))


def test_prereg_loads_when_committed(tmp_path):
    p = write_prereg(tmp_path, registered="2025-06-01")
    reg = load_registration(p, git=StubGit(clean=[p], first={p.name: "2025-06-01"}))
    assert reg.strategy_id == "sleeve_a_trend" and reg.lockbox_start == pd.Timestamp("2022-06-01")


def test_prereg_missing_fields(tmp_path):
    p = tmp_path / "bad.md"
    p.write_text("---\nstrategy_id: x\n---\n", encoding="utf-8")
    with pytest.raises(LockboxError, match="missing"):
        load_registration(p, git=StubGit(clean=[p], first={p.name: "2025-01-01"}))


def test_engine_validation_cannot_be_preregistered(tmp_path):
    p = write_prereg(tmp_path, family="engine_validation")
    with pytest.raises(LockboxError, match="not pre-registered"):
        load_registration(p, git=StubGit(clean=[p], first={p.name: "2026-01-01"}))


# --- lockbox opening ---------------------------------------------------------------------------

def test_engine_validation_lockbox_never_opens(tmp_path):
    with pytest.raises(LockboxError, match="never opened"):
        authorize_lockbox(engine_validation_registration("ma200_spy"), tmp_path / "l.jsonl", git=StubGit())


def test_lockbox_needs_committed_owner_approval(tmp_path):
    reg = Registration("toy", "sleeve_a", pd.Timestamp("2026-01-15"), "test")
    (tmp_path / "toy").mkdir()
    appr = tmp_path / "toy" / "lockbox_approval.md"
    with pytest.raises(LockboxError, match="owner-committed"):
        authorize_lockbox(reg, tmp_path / "l.jsonl", git=StubGit(), prereg_dir=tmp_path)
    appr.write_text("Approved.", encoding="utf-8")
    with pytest.raises(LockboxError, match="owner-committed"):       # exists but uncommitted
        authorize_lockbox(reg, tmp_path / "l.jsonl", git=StubGit(), prereg_dir=tmp_path)
    assert authorize_lockbox(reg, tmp_path / "l.jsonl", git=StubGit(clean=[appr]), prereg_dir=tmp_path) == appr


class Exploding:
    name, universe = "exploding", ["SPY"]

    def decide(self, view):
        raise RuntimeError("crash mid-run")


def test_opening_is_recorded_before_running_and_only_once(tmp_path):
    md = random_md(n=1500, seed=4, start="2020-01-01")
    reg = Registration("toy", "sleeve_a", md.calendar[-10].normalize(), "test")
    (tmp_path / "toy").mkdir()
    appr = tmp_path / "toy" / "lockbox_approval.md"
    appr.write_text("Approved.", encoding="utf-8")
    ledger = tmp_path / "lockbox.jsonl"
    git = StubGit(clean=[appr])
    with pytest.raises(RuntimeError, match="crash"):
        run_lockbox(md, reg, lambda p: Exploding(), {}, wf_sharpe=0.5, account=ACC, git=git, ledger=ledger,
                    prereg_dir=tmp_path)
    assert lockbox_opened("toy", ledger)                              # the crash still used the one opening
    entry = json.loads(ledger.read_text(encoding="utf-8").splitlines()[0])
    assert entry["lockbox_start"] == str(reg.lockbox_start.date())
    with pytest.raises(LockboxError, match="already opened"):
        run_lockbox(md, reg, lambda p: MovingAverageFilter("SPY", 50), {}, wf_sharpe=0.5, account=ACC,
                    git=git, ledger=ledger, prereg_dir=tmp_path)


def test_lockbox_run_covers_exactly_the_lockbox_window(tmp_path):
    md = random_md(n=1500, seed=4, start="2020-01-01")
    reg = Registration("toy2", "sleeve_a", md.calendar[-10].normalize(), "test")
    (tmp_path / "toy2").mkdir()
    appr = tmp_path / "toy2" / "lockbox_approval.md"
    appr.write_text("Approved.", encoding="utf-8")
    res, verdict = run_lockbox(md, reg, lambda p: MovingAverageFilter("SPY", 50), {"window": 50}, wf_sharpe=0.5,
                               account=ACC, git=StubGit(clean=[appr]), ledger=tmp_path / "l.jsonl",
                               prereg_dir=tmp_path)
    assert res.nav.index[0] == md.calendar[md.calendar.searchsorted(reg.lockbox_start)]
    assert res.nav.index[-1] <= reg.registered
    assert isinstance(verdict.passed, bool)


# --- standard error and pass rule ------------------------------------------------------------

def test_sharpe_se_from_moments_hand_values():
    # normal returns (skew 0, kurtosis 3), SR 0.1, n 101: sqrt((1 + 0.1^2 / 2) / 100) = 0.100250
    assert sharpe_se_from_moments(0.1, 0.0, 3.0, 101) == pytest.approx(0.1002497, abs=1e-7)
    # skew -1, kurtosis 6: sqrt((1 + 0.1 + 5/4 x 0.01) / 100) = sqrt(0.011125) = 0.105475
    assert sharpe_se_from_moments(0.1, -1.0, 6.0, 101) == pytest.approx(0.1054751, abs=1e-7)


def test_sharpe_with_se_two_point_distribution():
    # r = [2%, 0, 2%, 0], rf 0: mean 0.01, sample sd sqrt(4e-4 / 3) = 0.011547 -> SR 0.866025.
    # Two equally likely values: skew 0, raw kurtosis 1, so (k - 1) / 4 = 0 and
    # SE = sqrt(1 / (4 - 1)) = 0.577350 (ppy = 1)
    idx = pd.bdate_range("2024-01-01", periods=4)
    sr, se = sharpe_with_se(pd.Series([0.02, 0, 0.02, 0], idx), pd.Series(0.0, idx), ppy=1)
    assert sr == pytest.approx(0.866025, abs=1e-6) and se == pytest.approx(0.577350, abs=1e-6)


IDX = pd.bdate_range("2024-01-01", periods=4)
R = pd.Series([0.02, 0, 0.02, 0], IDX)          # SR 0.866025, SE 0.577350 at ppy = 1
RF = pd.Series(0.0, IDX)
SR, SE = 0.866025, 0.577350


def test_passes_within_two_se_below():
    v = evaluate_lockbox(R, RF, wf_sharpe=SR + 1.99 * SE, ppy=1)
    assert v.passed and not v.needs_owner_review and v.se_below_wf == pytest.approx(1.99, abs=1e-4)


def test_fails_more_than_two_se_below():
    v = evaluate_lockbox(R, RF, wf_sharpe=SR + 2.01 * SE, ppy=1)
    assert not v.passed and "below the walk-forward" in v.reasons[0]


def test_far_above_is_not_a_failure_but_needs_review():
    v = evaluate_lockbox(R, RF, wf_sharpe=SR - 2.01 * SE, ppy=1)
    assert v.passed and v.needs_owner_review


def test_non_positive_sharpe_fails():
    r = pd.Series([-0.02, 0, -0.02, 0.001], IDX)
    v = evaluate_lockbox(r, RF, wf_sharpe=-0.5, ppy=1)
    assert not v.passed and any("not above 0" in x for x in v.reasons)


def test_sleeve_breaker_at_25_percent():
    # -10%, -10%, -10%: drawdown 1 - 0.9^3 = 27.1% >= 25% -> tripped (also Sharpe < 0)
    r = pd.Series([0.05, -0.10, -0.10, -0.10], IDX)
    v = evaluate_lockbox(r, RF, wf_sharpe=0.0, ppy=1)
    assert v.breaker_tripped and v.breaker == "sleeve 25%"


def test_portfolio_level_uses_nav_breakers():
    # one 12% drop: under the sleeve's 25% but past the 10% NAV pause
    r = pd.Series([0.05, -0.12, 0.10, 0.08], IDX)
    assert not evaluate_lockbox(r, RF, 0.5, level="sleeve", ppy=1).breaker_tripped
    assert evaluate_lockbox(r, RF, 0.5, level="portfolio", ppy=1).breaker_tripped
