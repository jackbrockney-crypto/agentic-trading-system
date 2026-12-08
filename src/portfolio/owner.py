"""Owner actions, live session only (docs/phase4-design.md, Sections 3.1 and 7).

    .venv\\Scripts\\python.exe -m src.portfolio.owner review
    .venv\\Scripts\\python.exe -m src.portfolio.owner halt | resume
    .venv\\Scripts\\python.exe -m src.portfolio.owner clear-pause | clear-shutdown --ips-version 3.2
    .venv\\Scripts\\python.exe -m src.portfolio.owner clear-sleeve --sleeve A
    .venv\\Scripts\\python.exe -m src.portfolio.owner cash-flow --amount 200 --date 2026-11-20

Every command writes an owner-only event and is refused when the headless flag is set. This module
is deliberately NOT on the scheduled run's allowed-tools list, so a headless run can't even call it.
The agent runs it only on the owner's explicit instruction in a live session.
"""

import argparse
import json

import pandas as pd

from src.config import ROOT, risk_config
from src.portfolio.events import Event, EventLog, OwnerOnlyError, is_headless
from src.portfolio.flows import record_cash_flow


def _now():
    return pd.Timestamp.now(tz="America/New_York")


def _log(kind: str):
    ev = risk_config()["events"]
    return EventLog(ROOT / (ev["reviews"] if kind == "OWNER_REVIEW" else ev["breakers"]))


def latest_nav() -> float:
    p = ROOT / risk_config()["nav_history"]
    if not p.exists():
        raise RuntimeError("no NAV history yet: run the morning job once before recording a cash flow")
    hist = json.loads(p.read_text(encoding="utf-8"))
    return float(hist[max(hist)])


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="owner")
    ap.add_argument("action", choices=["review", "halt", "resume", "clear-pause", "clear-shutdown", "clear-sleeve",
                                       "cash-flow"])
    ap.add_argument("--note", default="")
    ap.add_argument("--sleeve")
    ap.add_argument("--ips-version")
    ap.add_argument("--amount", type=float)
    ap.add_argument("--date")
    a = ap.parse_args(argv)
    if is_headless():
        raise OwnerOnlyError("owner actions are live-session only")
    if a.action == "cash-flow":
        if a.amount is None or not a.date:
            raise SystemExit("cash-flow needs --amount (+deposit / -withdrawal) and --date")
        ev = record_cash_flow(a.amount, a.date, latest_nav())
        print(f"recorded {ev.detail['direction']} of {ev.detail['pct_nav']:.2f}% of NAV on {ev.detail['date']}")
        return
    kind = {"review": "OWNER_REVIEW", "halt": "HALT", "resume": "RESUME", "clear-pause": "CLEAR_PAUSE",
            "clear-shutdown": "CLEAR_SHUTDOWN", "clear-sleeve": "CLEAR_SLEEVE_FREEZE"}[a.action]
    detail = {"note": a.note}
    if kind == "CLEAR_SLEEVE_FREEZE":
        if not a.sleeve:
            raise SystemExit("clear-sleeve needs --sleeve")
        detail["sleeve"] = a.sleeve
    if kind == "CLEAR_SHUTDOWN":
        if not a.ips_version:
            raise SystemExit("clear-shutdown needs --ips-version (IPS Section 4: post-mortem plus an amendment)")
        detail["ips_version"] = a.ips_version
    _log(kind).append(Event(_now(), kind, detail))
    print(f"recorded {kind}")


if __name__ == "__main__":
    main()
