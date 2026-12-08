"""Post-close run, Python only (docs/phase4-design.md, Section 1).

    python -m src.execution.postclose

Refreshes the data the next morning needs (Tiingo closes for the system ETFs, FRED DTB3, State
Street SPY holdings), checks the closes are today's, and logs the sleeve targets. With no promoted
strategy, Sleeves A and B target 0% (IPS Section 7). Logged either way: a stale-data day is a
"no update" entry, never a silent success.
"""

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

from src.config import risk_config
from src.data.cache import DataError
from src.execution.calendar import is_trading_day
from src.execution.decision_log import log_path
from src.execution.paths import Paths
from src.execution.privacy import scan_text
from src.execution.shadow import PLUMBING_TARGETS

ET = "America/New_York"
SLEEVES = {"A": "no promoted strategy (v1 and v2 failed their pre-registrations): 0%",
           "B": "deferred (owner decision 2026-11-18): 0%",
           "D": "owner-directed, reconciled each morning",
           "cash": "remainder in the cash ETF"}


def run(now: pd.Timestamp, paths: Paths, refresh: bool = True) -> dict:
    today = pd.Timestamp(now).tz_convert(ET).normalize().tz_localize(None)
    if not is_trading_day(today):
        return {"ok": False, "reason": "not a trading day"}
    syms = sorted({risk_config()["cash_etf"], "BIL", *PLUMBING_TARGETS})
    status, problems = {}, []
    if refresh:
        from src.data.fred import load_dtb3
        from src.data.spy_holdings import load_holdings
        from src.data.tiingo import load_prices
        for s in syms:
            try:
                last = load_prices(s, refresh=True).index.max()
                status[s] = str(last.date())
                if last.normalize() != today:
                    problems.append(f"{s}: latest close is {last.date()}, not today")
            except DataError as e:
                problems.append(f"{s}: {e}")
        for name, fn in (("DTB3", lambda: load_dtb3(refresh=True).index.max()),
                         ("SPY holdings", lambda: load_holdings(refresh=True).index.max())):
            try:
                status[name] = str(pd.Timestamp(fn()).date())
            except DataError as e:
                problems.append(f"{name}: {e}")
    entry = {"ts": pd.Timestamp(now).isoformat(), "date": str(today.date()), "ledger": "production", "run": "postclose",
             "kind": "post-close signals" if not problems else "post-close: data not fully updated",
             "signal": {"sleeves": SLEEVES}, "inputs": {"data_as_of": status}, "problems": problems}
    text = json.dumps(entry, sort_keys=True, default=str) + "\n"
    if scan_text(text):
        raise RuntimeError("post-close entry failed the privacy scan")
    p = log_path(str(today.date()), "production", paths.decisions)
    from src.backtest.variants import refuse_real_paths_under_pytest
    refuse_real_paths_under_pytest(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(text)
    return {"ok": not problems, "data_as_of": status, "problems": problems}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="postclose")
    ap.add_argument("--out-root")
    ap.add_argument("--now")
    ap.add_argument("--no-refresh", action="store_true", help="dry runs only")
    a = ap.parse_args(argv)
    paths = Paths(Path(a.out_root)) if a.out_root else Paths()
    if (a.now or a.no_refresh) and paths.is_real:
        raise SystemExit("--now and --no-refresh are for dry runs (--out-root) only")
    now = pd.Timestamp(a.now) if a.now else pd.Timestamp.now(tz=ET)
    now = now.tz_localize(ET) if now.tzinfo is None else now.tz_convert(ET)
    res = run(now, paths, refresh=not a.no_refresh)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
