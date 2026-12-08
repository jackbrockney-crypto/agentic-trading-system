"""Variant log (docs/backtest-design.md, Section 9; IPS Section 7: "Log every parameter
variant tried").

Every research, sensitivity and lockbox run appends one JSON line to
logs/backtests/variants.jsonl (committed, append-only). Daily return series go to
data/backtests/<run_id>.csv (gitignored: a strategy holding SPY HAS SPY's returns, so
committing them would redistribute licensed data). They are reproducible from the logged
commit and settings.

What counts as a trial (owner-approved):
- Research-mode runs only. Grid points inside one walk-forward are not separate trials
  (the out-of-sample result already pays for that selection). Sensitivity runs are not trials.
- A trial is a distinct (configuration, result) pair: trial_key hashes the configuration AND
  the returns. An identical rerun adds nothing; a bug-fix rerun produces different returns and
  so counts as a new trial, while the buggy run still counts too (owner-approved).
- Trials are counted per family. engine_validation never deflates a real strategy.
"""

import hashlib
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import numpy as np
import pandas as pd

from src.analytics.metrics import excess_moments, turnover
from src.config import backtest_config

ROOT = Path(__file__).resolve().parents[2]
EXCLUDE_FROM_DIRTY = ("logs/", "data/", "reports/")
MODES = ("research", "sensitivity", "lockbox")


def default_log_path() -> Path:
    return ROOT / backtest_config()["variant_log"]


def default_returns_dir() -> Path:
    return ROOT / backtest_config()["variant_returns_dir"]


def real_paths() -> set[Path]:
    """The real, committed log locations, read straight from config (never patched)."""
    from src.config import risk_config
    cfg = backtest_config()
    paths = {(ROOT / cfg[k]).resolve() for k in ("variant_log", "variant_returns_dir", "lockbox_ledger")}
    paths |= {(ROOT / v).resolve() for v in risk_config()["events"].values()}
    rc = risk_config()
    paths |= {(ROOT / rc["cash_flows"][k]).resolve() for k in ("committed_log", "private_log")}
    paths |= {(ROOT / rc["nav_history"]).resolve(), (ROOT / rc["lock_file"]).resolve()}
    return paths


def real_dirs() -> set[Path]:
    """Real output directories (Phase 4): nothing under them may be written from a test."""
    from src.config import risk_config
    return {(ROOT / v).resolve() for v in risk_config()["paths"].values()}


def refuse_real_paths_under_pytest(*paths: Path) -> None:
    """Layer 2 of test isolation: tests may never write to the real logs or output folders."""
    if "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ:
        real, dirs = real_paths(), real_dirs()
        for p in paths:
            rp = Path(p).resolve()
            if rp in real or rp in dirs or any(d in rp.parents for d in dirs):
                raise RuntimeError(f"refusing to write the real log {Path(p).name} from a test")


def returns_sha256(r: pd.Series) -> str:
    h = hashlib.sha256()
    h.update("|".join(r.index.strftime("%Y-%m-%d")).encode())
    h.update(np.round(r.to_numpy(dtype=float), 12).tobytes())
    return h.hexdigest()


def config_sha256(config: dict) -> str:
    return hashlib.sha256(json.dumps(config, sort_keys=True, default=str).encode()).hexdigest()


def git_state(root: Path = ROOT) -> dict:
    def run(*a):
        return subprocess.run(["git", *a], cwd=root, capture_output=True, text=True).stdout
    commit = run("rev-parse", "HEAD").strip() or None
    # porcelain lines are 'XY path'; never strip the whole output, or the first line's leading
    # space is lost and its path is mangled (bug found 2026-11-18)
    changed = [line[3:] for line in run("status", "--porcelain").splitlines() if len(line) > 3]
    changed = [p for p in changed if not p.replace("\\", "/").startswith(EXCLUDE_FROM_DIRTY)]
    return {"code_commit": commit, "dirty": bool(changed), "dirty_paths": sorted(changed)[:20]}


def prereg_commit(source: str, root: Path = ROOT) -> str | None:
    if source in ("config", "test") or not Path(source).exists():
        return None
    rel = str(Path(source).resolve().relative_to(root.resolve())).replace("\\", "/")
    out = subprocess.run(["git", "log", "-1", "--format=%H", "--", rel], cwd=root, capture_output=True,
                         text=True).stdout.strip()
    return out or None


class VariantLog:
    def __init__(self, path: Path | None = None, returns_dir: Path | None = None):
        self.path = Path(path) if path else default_log_path()
        self.returns_dir = Path(returns_dir) if returns_dir else default_returns_dir()

    # --- reading ----------------------------------------------------------------------------

    def records(self, family: str | None = None) -> list[dict]:
        if not self.path.exists():
            return []
        recs = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return [r for r in recs if family is None or r["family"] == family]

    def get(self, run_id: str) -> dict:
        for r in self.records():
            if r["run_id"] == run_id:
                return r
        raise KeyError(f"no run {run_id} in {self.path.name}")

    def trials(self, family: str) -> list[dict]:
        """One record per distinct trial_key among research runs of this family, oldest first."""
        seen, out = set(), []
        for r in self.records(family):
            if r["mode"] == "research" and r["trial_key"] not in seen:
                seen.add(r["trial_key"])
                out.append(r)
        return out

    def returns(self, run_id: str) -> pd.Series:
        f = self.returns_dir / f"{run_id}.csv"
        if not f.exists():
            raise FileNotFoundError(f"returns for {run_id} not saved locally; rerun from the logged commit")
        s = pd.read_csv(f, index_col=0, parse_dates=True).iloc[:, 0]
        return s.rename(run_id)

    # --- writing ----------------------------------------------------------------------------

    def log_run(self, *, strategy_id: str, family: str, mode: str, prereg_source: str, config: dict,
                returns: pd.Series, rf: pd.Series, trades: pd.DataFrame, nav: pd.Series, gross_returns=None,
                parent: str | None = None, invalidates: str | None = None, reason: str | None = None,
                timestamp: str, git: dict | None = None) -> dict:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        if mode == "sensitivity":
            if not parent:
                raise ValueError("a sensitivity run must name its parent research run")
            p = self.get(parent)
            if p["strategy_id"] != strategy_id or p["mode"] != "research":
                raise ValueError("sensitivity parent must be a research run of the same strategy")
        if invalidates:
            if not reason or not reason.strip():
                raise ValueError("invalidating a run requires a written reason")
            if self.get(invalidates)["strategy_id"] != strategy_id:
                raise ValueError("can only invalidate a run of the same strategy")
        sr, skew, kurt, n = excess_moments(returns, rf.reindex(returns.index).rename("rf"))
        rsha = returns_sha256(returns)
        csha = config_sha256({"strategy_id": strategy_id, "family": family, **config})
        rec = {
            "run_id": uuid.uuid4().hex,
            "timestamp": timestamp,
            "strategy_id": strategy_id,
            "family": family,
            "mode": mode,
            "prereg": {"source": prereg_source, "commit": prereg_commit(prereg_source)},
            **(git if git is not None else git_state()),
            "config": config,
            "config_sha256": csha,
            "returns_sha256": rsha,
            "trial_key": hashlib.sha256((csha + rsha).encode()).hexdigest(),
            "stats": {
                "n_obs": n, "sr_per_period": sr, "sr_annual": sr * np.sqrt(252), "skew": skew, "kurtosis": kurt,
                "total_return": float((1 + returns).prod() - 1),
                "gross_total_return": float((1 + gross_returns).prod() - 1) if gross_returns is not None else None,
                "turnover_annual": turnover(trades, nav, 252),
                "start": str(returns.index[0].date()), "end": str(returns.index[-1].date()),
            },
            "parent": parent,
            "invalidates": invalidates,
            "reason": reason,
        }
        refuse_real_paths_under_pytest(self.path, self.returns_dir)
        self.returns_dir.mkdir(parents=True, exist_ok=True)
        returns.rename("ret").to_csv(self.returns_dir / f"{rec['run_id']}.csv")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:       # append only, never rewritten
            f.write(json.dumps(rec, sort_keys=True, default=str) + "\n")
        return rec
