"""Sleeve A research runs (preregistration/sleeve_a_trend/prereg.md). The lockbox is NOT opened.

    .venv\\Scripts\\python.exe -m src.backtest.sleeve_a

Trials T1 (next-day open) and T2 (next-day close), each with the owner-approved sensitivity runs,
all through src/backtest/research.py (lockbox-enforced, logged). Writes a research report and an
IPS Section 8 tearsheet to reports/backtests/. Percentages and ratios only.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.analytics import metrics as m  # noqa: E402
from src.analytics.benchmarks import rebalanced_portfolio  # noqa: E402
from src.analytics.tearsheet import BASE, GRID, INK, INK2, MUTED, SURFACE, day, num, pct, table, window_stats  # noqa: E402
from src.backtest.costs import ConfiguredCost  # noqa: E402
from src.backtest.data import MarketData  # noqa: E402
from src.backtest.engine import AccountSettings  # noqa: E402
from src.backtest.lockbox import load_registration  # noqa: E402
from src.backtest.research import deflated_sharpe_for_run, run_research  # noqa: E402
from src.config import backtest_config, costs_config, limits, universe  # noqa: E402
from src.signals.sleeve_a_trend import SleeveATrend, first_start  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
PREREG = ROOT / "preregistration" / "sleeve_a_trend" / "prereg.md"
OUT = ROOT / "reports" / "backtests"
DAILY = 252
TRIALS = {"T1": "open", "T2": "close"}
COLORS = {"T1 (open)": "#2a78d6", "T2 (close)": "#eb6834", "Benchmark": "#1baf7a"}   # palette slots 1-3
STRESS = {"2008": ("2008-01-01", "2008-12-31"), "Feb-Mar 2020": ("2020-02-19", "2020-03-23"),
          "2022": ("2022-01-01", "2022-12-31")}


def factory(params: dict) -> SleeveATrend:
    return SleeveATrend()


def load_market() -> MarketData:
    from src.data.fred import daily_rf, load_dtb3
    from src.data.tiingo import load_prices
    syms = list(universe().sleeve_a) + list(universe().inverse_map.values())
    frames = {s: load_prices(s) for s in syms}
    return MarketData.from_tiingo(frames, daily_rf(load_dtb3(), frames["SPY"].index))


def benchmark_returns(md: MarketData, start, end) -> pd.Series:
    """IPS Section 3: equal-weight 9 Sleeve A ETFs, rebalanced monthly, total return, no costs."""
    u9 = list(universe().sleeve_a)
    rets = md.tr[u9].pct_change(fill_method=None).loc[start:end].iloc[1:]
    return rebalanced_portfolio(rets, {s: 1 / len(u9) for s in u9}).rename("Benchmark")


def run_all(md: MarketData) -> dict:
    reg = load_registration(PREREG)                     # real git checks: committed, clean, not post-dated
    start = first_start(md)
    acc_cfg = backtest_config()["account"]
    grid = [{"rule": "prereg Section 4-5"}]
    out = {"reg": reg, "start": start, "trials": {}, "sens": {}}
    for t, fill in TRIALS.items():                       # research trials first, so the DSR sees N = 2
        out["trials"][t] = run_research(md, reg, factory, grid, start, costs=ConfiguredCost(),
                                        account=AccountSettings.from_config(fill=fill))
    for t, fill in TRIALS.items():
        pid = out["trials"][t].record["run_id"]
        runs = {}
        for k in costs_config()["stress_multipliers"]:
            runs[f"Costs x{k}"] = (ConfiguredCost(stress=k), AccountSettings.from_config(fill=fill))
        for nav in acc_cfg["nav_sensitivity"]:
            runs[f"Account {int(nav / acc_cfg['nav_base'])}x base"] = (ConfiguredCost(),
                                                                      AccountSettings.from_config(nav=nav, fill=fill))
        for lag in acc_cfg["settlement_lag_sensitivity"]:
            runs[f"Settlement {lag}-day lag"] = (ConfiguredCost(), AccountSettings.from_config(fill=fill, settlement_lag=lag))
        out["sens"][t] = {label: run_research(md, reg, factory, grid, start, costs=c, account=a, mode="sensitivity",
                                              parent=pid) for label, (c, a) in runs.items()}
    out["dsr"] = {t: deflated_sharpe_for_run(wf.record["run_id"]) for t, wf in out["trials"].items()}
    return out


def evaluate(md: MarketData, res: dict) -> dict:
    lim = limits()
    ev = {}
    for t, wf in res["trials"].items():
        r = wf.oos.returns
        rf = md.rf.reindex(r.index).rename("rf")
        b = benchmark_returns(md, wf.oos.nav.index[0], wf.oos.nav.index[-1]).reindex(r.index)
        sr = m.sharpe(r, rf, DAILY)
        ir = m.information_ratio(r, b, DAILY)
        dd, bdd = m.max_drawdown(r).max_drawdown, m.max_drawdown(b).max_drawdown
        dsr = res["dsr"][t]
        crit = {
            "1. Sharpe >= 0.4 (net)": lim.holds("lifecycle.min_oos_sharpe", sr),
            "2. DSR >= 0.95 (raw N)": dsr.passed,
            "3. Information ratio > 0 vs benchmark": ir > 0,
            "4. Max drawdown < benchmark's": dd < bdd,
        }
        ev[t] = {"sharpe": sr, "ir": ir, "dd": dd, "bench_dd": bdd, "dsr": dsr, "criteria": crit,
                 "passes_1_4": all(crit.values()), "bench": b, "rf": rf}
    passers = [t for t in ev if ev[t]["passes_1_4"]]
    ev["candidate"] = max(passers, key=lambda t: ev[t]["sharpe"]) if passers else None
    return ev


# --- report ---------------------------------------------------------------------------------

def _chart(series: dict, path: Path, title: str, ylabel: str, log=False, fmt=None, lines=(), colors=None):
    colors = colors or COLORS
    fig, ax = plt.subplots(figsize=(9, 3.4), facecolor=SURFACE)
    for name, s in series.items():
        ax.plot(s.index, s, color=colors[name], linewidth=1.3, label=name)
    for level, text in lines:
        ax.axhline(level, color=MUTED, linewidth=0.9, linestyle=(0, (4, 3)), zorder=1)
        ax.annotate(text, xy=(1.0, level), xycoords=("axes fraction", "data"), xytext=(6, 0),
                    textcoords="offset points", va="center", fontsize=7.5, color=INK2)
    if log:
        ax.set_yscale("log")
    if fmt:
        ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(fmt))
    ax.set_facecolor(SURFACE)
    ax.set_title(title, loc="left", color=INK, fontsize=11, fontweight="bold", pad=10)
    ax.set_ylabel(ylabel, color=INK2, fontsize=9)
    ax.tick_params(colors=MUTED, labelsize=8, length=0)
    ax.grid(axis="y", color=GRID, linewidth=0.6)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(BASE)
    ax.legend(loc="upper left" if log else "lower left", frameon=False, fontsize=8, labelcolor=INK2)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150, facecolor=SURFACE, bbox_inches="tight")
    plt.close(fig)


def _rel(source: str) -> str:
    try:
        return Path(source).resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return source


def _period(r: pd.Series, a, b) -> float:
    seg = r.loc[a:b]
    return float((1 + seg).prod() - 1) if len(seg) else float("nan")


def build_report(md: MarketData, res: dict, ev: dict, as_of: pd.Timestamp, out_dir: Path = OUT) -> Path:
    reg = res["reg"]
    t1, t2 = res["trials"]["T1"], res["trials"]["T2"]
    bench = ev["T1"]["bench"]
    prefix = f"sleeve_a_trend_research_{day(as_of)}"
    img = out_dir / "img"
    curves = {"T1 (open)": (1 + t1.oos.returns).cumprod(), "T2 (close)": (1 + t2.oos.returns).cumprod(),
              "Benchmark": (1 + bench).cumprod()}
    _chart(curves, img / f"{prefix}_growth.png", "Growth of 1, net of costs (log scale)", "Multiple of start",
           log=True, fmt=lambda v, _: f"{v:g}x")
    dds = {k: -m.drawdown_series(v.pct_change().fillna(v.iloc[0] - 1)) * 100 for k, v in curves.items()}
    _chart(dds, img / f"{prefix}_drawdown.png", "Drawdown from previous peak", "Below peak",
           fmt=lambda v, _: f"{v:.0f}%", lines=[(-limits()["breakers.sleeve_drawdown_freeze"] * 100, "Sleeve breaker 25%")])

    def col(t):
        e, wf = ev[t], res["trials"][t]
        r = wf.oos.returns
        drag = m.cost_drag(wf.gross.returns.reindex(r.index), r, DAILY)
        w = wf.oos.weights
        inv = w[[c for c in ("SH", "PSQ") if c in w]].sum(axis=1) if any(c in w for c in ("SH", "PSQ")) else w.iloc[:, 0] * 0
        return {
            "cagr": m.annualized_return(r, DAILY), "vol": m.annualized_vol(r, DAILY), "sharpe": e["sharpe"],
            "sortino": m.sortino(r, e["rf"], DAILY), "dd": m.max_drawdown(r), "ir": e["ir"],
            "te": m.tracking_error(r, e["bench"], DAILY), "turnover": m.turnover(wf.oos.trades, wf.oos.nav, DAILY),
            "drag": drag, "cash": float((1 - w.sum(axis=1)).mean()), "inv_share": float((inv > 0).mean()),
        }
    c1, c2 = col("T1"), col("T2")
    b_rf = ev["T1"]["rf"]
    b = {"cagr": m.annualized_return(bench, DAILY), "vol": m.annualized_vol(bench, DAILY),
         "sharpe": m.sharpe(bench, b_rf, DAILY), "sortino": m.sortino(bench, b_rf, DAILY), "dd": m.max_drawdown(bench)}

    def mark(ok):
        return "PASS" if ok else "FAIL"

    crit_rows = []
    for k in ev["T1"]["criteria"]:
        crit_rows.append([k, mark(ev["T1"]["criteria"][k]), mark(ev["T2"]["criteria"][k])])
    crit_rows.append(["5. Lockbox (IPS Section 7)", "not run", "not run"])
    sens_rows = []
    for t in ("T1", "T2"):
        for label, wf in [("Research run", res["trials"][t])] + list(res["sens"][t].items()):
            rr = wf.oos.returns
            sens_rows.append([t, label, pct(m.annualized_return(rr, DAILY), 2),
                              num(m.sharpe(rr, md.rf.reindex(rr.index).rename("rf"), DAILY)),
                              pct(m.max_drawdown(rr).max_drawdown), pct(m.turnover(wf.oos.trades, wf.oos.nav, DAILY), 0)])
    stress_rows = [[name, pct(_period(t1.oos.returns, a, z)), pct(_period(t2.oos.returns, a, z)), pct(_period(bench, a, z))]
                   for name, (a, z) in STRESS.items()]
    years = pd.DataFrame({"T1": (1 + t1.oos.returns).groupby(t1.oos.returns.index.year).prod() - 1,
                          "T2": (1 + t2.oos.returns).groupby(t2.oos.returns.index.year).prod() - 1,
                          "B": (1 + bench).groupby(bench.index.year).prod() - 1})
    yr_rows = [[str(y) + (" (part)" if y in (years.index[0], years.index[-1]) else ""), pct(v.T1), pct(v.T2), pct(v.B)]
               for y, v in years.iterrows()]
    cand = ev["candidate"]
    d1, d2 = ev["T1"]["dsr"], ev["T2"]["dsr"]
    r = t1.oos.returns
    out = [
        "# Sleeve A research results: time-series momentum",
        "",
        f"Report date {day(as_of)} · Research window {day(r.index[0])} to {day(r.index[-1])} "
        f"({len(r):,} trading days) · Pre-registration `{_rel(reg.source)}` "
        f"(registered {day(reg.registered)})",
        "",
        "> **Research window only. The lockbox (2023-11-18 to 2026-11-18) has NOT been opened.** Under IPS "
        "Section 3's honesty clause this simulated history is not evidence of skill; under Section 7 no "
        "strategy trades until the owner promotes it.",
        "",
        "## Pass/fail against the pre-registration (Section 12)",
        "",
        table(["Criterion", "T1 (next open)", "T2 (next close)"], crit_rows),
        "",
        table(["Value", "T1", "T2", "Benchmark"], [
            ["Sharpe ratio, net", num(ev["T1"]["sharpe"]), num(ev["T2"]["sharpe"]), num(b["sharpe"])],
            ["Deflated Sharpe ratio (N = 2, raw)", f"{d1.dsr:.3f}", f"{d2.dsr:.3f}", "n/a"],
            ["... luck hurdle, annualized Sharpe", num(d1.sr0_annual), num(d2.sr0_annual), "n/a"],
            ["Information ratio vs benchmark", num(ev["T1"]["ir"]), num(ev["T2"]["ir"]), "n/a"],
            ["Max drawdown", pct(ev["T1"]["dd"]), pct(ev["T2"]["dd"]), pct(ev["T1"]["bench_dd"])],
        ]),
        "",
        f"**Selection rule (pre-registered):** among trials passing criteria 1-4, the higher Sharpe is the "
        f"lockbox candidate. **Candidate: {cand or 'none (neither trial passes criteria 1-4)'}.**"
        + (" Opening its lockbox needs the owner's committed `lockbox_approval.md`." if cand else ""),
        "",
        "## Results, net of costs (base case)",
        "",
        table(["Metric", "T1 (open)", "T2 (close)", "Benchmark"], [
            ["Annualized return", pct(c1["cagr"], 2), pct(c2["cagr"], 2), pct(b["cagr"], 2)],
            ["Annualized volatility", pct(c1["vol"], 2), pct(c2["vol"], 2), pct(b["vol"], 2)],
            ["Sharpe ratio", num(c1["sharpe"]), num(c2["sharpe"]), num(b["sharpe"])],
            ["Sortino ratio", num(c1["sortino"]), num(c2["sortino"]), num(b["sortino"])],
            ["Max drawdown", pct(c1["dd"].max_drawdown), pct(c2["dd"].max_drawdown), pct(b["dd"].max_drawdown)],
            ["... peak to trough", f"{day(c1['dd'].peak)} to {day(c1['dd'].trough)}",
             f"{day(c2['dd'].peak)} to {day(c2['dd'].trough)}", f"{day(b['dd'].peak)} to {day(b['dd'].trough)}"],
            ["Tracking error vs benchmark", pct(c1["te"], 2), pct(c2["te"], 2), "n/a"],
            ["Turnover, one-way per year", pct(c1["turnover"], 0), pct(c2["turnover"], 0), "n/a"],
            ["Return before costs / cost drag", f"{pct(c1['drag'].gross_annual, 2)} / {pct(c1['drag'].drag, 2)}",
             f"{pct(c2['drag'].gross_annual, 2)} / {pct(c2['drag'].drag, 2)}", "n/a"],
            ["Average cash share", pct(c1["cash"]), pct(c2["cash"]), "0%"],
            ["Share of days holding SH or PSQ", pct(c1["inv_share"]), pct(c2["inv_share"]), "n/a"],
        ]),
        "",
        f"![Growth of 1, Sleeve A T1 and T2 vs equal-weight benchmark, log scale](img/{prefix}_growth.png)",
        "",
        f"![Drawdown from previous peak, Sleeve A vs benchmark](img/{prefix}_drawdown.png)",
        "",
        "## Stress periods",
        "",
        table(["Period", "T1", "T2", "Benchmark"], stress_rows),
        "",
        "## Sensitivity runs (not trials)",
        "",
        table(["Trial", "Run", "Annualized return", "Sharpe", "Max drawdown", "Turnover"], sens_rows),
        "",
        "## Calendar-year returns, net",
        "",
        table(["Year", "T1", "T2", "Benchmark"], yr_rows),
        "",
        "## Caveats (pre-registration Section 15)",
        "",
        "- The hypothesis comes from research whose sample overlaps this window; the lockbox is the clean test.",
        "- T2 was suggested by Phase 2 results on overlapping SPY data; it is counted as a trial (N = 2).",
        "- About 17 years of data, dominated by a few regimes. ETFs, not the paper's futures.",
        "",
        "Method: pre-registration Sections 3-7; costs config/costs.yaml; every run in logs/backtests/variants.jsonl. "
        "Percentages and ratios only.",
        "",
    ]
    path = out_dir / f"{prefix}.md"
    path.write_text(chr(10).join(out), encoding="utf-8")
    return path


def build_tearsheet(md: MarketData, res: dict, ev: dict, as_of: pd.Timestamp, ff_d, ff_m, out_dir: Path = OUT) -> Path:
    """IPS Section 8 metrics for both trials; relative metrics vs the IPS Section 3 benchmark."""
    prefix = f"sleeve_a_trend_research_{day(as_of)}"
    ws = {}
    for t in ("T1", "T2"):
        wf = res["trials"][t]
        r = wf.oos.returns.rename(t)
        ws[t] = window_stats(r, ev[t]["bench"].rename("SPY"), ev[t]["rf"], wf.oos.nav.index[0], ff_d, ff_m)
    rows = []
    for label, f in [
        ("Annualized return", lambda w: pct(w["60/40"]["cagr"], 2)), ("Annualized volatility", lambda w: pct(w["60/40"]["vol"], 2)),
        ("Sharpe ratio", lambda w: num(w["60/40"]["sharpe"])), ("Sortino ratio", lambda w: num(w["60/40"]["sortino"])),
        ("Max drawdown", lambda w: pct(w["60/40"]["dd"].max_drawdown)),
        ("1-day VaR / ES, 95%", lambda w: f"{pct(w['60/40']['var'], 2)} / {pct(w['60/40']['es'], 2)}"),
        ("Treynor (beta vs benchmark)", lambda w: pct(w["60/40"]["treynor"], 2)),
        ("Beta vs benchmark, monthly", lambda w: num(w["capm_monthly"]["HAC"].betas["MKT"])),
        ("Alpha vs benchmark, monthly (HAC t / OLS t)", lambda w: f"{pct(w['capm_monthly']['HAC'].alpha_annual, 2)} "
         f"({num(w['capm_monthly']['HAC'].alpha_t)} / {num(w['capm_monthly']['nonrobust'].alpha_t)})"),
        ("Tracking error / information ratio", lambda w: f"{pct(w['te'], 2)} / {num(w['ir'])}"),
        ("M-squared minus benchmark return", lambda w: pct(w["m2"] - w["spy_arith"], 2)),
        ("FF6 alpha, monthly (HAC t / OLS t)", lambda w: f"{pct(w['ff_monthly']['HAC'].alpha_annual, 2)} "
         f"({num(w['ff_monthly']['HAC'].alpha_t)} / {num(w['ff_monthly']['nonrobust'].alpha_t)})"),
    ] + [(f"FF6 {c} loading (HAC t)", (lambda c: lambda w: f"{num(w['ff_monthly']['HAC'].betas[c])} "
                                       f"({num(w['ff_monthly']['HAC'].beta_t[c], 1)})")(c)) for c in m.FF6_COLS]:
        rows.append([label, f(ws["T1"]), f(ws["T2"])])
    fm_end = ws["T1"]["ff_monthly_window"]
    out = [
        "# Tearsheet: Sleeve A research window (lockbox not opened)",
        "",
        f"Report date {day(as_of)} · {day(ws['T1']['start'])} to {day(ws['T1']['end'])} · Net of costs, base case · "
        f"Benchmark: equal-weight 9 Sleeve A ETFs, rebalanced monthly (IPS Section 3)",
        "",
        f"> An alpha is called real only if t > {num(limits()['measurement.alpha_t_stat_threshold'], 0)} (IPS Section 8). "
        "Simulated history, not live results (IPS Section 3).",
        "",
        table(["Metric", "T1 (next open)", "T2 (next close)"], rows),
        "",
        f"FF6 regression: monthly, {fm_end[2]} months to {day(fm_end[1])[:7]}; Ken French factors; HAC (Newey-West) t-stats with OLS beside.",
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
    for t in ("T1", "T2"):
        e = ev[t]
        print(t, {k: v for k, v in e["criteria"].items()}, "sharpe", round(e["sharpe"], 3), "dsr", round(e["dsr"].dsr, 4),
              "ir", round(e["ir"], 3), "dd", round(e["dd"], 4), "bench_dd", round(e["bench_dd"], 4))
    print("candidate:", ev["candidate"])
    as_of = pd.Timestamp(now_et().date())
    print(build_report(md, res, ev, as_of))
    print(build_tearsheet(md, res, ev, as_of, load_factors("daily"), load_factors("monthly")))


if __name__ == "__main__":
    main()
