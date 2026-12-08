"""Benchmark tearsheet: 60/40 vs SPY (Phase 1 deliverable).

    .venv\\Scripts\\python.exe -m src.analytics.tearsheet

Writes reports/tearsheets/benchmark_60_40_<date>.md plus PNG charts in
reports/tearsheets/img/. Percentages and ratios only, never prices or dollar amounts
(CLAUDE.md rule 6; Tiingo licence, docs/data-sources.md).
"""

from dataclasses import dataclass
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from src.analytics import metrics as m  # noqa: E402
from src.analytics.benchmarks import full_months, rebalanced_portfolio, target_6040  # noqa: E402
from src.config import limits  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "reports" / "tearsheets"
DAILY, MONTHLY = 252, 12
TRADING_DAYS_PER_MONTH = 21

# Chart styling: reference palette, light mode (dataviz skill, references/palette.md).
SERIES = {"60/40": "#2a78d6", "SPY": "#eb6834"}
INK, INK2, MUTED, GRID, BASE, SURFACE = "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7", "#fcfcfb"


@dataclass
class Inputs:
    spy: pd.Series            # daily total returns
    agg: pd.Series
    rf_daily: pd.Series       # per-day rf on (at least) every return date, prior-day yield
    ff_daily: pd.DataFrame    # Ken French daily factors (decimals)
    ff_monthly: pd.DataFrame
    start_close: pd.Timestamp  # close at which the 60/40 is first established
    as_of: pd.Timestamp       # report date (US Eastern)


# --- formatting ----------------------------------------------------------------------

def pct(x: float, d: int = 1) -> str:
    return "n/a" if pd.isna(x) else f"{x * 100:.{d}f}%"


def num(x: float, d: int = 2) -> str:
    return "n/a" if pd.isna(x) else f"{x:.{d}f}"


def day(ts) -> str:
    return "not yet" if ts is None else pd.Timestamp(ts).strftime("%Y-%m-%d")


def table(header: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join(["---"] + ["---:"] * (len(header) - 1)) + " |"]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(lines)


# --- computation ---------------------------------------------------------------------

def window_stats(p: pd.Series, b: pd.Series, rf: pd.Series, start_close: pd.Timestamp,
                 ff_d: pd.DataFrame, ff_m: pd.DataFrame) -> dict:
    """All Section 8 metrics for one window. p = 60/40, b = SPY, daily, same index."""
    out = {"start": p.index[0], "end": p.index[-1], "days": len(p)}
    for name, r in (("60/40", p), ("SPY", b)):
        dd = m.max_drawdown(r)
        var, es = m.var_es(r)
        out[name] = {
            "total": float((1 + r).prod() - 1),
            "cagr": m.annualized_return(r, DAILY),
            "vol": m.annualized_vol(r, DAILY),
            "sharpe": m.sharpe(r, rf, DAILY),
            "sortino": m.sortino(r, rf, DAILY),
            "dd": dd, "var": var, "es": es,
            "treynor": m.treynor(r, b, rf, DAILY),
        }
    # Benchmark-relative (60/40 vs SPY)
    out["te"] = m.tracking_error(p, b, DAILY)
    out["ir"] = m.information_ratio(p, b, DAILY)
    out["m2"] = m.m_squared(p, b, rf, DAILY)
    out["spy_arith"] = float(b.mean() * DAILY)

    # Monthly series (complete months only) for the headline regressions
    pm, bm, rfm = (full_months(x, start_close) for x in (p, b, rf))
    out["months"] = len(pm)
    for label, ppy, (pp, bb, rr) in (("monthly", MONTHLY, (pm, bm, rfm)), ("daily", DAILY, (p, b, rf))):
        out[f"capm_{label}"] = {
            ct: m.capm(pp.rename("p"), bb.rename("b"), rr.rename("rf"), ppy, cov_type=ct) for ct in ("HAC", "nonrobust")
        }
        ff = ff_m if label == "monthly" else ff_d
        (pa, ra, fa), rep = m.align(pp.rename("p"), rr.rename("rf"), ff[m.FF6_COLS])
        out[f"ff_{label}"] = {ct: m.factor_regression(pa, ra, fa, ppy, cov_type=ct) for ct in ("HAC", "nonrobust")}
        out[f"ff_{label}_window"] = (rep["start"], rep["end"], rep["rows"])
    return out


def build(inp: Inputs) -> dict:
    (spy, agg), _ = m.align(inp.spy.rename("SPY"), inp.agg.rename("AGG"))
    p = rebalanced_portfolio(pd.concat([spy, agg], axis=1), target_6040())
    rf = inp.rf_daily.reindex(p.index)
    if rf.isna().any():
        raise ValueError("risk-free rate missing on some return dates")
    rf = rf.rename("rf")

    ten_start = p.index[p.index > p.index[-1] - pd.DateOffset(years=10)][0]
    prev_close = p.index[p.index.get_loc(ten_start) - 1]
    windows = {
        "full": window_stats(p, spy, rf, inp.start_close, inp.ff_daily, inp.ff_monthly),
        "10y": window_stats(p.loc[ten_start:], spy.loc[ten_start:], rf.loc[ten_start:], prev_close,
                            inp.ff_daily, inp.ff_monthly),
    }
    roll_n = limits()["objectives.rolling_sharpe_window_months"] * TRADING_DAYS_PER_MONTH
    roll = pd.DataFrame({
        name: ((r - rf).rolling(roll_n).mean() / (r - rf).rolling(roll_n).std()) * DAILY ** 0.5
        for name, r in (("60/40", p), ("SPY", spy))
    }).dropna()
    years = pd.DataFrame({"60/40": (1 + p).groupby(p.index.year).prod() - 1,
                          "SPY": (1 + spy).groupby(spy.index.year).prod() - 1})
    return {"p": p, "spy": spy, "rf": rf, "windows": windows, "roll": roll, "roll_n": roll_n,
            "years": years, "inputs": inp}


# --- charts --------------------------------------------------------------------------

def _style(ax, title: str, ylabel: str) -> None:
    ax.set_facecolor(SURFACE)
    ax.set_title(title, loc="left", color=INK, fontsize=11, fontweight="bold", pad=10)
    ax.set_ylabel(ylabel, color=INK2, fontsize=9)
    ax.tick_params(colors=MUTED, labelsize=8, length=0)
    ax.grid(axis="y", color=GRID, linewidth=0.6)
    ax.grid(axis="x", visible=False)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(BASE)


def _end_labels(ax, frame: pd.DataFrame, fmt) -> None:
    """Direct labels at each line's right end, nudged apart if they would collide."""
    ends = sorted(((frame[c].iloc[-1], c) for c in frame.columns), key=lambda t: t[0])
    lo, hi = ax.get_ylim()
    gap = (hi - lo) * 0.06
    placed = []
    for y, c in ends:
        if ax.get_yscale() == "log":
            yy = y
        else:
            yy = max(y, placed[-1] + gap) if placed else y
        placed.append(yy)
        ax.annotate(f"{c} {fmt(y)}", xy=(frame.index[-1], yy), xytext=(6, 0), textcoords="offset points",
                    va="center", fontsize=8, color=INK2)


def make_charts(res: dict, img_dir: Path, prefix: str) -> dict[str, str]:
    img_dir.mkdir(parents=True, exist_ok=True)
    paths = {}
    plt.rcParams["font.family"] = "DejaVu Sans"

    def save(fig, key):
        path = img_dir / f"{prefix}_{key}.png"
        fig.savefig(path, dpi=150, facecolor=SURFACE, bbox_inches="tight")
        plt.close(fig)
        paths[key] = f"img/{path.name}"

    # 1. Growth of 1 (log scale)
    growth = pd.DataFrame({"60/40": (1 + res["p"]).cumprod(), "SPY": (1 + res["spy"]).cumprod()})
    fig, ax = plt.subplots(figsize=(9, 3.6), facecolor=SURFACE)
    for c in growth:
        ax.plot(growth.index, growth[c], color=SERIES[c], linewidth=1.6, label=c)
    ax.set_yscale("log")
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}x"))
    _style(ax, "Growth of 1, total return (log scale)", "Multiple of starting value")
    ax.legend(loc="upper left", frameon=False, fontsize=8, labelcolor=INK2)
    _end_labels(ax, growth, lambda v: f"{v:.1f}x")
    save(fig, "growth")

    # 2. Drawdown, with the IPS breaker levels for context
    lim = limits()
    dd = pd.DataFrame({"60/40": -m.drawdown_series(res["p"]), "SPY": -m.drawdown_series(res["spy"])})
    fig, ax = plt.subplots(figsize=(9, 3.2), facecolor=SURFACE)
    for c, z in (("SPY", 2), ("60/40", 3)):  # the benchmark under study on top
        ax.plot(dd.index, dd[c] * 100, color=SERIES[c], linewidth=1.0, label=c, zorder=z)
    for key, text in (("breakers.drawdown_pause", "IPS pause"), ("breakers.drawdown_shutdown", "IPS shutdown")):
        level = -lim[key] * 100
        ax.axhline(level, color=MUTED, linewidth=0.9, linestyle=(0, (4, 3)), zorder=1)
        ax.annotate(f"{text} {-level:.0f}%", xy=(1.0, level), xycoords=("axes fraction", "data"),
                    xytext=(6, 0), textcoords="offset points", va="center", fontsize=7.5, color=INK2)
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:.0f}%"))
    _style(ax, "Drawdown from previous peak", "Below peak")
    ax.legend(loc="lower right", frameon=False, fontsize=8, labelcolor=INK2)
    save(fig, "drawdown")

    # 3. Rolling 12-month Sharpe gap: the two Sharpe lines nearly coincide, so plot the
    #    difference. Above zero = 60/40 had the better risk-adjusted return that year.
    gap = res["roll"]["60/40"] - res["roll"]["SPY"]
    fig, ax = plt.subplots(figsize=(9, 3.2), facecolor=SURFACE)
    ax.axhline(0, color=BASE, linewidth=1.0)
    ax.plot(gap.index, gap, color=SERIES["60/40"], linewidth=1.2)
    _style(ax, "Rolling 12-month Sharpe ratio: 60/40 minus SPY", "Sharpe difference")
    ax.annotate("60/40 better", xy=(0.0, 1.0), xycoords="axes fraction", xytext=(4, -4),
                textcoords="offset points", va="top", fontsize=7.5, color=INK2)
    ax.annotate("SPY better", xy=(0.0, 0.0), xycoords="axes fraction", xytext=(4, 4),
                textcoords="offset points", va="bottom", fontsize=7.5, color=INK2)
    save(fig, "rolling_sharpe")
    return paths


# --- markdown ------------------------------------------------------------------------

def _window_section(w: dict, title: str) -> str:
    a, s = w["60/40"], w["SPY"]
    lines = [f"### {title}: {day(w['start'])} to {day(w['end'])} ({w['days']:,} trading days, "
             f"{w['months']} complete months)", ""]
    rows = [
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
    ]
    lines += [table(["Metric", "60/40", "SPY"], rows), ""]

    cm, cd = w["capm_monthly"], w["capm_daily"]
    rel = [
        ["Beta to SPY", num(cm["HAC"].betas["MKT"]), num(cd["HAC"].betas["MKT"])],
        ["CAPM alpha, annualized", pct(cm["HAC"].alpha_annual, 2), pct(cd["HAC"].alpha_annual, 2)],
        ["... t-stat, HAC (headline)", num(cm["HAC"].alpha_t), num(cd["HAC"].alpha_t)],
        ["... t-stat, OLS", num(cm["nonrobust"].alpha_t), num(cd["nonrobust"].alpha_t)],
        ["R-squared", num(cm["HAC"].r2), num(cd["HAC"].r2)],
    ]
    lines += ["**60/40 relative to SPY**", "", table(["", "Monthly (headline)", "Daily"], rel), ""]
    m2_gap = w["m2"] - w["spy_arith"]
    lines += [table(["", "60/40 vs SPY"], [
        ["Tracking error, annualized", pct(w["te"], 2)],
        ["Information ratio", num(w["ir"])],
        ["M-squared (60/40 scaled to SPY's volatility)", pct(w["m2"], 2)],
        ["... minus SPY's return (arithmetic)", pct(m2_gap, 2)],
    ]), ""]

    fm, fd = w["ff_monthly"], w["ff_daily"]
    (ms, me, mn), (ds, de, dn) = w["ff_monthly_window"], w["ff_daily_window"]
    ff_rows = [
        ["Alpha, annualized", pct(fm["HAC"].alpha_annual, 2), pct(fd["HAC"].alpha_annual, 2)],
        ["... t-stat, HAC (headline)", num(fm["HAC"].alpha_t), num(fd["HAC"].alpha_t)],
        ["... t-stat, OLS", num(fm["nonrobust"].alpha_t), num(fd["nonrobust"].alpha_t)],
    ]
    for c in m.FF6_COLS:
        ff_rows.append([f"{c} loading (HAC t)", f"{num(fm['HAC'].betas[c])} ({num(fm['HAC'].beta_t[c], 1)})",
                        f"{num(fd['HAC'].betas[c])} ({num(fd['HAC'].beta_t[c], 1)})"])
    ff_rows += [["R-squared", num(fm["HAC"].r2), num(fd["HAC"].r2)],
                ["Observations", f"{mn} months, {day(ms)[:7]} to {day(me)[:7]}", f"{dn:,} days to {day(de)}"]]
    lines += ["**60/40 Fama-French 5-factor + momentum regression**", "",
              table(["", "Monthly (headline)", "Daily"], ff_rows), ""]
    return "\n".join(lines)


def render(res: dict, charts: dict[str, str]) -> str:
    inp: Inputs = res["inputs"]
    lim = limits()
    full, ten = res["windows"]["full"], res["windows"]["10y"]
    roll = res["roll"]
    beat = float((roll["60/40"] > roll["SPY"]).mean())
    ff_end = full["ff_monthly_window"][1]
    mdd_obj = lim["objectives.total_max_drawdown_objective"]
    a_dd = full["60/40"]["dd"].max_drawdown

    years = res["years"]
    first_year, last_year = years.index[0], years.index[-1]
    yr_rows = []
    for y, row in years.iterrows():
        label = str(y)
        if y == first_year:
            label += f" (from {day(res['p'].index[0])[5:]})"
        if y == last_year:
            label += f" (to {day(res['p'].index[-1])[5:]})"
        yr_rows.append([label, pct(row["60/40"]), pct(row["SPY"]), pct(row["60/40"] - row["SPY"])])

    out = [
        f"# Benchmark tearsheet: 60/40 vs SPY",
        "",
        f"Report date {day(inp.as_of)} · Returns through {day(res['p'].index[-1])} · "
        f"Factor data through {day(ff_end)}",
        "",
        "> **What this is.** A simulated history of the IPS total-portfolio benchmark "
        "(IPS Section 3): 60% SPY / 40% AGG, total return, rebalanced at each month-end close, "
        "with no trading costs. It is a yardstick, not a strategy and not live results. "
        "Under IPS Section 3's honesty clause, only 12+ months of *live* data can count as "
        "evidence of skill.",
        "",
        "## Key points",
        "",
        f"- **Sharpe:** 60/40 {num(full['60/40']['sharpe'])} vs SPY {num(full['SPY']['sharpe'])} over the full "
        f"history; {num(ten['60/40']['sharpe'])} vs {num(ten['SPY']['sharpe'])} over the last 10 years. "
        "This is the bar the total portfolio must clear (IPS Section 3).",
        f"- **Rolling 12-month Sharpe:** 60/40 was higher than SPY in {pct(beat, 0)} of "
        f"{len(roll):,} rolling windows.",
        f"- **Drawdown:** the 60/40's worst drawdown was {pct(a_dd)} "
        f"({day(full['60/40']['dd'].peak)} to {day(full['60/40']['dd'].trough)}), "
        f"{'beyond' if a_dd >= mdd_obj else 'inside'} the IPS objective of under {pct(mdd_obj, 0)} and "
        f"{'past' if a_dd >= lim['breakers.drawdown_shutdown'] else 'short of'} the "
        f"{pct(lim['breakers.drawdown_shutdown'], 0)} shutdown breaker. "
        "Even the benchmark would have tripped the IPS breakers in 2008.",
        f"- **Alpha:** none, as expected for a passive mix. Monthly FF6 alpha "
        f"{pct(full['ff_monthly']['HAC'].alpha_annual, 2)} a year, HAC t = {num(full['ff_monthly']['HAC'].alpha_t)}. "
        f"IPS Section 8 counts an alpha as real only if t > {num(lim['measurement.alpha_t_stat_threshold'], 0)}.",
        "",
        "## Charts",
        "",
        f"![Growth of 1, 60/40 vs SPY, log scale]({charts['growth']})",
        "",
        f"![Drawdown from previous peak, 60/40 vs SPY, with IPS breaker levels]({charts['drawdown']})",
        "",
        f"![Rolling 12-month Sharpe ratio, 60/40 minus SPY; above zero means 60/40 was better]"
        f"({charts['rolling_sharpe']})",
        "",
        "## Metrics",
        "",
        _window_section(full, "Full history"),
        _window_section(ten, "Last 10 years"),
        "## Calendar-year total returns",
        "",
        table(["Year", "60/40", "SPY", "Difference"], yr_rows),
        "",
        "## Method and data",
        "",
        "- **Prices:** Tiingo end-of-day, split- and dividend-adjusted closes, so returns are "
        f"total returns. The 60/40 starts at the {day(inp.start_close)} close, AGG's first trading day.",
        "- **Rebalancing:** back to 60/40 at the close of the last trading day of each month; "
        "weights drift in between. No costs, taxes, or cash drag.",
        "- **Risk-free rate:** FRED DTB3 (3-month T-bill), converted to a daily rate. Each day "
        "earns the prior day's yield (no lookahead).",
        "- **Annualization:** daily metrics x 252 (means) and x sqrt(252) (volatility). "
        "Sortino measures downside below the T-bill rate. VaR and ES are historical, one day, 95%.",
        "- **Regressions:** CAPM uses SPY as the market. Fama-French 5 + momentum factors come "
        "from the Ken French Data Library, which runs 1-2 months behind, so regressions end at "
        f"{day(ff_end)}. Monthly results use complete months only and are the headline. t-stats "
        "are Newey-West (HAC), which allows for autocorrelation and changing volatility; plain "
        "OLS t-stats are shown beside them.",
        "- **M-squared:** the 60/40's Sharpe ratio applied to SPY's volatility, plus the T-bill "
        "rate. It answers: at equal risk, would 60/40 have beaten SPY?",
        f"- **Rolling Sharpe:** {res['roll_n']}-trading-day windows (12 months x 21 days).",
        "",
        "Percentages and ratios only. No prices, balances, or account details.",
        "",
    ]
    return "\n".join(out)


def write_tearsheet(inp: Inputs, out_dir: Path = OUT_DIR) -> Path:
    res = build(inp)
    prefix = f"benchmark_60_40_{day(inp.as_of)}"
    charts = make_charts(res, out_dir / "img", prefix)
    path = out_dir / f"{prefix}.md"
    path.write_text(render(res, charts), encoding="utf-8")
    return path


def main() -> None:
    from src.data.cache import now_et
    from src.data.french import load_factors
    from src.data.fred import daily_rf, load_dtb3
    from src.data.tiingo import load_prices, total_returns

    spy_px, agg_px = load_prices("SPY"), load_prices("AGG")
    spy, agg = total_returns(spy_px), total_returns(agg_px)
    rf = daily_rf(load_dtb3(), spy_px.index)  # full SPY calendar, so day one has a prior yield
    inp = Inputs(spy=spy, agg=agg, rf_daily=rf, ff_daily=load_factors("daily"), ff_monthly=load_factors("monthly"),
                 start_close=agg_px.index[0], as_of=pd.Timestamp(now_et().date()))
    print(write_tearsheet(inp))


if __name__ == "__main__":
    main()
