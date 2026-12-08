"""NYSE trading days from config/calendar.yaml. Dates past `covers_through` raise (fail safe:
the calendar must be extended each year before the scripts will run)."""

import pandas as pd

from src.config import calendar_config


def _cfg():
    c = calendar_config()
    return pd.Timestamp(c["covers_through"]), {pd.Timestamp(d) for d in c["holidays"]}


def is_trading_day(d) -> bool:
    d = pd.Timestamp(d).normalize().tz_localize(None) if pd.Timestamp(d).tzinfo else pd.Timestamp(d).normalize()
    through, hol = _cfg()
    if d > through:
        raise ValueError(f"config/calendar.yaml covers only through {through.date()}: extend it")
    return d.weekday() < 5 and d not in hol


def previous_trading_day(d) -> pd.Timestamp:
    d = pd.Timestamp(d).normalize()
    d = d.tz_localize(None) if d.tzinfo else d
    p = d - pd.Timedelta(days=1)
    while not is_trading_day(p):
        p -= pd.Timedelta(days=1)
    return p
