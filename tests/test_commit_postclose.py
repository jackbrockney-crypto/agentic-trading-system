"""The commit step refuses leaks; the post-close job logs targets (offline, scratch root)."""

import json

import pandas as pd

from src.execution.commit import check
from src.execution.paths import Paths
from src.execution.postclose import run


def test_commit_check_refuses_money_in_committed_folders(tmp_path):
    (tmp_path / "plans").mkdir()
    (tmp_path / "plans" / "ok.json").write_text('{"pct_nav": 0.25}', encoding="utf-8")
    assert check(tmp_path) == []
    (tmp_path / "logs" / "decisions").mkdir(parents=True)
    (tmp_path / "logs" / "decisions" / "bad.jsonl").write_text('{"dollars": 125.0}\n', encoding="utf-8")
    problems = check(tmp_path)
    assert len(problems) == 1 and "money-bearing field" in problems[0]


def test_commit_check_ignores_private_folder(tmp_path):
    (tmp_path / "logs" / "private").mkdir(parents=True)
    (tmp_path / "logs" / "private" / "ledger.json").write_text('{"equity": 500}', encoding="utf-8")
    assert check(tmp_path) == []


def test_postclose_logs_targets_without_refresh(tmp_path):
    now = pd.Timestamp("2026-11-19 18:30", tz="America/New_York")
    res = run(now, Paths(tmp_path), refresh=False)
    assert res["ok"]
    e = json.loads((tmp_path / "logs" / "decisions" / "2026-11.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert e["kind"] == "post-close signals" and "0%" in e["signal"]["sleeves"]["A"]


def test_postclose_skips_non_trading_days(tmp_path):
    res = run(pd.Timestamp("2026-11-26 18:30", tz="America/New_York"), Paths(tmp_path), refresh=False)
    assert res == {"ok": False, "reason": "not a trading day"}
