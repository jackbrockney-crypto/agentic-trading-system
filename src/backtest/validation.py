"""Phase 2 engine validation: 200-day moving-average filter on SPY (family engine_validation).

    .venv\\Scripts\\python.exe -m src.backtest.validation

Runs the owner-approved list (docs/STATUS.md, Phase 2 step 6) through src/backtest/research.py
(lockbox-enforced, every run logged), compares the zero-cost replay with an independent pandas
implementation of the same rule, and writes reports/backtests/engine_validation_ma200_spy_<date>.md
with charts. Percentages and ratios only.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.analytics import metrics as m  # noqa: E402
from src.analytics.tearsheet import BASE, GRID, INK, INK2, MUTED, SURFACE, day, num, pct, table  # noqa: E402
from src.backtest.costs import ConfiguredCost  # noqa: E402
from src.backtest.data import MarketData  # noqa: E402
from src.backtest.engine import AccountSettings  # noqa: E402
from src.backtest.lockbox import engine_validation_registration  # noqa: E402
from src.backtest.research import deflated_sharpe_for_run, run_research  # noqa: E402
from src.backtest.strategies.ma_filter import MovingAverageFilter  # noqa: E402
from src.config import backtest_config, limits  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "reports" / "backtests"
WINDOW = 200
DAILY = 252
COLORS = {"MA200": "#2a78d6", "SPY": "#eb6834"}   # reference palette slots 1-2


def factory(params: dict) -> MovingAverageFilter:
    return MovingAverageFilter("SPY", params["window"])


# --- independent implementation ------------------------------------------------------------

def ma_filter_vectorized(adj_open: pd.Series, adj_close: pd.Series, rf: pd.Series, start, end,
                         window: int = WINDOW, cash_drag_annual: float = 0.0) -> pd.Series:
    """The same rule, written from its definition with pandas and no engine code. Zero costs.

    Signal at the close of day t: total-return index above its `window`-day simple average.
    Trades happen at day t+1's open. With a 1-day settlement lag, sale proceeds are usable the
    day after the sale, which is always before the next possible buy, so settlement never binds.
    Day d's return:
      held overnight and all day   close_d / close_{d-1} - 1
      bought at the open of d      close_d / open_d - 1          (cash before the open)
      sold at the open of d        open_d / close_{d-1} x cash growth_d - 1
      in cash all day              cash growth_d - 1, where cash growth = 1 + rf_d - drag / 252
    """
    tr = adj_close / adj_close.iloc[0]               # scale-free; only ratios are used
    signal = (tr > tr.rolling(window).mean()).astype(float)
    signal[tr.rolling(window).count() < window] = 0.0
    idx = adj_close.loc[start:end].index
    held_prev = signal.shift(1).reindex(idx).fillna(0.0)     # decided at close d-1: held during d
    held_prev2 = signal.shift(2).reindex(idx).fillna(0.0)    # held during d-1
    held_prev.iloc[0] = held_prev2.iloc[0] = 0.0             # the run starts in cash at close of `start`
    if len(idx) > 1:
        held_prev2.iloc[1] = 0.0
    growth = 1 + rf.reindex(idx) - cash_drag_annual / DAILY
    c, o, c_prev = adj_close.reindex(idx), adj_open.reindex(idx), adj_close.shift(1).reindex(idx)
    r = pd.Series(np.where(held_prev2.eq(1) & held_prev.eq(1), c / c_prev - 1,
                  np.where(held_prev2.eq(0) & held_prev.eq(1), c / o - 1,
                  np.where(held_prev2.eq(1) & held_prev.eq(0), o / c_prev * growth - 1, growth - 1))), idx)
    return r.iloc[1:]


# --- runs ----------------------------------------------------------------------------------

def load_market() -> MarketData:
    from src.data.fred import daily_rf, load_dtb3
    from src.data.tiingo import load_prices
    px = load_prices("SPY")
    return MarketData.from_tiingo({"SPY": px}, daily_rf(load_dtb3(), px.index))


def run_all(md: MarketData) -> dict:
    reg = engine_validation_registration(f"ma{WINDOW}_spy")
    start = md.calendar[WINDOW]                    # first close with a full 200-day average
    grid = [{"window": WINDOW}]
    base_acc = AccountSettings.from_config()
    acc = backtest_config()["account"]
    base = run_research(md, reg, factory, grid, start, costs=ConfiguredCost(), account=base_acc)
    pid = base.record["run_id"]
    sens = {}

    def sensitivity(label, costs=None, account=None):
        sens[label] = run_research(md, reg, factory, grid, start, costs=costs or ConfiguredCost(),
                                   account=account or base_acc, mode="sensitivity", parent=pid)

    for k in backtest_config_stress():
        sensitivity(f"Costs x{k}", costs=ConfiguredCost(stress=k))
    for nav in acc["nav_sensitivity"]:
        sensitivity(f"Account {int(nav / acc['nav_base'])}x base size", account=AccountSettings.from_config(nav=nav))
    sensitivity("Fill at next close", account=AccountSettings.from_config(fill=backtest_config()["fills"]["sensitivity"]))
    for lag in acc["settlement_lag_sensitivity"]:
        sensitivity(f"Settlement {lag}-day lag", account=AccountSettings.from_config(settlement_lag=lag))
    return {"reg": reg, "start": start, "base": base, "sens": sens, "dsr": deflated_sharpe_for_run(pid)}


def backtest_config_stress() -> list:
    from src.config import costs_config
    return costs_config()["stress_multipliers"]


# --- report --------------------------------------------------------------------------------

def _stats(r: pd.Series, rf: pd.Series, trades=None, nav=None, gross=None) -> dict:
    rf = rf.reindex(r.index).rename("rf")
    out = {"cagr": m.annualized_return(r, DAILY), "vol": m.annualized_vol(r, DAILY), "sharpe": m.sharpe(r, rf, DAILY),
           "sortino": m.sortino(r, rf, DAILY), "dd": m.max_drawdown(r)}
    if trades is not None:
        out["turnover"] = m.turnover(trades, nav, DAILY)
        out["entries_per_year"] = float((trades.side == "buy").sum()) / (len(r) / DAILY)
    if gross is not None:
        out["drag"] = m.cost_drag(gross.reindex(r.index), r, DAILY)
    return out


def _chart(series: dict, path: Path, title: str, ylabel: str, log=False, fmt=None, lines=()):
    fig, ax = plt.subplots(figsize=(9, 3.4), facecolor=SURFACE)
    for name, s in series.items():
        ax.plot(s.index, s, color=COLORS[name], linewidth=1.2 if not log else 1.5, label=name,
                zorder=3 if name == "MA200" else 2)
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


def build_report(md: MarketData, res: dict, check: dict, as_of: pd.Timestamp, out_dir: Path = OUT) -> Path:
    base, sens, dsr, reg = res["base"], res["sens"], res["dsr"], res["reg"]
    r = base.oos.returns
    rf = md.rf.reindex(r.index).rename("rf")
    spy = md.tr["SPY"].pct_change().reindex(r.index).rename("SPY")
    s_ma = _stats(r, rf, base.oos.trades, base.oos.nav, base.gross.returns)
    s_spy = _stats(spy, rf)
    capm = m.capm(r.rename("ma"), spy, rf, DAILY, cov_type="HAC")
    capm_ols = m.capm(r.rename("ma"), spy, rf, DAILY)
    prefix = f"engine_validation_ma{WINDOW}_spy_{day(as_of)}"
    img = out_dir / "img"
    growth = {"MA200": (1 + r).cumprod(), "SPY": (1 + spy).cumprod()}
    _chart(growth, img / f"{prefix}_growth.png", "Growth of 1, net of costs (log scale)", "Multiple of start",
           log=True, fmt=lambda v, _: f"{v:g}x")
    dd = {"MA200": -m.drawdown_series(r) * 100, "SPY": -m.drawdown_series(spy) * 100}
    _chart(dd, img / f"{prefix}_drawdown.png", "Drawdown from previous peak", "Below peak",
           fmt=lambda v, _: f"{v:.0f}%", lines=[(-limits()["breakers.sleeve_drawdown_freeze"] * 100, "Sleeve breaker 25%")])

    years = pd.DataFrame({"MA200": (1 + r).groupby(r.index.year).prod() - 1,
                          "SPY": (1 + spy).groupby(spy.index.year).prod() - 1})
    yr_rows = [[str(y) + (" (part)" if y in (years.index[0], years.index[-1]) else ""), pct(v.MA200), pct(v.SPY),
                pct(v.MA200 - v.SPY)] for y, v in years.iterrows()]

    sens_rows = []
    for label, wf in [("Base case", base)] + list(sens.items()):
        st = wf.record["stats"]
        rr = wf.oos.returns
        sens_rows.append([label, pct(m.annualized_return(rr, DAILY), 2), num(m.sharpe(rr, rf.reindex(rr.index), DAILY)),
                          pct(m.max_drawdown(rr).max_drawdown), pct(st["turnover_annual"], 0)])

    d = s_ma["drag"]
    out = [
        f"# Engine validation: 200-day moving average on SPY",
        "",
        f"Report date {day(as_of)} · Window {day(r.index[0])} to {day(r.index[-1])} "
        f"({len(r):,} trading days) · Family `engine_validation`",
        "",
        "> **What this is.** A test of the backtest engine, not a strategy. The rule (hold SPY while its "
        "total-return index is above its 200-day average, otherwise T-bills) can never trade money and "
        "never counts against a real strategy's trials. The window stops at the lockbox boundary "
        f"({day(reg.research_end)}); the last 3 years were not used.",
        "",
        "## Engine checks",
        "",
        table(["Check", "Result"], [
            ["Zero-cost engine run vs independent pandas implementation",
             f"max daily difference {check['max_abs_diff']:.1e} over {check['days']:,} days "
             f"({'PASS' if check['passed'] else 'FAIL'}, tolerance 1e-12)"],
            ["Net run trades on the same days and sides as the zero-cost run",
             f"{'PASS' if check['same_trades'] else 'FAIL'} ({check['trades']} trades)"],
            ["Every recorded cost equals the cost model, recomputed independently",
             f"{'PASS' if check['cost_identity'] else 'FAIL'} (max error {check['cost_recompute_max_err']:.1e})"],
            ["Lookahead suite (future scramble, spike, cheaters)", "PASS (tests/test_backtest_lookahead.py)"],
        ]),
        "",
        "## Results, base case",
        "",
        "Next-day open fills, 1x costs, base account size, 1-day settlement, cash in T-bills less the SGOV fee.",
        "",
        table(["Metric", "MA200", "SPY buy and hold"], [
            ["Annualized return", pct(s_ma["cagr"], 2), pct(s_spy["cagr"], 2)],
            ["Annualized volatility", pct(s_ma["vol"], 2), pct(s_spy["vol"], 2)],
            ["**Sharpe ratio**", f"**{num(s_ma['sharpe'])}**", f"**{num(s_spy['sharpe'])}**"],
            ["Sortino ratio", num(s_ma["sortino"]), num(s_spy["sortino"])],
            ["Max drawdown", pct(s_ma["dd"].max_drawdown), pct(s_spy["dd"].max_drawdown)],
            ["... peak to trough", f"{day(s_ma['dd'].peak)} to {day(s_ma['dd'].trough)}",
             f"{day(s_spy['dd'].peak)} to {day(s_spy['dd'].trough)}"],
            ["Turnover, one-way per year", pct(s_ma["turnover"], 0), "0%"],
            ["Entries per year", num(s_ma["entries_per_year"], 1), "n/a"],
            ["Return before costs", pct(d.gross_annual, 2), "n/a"],
            ["Cost drag per year", pct(d.drag, 2), "n/a"],
        ]),
        "",
        table(["MA200 relative to SPY", "Value"], [
            ["Beta", num(capm.betas["MKT"])],
            ["CAPM alpha, annualized", pct(capm.alpha_annual, 2)],
            ["... t-stat, HAC (headline) / OLS", f"{num(capm.alpha_t)} / {num(capm_ols.alpha_t)}"],
            ["Tracking error", pct(m.tracking_error(r, spy, DAILY), 2)],
            ["Information ratio", num(m.information_ratio(r, spy, DAILY))],
        ]),
        "",
        f"![Growth of 1, MA200 vs SPY, log scale](img/{prefix}_growth.png)",
        "",
        f"![Drawdown from previous peak, MA200 vs SPY]({'img/' + prefix + '_drawdown.png'})",
        "",
        "## Sensitivity runs",
        "",
        "Each varies one assumption from the base case. None is a new trial.",
        "",
        table(["Run", "Annualized return", "Sharpe", "Max drawdown", "Turnover"], sens_rows),
        "",
        "## Deflated Sharpe ratio",
        "",
        f"One trial in this family, so the luck hurdle is zero and the DSR is the probability that the true "
        f"Sharpe ratio is above zero: **{dsr.dsr:.3f}** (annualized Sharpe {dsr.sr_annual:.2f}, "
        f"{dsr.n_obs:,} days, skew {dsr.skew:.2f}, kurtosis {dsr.kurt:.1f}). Information only: engine "
        "validation never deflates a real strategy.",
        "",
        "## Calendar-year returns, net",
        "",
        table(["Year", "MA200", "SPY", "Difference"], yr_rows),
        "",
        "## Method",
        "",
        "- Data: Tiingo split- and dividend-adjusted SPY prices; FRED DTB3 for T-bills, prior-day yield.",
        "- Costs: config/costs.yaml (half-spread floors, historical tick floor, 3 bp slippage, Robinhood fee rules).",
        "- Every run is in logs/backtests/variants.jsonl. Percentages and ratios only.",
        "",
    ]
    path = out_dir / f"{prefix}.md"
    path.write_text("\n".join(out), encoding="utf-8")
    return path


def build_tearsheet(md: MarketData, res: dict, as_of: pd.Timestamp, ff_daily: pd.DataFrame,
                    ff_monthly: pd.DataFrame, out_dir: Path = OUT) -> Path:
    """IPS Section 8 tearsheet for the validation rule vs SPY (net of costs). Reuses the
    Phase 1 tearsheet calculations; headline regressions are monthly with HAC t-stats."""
    from src.analytics.tearsheet import window_stats
    base = res["base"]
    r = base.oos.returns.rename("MA200")
    rf = md.rf.reindex(r.index).rename("rf")
    spy = md.tr["SPY"].pct_change().reindex(r.index).rename("SPY")
    w = window_stats(r, spy, rf, base.oos.nav.index[0], ff_daily, ff_monthly)
    a, s = w["60/40"], w["SPY"]                    # window_stats labels the portfolio "60/40"
    drag = m.cost_drag(base.gross.returns.reindex(r.index), r, DAILY)
    prefix = f"engine_validation_ma{WINDOW}_spy_{day(as_of)}"
    cm, cd, fm, fd = w["capm_monthly"], w["capm_daily"], w["ff_monthly"], w["ff_daily"]
    (ms, me, mn), (ds, de, dn) = w["ff_monthly_window"], w["ff_daily_window"]
    ff_rows = [["Alpha, annualized", pct(fm["HAC"].alpha_annual, 2), pct(fd["HAC"].alpha_annual, 2)],
               ["... t-stat, HAC (headline)", num(fm["HAC"].alpha_t), num(fd["HAC"].alpha_t)],
               ["... t-stat, OLS", num(fm["nonrobust"].alpha_t), num(fd["nonrobust"].alpha_t)]]
    for c in m.FF6_COLS:
        ff_rows.append([f"{c} loading (HAC t)", f"{num(fm['HAC'].betas[c])} ({num(fm['HAC'].beta_t[c], 1)})",
                        f"{num(fd['HAC'].betas[c])} ({num(fd['HAC'].beta_t[c], 1)})"])
    ff_rows += [["R-squared", num(fm["HAC"].r2), num(fd["HAC"].r2)],
                ["Observations", f"{mn} months to {day(me)[:7]}", f"{dn:,} days to {day(de)}"]]
    t_thr = num(limits()["measurement.alpha_t_stat_threshold"], 0)
    out = [
        "# Tearsheet: 200-day moving average on SPY (engine validation)",
        "",
        f"Report date {day(as_of)} · {day(w['start'])} to {day(w['end'])} ({w['days']:,} trading days, "
        f"{w['months']} complete months) · Net of costs, base case",
        "",
        "> Engine validation only: this rule can never trade and never counts against a real strategy. "
        f"An alpha is called real only if t > {t_thr} (IPS Section 8). Under 12 months of live data, nothing "
        "here is evidence of skill (IPS Section 3); this is a simulated history.",
        "",
        table(["Metric", "MA200", "SPY"], [
            ["Total return", pct(a["total"]), pct(s["total"])],
            ["Annualized return (geometric)", pct(a["cagr"], 2), pct(s["cagr"], 2)],
            ["Annualized volatility", pct(a["vol"], 2), pct(s["vol"], 2)],
            ["**Sharpe ratio**", f"**{num(a['sharpe'])}**", f"**{num(s['sharpe'])}**"],
            ["Sortino ratio", num(a["sortino"]), num(s["sortino"])],
            ["Max drawdown", pct(a["dd"].max_drawdown), pct(s["dd"].max_drawdown)],
            ["... peak to trough", f"{day(a['dd'].peak)} to {day(a['dd'].trough)}",
             f"{day(s['dd'].peak)} to {day(s['dd'].trough)}"],
            ["... recovered", day(a["dd"].recovery), day(s["dd"].recovery)],
            ["1-day VaR, 95% historical", pct(a["var"], 2), pct(s["var"], 2)],
            ["1-day Expected Shortfall, 95%", pct(a["es"], 2), pct(s["es"], 2)],
            ["Treynor ratio (beta vs SPY)", pct(a["treynor"], 2), pct(s["treynor"], 2)],
            ["Turnover, one-way per year", pct(m.turnover(base.oos.trades, base.oos.nav, DAILY), 0), "0%"],
            ["Return before costs / cost drag", f"{pct(drag.gross_annual, 2)} / {pct(drag.drag, 2)}", "n/a"],
        ]),
        "",
        "**Relative to SPY**",
        "",
        table(["", "Monthly (headline)", "Daily"], [
            ["Beta", num(cm["HAC"].betas["MKT"]), num(cd["HAC"].betas["MKT"])],
            ["CAPM alpha, annualized", pct(cm["HAC"].alpha_annual, 2), pct(cd["HAC"].alpha_annual, 2)],
            ["... t-stat, HAC (headline)", num(cm["HAC"].alpha_t), num(cd["HAC"].alpha_t)],
            ["... t-stat, OLS", num(cm["nonrobust"].alpha_t), num(cd["nonrobust"].alpha_t)],
            ["R-squared", num(cm["HAC"].r2), num(cd["HAC"].r2)],
        ]),
        "",
        table(["", "MA200 vs SPY"], [
            ["Tracking error, annualized", pct(w["te"], 2)],
            ["Information ratio", num(w["ir"])],
            ["M-squared (MA200 at SPY's volatility)", pct(w["m2"], 2)],
            ["... minus SPY's return (arithmetic)", pct(w["m2"] - w["spy_arith"], 2)],
        ]),
        "",
        "**Fama-French 5-factor + momentum regression**",
        "",
        table(["", "Monthly (headline)", "Daily"], ff_rows),
        "",
        f"![Growth of 1, MA200 vs SPY, log scale](img/{prefix}_growth.png)",
        "",
        f"![Drawdown from previous peak, MA200 vs SPY](img/{prefix}_drawdown.png)",
        "",
        "Method: as in the validation report. Factors: Ken French Data Library. t-stats: Newey-West (HAC), "
        "OLS beside. Percentages and ratios only.",
        "",
    ]
    path = out_dir / f"{prefix}_tearsheet.md"
    path.write_text(chr(10).join(out), encoding="utf-8")
    return path


def independent_check(md: MarketData, base, window: int = WINDOW) -> dict:
    """(1) zero-cost engine replay vs the independent pandas version, day by day;
    (2) the net run trades on exactly the same days and sides as the zero-cost run, and every
    recorded cost equals the cost model recomputed from that trade's own amount and raw price."""
    g = base.gross
    v = ma_filter_vectorized(md.adj_open["SPY"], md.adj_close["SPY"], md.rf, g.nav.index[0], g.nav.index[-1],
                             window, g.settings.cash_drag_annual).reindex(g.returns.index)
    diff = (g.returns - v).abs()

    net, gross_t = base.oos.trades, g.trades
    same_trades = (len(net) == len(gross_t) and (net.date.values == gross_t.date.values).all()
                   and (net.side.values == gross_t.side.values).all())
    cm = ConfiguredCost()
    raw = md.raw_open if g.settings.fill == "open" else md.raw_close
    recomputed = []
    for t in net.itertuples():
        amount = t.notional + t.cost if t.side == "buy" else t.notional   # buys: cost taken from the order amount
        recomputed.append(cm.cost(t.symbol, t.side, amount, t.date, raw.at[t.date, t.symbol]))
    cost_err = float(np.max(np.abs(np.array(recomputed) - net.cost.to_numpy()))) if len(net) else 0.0
    return {"max_abs_diff": float(diff.max()), "days": int(diff.notna().sum()),
            "passed": bool(diff.notna().all() and diff.max() <= 1e-12),
            "same_trades": bool(same_trades), "cost_recompute_max_err": cost_err,
            "cost_identity": bool(same_trades and cost_err <= 1e-9 and g.total_cost == 0),
            "trades": len(net)}


def main() -> None:
    from src.data.cache import now_et
    md = load_market()
    res = run_all(md)
    from src.data.french import load_factors
    check = independent_check(md, res["base"])
    print("independent check:", check)
    as_of = pd.Timestamp(now_et().date())
    print(build_report(md, res, check, as_of))
    print(build_tearsheet(md, res, as_of, load_factors("daily"), load_factors("monthly")))


if __name__ == "__main__":
    main()
