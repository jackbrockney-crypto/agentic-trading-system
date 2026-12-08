"""Trade Memos (IPS Section 10; docs/phase4-design.md, Section 6).

One memo per proposed order, required before every live order and written for every shadow order
too, in the five IPS parts: what and how much; the rule that triggered it; the evidence, with
sources; the risk (what would make it wrong); the exit plan. Percentages of NAV only: no dollars,
share counts or prices. logs/memos/YYYY-MM-DD-<order id>.md (committed).
"""

from pathlib import Path

from src.backtest.variants import refuse_real_paths_under_pytest
from src.config import ROOT, risk_config
from src.execution.planner import Plan, PlannedOrder

RISK = {
    "cash": "Very low: the Treasury bill ETF tracks short-dated T-bills. Risks: a small tracking gap to "
            "T-bills, and the fund's expense ratio.",
    "D": "Owner-directed: the owner's own thesis. The system checks only IPS limits, not the idea.",
    "A": "The trend signal reverses (whipsaw), or the sleeve's research edge doesn't hold out of sample.",
    "B": "The earnings surprise is reversed by later news, or the drift doesn't appear.",
}
EXIT = {
    "cash": "Sold only when capital is needed by a promoted sleeve, by a Sleeve D instruction, or never.",
    "D": "As the owner directs.",
    "A": "The next monthly rebalance re-evaluates the trend; sold if it turns negative.",
    "B": "Held up to 60 trading days, or exited on a thesis-breaking verified event.",
}


def render(o: PlannedOrder, plan: Plan) -> str:
    passed = [c for c in o.checks if c.passed]
    failed = [c for c in o.checks if not c.passed]
    spread = next((c.value for c in o.checks if c.key == "positions.fractional_max_spread"), None)
    evidence = [
        f"- Current weight {plan.current.get(o.symbol, 0.0):.2%} of NAV; target {plan.targets.get(o.symbol, 0.0):.2%} "
        f"(plan `{plan.date}`, ledger `{plan.ledger}`).",
        f"- Breaker state: `{plan.breaker['allowed']}`; drawdown from peak {plan.breaker['drawdown_pct']:.2f}%.",
        f"- Live quote from Robinhood (read-only MCP) at the plan time; "
        + (f"bid-ask spread {spread:.3%} of the midpoint." if isinstance(spread, float) else "spread not applicable."),
        f"- Checks passed: {len(passed)} of {len(o.checks)}"
        + ("." if not failed else "; failed: " + "; ".join(c.rule for c in failed) + "."),
        f"- Inputs and as-of times: {', '.join(f'{k} {v}' for k, v in plan.inputs.items()) or 'see plan file'}.",
    ]
    return "\n".join([
        f"# Trade Memo {o.id}",
        "",
        f"**Status: {o.status}.** BUILD stage: shadow only, never sent to Robinhood.",
        "",
        "## 1. What is being traded, and how much",
        f"{o.side.capitalize()} {o.symbol}, {o.pct_nav:.2%} of NAV, as a {o.kind} {o.order_type} order (sleeve {o.sleeve}).",
        "",
        "## 2. The rule that triggered it",
        {"cash": "IPS Section 6: capital no promoted sleeve claims is held in the Treasury bill ETF "
                 "(cash proxy, IPS Section 2).",
         "D": "IPS Section 5: owner-directed instruction, confirmed back before planning.",
         "A": "Sleeve A pre-registered rule (preregistration/).",
         "B": "Sleeve B pre-registered rule (preregistration/)."}.get(o.sleeve, o.sleeve),
        "",
        "## 3. The evidence",
        *evidence,
        "",
        "## 4. The risk: what would make this wrong",
        RISK.get(o.sleeve, "See the sleeve's pre-registration."),
        "",
        "## 5. The exit plan",
        EXIT.get(o.sleeve, "See the sleeve's pre-registration."),
        "",
    ])


def write_memos(plan: Plan, root: Path | None = None) -> list[Path]:
    base = root or ROOT / risk_config()["paths"]["memos"]
    out = []
    for o in plan.orders:
        p = base / f"{o.id}.md"
        refuse_real_paths_under_pytest(p)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(render(o, plan), encoding="utf-8")
        out.append(p)
    return out
