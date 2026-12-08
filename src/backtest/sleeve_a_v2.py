"""Sleeve A v2 research runs (preregistration/sleeve_a_v2/prereg.md). The lockbox is NOT opened.

    .venv\\Scripts\\python.exe -m src.backtest.sleeve_a_v2

Trial V2-T1 (next-day open) plus the owner-approved sensitivity runs, through
src/backtest/research.py (lockbox-enforced, logged). The DSR uses every logged sleeve_a trial
(v1 T1, v1 T2, V2-T1: N = 3). v1 appears for comparison only, read from its logged returns; it is
not rerun. Writes a report and tearsheet to reports/backtests/. Percentages and ratios only.
"""

from pathlib import Path

import pandas as pd

from src.analytics import metrics as m
from src.analytics.tearsheet import day, num, pct, table, window_stats
from src.backtest.costs import ConfiguredCost
from src.backtest.data import MarketData
from src.backtest.engine import AccountSettings
from src.backtest.lockbox import load_registration
from src.backtest.research import deflated_sharpe_for_run, run_research
from src.backtest.sleeve_a import STRESS, _chart, _period, _rel, benchmark_returns, load_market
from src.backtest.variants import VariantLog
from src.config import backtest_config, costs_config, limits
from src.signals.sleeve_a_trend import first_start
from src.signals.sleeve_a_v2 import SleeveAV2

ROOT = Path(__file__).resolve().parents[2]
PREREG = ROOT / "preregistration" / "sleeve_a_v2" / "prereg.md"
OUT = ROOT / "reports" / "backtests"
DAILY = 252
COLORS = {"V2-T1": "#2a78d6", "v1 T1 (failed)": "#eb6834", "Benchmark": "#1baf7a"}   # palette slots 1-3


def factory(params: dict) -> SleeveAV2:
    return SleeveAV2()


def run_all(md: MarketData) -> dict:
    reg = load_registration(PREREG)                     # real git checks
    start = first_start(md)
    grid = [{"rule": "v2 prereg Section 5"}]
    acc_cfg = backtest_config()["account"]
    base_acc = AccountSettings.from_config(fill="open")
    main = run_research(md, reg, factory, grid, start, costs=ConfiguredCost(), account=base_acc)
    pid = main.record["run_id"]
    runs = {}
    for k in costs_config()["stress_multipliers"]:
        runs[f"Costs x{k}"] = (ConfiguredCost(stress=k), base_acc)
    for nav in acc_cfg["nav_sensitivity"]:
        runs[f"Account {int(nav / acc_cfg['nav_base'])}x base"] = (ConfiguredCost(), AccountSettings.from_config(nav=nav, fill="open"))
    for lag in acc_cfg["settlement_lag_sensitivity"]:
        runs[f"Settlement {lag}-day lag"] = (ConfiguredCost(), AccountSettings.from_config(fill="open", settlement_lag=lag))
    sens = {label: run_research(md, reg, factory, grid, start, costs=c, account=a, mode="sensitivity", parent=pid)
            for label, (c, a) in runs.items()}
    return {"reg": reg, "start": start, "main": main, "sens": sens, "dsr": deflated_sharpe_for_run(pid)}


def v1_reference(log: VariantLog | None = None) -> pd.Series | None:
    """v1 T1's logged daily returns (for comparison only), or None if not available locally."""
    log = log or VariantLog()
    for r in log.trials("sleeve_a"):
        if r["strategy_id"] == "sleeve_a_trend" and r["config"]["account"]["fill"] == "open":
            try:
                return log.returns(r["run_id"]).rename("v1 T1 (failed)")
            except FileNotFoundError:
                return None
    return None


def evaluate(md: MarketData, res: dict) -> dict:
    lim = limits()
    wf = res["main"]
    r = wf.oos.returns
    rf = md.rf.reindex(r.index).rename("rf")
    b = benchmark_returns(md, wf.oos.nav.index[0], wf.oos.nav.index[-1]).reindex(r.index)
    sr, ir = m.sharpe(r, rf, DAILY), m.information_ratio(r, b, DAILY)
    dd, bdd = m.max_drawdown(r).max_drawdown, m.max_drawdown(b).max_drawdown
    crit = {
        "1. Sharpe >= 0.4 (net)": lim.holds("lifecycle.min_oos_sharpe", sr),
        "2. DSR >= 0.95 (raw N)": res["dsr"].passed,
        "3. Information ratio > 0 vs benchmark": ir > 0,
        "4. Max drawdown < benchmark's": dd < bdd,
    }
    return {"sharpe": sr, "ir": ir, "dd": dd, "bench_dd": bdd, "criteria": crit, "passes_1_4": all(crit.values()),
            "bench": b, "rf": rf}


def build_report(md: MarketData, res: dict, ev: dict, as_of: pd.Timestamp, v1: pd.Series | None,
                 out_dir: Path = OUT) -> Path:
    reg, wf, dsr = res["reg"], res["main"], res["dsr"]
    r, b, rf = wf.oos.returns, ev["bench"], ev["rf"]
    prefix = f"sleeve_a_v2_research_{day(as_of)}"
    img = out_dir / "img"
    curves = {"V2-T1": (1 + r).cumprod(), "Benchmark": (1 + b).cumprod()}
    if v1 is not None:
        curves["v1 T1 (failed)"] = (1 + v1.reindex(r.index).fillna(0.0)).cumprod()
    _chart(curves, img / f"{prefix}_growth.png", "Growth of 1, net of costs (log scale)", "Multiple of start",
           log=True, fmt=lambda v, _: f"{v:g}x", colors=COLORS)
    dds = {k: -m.drawdown_series(v.pct_change().fillna(v.iloc[0] - 1)) * 100 for k, v in curves.items()}
    _chart(dds, img / f"{prefix}_drawdown.png", "Drawdown from previous peak", "Below peak",
           fmt=lambda v, _: f"{v:.0f}%", lines=[(-limits()["breakers.sleeve_drawdown_freeze"] * 100, "Sleeve breaker 25%")],
           colors=COLORS)

    def stats(x):
        return {"cagr": m.annualized_return(x, DAILY), "vol": m.annualized_vol(x, DAILY),
                "sharpe": m.sharpe(x, rf.reindex(x.index).rename("rf"), DAILY),
                "sortino": m.sortino(x, rf.reindex(x.index).rename("rf"), DAILY), "dd": m.max_drawdown(x)}
    sv, sb = stats(r), stats(b)
    s1 = stats(v1.reindex(r.index).fillna(0.0)) if v1 is not None else None
    drag = m.cost_drag(wf.gross.returns.reindex(r.index), r, DAILY)
    w = wf.oos.weights
    cash = float((1 - w.sum(axis=1)).mean())
    n_held = float((w > 1e-9).sum(axis=1).mean())

    def mark(ok):
        return "PASS" if ok else "FAIL"
    crit_rows = [[k, mark(v)] for k, v in ev["criteria"].items()] + [["5. Lockbox (IPS Section 7)", "not run"]]
    v1c = (lambda f: f(s1)) if s1 else (lambda f: "n/a")
    sens_rows = [[label, pct(m.annualized_return(x.oos.returns, DAILY), 2),
                  num(m.sharpe(x.oos.returns, md.rf.reindex(x.oos.returns.index).rename("rf"), DAILY)),
                  pct(m.max_drawdown(x.oos.returns).max_drawdown), pct(m.turnover(x.oos.trades, x.oos.nav, DAILY), 0)]
                 for label, x in [("Research run", wf)] + list(res["sens"].items())]
    stress_rows = [[n, pct(_period(r, a, z)), pct(_period(v1, a, z)) if v1 is not None else "n/a", pct(_period(b, a, z))]
                   for n, (a, z) in STRESS.items()]
    years = pd.DataFrame({"V2": (1 + r).groupby(r.index.year).prod() - 1, "B": (1 + b).groupby(b.index.year).prod() - 1})
    yr_rows = [[str(y) + (" (part)" if y in (years.index[0], years.index[-1]) else ""), pct(v.V2), pct(v.B), pct(v.V2 - v.B)]
               for y, v in years.iterrows()]
    cand = "V2-T1" if ev["passes_1_4"] else None
    out = [
        "# Sleeve A v2 research results: time-series momentum, fully invested",
        "",
        f"Report date {day(as_of)} · Research window {day(r.index[0])} to {day(r.index[-1])} ({len(r):,} trading days) · "
        f"Pre-registration `{_rel(reg.source)}` (registered {day(reg.registered)}, IPS v3.1 Section 6)",
        "",
        "> **Research window only. The lockbox (2023-11-18 to 2026-11-18) has NOT been opened.** This design was "
        "made after Sleeve A v1 failed and targets the criterion v1 failed, so its research-window evidence is "
        "weaker than for a design fixed in advance (pre-registration Section 1).",
        "",
        "## Pass/fail against the pre-registration (Section 12)",
        "",
        table(["Criterion", "V2-T1"], crit_rows),
        "",
        table(["Value", "V2-T1", "v1 T1 (failed, for reference)", "Benchmark"], [
            ["Sharpe ratio, net", num(ev["sharpe"]), v1c(lambda s: num(s["sharpe"])), num(sb["sharpe"])],
            [f"Deflated Sharpe ratio (N = {dsr.n_trials}, raw)", f"{dsr.dsr:.3f}", "n/a", "n/a"],
            ["... luck hurdle, annualized Sharpe", num(dsr.sr0_annual), "n/a", "n/a"],
            ["... effective trials (information only)", num(dsr.n_eff, 2), "n/a", "n/a"],
            ["Information ratio vs benchmark", num(ev["ir"]), "n/a", "n/a"],
            ["Max drawdown", pct(ev["dd"]), v1c(lambda s: pct(s["dd"].max_drawdown)), pct(ev["bench_dd"])],
        ]),
        "",
        f"**Selection rule (pre-registered):** V2-T1 is the lockbox candidate if it passes criteria 1-4. "
        f"**Candidate: {cand or 'none (V2-T1 does not pass criteria 1-4)'}.**"
        + (" Opening its lockbox needs the owner's committed `preregistration/sleeve_a_v2/lockbox_approval.md`." if cand else ""),
        "",
        "## Results, net of costs (base case)",
        "",
        table(["Metric", "V2-T1", "v1 T1 (failed)", "Benchmark"], [
            ["Annualized return", pct(sv["cagr"], 2), v1c(lambda s: pct(s["cagr"], 2)), pct(sb["cagr"], 2)],
            ["Annualized volatility", pct(sv["vol"], 2), v1c(lambda s: pct(s["vol"], 2)), pct(sb["vol"], 2)],
            ["Sharpe ratio", num(sv["sharpe"]), v1c(lambda s: num(s["sharpe"])), num(sb["sharpe"])],
            ["Sortino ratio", num(sv["sortino"]), v1c(lambda s: num(s["sortino"])), num(sb["sortino"])],
            ["Max drawdown", pct(sv["dd"].max_drawdown), v1c(lambda s: pct(s["dd"].max_drawdown)), pct(sb["dd"].max_drawdown)],
            ["... peak to trough", f"{day(sv['dd'].peak)} to {day(sv['dd'].trough)}", "n/a",
             f"{day(sb['dd'].peak)} to {day(sb['dd'].trough)}"],
            ["Tracking error vs benchmark", pct(m.tracking_error(r, b, DAILY), 2), "n/a", "n/a"],
            ["Turnover, one-way per year", pct(m.turnover(wf.oos.trades, wf.oos.nav, DAILY), 0), "n/a", "n/a"],
            ["Return before costs / cost drag", f"{pct(drag.gross_annual, 2)} / {pct(drag.drag, 2)}", "n/a", "n/a"],
            ["Average cash share", pct(cash), "about 34%", "0%"],
            ["Average number of ETFs held", num(n_held, 1), "n/a", "9"],
        ]),
        "",
        f"![Growth of 1, Sleeve A v2 vs v1 and the equal-weight benchmark, log scale](img/{prefix}_growth.png)",
        "",
        f"![Drawdown from previous peak, Sleeve A v2 vs v1 and benchmark](img/{prefix}_drawdown.png)",
        "",
        "## Stress periods",
        "",
        table(["Period", "V2-T1", "v1 T1 (failed)", "Benchmark"], stress_rows),
        "",
        "## Sensitivity runs (not trials)",
        "",
        table(["Run", "Annualized return", "Sharpe", "Max drawdown", "Turnover"], sens_rows),
        "",
        "## Calendar-year returns, net",
        "",
        table(["Year", "V2-T1", "Benchmark", "Difference"], yr_rows),
        "",
        "## Caveats (pre-registration Section 15)",
        "",
        "- Data-informed design: built after v1's failure, aimed at the criterion v1 failed. The lockbox is the clean test.",
        "- Concentration: criteria 3 and 4 pull in opposite directions (more invested helps the IR, hurts drawdown).",
        "- Publication overlap; about 17 years and a few regimes; ETF proxies for futures.",
        "",
        "Method: pre-registration Sections 3-7; costs config/costs.yaml; every run in logs/backtests/variants.jsonl; "
        "v1 shown from its logged returns, not rerun. Percentages and ratios only.",
        "",
    ]
    path = out_dir / f"{prefix}.md"
    path.write_text(chr(10).join(out), encoding="utf-8")
    return path


def build_tearsheet(md: MarketData, res: dict, ev: dict, as_of: pd.Timestamp, ff_d, ff_m, out_dir: Path = OUT) -> Path:
    wf = res["main"]
    w = window_stats(wf.oos.returns.rename("V2-T1"), ev["bench"].rename("SPY"), ev["rf"], wf.oos.nav.index[0], ff_d, ff_m)
    a = w["60/40"]
    fm = w["ff_monthly"]
    rows = [
        ["Annualized return / volatility", f"{pct(a['cagr'], 2)} / {pct(a['vol'], 2)}"],
        ["Sharpe / Sortino", f"{num(a['sharpe'])} / {num(a['sortino'])}"],
        ["Max drawdown", pct(a["dd"].max_drawdown)],
        ["1-day VaR / ES, 95%", f"{pct(a['var'], 2)} / {pct(a['es'], 2)}"],
        ["Treynor (beta vs benchmark)", pct(a["treynor"], 2)],
        ["Beta vs benchmark, monthly", num(w["capm_monthly"]["HAC"].betas["MKT"])],
        ["Alpha vs benchmark, monthly (HAC t / OLS t)", f"{pct(w['capm_monthly']['HAC'].alpha_annual, 2)} "
         f"({num(w['capm_monthly']['HAC'].alpha_t)} / {num(w['capm_monthly']['nonrobust'].alpha_t)})"],
        ["Tracking error / information ratio", f"{pct(w['te'], 2)} / {num(w['ir'])}"],
        ["M-squared minus benchmark return", pct(w["m2"] - w["spy_arith"], 2)],
        ["FF6 alpha, monthly (HAC t / OLS t)", f"{pct(fm['HAC'].alpha_annual, 2)} ({num(fm['HAC'].alpha_t)} / "
         f"{num(fm['nonrobust'].alpha_t)})"],
    ] + [[f"FF6 {c} loading (HAC t)", f"{num(fm['HAC'].betas[c])} ({num(fm['HAC'].beta_t[c], 1)})"] for c in m.FF6_COLS]
    prefix = f"sleeve_a_v2_research_{day(as_of)}"
    out = [
        "# Tearsheet: Sleeve A v2 research window (lockbox not opened)",
        "",
        f"Report date {day(as_of)} · {day(w['start'])} to {day(w['end'])} · Net of costs, base case · "
        "Benchmark: equal-weight 9 Sleeve A ETFs, rebalanced monthly (IPS Section 3)",
        "",
        f"> An alpha is called real only if t > {num(limits()['measurement.alpha_t_stat_threshold'], 0)} (IPS Section 8). "
        "Simulated history, not live results.",
        "",
        table(["Metric", "V2-T1 (next open)"], rows),
        "",
        f"FF6: monthly, {w['ff_monthly_window'][2]} months; HAC t-stats with OLS beside.",
        "",
        f"![Growth of 1](img/{prefix}_growth.png)",
        "",
        f"![Drawdown](img/{prefix}_drawdown.png)",
        "",
        "Percentages and ratios only.",
        "",
    ]
    path = out_dir / f"{prefix}_tearsheet.md"
    path.write_text(chr(10).join(out), encoding="utf-8")
    return path


def main() -> None:
    from src.data.cache import now_et
    from src.data.french import load_factors
    md = load_market()
    res = run_all(md)
    ev = evaluate(md, res)
    d = res["dsr"]
    print("criteria:", ev["criteria"])
    print(f"sharpe {ev['sharpe']:.3f}  dsr {d.dsr:.4f} (N={d.n_trials}, hurdle {d.sr0_annual:.3f}, n_eff {d.n_eff:.2f})  "
          f"ir {ev['ir']:.3f}  dd {ev['dd']:.4f}  bench_dd {ev['bench_dd']:.4f}")
    as_of = pd.Timestamp(now_et().date())
    print(build_report(md, res, ev, as_of, v1_reference()))
    print(build_tearsheet(md, res, ev, as_of, load_factors("daily"), load_factors("monthly")))


if __name__ == "__main__":
    main()
