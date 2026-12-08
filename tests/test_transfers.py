"""Unrecorded bank transfers block trading (owner decision 2026-11-18)."""

import json

import pandas as pd

from src.execution.transfers import check_transfers

FLOWS = pd.Series([200.0, -50.0], index=pd.DatetimeIndex(["2026-11-20", "2026-11-24"]))
SINCE = "2026-11-19"


def tr(date, direction, amount, state="completed", id_="t1"):
    return {"id": id_, "date": date, "direction": direction, "amount": amount, "state": state}


def test_recorded_transfers_pass():
    assert check_transfers([tr("2026-11-20", "deposit", 200.0), tr("2026-11-23", "withdrawal", 50.0, id_="t2")],
                           FLOWS, SINCE) == []


def test_unrecorded_deposit_blocks_and_hides_the_amount():
    probs = check_transfers([tr("2026-11-25", "deposit", 300.0)], FLOWS, SINCE)
    assert len(probs) == 1 and "unrecorded deposit dated 2026-11-25" in probs[0]
    assert "300" not in probs[0]                                     # committed log: no amounts


def test_wrong_direction_or_amount_does_not_match():
    assert check_transfers([tr("2026-11-20", "withdrawal", 200.0)], FLOWS, SINCE)   # recorded as a deposit
    assert check_transfers([tr("2026-11-20", "deposit", 200.01)], FLOWS, SINCE)     # off by a cent


def test_each_recorded_flow_matches_only_once():
    probs = check_transfers([tr("2026-11-20", "deposit", 200.0), tr("2026-11-21", "deposit", 200.0, id_="t2")],
                            FLOWS, SINCE)
    assert len(probs) == 1


def test_date_tolerance():
    assert check_transfers([tr("2026-11-25", "deposit", 200.0)], FLOWS, SINCE) == []      # 5 days apart
    assert check_transfers([tr("2026-11-26", "deposit", 200.0)], FLOWS, SINCE)            # 6 days apart


def test_cancelled_and_pre_start_transfers_ignored():
    assert check_transfers([tr("2026-11-21", "deposit", 999.0, state="Cancelled"),
                            tr("2026-11-10", "deposit", 999.0)], FLOWS, SINCE) == []


def test_missing_field_is_fail_safe():
    assert "not checked" in check_transfers(None, FLOWS, SINCE)[0]
    assert "missing" in check_transfers([{"date": "2026-11-20"}], FLOWS, SINCE)[0]


def test_morning_run_rejects_snapshot_with_unrecorded_transfer(tmp_path, monkeypatch):
    from src.execution.morning import cmd_plan
    from src.execution.paths import Paths
    from tests.test_morning import D1, snap
    monkeypatch.delenv("TRADING_HEADLESS", raising=False)
    s = snap(D1)
    s.bank_transfers = [tr("2026-11-19", "deposit", 300.0)]
    p = Paths(tmp_path)
    sp = p.run_dir("2026-11-19") / "snapshot.json"
    sp.parent.mkdir(parents=True)
    sp.write_text(s.to_json(), encoding="utf-8")
    res = cmd_plan(sp, D1, p, crosscheck=False)
    assert res["ok"] is False and "unrecorded deposit" in res["problems"][0]
    log = (p.decisions / "2026-11.jsonl").read_text(encoding="utf-8")
    assert "unrecorded deposit" in log and "300" not in log
    assert not (p.plans / "2026-11-19.json").exists()


def test_snapshot_without_bank_field_is_rejected():
    from src.execution.snapshot import Snapshot
    from tests.test_morning import D1, snap
    d = json.loads(snap(D1).to_json())
    del d["bank_transfers"]
    assert Snapshot.from_dict(d).bank_transfers is None             # -> "not checked" -> no orders
