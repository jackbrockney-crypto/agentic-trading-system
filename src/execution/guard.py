"""Run guards for the scheduled scripts (docs/phase4-design.md, Section 1).

    python -m src.execution.guard morning acquire     -> exit 0 to proceed, 10 to skip, 11 if HALT
    python -m src.execution.guard morning release

In order: the HALT file; an NYSE trading day; inside the run's time window; no other run in
progress (lock file). A missed run is simply skipped, never caught up (IPS Section 2). Every
decision is printed (the script appends it to the private run log).
"""

import argparse
import json
import os
import sys

import pandas as pd

from src.config import risk_config
from src.execution.calendar import is_trading_day
from src.execution.paths import Paths

PROCEED, SKIP, HALTED = 0, 10, 11
ET = "America/New_York"


def check(run: str, now: pd.Timestamp, paths: Paths = Paths()) -> tuple[int, str]:
    now = pd.Timestamp(now).tz_convert(ET) if pd.Timestamp(now).tzinfo else pd.Timestamp(now).tz_localize(ET)
    if paths.halt.exists():
        return HALTED, "HALT file present: stopping before doing anything"
    try:
        if not is_trading_day(now.date()):
            return SKIP, f"{now.date()} is not an NYSE trading day"
    except ValueError as e:
        return SKIP, str(e)
    w = risk_config()["runs"][run]
    hhmm = now.strftime("%H:%M")
    if not (w["start"] <= hhmm <= w["end"]):
        return SKIP, f"{hhmm} ET is outside the {run} window {w['start']}-{w['end']}; missed runs are skipped"
    return PROCEED, "ok"


def acquire(run: str, now: pd.Timestamp, paths: Paths = Paths()) -> tuple[int, str]:
    code, why = check(run, now, paths)
    if code != PROCEED:
        return code, why
    lock = paths.lock
    if lock.exists():
        info = json.loads(lock.read_text(encoding="utf-8"))
        age = (pd.Timestamp(now) - pd.Timestamp(info["started"])).total_seconds() / 60
        if age < risk_config()["lock_stale_minutes"]:
            return SKIP, f"another run ({info['run']}) started {age:.0f} minutes ago"
        why = f"replaced a stale lock from {info['run']} ({age:.0f} minutes old)"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(json.dumps({"run": run, "pid": os.getpid(), "started": pd.Timestamp(now).isoformat()}),
                    encoding="utf-8")
    return PROCEED, why


def release(paths: Paths = Paths()) -> None:
    if paths.lock.exists():
        paths.lock.unlink()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="guard")
    ap.add_argument("run", choices=["postclose", "morning"])
    ap.add_argument("action", choices=["acquire", "release", "check"])
    ap.add_argument("--now", help="ISO time, for dry runs only")
    a = ap.parse_args(argv)
    now = pd.Timestamp(a.now) if a.now else pd.Timestamp.now(tz=ET)
    if a.action == "release":
        release()
        print(f"{now.isoformat()} {a.run}: lock released")
        return 0
    code, why = (acquire if a.action == "acquire" else check)(a.run, now)
    print(f"{now.isoformat()} {a.run}: {'PROCEED' if code == PROCEED else 'SKIP' if code == SKIP else 'HALT'}: {why}")
    return code


if __name__ == "__main__":
    sys.exit(main())
