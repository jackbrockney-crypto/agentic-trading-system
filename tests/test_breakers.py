"""Breaker state machine and event log (IPS Section 4; docs/phase4-design.md 3.1).
Every threshold is checked exactly at its IPS boundary."""

import pandas as pd
import pytest

from src.portfolio.breakers import evaluate
from src.portfolio.events import Event, EventLog, OwnerOnlyError

IDX = pd.bdate_range("2024-01-01", periods=6)          # Mon 1 Jan .. Mon 8 Jan


def ts(d):
    return pd.Timestamp(d).tz_localize("America/New_York")


REVIEWED = [Event(ts("2024-01-01"), "OWNER_REVIEW", {})]


def nav(*vals):
    return pd.Series(vals, index=IDX[: len(vals)], dtype=float)


# --- drawdown breakers ----------------------------------------------------------------------

def test_exactly_10_percent_in_one_day_trips_pause_and_day_halt_float_safe():
    # 100 -> 90: 1 - 90/100 is 0.09999999999999998 in floats; it must still trip. A -10% day is
    # also a day halt, and the strictest state wins: no orders at all today.
    st = evaluate(nav(100, 100, 90), IDX[2], REVIEWED)
    assert st.paused and st.day_halt and st.allowed == "none"
    assert [e.type for e in st.new_trips] == ["TRIP_PAUSE", "TRIP_DAY_HALT"]


def test_gradual_10_percent_pauses_without_day_halt():
    # 100 -> 90 in steps under 3% a day: pause only, so risk-reducing exits are still allowed
    idx = pd.bdate_range("2024-01-01", periods=6)
    n = pd.Series([100, 98, 96, 94, 92, 90], index=idx, dtype=float)
    st = evaluate(n, idx[-1], REVIEWED + [Event(ts("2024-01-08"), "OWNER_REVIEW", {})])
    assert st.paused and not st.day_halt and st.allowed == "reduce_only"


def test_just_under_10_percent_does_not_trip():
    st = evaluate(nav(100, 98, 96, 94, 92, 90.01), IDX[5], REVIEWED + [Event(ts("2024-01-08"), "OWNER_REVIEW", {})])
    assert not st.paused and st.allowed == "all"


def test_20_percent_trips_shutdown_and_liquidate():
    st = evaluate(nav(100, 95, 90, 85, 80), IDX[4], REVIEWED)
    assert st.shutdown and st.paused and st.allowed in ("liquidate", "none")


def test_shutdown_without_a_day_halt_is_liquidate():
    # spread the fall so no single day is down 3%: 100 -> 80 over many days
    idx = pd.bdate_range("2024-01-01", periods=12)
    n = pd.Series([100 - 2 * i for i in range(11)] + [80], index=idx, dtype=float)
    evs = [Event(ts(d), "OWNER_REVIEW", {}) for d in idx[::5]]
    st = evaluate(n, idx[-1], evs)
    assert st.shutdown and not st.day_halt and st.allowed == "liquidate"


def test_trips_are_not_duplicated_on_later_days():
    first = evaluate(nav(100, 100, 89), IDX[2], REVIEWED)
    evs = REVIEWED + first.new_trips
    later = evaluate(nav(100, 100, 89, 88.5), IDX[3], evs)
    assert later.paused and "TRIP_PAUSE" not in [e.type for e in later.new_trips]


def test_peak_resets_after_owner_clearance():
    trip = evaluate(nav(100, 100, 89), IDX[2], REVIEWED)
    evs = REVIEWED + trip.new_trips + [Event(ts("2024-01-04"), "CLEAR_PAUSE", {"owner": "sign-off"})]
    # 4 Jan: NAV 89, still 11% below the old peak, but the reference peak is now 89
    st = evaluate(nav(100, 100, 89, 89, 88), IDX[4], evs)
    assert not st.paused and st.drawdown == pytest.approx(1 - 88 / 89)


# --- day halt -------------------------------------------------------------------------------

def test_day_halt_exactly_minus_3_percent_intraday():
    st = evaluate(nav(100, 100), IDX[1], REVIEWED, intraday_nav=97.0)
    assert st.day_halt and st.allowed == "none" and st.day_change == pytest.approx(-0.03)


def test_minus_2_99_percent_is_not_a_day_halt():
    st = evaluate(nav(100, 100), IDX[1], REVIEWED, intraday_nav=97.01)
    assert not st.day_halt and st.allowed == "all"


def test_day_halt_clears_next_day_automatically():
    halted = evaluate(nav(100, 96.9), IDX[1], REVIEWED)
    st = evaluate(nav(100, 96.9, 97), IDX[2], REVIEWED + halted.new_trips)
    assert halted.day_halt and not st.day_halt


# --- dead-man switch ------------------------------------------------------------------------

def test_no_review_ever_is_close_only():
    st = evaluate(nav(100, 101), IDX[1], [])
    assert st.close_only and st.allowed == "reduce_only" and st.days_since_review is None


def test_close_only_at_exactly_10_days():
    idx = pd.bdate_range("2024-01-01", "2024-01-11")
    n = pd.Series(100.0, index=idx)
    assert not evaluate(n, pd.Timestamp("2024-01-10"), REVIEWED).close_only     # 9 days
    st = evaluate(n, pd.Timestamp("2024-01-11"), REVIEWED)                       # 10 days
    assert st.close_only and st.days_since_review == 10


def test_review_lifts_close_only():
    idx = pd.bdate_range("2024-01-01", "2024-01-15")
    n = pd.Series(100.0, index=idx)
    evs = REVIEWED + [Event(ts("2024-01-15"), "OWNER_REVIEW", {})]
    assert not evaluate(n, pd.Timestamp("2024-01-15"), evs).close_only


# --- HALT -----------------------------------------------------------------------------------

def test_halt_event_and_resume():
    evs = REVIEWED + [Event(ts("2024-01-02"), "HALT", {})]
    assert evaluate(nav(100, 100, 100), IDX[2], evs).allowed == "none"
    evs.append(Event(ts("2024-01-03"), "RESUME", {}))
    assert evaluate(nav(100, 100, 100), IDX[2], evs).allowed == "all"


def test_halt_file_stops_everything():
    st = evaluate(nav(100, 100), IDX[1], REVIEWED, halt_file=True)
    assert st.halted and st.allowed == "none"


# --- sleeve freeze --------------------------------------------------------------------------

def test_sleeve_freeze_at_25_percent():
    a = nav(100, 90, 75)                                 # 25% below its peak
    st = evaluate(nav(100, 99, 98), IDX[2], REVIEWED, sleeve_navs={"A": a, "D": nav(100, 99, 76)})
    assert st.frozen_sleeves == {"A"}                    # D at 24% is not frozen
    assert st.new_trips[0].detail["sleeve"] == "A"


# --- event log: owner-only events and append-only -------------------------------------------

def test_headless_run_cannot_write_owner_events(tmp_path, monkeypatch):
    log = EventLog(tmp_path / "e.jsonl")
    monkeypatch.setenv("TRADING_HEADLESS", "1")
    for kind in ("OWNER_REVIEW", "CLEAR_PAUSE", "CLEAR_SHUTDOWN", "CLEAR_SLEEVE_FREEZE", "HALT", "RESUME"):
        with pytest.raises(OwnerOnlyError):
            log.append(Event(ts("2024-01-02"), kind, {}))
    log.append(Event(ts("2024-01-02"), "TRIP_PAUSE", {"drawdown_pct": 10.0}))  # adding restrictions is fine
    assert [e.type for e in log.read()] == ["TRIP_PAUSE"]


def test_resume_refused_while_halt_file_exists(tmp_path, monkeypatch):
    import src.portfolio.events as ev
    monkeypatch.delenv("TRADING_HEADLESS", raising=False)
    (tmp_path / "HALT").write_text("", encoding="utf-8")
    log = EventLog(tmp_path / "e.jsonl")
    with pytest.raises(OwnerOnlyError, match="HALT file"):
        log.append(Event(ts("2024-01-02"), "RESUME", {}), root=tmp_path)
    (tmp_path / "HALT").unlink()
    log.append(Event(ts("2024-01-02"), "RESUME", {}), root=tmp_path)
    assert ev.halt_file_present(tmp_path) is False


def test_event_log_is_append_only(tmp_path, monkeypatch):
    monkeypatch.delenv("TRADING_HEADLESS", raising=False)
    log = EventLog(tmp_path / "e.jsonl")
    log.append(Event(ts("2024-01-02"), "OWNER_REVIEW", {}))
    before = log.path.read_bytes()
    log.append(Event(ts("2024-01-03"), "TRIP_PAUSE", {}))
    assert log.path.read_bytes().startswith(before)


def test_real_event_logs_are_protected_from_tests():
    from src.config import ROOT, risk_config
    with pytest.raises(RuntimeError, match="refusing"):
        EventLog(ROOT / risk_config()["events"]["breakers"]).append(Event(ts("2024-01-02"), "TRIP_PAUSE", {}))


def test_unknown_event_type_rejected(tmp_path):
    with pytest.raises(ValueError):
        EventLog(tmp_path / "e.jsonl").append(Event(ts("2024-01-02"), "MAKE_MONEY", {}))


def test_empty_nav_is_fail_safe():
    with pytest.raises(ValueError, match="fail safe"):
        evaluate(pd.Series(dtype=float), pd.Timestamp("2024-01-02"), [])
