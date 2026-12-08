"""Replay the IPS Section 4 breakers over a historical NAV series (docs/phase4-design.md 3.4).

    .venv\\Scripts\\python.exe -m src.portfolio.replay

Runs the real state machine (src/portfolio/breakers.evaluate) day by day over the 60/40 benchmark,
with a simulated owner: a review every Friday, and a sign-off clearing a pause or shutdown once NAV
is back at its pre-trip peak. An independent vectorized drawdown calculation must give the same
trip dates. Writes reports/risk/breaker_replay_60_40_<date>.md. Percentages and dates only.

The window stops at 2023-11-17, the same lockbox boundary as engine validation, for consistency.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from src.analytics.tearsheet import BASE, GRID, INK, INK2, MUTED, SURFACE, day, pct, table  # noqa: E402
from src.config import limits  # noqa: E402
from src.portfolio.breakers import _active, evaluate  # noqa: E402
from src.portfolio.events import Event  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "reports" / "risk"
END = "2023-11-17"


def _ts(d) -> pd.Timestamp:
    return pd.Timestamp(d).tz_localize("America/New_York")


def replay(nav: pd.Series) -> tuple[pd.DataFrame, list[Event]]:
    """Day-by-day state over `nav`. The simulated owner reviews on the first trading day of each week
    (never more than 8 days apart, so the 10-day dead-man switch doesn't trip on holiday weeks) and
    clears a pause or shutdown once NAV regains the peak it had when the breaker tripped."""
    events: list[Event] = [Event(_ts(nav.index[0]), "OWNER_REVIEW", {"simulated": True})]
    rows = []
    trip_peak = None
    for i in range(1, len(nav)):
        d = nav.index[i]
        if d.weekday() < nav.index[i - 1].weekday():          # first trading day of a new week
            events.append(Event(_ts(d), "OWNER_REVIEW", {"simulated": True}))
        stamp = _ts(d)
        if trip_peak is not None and nav.iloc[i] >= trip_peak:
            if _active(events, "TRIP_SHUTDOWN", "CLEAR_SHUTDOWN", stamp):
                events.append(Event(stamp, "CLEAR_SHUTDOWN", {"simulated": True}))
            if _active(events, "TRIP_PAUSE", "CLEAR_PAUSE", stamp):
                events.append(Event(stamp, "CLEAR_PAUSE", {"simulated": True}))
            trip_peak = None
        st = evaluate(nav.iloc[: i + 1], d, events)
        for e in st.new_trips:
            if e.type == "TRIP_PAUSE" and trip_peak is None:
                trip_peak = float(nav.iloc[: i + 1].max())   # clearances only happen at full recovery
        events.extend(st.new_trips)
        rows.append({"date": d, "drawdown": st.drawdown, "allowed": st.allowed, "paused": st.paused,
                     "shutdown": st.shutdown, "day_halt": st.day_halt})
    return pd.DataFrame(rows).set_index("date"), events


def independent_crossings(nav: pd.Series, threshold: float) -> list[pd.Timestamp]:
    """First date in each underwater episode where the drawdown from the running peak reaches
    `threshold`. Written without the state machine, to check it."""
    dd = (1 - nav / nav.cummax()).round(12)
    out, armed = [], True
    for d, x in dd.items():
        if x == 0:
            armed = True
        elif armed and x >= threshold:
            out.append(d)
            armed = False
    return out


def episodes(nav: pd.Series, timeline: pd.DataFrame, events: list[Event]) -> pd.DataFrame:
    trips = {t: [e.ts.tz_localize(None).normalize() for e in events if e.type == t] for t in ("TRIP_PAUSE", "TRIP_SHUTDOWN")}
    dd = 1 - nav / nav.cummax()
    rows = []
    for p in trips["TRIP_PAUSE"]:
        start = nav.loc[:p].idxmax()
        after = nav.loc[p:]
        rec = after[after >= nav.loc[start]]
        end = rec.index[0] if len(rec) else nav.index[-1]
        seg = dd.loc[start:end]
        sd = [s for s in trips["TRIP_SHUTDOWN"] if start <= s <= end]
        rows.append({"peak": start, "pause": p, "shutdown": sd[0] if sd else None, "trough": seg.idxmax(),
                     "max_dd": float(seg.max()), "recovered": rec.index[0] if len(rec) else None})
    return pd.DataFrame(rows)


def build_report(nav: pd.Series, timeline: pd.DataFrame, events: list[Event], as_of: pd.Timestamp,
                 label: str = "60/40 benchmark", out_dir: Path = OUT) -> Path:
    lim = limits()
    ep = episodes(nav, timeline, events)
    halts = [e.ts.tz_localize(None).normalize() for e in events if e.type == "TRIP_DAY_HALT"]
    pause_check = independent_crossings(nav, lim["breakers.drawdown_pause"])
    shut_check = independent_crossings(nav, lim["breakers.drawdown_shutdown"])
    sm_pause = [e.ts.tz_localize(None).normalize() for e in events if e.type == "TRIP_PAUSE"]
    sm_shut = [e.ts.tz_localize(None).normalize() for e in events if e.type == "TRIP_SHUTDOWN"]
    prefix = f"breaker_replay_60_40_{day(as_of)}"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "img").mkdir(exist_ok=True)

    fig, ax = plt.subplots(figsize=(9, 3.4), facecolor=SURFACE)
    ax.plot(timeline.index, -timeline["drawdown"] * 100, color="#2a78d6", linewidth=1.2, label="Drawdown from peak")
    for key, text in (("breakers.drawdown_pause", "Pause 10%"), ("breakers.drawdown_shutdown", "Shutdown 20%")):
        lvl = -lim[key] * 100
        ax.axhline(lvl, color=MUTED, linewidth=0.9, linestyle=(0, (4, 3)))
        ax.annotate(text, xy=(1.0, lvl), xycoords=("axes fraction", "data"), xytext=(6, 0),
                    textcoords="offset points", va="center", fontsize=7.5, color=INK2)
    for d in sm_pause:
        ax.plot([d], [-timeline.loc[d, "drawdown"] * 100], marker="v", color="#eda100", markersize=8, linestyle="none")
    for d in sm_shut:
        ax.plot([d], [-timeline.loc[d, "drawdown"] * 100], marker="v", color="#e34948", markersize=8, linestyle="none")
    ax.set_facecolor(SURFACE)
    ax.set_title(f"Breaker replay: {label}", loc="left", color=INK, fontsize=11, fontweight="bold", pad=10)
    ax.set_ylabel("Below peak (%)", color=INK2, fontsize=9)
    ax.tick_params(colors=MUTED, labelsize=8, length=0)
    ax.grid(axis="y", color=GRID, linewidth=0.6)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(BASE)
    ax.annotate("triangles: pause (amber) and shutdown (red) trips", xy=(0.01, 0.04), xycoords="axes fraction",
                fontsize=7.5, color=INK2)
    fig.savefig(out_dir / "img" / f"{prefix}.png", dpi=150, facecolor=SURFACE, bbox_inches="tight")
    plt.close(fig)

    ep_rows = [[day(r.peak), day(r.pause), day(r.shutdown) if pd.notna(r.shutdown) else "not tripped", day(r.trough),
                pct(r.max_dd), day(r.recovered) if pd.notna(r.recovered) else "not recovered"] for r in ep.itertuples()]
    halt_years = pd.Series(1, index=pd.DatetimeIndex(halts)).groupby(lambda d: d.year).sum() if halts else pd.Series(dtype=int)
    out = [
        f"# Breaker replay: {label}",
        "",
        f"Report date {day(as_of)} · {day(nav.index[0])} to {day(nav.index[-1])} ({len(nav):,} trading days) · "
        "State machine: `src/portfolio/breakers.py`; thresholds from `config/limits.yaml`",
        "",
        "> A test of the IPS Section 4 breakers on real history, not a strategy result. The simulated owner "
        "reviews on the first trading day of each week and clears a pause or shutdown once NAV regains its "
        "pre-trip peak.",
        "",
        "## Check: state machine vs an independent drawdown calculation",
        "",
        table(["Breaker", "State machine trips", "Independent calculation", "Match"], [
            ["Pause (10% from peak)", str(len(sm_pause)), str(len(pause_check)), "YES" if sm_pause == pause_check else "NO"],
            ["Shutdown (20% from peak)", str(len(sm_shut)), str(len(shut_check)), "YES" if sm_shut == shut_check else "NO"],
        ]),
        "",
        "## Drawdown episodes that tripped a breaker",
        "",
        table(["Peak", "Pause tripped", "Shutdown tripped", "Trough", "Max drawdown", "Back at peak"], ep_rows),
        "",
        f"![Drawdown with breaker trips, {label}](img/{prefix}.png)",
        "",
        "## Day halts (NAV down 3% or more in one day)",
        "",
        f"{len(halts)} day-halt days in total."
        + (" By year: " + ", ".join(f"{y}: {n}" for y, n in halt_years.items()) + "." if len(halts) else ""),
        "",
        "Percentages and dates only.",
        "",
    ]
    path = out_dir / f"{prefix}.md"
    path.write_text(chr(10).join(out), encoding="utf-8")
    return path


def main() -> None:
    from src.analytics.benchmarks import rebalanced_portfolio, target_6040
    from src.data.cache import now_et
    from src.data.tiingo import load_prices, total_returns
    spy, agg = total_returns(load_prices("SPY")), total_returns(load_prices("AGG"))
    rets = pd.concat([spy.rename("SPY"), agg.rename("AGG")], axis=1, join="inner").loc[:END]
    nav = (1 + rebalanced_portfolio(rets, target_6040())).cumprod()
    timeline, events = replay(nav)
    path = build_report(nav, timeline, events, pd.Timestamp(now_et().date()))
    for e in events:
        if e.type in ("TRIP_PAUSE", "TRIP_SHUTDOWN"):
            print(e.type, e.ts.date(), f"{e.detail['drawdown_pct']:.2f}%")
    print(path)


if __name__ == "__main__":
    main()
