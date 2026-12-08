"""Unrecorded bank transfers block trading (owner decision 2026-11-18).

If the owner moves money in or out and forgets to record it as a cash flow, a deposit could hide a
real drawdown, and a withdrawal could look like one. So each morning the agent reads the account's
bank transfers (read-only `get_banking_transactions`), and every live transfer since the system
started must match a recorded cash flow: same direction, same amount (to the cent), dates within
`transfer_match_days`. Any unmatched transfer means no orders that day until the owner records it.

Problem messages carry the date and direction only, never the amount: they go into the committed
decision log.
"""

import pandas as pd

from src.config import risk_config


def check_transfers(transfers: list[dict] | None, flows: pd.Series, since) -> list[str]:
    if transfers is None:
        return ["bank transfers were not checked (snapshot has no bank_transfers field): no orders until they are"]
    cfg = risk_config()["cash_flows"]
    tol = pd.Timedelta(days=int(cfg["transfer_match_days"]))
    ignore = {s.lower() for s in cfg["ignore_transfer_states"]}
    since = pd.Timestamp(since).normalize()
    available = [(pd.Timestamp(d).normalize(), float(a)) for d, a in flows.items()]
    problems = []
    for t in sorted(transfers, key=lambda x: str(x.get("date"))):
        try:
            d = pd.Timestamp(t["date"]).normalize()
            d = d.tz_localize(None) if d.tzinfo else d
            amt = abs(float(t["amount"]))
            direction = str(t["direction"]).lower()
        except (KeyError, ValueError, TypeError):
            problems.append("a bank transfer record is missing its date, amount or direction")
            continue
        if str(t.get("state", "")).lower() in ignore or d < since:
            continue
        if direction not in ("deposit", "withdrawal"):
            problems.append(f"bank transfer dated {d.date()} has unknown direction")
            continue
        signed = amt if direction == "deposit" else -amt
        match = next((i for i, (fd, fa) in enumerate(available) if abs(fa - signed) < 0.005 and abs(fd - d) <= tol), None)
        if match is None:
            problems.append(f"unrecorded {direction} dated {d.date()}: record it with "
                            "`python -m src.portfolio.owner cash-flow` (live session); no orders until then")
        else:
            available.pop(match)                 # each recorded flow matches at most one transfer
    return problems
