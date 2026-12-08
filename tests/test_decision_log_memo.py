"""Decision log (IPS Section 10 fields, append-only, % only) and Trade Memos (five IPS parts)."""

import json

import pytest

from src.execution.decision_log import SENT_BUILD, append, entries_for_plan, log_path
from src.execution.memo import render, write_memos
from src.execution.planner import Holdings, build_plan, finalize
from src.execution.privacy import scan_text
from tests.execution_fixtures import WHEN, breaker, snapshot


def finalized_plan(**kw):
    s = snapshot(**kw)
    h = Holdings.from_snapshot(s)
    p = build_plan(h, {}, s.quotes, s.fractional_ok, breaker(), WHEN, inputs={"snapshot": WHEN.isoformat()})
    return finalize(p, s.quotes, {o.id: True for o in p.orders}, WHEN, h, breaker())


IPS_FIELDS = {"ts", "inputs", "signal", "rule", "sent", "fill", "blocked_or_changed_by"}


def test_one_entry_per_order_with_ips_fields():
    p = finalized_plan()
    es = entries_for_plan(p, "morning")
    orders = [e for e in es if e["kind"] == "order"]
    assert len(orders) == len(p.orders) == 2
    for e in orders:
        assert IPS_FIELDS <= set(e)
        assert e["sent"] == SENT_BUILD and e["fill"] is None and e["order"]["pct_nav"] > 0


def test_no_trade_decision_is_logged_too():
    p = finalized_plan(equity=350.5, settled=0.5)
    kinds = [e["kind"] for e in entries_for_plan(p, "morning")]
    assert "no trade" in kinds and "skipped" in kinds


def test_log_is_append_only_and_monthly(tmp_path):
    p = finalized_plan()
    path = log_path(p.date, p.ledger, tmp_path)
    assert path.name == "2026-11.jsonl"
    append(entries_for_plan(p, "morning"), path)
    before = path.read_bytes()
    append(entries_for_plan(p, "morning"), path)
    assert path.read_bytes().startswith(before)
    assert all(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines())


def test_plumbing_goes_to_its_own_folder(tmp_path):
    assert log_path("2026-11-19", "plumbing", tmp_path).relative_to(tmp_path).as_posix() == "plumbing/2026-11.jsonl"


def test_log_is_percent_only():
    p = finalized_plan()
    assert scan_text("\n".join(json.dumps(e) for e in entries_for_plan(p, "morning"))) == []


def test_memo_has_the_five_ips_parts_and_no_money():
    p = finalized_plan()
    text = render(p.orders[0], p)
    for h in ("## 1. What is being traded, and how much", "## 2. The rule that triggered it", "## 3. The evidence",
              "## 4. The risk: what would make this wrong", "## 5. The exit plan"):
        assert h in text
    assert "25.00% of NAV" in text and "never sent" in text
    assert scan_text(text) == []


def test_memos_written_per_order(tmp_path):
    p = finalized_plan()
    paths = write_memos(p, tmp_path)
    assert [x.name for x in paths] == [f"{o.id}.md" for o in p.orders]


def test_real_decision_log_protected_from_tests():
    p = finalized_plan()
    with pytest.raises(RuntimeError, match="refusing"):
        append(entries_for_plan(p, "morning"), log_path(p.date, p.ledger))
