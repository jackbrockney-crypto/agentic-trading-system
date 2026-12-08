"""Morning orchestrator end to end on synthetic snapshots in a scratch root: two trading days, a
rejected snapshot, an owner deposit between days, and privacy of every committed output."""

import json

import pandas as pd
import pytest

from src.execution.morning import cmd_finalize, cmd_plan, system_symbols
from src.execution.paths import Paths
from src.execution.privacy import COMMITTED_DIRS, scan_paths
from src.portfolio.events import Event, EventLog
from tests.execution_fixtures import quote, snapshot

D1 = pd.Timestamp("2026-11-19 09:46", tz="America/New_York")      # Thursday
D2 = pd.Timestamp("2026-11-20 09:46", tz="America/New_York")      # Friday


def snap(when, mult=1.0, **kw):
    s = snapshot(extra_quotes={"SPY": quote("SPY", 733.0 * mult), "IEF": quote("IEF", 90.0 * mult),
                               "TLT": quote("TLT", 80.0 * mult)}, **kw)
    s.taken_at = when
    for q in s.quotes.values():
        q.quote_time = when - pd.Timedelta(minutes=0.5)
    return s


def write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(obj if isinstance(obj, str) else json.dumps(obj), encoding="utf-8")
    return path


def quotes_json(s):
    return {k: {"bid": q.bid, "ask": q.ask, "last": q.last, "quote_time": q.quote_time.isoformat()} for k, q in s.quotes.items()}


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.delenv("TRADING_HEADLESS", raising=False)
    p = Paths(tmp_path)
    EventLog(p.reviews_log).append(Event(D1 - pd.Timedelta(days=1), "OWNER_REVIEW", {"note": "test"}), root=tmp_path)
    return p


def run_day(p, s, when, previews=True):
    sp = write(p.run_dir(str(when.date())) / "snapshot.json", s.to_json())
    planned = cmd_plan(sp, when, p, crosscheck=False)
    assert planned["ok"], planned
    rq = write(p.run_dir(str(when.date())) / "requotes.json", quotes_json(s))
    pv = write(p.run_dir(str(when.date())) / "previews.json", {o["id"]: previews for o in planned["previews_needed"]})
    return planned, cmd_finalize(sp, rq, pv, when, p, crosscheck=False)


def test_required_symbols_include_plumbing_and_cash(root):
    assert set(system_symbols(root)) >= {"SGOV", "SPY", "QQQ", "IEF", "TLT"}


def test_day_one_end_to_end(root):
    planned, done = run_day(root, snap(D1), D1)
    ids = {o["id"] for o in planned["previews_needed"]}
    assert ids == {"2026-11-19-production-01", "2026-11-19-production-02"}           # plumbing: exempt
    assert done["production"]["fills"] == 2                                           # SGOV 25% + 5%
    # Plumbing 35/25/35/5 from cash: SPY and IEF tie at 35%, broken by symbol (deterministic), so
    # IEF 25% + 10%, then SPY 15% reaches the 50% turnover cap; the rest (SPY 20%, QQQ 25%, TLT 5%)
    # waits for the next run. No real-account preview for the test ledger.
    assert done["plumbing"]["fills"] == 3 and done["plumbing"]["blocked"] == 0
    plumb = json.loads((root.plans / "plumbing" / "2026-11-19.json").read_text(encoding="utf-8"))
    assert [(o["symbol"], round(o["pct_nav"], 4)) for o in plumb["orders"]] == [("IEF", 0.25), ("IEF", 0.10), ("SPY", 0.15)]
    assert all(any(c["rule"] == "preview not required: test ledger" and c["passed"] for c in o["checks"])
               for o in plumb["orders"])
    for f in ("plans/2026-11-19.json", "plans/plumbing/2026-11-19.json", "logs/decisions/2026-11.jsonl",
              "logs/decisions/plumbing/2026-11.jsonl", "logs/private/ledgers/production.json",
              "logs/private/nav_history.json"):
        assert (root.root / f).exists(), f
    assert len(list(root.memos.glob("*.md"))) == 5                                    # 2 production + 3 plumbing
    plan = json.loads((root.plans / "2026-11-19.json").read_text(encoding="utf-8"))
    assert plan["finalized"] and all(o["status"] == "approved for shadow" for o in plan["orders"])
    files = [p for d in COMMITTED_DIRS for p in (root.root / d).rglob("*")]
    assert scan_paths(files) == {}                                                   # % only everywhere committed


def test_failed_previews_block_everything(root):
    _, done = run_day(root, snap(D1), D1, previews=False)
    assert done["production"]["fills"] == 0 and done["production"]["blocked"] == 2


def test_no_owner_review_means_close_only_but_cash_moves_still_allowed(tmp_path):
    p = Paths(tmp_path)                                                                # no review event at all
    _, done = run_day(p, snap(D1), D1)
    assert done["breaker"] == "reduce_only"
    assert done["production"]["fills"] == 2                                            # SGOV buys reduce risk
    assert done["plumbing"]["fills"] == 0 and done["plumbing"]["blocked"] == 3        # risk-asset buys blocked


def test_stale_snapshot_rejected_and_logged(root):
    s = snap(D1)
    sp = write(root.run_dir("2026-11-19") / "snapshot.json", s.to_json())
    res = cmd_plan(sp, D1 + pd.Timedelta(minutes=20), root, crosscheck=False)
    assert res["ok"] is False and any("minutes old" in x for x in res["problems"])
    log = (root.decisions / "2026-11.jsonl").read_text(encoding="utf-8")
    assert "snapshot rejected" in log
    assert not (root.plans / "2026-11-19.json").exists()


def test_day_two_with_owner_deposit_is_time_weighted(root):
    from src.portfolio.flows import record_cash_flow
    run_day(root, snap(D1), D1)
    record_cash_flow(100.0, "2026-11-19", 500.0, root=root.root)                      # owner deposits 100
    # Day 2: real account shows the deposit in cash; prices unchanged
    s2 = snap(D2, equity=600.0, settled=150.0, unsettled=100.0, previous_close_equity=600.0)
    _, done = run_day(root, s2, D2)
    assert done["production"]["daily_return_pct"] == pytest.approx(0.0, abs=0.01)    # the deposit is not a return
    assert done["breaker"] == "all"


def test_plan_and_finalize_are_deterministic(root):
    s = snap(D1)
    sp = write(root.run_dir("2026-11-19") / "snapshot.json", s.to_json())
    a = cmd_plan(sp, D1, root, crosscheck=False)
    b = cmd_plan(sp, D1, root, crosscheck=False)
    assert [o["id"] for o in a["previews_needed"]] == [o["id"] for o in b["previews_needed"]]


def test_order_ids_identical_across_processes_with_different_hash_seeds(tmp_path):
    """plan and finalize run in separate processes; ties must break identically whatever the hash
    seed, or a preview could be applied to the wrong order."""
    import os
    import subprocess
    import sys
    from pathlib import Path
    code = (
        "import json, pandas as pd\n"
        "from src.execution.planner import Holdings, build_plan\n"
        "from src.execution.shadow import PLUMBING_TARGETS\n"
        "from tests.execution_fixtures import WHEN, breaker, quote\n"
        "q = {k: quote(k, v) for k, v in {'SPY': 733.0, 'QQQ': 660.0, 'IEF': 90.0, 'TLT': 80.0, 'SGOV': 100.0}.items()}\n"
        "h = Holdings('plumbing', 500.0, 500.0, {}, {})\n"
        "p = build_plan(h, {'P': dict(PLUMBING_TARGETS)}, q, {k: True for k in q}, breaker(), WHEN)\n"
        "print(json.dumps([(o.id, o.symbol, round(o.pct_nav, 6)) for o in p.orders]))\n"
    )
    root = Path(__file__).resolve().parents[1]
    outs = set()
    for seed in ("1", "2", "3", "12345"):
        env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(root)}
        r = subprocess.run([sys.executable, "-c", code], cwd=root, env=env, capture_output=True, text=True, check=True)
        outs.add(r.stdout.strip())
    assert len(outs) == 1, outs


# --- incomplete snapshots are a logged "no trade", never a crash (fix after the 2026-11-19 run) ----

from src.execution.snapshot import REQUIRED


def _raw_snapshot(when):
    d = json.loads(snap(when).to_json())
    d.pop("previous_close_equity")                       # the agent no longer writes it
    return d


@pytest.mark.parametrize("field", REQUIRED)
def test_missing_field_rejected_and_logged_not_crash(root, field):
    d = _raw_snapshot(D1)
    del d[field]
    sp = write(root.run_dir("2026-11-19") / "snapshot.json", d)
    res = cmd_plan(sp, D1, root, crosscheck=False)
    assert res == {"ok": False, "problems": [f"missing required field: {field}"]}
    for ledger_log in (root.decisions / "2026-11.jsonl", root.decisions / "plumbing" / "2026-11.jsonl"):
        entry = json.loads(ledger_log.read_text(encoding="utf-8").splitlines()[-1])
        assert entry["kind"] == "no trade: snapshot rejected"
        assert entry["blocked_or_changed_by"] == [f"missing required field: {field}"]
    assert not (root.plans / "2026-11-19.json").exists() and not root.nav_history.exists()
    files = [p for d in COMMITTED_DIRS for p in (root.root / d).rglob("*")]
    assert scan_paths(files) == {}


def test_missing_quote_field_rejected_at_finalize_too(root):
    d = _raw_snapshot(D1)
    del d["quotes"]["SGOV"]["bid"]
    sp = write(root.run_dir("2026-11-19") / "snapshot.json", d)
    rq = write(root.run_dir("2026-11-19") / "requotes.json", {})
    pv = write(root.run_dir("2026-11-19") / "previews.json", {})
    res = cmd_finalize(sp, rq, pv, D1, root, crosscheck=False)
    assert res["ok"] is False and res["problems"] == ["quotes[SGOV]: missing required field: bid"]
    assert "snapshot rejected" in (root.decisions / "2026-11.jsonl").read_text(encoding="utf-8")


def test_missing_snapshot_file_rejected_and_logged(root):
    res = cmd_plan(root.run_dir("2026-11-19") / "snapshot.json", D1, root, crosscheck=False)
    assert res == {"ok": False, "problems": ["snapshot file not found"]}
    assert "snapshot rejected" in (root.decisions / "2026-11.jsonl").read_text(encoding="utf-8")


def test_main_exits_2_not_a_traceback(root, capsys):
    from src.execution.morning import main
    d = _raw_snapshot(D1)
    del d["cash_settled"]
    sp = write(root.run_dir("2026-11-19") / "snapshot.json", d)
    # main() refuses --now on the real root, so call through cmd_plan's CLI path with a scratch root
    rc = main(["plan", "--snapshot", str(sp), "--out-root", str(root.root), "--now", D1.isoformat(),
               "--no-crosscheck"])
    assert rc == 2 and '"ok": false' in capsys.readouterr().out


# --- derived previous-close equity and the same-date nav_history check -----------------------------

def test_previous_close_equity_is_derived_and_recorded(root):
    s = snap(D1)
    s.quotes["SGOV"].previous_close = 99.0                # 3 shares; QQQ unchanged since the close
    sp = write(root.run_dir("2026-11-19") / "snapshot.json", _strip(s))
    assert cmd_plan(sp, D1, root, crosscheck=False)["ok"]
    hist = json.loads(root.nav_history.read_text(encoding="utf-8"))
    assert hist == {"2026-11-18": pytest.approx(150.0 + 3 * 99.0 + 50.0)}


def _strip(s):
    d = json.loads(s.to_json())
    d.pop("previous_close_equity")
    return d


def test_rerun_after_a_cash_move_is_rejected(root):
    sp = write(root.run_dir("2026-11-19") / "snapshot.json", _strip(snap(D1)))
    assert cmd_plan(sp, D1, root, crosscheck=False)["ok"]
    # Rerun the same morning after an owner deposit lands: current cash is up, so the derived
    # "previous close" equity is wrong; nav_history already holds 2026-11-18 -> reject.
    later = D1 + pd.Timedelta(minutes=5)
    s = snap(later, equity=600.0, settled=250.0)
    sp2 = write(root.run_dir("2026-11-19") / "snapshot2.json", _strip(s))
    res = cmd_plan(sp2, later, root, crosscheck=False)
    assert res["ok"] is False
    assert any("differs from the value already recorded for 2026-11-18 by 20.00%" in p for p in res["problems"])
    assert json.loads(root.nav_history.read_text(encoding="utf-8")) == {"2026-11-18": pytest.approx(500.0)}


def test_rerun_with_same_inputs_passes_the_nav_history_check(root):
    sp = write(root.run_dir("2026-11-19") / "snapshot.json", _strip(snap(D1)))
    assert cmd_plan(sp, D1, root, crosscheck=False)["ok"]
    assert cmd_plan(sp, D1, root, crosscheck=False)["ok"]   # finalize relies on this too (see day-one test)


def test_unpriceable_position_rejects_the_snapshot(root, monkeypatch):
    import src.execution.morning as m
    monkeypatch.setattr(m, "_reference_closes", lambda syms, day: {})   # no Tiingo close either
    s = snap(D1)
    s.quotes["QQQ"].previous_close = None
    sp = write(root.run_dir("2026-11-19") / "snapshot.json", _strip(s))
    res = cmd_plan(sp, D1, root, crosscheck=False)
    assert res["ok"] is False and any(p.startswith("QQQ: no previous close") for p in res["problems"])
