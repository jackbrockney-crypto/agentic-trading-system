"""End-to-end smoke test of the Sleeve A runner on synthetic data (logs isolated by conftest)."""

import pandas as pd
import pytest

import src.backtest.sleeve_a as sa
from src.backtest.lockbox import Registration
from tests.backtest_helpers import random_md
from tests.test_public_outputs import FORBIDDEN

SYMS = ("SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "IEF", "GLD", "DBC", "SH", "PSQ")


@pytest.fixture(scope="module")
def outputs(tmp_path_factory):
    md = random_md(symbols=SYMS, n=1300, seed=17, start="2010-01-04", cycle_days=240)
    reg = Registration("sleeve_a_trend", "sleeve_a", pd.Timestamp("2030-01-01"), "test")
    logs = tmp_path_factory.mktemp("runner_logs")
    import src.backtest.variants as variants
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sa, "load_registration", lambda path: reg)
        mp.setattr(variants, "default_log_path", lambda: logs / "variants.jsonl")   # own log: no other test's trials
        mp.setattr(variants, "default_returns_dir", lambda: logs / "returns")
        res = sa.run_all(md)
        ev = sa.evaluate(md, res)
    out = tmp_path_factory.mktemp("reports")
    import numpy as np
    rng = np.random.default_rng(1)
    ff_d = pd.DataFrame(rng.normal(0, 0.004, (len(md.calendar), 6)), md.calendar, columns=sa.m.FF6_COLS)
    ff_m = (1 + ff_d).resample("ME").prod() - 1
    rep = sa.build_report(md, res, ev, pd.Timestamp("2026-11-18"), out_dir=out)
    ts = sa.build_tearsheet(md, res, ev, pd.Timestamp("2026-11-18"), ff_d, ff_m, out_dir=out)
    return res, ev, rep, ts


def test_two_trials_and_ten_sensitivities(outputs):
    res, ev, _, _ = outputs
    assert set(res["trials"]) == {"T1", "T2"}
    assert all(len(v) == 5 for v in res["sens"].values())
    assert res["dsr"]["T1"].n_trials == 2 and res["dsr"]["T2"].n_trials == 2


def test_trials_differ_only_in_fill(outputs):
    res, _, _, _ = outputs
    a1, a2 = (res["trials"][t].record["config"]["account"] for t in ("T1", "T2"))
    assert a1["fill"] == "open" and a2["fill"] == "close"
    assert {k: v for k, v in a1.items() if k != "fill"} == {k: v for k, v in a2.items() if k != "fill"}


def test_criteria_and_candidate(outputs):
    _, ev, _, _ = outputs
    for t in ("T1", "T2"):
        assert len(ev[t]["criteria"]) == 4
    assert ev["candidate"] in (None, "T1", "T2")


def test_reports_render_and_are_public_safe(outputs):
    _, _, rep, ts = outputs
    for p in (rep, ts):
        text = p.read_text(encoding="utf-8")
        assert "lockbox" in text.lower()
        for label, pattern in FORBIDDEN.items():
            assert not pattern.search(text), (p.name, label)
    assert "has NOT been opened" in rep.read_text(encoding="utf-8")
