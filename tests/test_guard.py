"""Run guards: HALT file, NYSE calendar, time windows, lock."""

import pandas as pd
import pytest

from src.execution.calendar import is_trading_day, previous_trading_day
from src.execution.guard import HALTED, PROCEED, SKIP, acquire, check, release
from src.execution.paths import Paths


def t(s):
    return pd.Timestamp(s, tz="America/New_York")


@pytest.mark.parametrize("d, ok", [("2026-11-19", True), ("2026-11-26", False), ("2026-11-28", False),
                                   ("2026-11-27", True), ("2027-03-26", False), ("2027-12-24", False)])
def test_calendar(d, ok):
    assert is_trading_day(d) is ok        # Thanksgiving, a Saturday, early-close day (open), Good Friday 2027


def test_previous_trading_day_skips_holidays_and_weekends():
    assert previous_trading_day("2026-11-27") == pd.Timestamp("2026-11-25")      # over Thanksgiving
    assert previous_trading_day("2026-11-30") == pd.Timestamp("2026-11-27")      # over the weekend


def test_calendar_beyond_coverage_refuses():
    with pytest.raises(ValueError, match="extend it"):
        is_trading_day("2028-01-03")


def test_windows(tmp_path):
    p = Paths(tmp_path)
    assert check("morning", t("2026-11-19 09:46"), p)[0] == PROCEED
    assert check("morning", t("2026-11-19 09:45"), p)[0] == SKIP
    assert check("morning", t("2026-11-19 10:31"), p)[0] == SKIP          # missed: skipped, not caught up
    assert check("postclose", t("2026-11-19 18:30"), p)[0] == PROCEED
    assert check("postclose", t("2026-11-26 18:30"), p)[0] == SKIP         # Thanksgiving


def test_halt_file_beats_everything(tmp_path):
    (tmp_path / "HALT").write_text("", encoding="utf-8")
    code, why = check("morning", t("2026-11-19 09:46"), Paths(tmp_path))
    assert code == HALTED and "HALT" in why


def test_lock(tmp_path):
    p = Paths(tmp_path)
    assert acquire("morning", t("2026-11-19 09:46"), p)[0] == PROCEED
    code, why = acquire("morning", t("2026-11-19 09:50"), p)
    assert code == SKIP and "another run" in why
    code, why = acquire("morning", t("2026-11-19 10:50"), p)               # 64 minutes later: stale lock replaced
    assert code == SKIP                                                   # ...but 10:50 is outside the window
    p.lock.write_text('{"run": "morning", "pid": 1, "started": "2026-11-19T08:30:00-05:00"}', encoding="utf-8")
    code, why = acquire("morning", t("2026-11-19 09:47"), p)
    assert code == PROCEED and "stale lock" in why
    release(p)
    assert not p.lock.exists()
