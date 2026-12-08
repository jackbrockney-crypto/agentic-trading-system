"""Lockbox enforcement (IPS Section 7; docs/backtest-design.md, Section 8).

- Each strategy's lockbox is the 3 years before its pre-registration date, fixed at
  registration. Research may only use data BEFORE the lockbox starts. Research runs get a
  truncated copy of the market data, so lockbox data is physically absent, not merely
  off-limits.
- A pre-registration must be committed to git, with no uncommitted edits, before any
  backtest (IPS Section 7, stage 1). Its `registered` date may not be later than the date the
  file was first committed, so a lockbox can't be moved forward by post-dating.
- A lockbox run needs an owner-committed `preregistration/<id>/lockbox_approval.md`. It is
  recorded in an append-only ledger BEFORE it runs, and a second opening is refused.
- Engine validation is never pre-registered, and its lockbox is never opened.
"""

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import yaml

from src.analytics.metrics import max_drawdown, sharpe_with_se
from src.backtest.data import MarketData
from src.config import backtest_config, limits

ROOT = Path(__file__).resolve().parents[2]
PREREG_DIR = ROOT / "preregistration"
ENGINE_VALIDATION = "engine_validation"


class LockboxError(RuntimeError):
    """A run would touch lockbox data, or a lockbox rule was not met."""


class GitInfo:
    """Read-only git queries (injectable so tests can stub them)."""

    def __init__(self, root: Path = ROOT):
        self.root = root

    def _git(self, *args) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True)

    def is_committed_clean(self, path: Path) -> bool:
        rel = str(Path(path).resolve().relative_to(self.root.resolve())).replace("\\", "/")
        tracked = self._git("ls-files", "--error-unmatch", rel).returncode == 0
        clean = self._git("status", "--porcelain", "--", rel).stdout.strip() == ""
        return tracked and clean

    def first_commit_date(self, path: Path) -> pd.Timestamp | None:
        rel = str(Path(path).resolve().relative_to(self.root.resolve())).replace("\\", "/")
        out = self._git("log", "--diff-filter=A", "--follow", "--format=%cI", "--", rel).stdout.split()
        if not out:
            return None
        return pd.Timestamp(out[-1]).tz_convert("America/New_York").tz_localize(None).normalize()


@dataclass(frozen=True)
class Registration:
    strategy_id: str
    family: str
    registered: pd.Timestamp
    source: str                      # pre-registration file, or "config" for engine validation

    @property
    def lockbox_start(self) -> pd.Timestamp:
        return self.registered - pd.DateOffset(years=int(limits()["lifecycle.lockbox_years"]))

    @property
    def research_end(self) -> pd.Timestamp:
        """Last date research may use."""
        return self.lockbox_start - pd.Timedelta(days=1)


def engine_validation_registration(strategy_id: str) -> Registration:
    reg = pd.Timestamp(backtest_config()["engine_validation"]["registered"])
    return Registration(strategy_id, ENGINE_VALIDATION, reg, "config")


def _front_matter(text: str) -> dict:
    if not text.startswith("---"):
        raise LockboxError("pre-registration must start with a YAML front-matter block")
    try:
        _, fm, _ = text.split("---", 2)
    except ValueError as exc:
        raise LockboxError("unterminated front-matter block") from exc
    return yaml.safe_load(fm) or {}


def load_registration(path: Path, git: GitInfo | None = None) -> Registration:
    git = git or GitInfo()
    path = Path(path)
    meta = _front_matter(path.read_text(encoding="utf-8"))
    missing = {"strategy_id", "family", "registered"} - set(meta)
    if missing:
        raise LockboxError(f"{path.name}: front matter missing {sorted(missing)}")
    if meta["family"] == ENGINE_VALIDATION:
        raise LockboxError("engine_validation is not pre-registered; use engine_validation_registration()")
    reg = Registration(str(meta["strategy_id"]), str(meta["family"]), pd.Timestamp(meta["registered"]), str(path))
    if not git.is_committed_clean(path):
        raise LockboxError(f"{path.name} must be committed with no uncommitted edits before any backtest "
                           "(IPS Section 7, stage 1)")
    first = git.first_commit_date(path)
    if first is None or reg.registered > first:
        raise LockboxError(f"{path.name}: registered date {reg.registered.date()} is later than the file's "
                           f"first commit ({first.date() if first is not None else 'none'})")
    return reg


def guard_research(reg: Registration, md: MarketData, start, end) -> MarketData:
    """Refuse research windows that reach the lockbox; return data truncated before it."""
    end = pd.Timestamp(end)
    if end > reg.research_end:
        raise LockboxError(f"{reg.strategy_id}: research must end by {reg.research_end.date()} "
                           f"(lockbox starts {reg.lockbox_start.date()}); requested {end.date()}")
    if pd.Timestamp(start) >= end:
        raise LockboxError("research window is empty")
    return md.truncate(reg.research_end)


# --- lockbox opening ------------------------------------------------------------------------

def ledger_path() -> Path:
    return ROOT / backtest_config()["lockbox_ledger"]


def lockbox_opened(strategy_id: str, ledger: Path) -> bool:
    if not ledger.exists():
        return False
    return any(json.loads(line).get("strategy_id") == strategy_id
               for line in ledger.read_text(encoding="utf-8").splitlines() if line.strip())


def authorize_lockbox(reg: Registration, ledger: Path, git: GitInfo | None = None,
                      prereg_dir: Path = PREREG_DIR) -> Path:
    git = git or GitInfo()
    if reg.family == ENGINE_VALIDATION:
        raise LockboxError("the engine-validation lockbox is never opened")
    approval = prereg_dir / reg.strategy_id / "lockbox_approval.md"
    if not approval.exists() or not git.is_committed_clean(approval):
        raise LockboxError(f"lockbox for {reg.strategy_id} needs an owner-committed {approval.name}")
    if lockbox_opened(reg.strategy_id, ledger):
        raise LockboxError(f"lockbox for {reg.strategy_id} was already opened; IPS Section 7 allows one run")
    return approval


def record_opening(reg: Registration, ledger: Path, params: dict, timestamp: str) -> None:
    """Append BEFORE running, so a crash mid-run still counts as the one opening."""
    from src.backtest.variants import refuse_real_paths_under_pytest
    refuse_real_paths_under_pytest(ledger)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    entry = {"timestamp": timestamp, "strategy_id": reg.strategy_id, "family": reg.family,
             "registered": str(reg.registered.date()), "lockbox_start": str(reg.lockbox_start.date()),
             "params": params}
    with ledger.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")


# --- pass rule --------------------------------------------------------------------------------

@dataclass
class LockboxVerdict:
    sharpe: float              # annualized, net of costs
    se: float                  # annualized, fat-tail adjusted
    wf_sharpe: float
    se_below_wf: float         # (walk-forward - lockbox) / se
    max_drawdown: float
    breaker: str
    breaker_tripped: bool
    passed: bool
    needs_owner_review: bool   # more than 2 SE above the walk-forward Sharpe
    reasons: list[str]


def evaluate_lockbox(returns: pd.Series, rf: pd.Series, wf_sharpe: float, level: str = "sleeve",
                     ppy: int = 252) -> LockboxVerdict:
    """IPS Section 7 lockbox pass rule. `level` picks the breaker: a lone sleeve is held to
    the sleeve breaker (25%); a whole portfolio to the NAV breakers (10% pause, 20% shutdown)."""
    lim = limits()
    sr, se = sharpe_with_se(returns, rf, ppy)
    dd = max_drawdown(returns).max_drawdown
    if level == "sleeve":
        breaker, tripped = "sleeve 25%", lim.holds("breakers.sleeve_drawdown_freeze", dd)
    elif level == "portfolio":
        breaker = "NAV 10% pause / 20% shutdown"
        tripped = lim.holds("breakers.drawdown_pause", dd) or lim.holds("breakers.drawdown_shutdown", dd)
    else:
        raise ValueError("level must be 'sleeve' or 'portfolio'")
    below = (wf_sharpe - sr) / se
    above = (sr - wf_sharpe) / se
    reasons = []
    if not lim.holds("lifecycle.lockbox_min_sharpe", sr):
        reasons.append(f"Sharpe {sr:.2f} is not above 0")
    if tripped:
        reasons.append(f"drawdown {dd:.1%} tripped the {breaker} breaker")
    if not lim.holds("lifecycle.lockbox_max_se_below_wf", below):
        reasons.append(f"Sharpe is {below:.2f} standard errors below the walk-forward Sharpe (limit 2)")
    review = lim.holds("lifecycle.lockbox_review_se_above_wf", above)
    return LockboxVerdict(sr, se, wf_sharpe, below, dd, breaker, tripped, not reasons, review, reasons)
