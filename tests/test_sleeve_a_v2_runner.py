"""End-to-end smoke test of the v2 runner on synthetic data, with its own isolated log."""

import numpy as np
import pandas as pd
import pytest

import src.backtest.sleeve_a_v2 as v2
import src.backtest.variants as variants
from src.backtest.costs import ConfiguredCost
from src.backtest.engine import AccountSettings
from src.backtest.lockbox import Registration
from src.backtest.research import run_research
from src.signals.sleeve_a_trend import SleeveATrend, first_start
from tests.backtest_helpers import random_md
from tests.test_public_outputs import FORBIDDEN

SYMS = ("SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "IEF", "GLD", "DBC", "SH", "PSQ")


@pytest.fixture(scope="module")
def outputs(tmp_path_factory):
    md = random_md(symbols=SYMS, n=1300, seed=17, start="2010-01-04", cycle_days=240)
    logs = tmp_path_factory.mktemp("v2_logs")
    reg1 = Registration("sleeve_a_trend", "sleeve_a", pd.Timestamp("2030-01-01"), "test")
    reg2 = Registration("sleeve_a_v2", "sleeve_a", pd.Timestamp("2030-01-01"), "test")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(variants, "default_log_path", lambda: logs / "variants.jsonl")
        mp.setattr(variants, "default_returns_dir", lambda: logs / "returns")
        # an earlier family trial (stands in for v1 T1), so the family count must include it
        run_research(md, reg1, lambda p: SleeveATrend(), [{"rule": "v1"}], first_start(md), costs=ConfiguredCost(),
                     account=AccountSettings.from_config(fill="open"))
        mp.setattr(v2, "load_registration", lambda path: reg2)
        res = v2.run_all(md)
        ev = v2.evaluate(md, res)
        v1 = v2.v1_reference()
        n_records = len(variants.VariantLog().records())
    rng = np.random.default_rng(1)
    ff_d = pd.DataFrame(rng.normal(0, 0.004, (len(md.calendar), 6)), md.calendar, columns=v2.m.FF6_COLS)
    ff_m = (1 + ff_d).resample("ME").prod() - 1
    out = tmp_path_factory.mktemp("reports")
    rep = v2.build_report(md, res, ev, pd.Timestamp("2026-11-18"), v1, out_dir=out)
    ts = v2.build_tearsheet(md, res, ev, pd.Timestamp("2026-11-18"), ff_d, ff_m, out_dir=out)
    return res, ev, v1, n_records, rep, ts


def test_family_count_includes_earlier_trials(outputs):
    res = outputs[0]
    assert res["dsr"].n_trials == 2                 # synthetic v1 trial + V2-T1 (real log: 3)


def test_one_trial_five_sensitivities_and_v1_not_rerun(outputs):
    res, _, v1, n_records, _, _ = outputs
    assert len(res["sens"]) == 5
    assert n_records == 1 + 1 + 5                   # v1 stand-in + V2-T1 + 5 sensitivity; no v1 rerun
    assert v1 is not None and len(v1) > 100


def test_reports_render_and_are_public_safe(outputs):
    *_, rep, ts = outputs
    for p in (rep, ts):
        text = p.read_text(encoding="utf-8")
        for label, pattern in FORBIDDEN.items():
            assert not pattern.search(text), (p.name, label)
    assert "has NOT been opened" in rep.read_text(encoding="utf-8")
