"""Append-only decision log (IPS Section 10; docs/phase4-design.md, Section 6).

logs/decisions/YYYY-MM.jsonl, committed daily. One entry per proposed order and one per "no
trade" decision. Each entry records the IPS Section 10 fields: timestamp, data inputs and their
as-of times, the signal, the rule applied, the order sent, the fill received, and any limit that
blocked or changed the trade. Amounts are fractions of NAV only (no dollars, no share counts).
"""

import json
from pathlib import Path

import pandas as pd

from src.backtest.variants import refuse_real_paths_under_pytest
from src.config import ROOT, risk_config
from src.execution.planner import Plan

SENT_BUILD = "not sent: BUILD stage, shadow only"


def log_path(date: str, ledger: str, root: Path | None = None) -> Path:
    base = root or ROOT / risk_config()["paths"]["decisions"]
    sub = "" if ledger == "production" else ledger
    return base / sub / f"{date[:7]}.jsonl"


def entries_for_plan(plan: Plan, run: str) -> list[dict]:
    common = {"ts": plan.created_at, "date": plan.date, "ledger": plan.ledger, "run": run,
              "inputs": plan.inputs, "breaker": plan.breaker, "signal": {"targets_pct_nav": plan.targets},
              "fingerprints": plan.fingerprints}
    out = []
    for o in plan.orders:
        failed = [{"rule": c.rule, "value": c.value if not isinstance(c.value, tuple) else "quote",
                   "threshold": c.threshold} for c in o.checks if not c.passed]
        out.append({**common, "kind": "order", "rule": _rule(o.sleeve),
                    "order": {"id": o.id, "sleeve": o.sleeve, "symbol": o.symbol, "side": o.side,
                              "pct_nav": o.pct_nav, "type": o.kind, "order_type": o.order_type},
                    "status": o.status, "sent": SENT_BUILD, "fill": None, "blocked_or_changed_by": failed})
    for s in plan.skipped:
        out.append({**common, "kind": "skipped", "rule": "order minimum / settled cash", "skipped": s,
                    "sent": "nothing to send", "fill": None, "blocked_or_changed_by": [{"rule": s["reason"]}]})
    if not plan.orders:
        out.append({**common, "kind": "no trade", "rule": "targets already met or nothing allowed",
                    "sent": "nothing to send", "fill": None, "blocked_or_changed_by": plan.breaker["reasons"],
                    "flags": plan.flags})
    elif plan.flags:
        out.append({**common, "kind": "flags", "flags": plan.flags})
    return out


def _rule(sleeve: str) -> str:
    return {"cash": "IPS Section 6: remainder in the Treasury bill ETF",
            "D": "IPS Section 5: owner-directed (Sleeve D)",
            "A": "Sleeve A pre-registered rule", "B": "Sleeve B pre-registered rule"}.get(sleeve, sleeve)


def append(entries: list[dict], path: Path) -> None:
    refuse_real_paths_under_pytest(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:                 # append only
        for e in entries:
            f.write(json.dumps(e, sort_keys=True, default=str) + "\n")


def log_fill(order_id: str, ledger: str, date: str, fill: dict, path: Path) -> None:
    """Shadow fill (step 4): a separate entry referencing the order, written at decision time."""
    append([{"ts": pd.Timestamp.now(tz="America/New_York").isoformat(), "date": date, "ledger": ledger,
             "kind": "shadow fill", "order_id": order_id, "sent": SENT_BUILD, "fill": fill}], path)
