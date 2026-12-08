"""Morning run, Python side (docs/phase4-design.md, Sections 1-7). Called by the headless agent:

    python -m src.execution.morning required-symbols
    python -m src.execution.morning plan     --snapshot <file>
    python -m src.execution.morning finalize --snapshot <file> --requotes <file> --previews <file>

`plan` validates the snapshot, evaluates the breakers on flow-adjusted NAV, builds the production
(all-cash) and plumbing (test-only) plans, writes them as "awaiting preview", and prints the orders
the agent must preview. `finalize` rebuilds the SAME plans deterministically (same snapshot, same
ledgers; nothing is saved between the two steps except NAV history and trip events), applies the
agent's re-quotes and previews, simulates shadow fills, updates the ledgers, and writes plans,
decision log, memos. Every committed output is privacy-scanned BEFORE it is written.

Dry runs pass --out-root (a scratch folder) and --now; nothing touches the real logs.
"""

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

from src.config import ROOT, risk_config
from src.data.cache import DataError, read_cached
from src.execution.calendar import is_trading_day, previous_trading_day
from src.execution.decision_log import entries_for_plan, log_path
from src.execution.memo import render
from src.execution.paths import Paths
from src.execution.planner import Holdings, build_plan, finalize as finalize_plan
from src.execution.privacy import scan_text
from src.execution.shadow import PLUMBING_TARGETS, Ledger, after_plumbing_plan, plumbing_targets, simulate_fill
from src.execution.snapshot import Quote, Snapshot, SnapshotError, derive_previous_close_equity, validate
from src.portfolio.breakers import evaluate
from src.portfolio.events import EventLog
from src.portfolio.flows import load_flows

ET = "America/New_York"
NOT_REAL_ROOT = "cross-check can only be disabled for a dry run (--out-root other than the real root)"


class PrivacyLeak(RuntimeError):
    pass


def _ledgers(paths: Paths) -> dict[str, Ledger | None]:
    return {n: Ledger.load(n, paths.private) for n in risk_config()["ledgers"]}


def system_symbols(paths: Paths) -> list[str]:
    """Symbols the agent must quote besides the account's own positions."""
    syms = {risk_config()["cash_etf"], *PLUMBING_TARGETS}
    for led in _ledgers(paths).values():
        if led:
            syms |= {s for s, n in led.shares.items() if n}
    return sorted(syms)


def _reference_closes(syms, prev_day: pd.Timestamp) -> dict[str, float]:
    out = {}
    for s in syms:
        df = read_cached("tiingo", s)
        if df is not None and prev_day in df.index:
            out[s] = float(df.loc[prev_day, "close"])
    return out


def _sp500(today) -> tuple[frozenset, str | None]:
    try:
        from src.data.spy_holdings import sp500_members
        return sp500_members(today), None
    except (DataError, FileNotFoundError, TypeError, KeyError) as e:
        return frozenset(), f"S&P 500 membership unavailable ({e}); Sleeve D stock checks will block"


def _flows_between(flows: pd.Series, after: str | None, upto) -> float:
    if flows.empty:
        return 0.0
    upto = pd.Timestamp(upto).normalize()
    sel = flows[(flows.index <= upto) & ((flows.index > pd.Timestamp(after)) if after else True)]
    return float(sel.sum())


def _today(now) -> pd.Timestamp:
    return pd.Timestamp(now).tz_convert(ET).normalize().tz_localize(None)


def _check_previous_close_equity(s: Snapshot, prev_day: pd.Timestamp, hist: dict) -> list[str]:
    """Derive previous-close equity into the snapshot (owner decision 2026-11-19) and, if nav_history
    already holds a value for the same close (a rerun that day, or finalize after plan), reject when
    they disagree beyond tolerance: a trade or cash move since then would skew the derivation.
    Messages carry percentages only (they go into the committed decision log)."""
    held = {p.symbol for p in s.positions if p.quantity}
    pce, problems = derive_previous_close_equity(s, _reference_closes(held, prev_day))
    s.previous_close_equity = pce
    recorded = hist.get(str(prev_day.date()))
    if pce is not None and recorded:
        gap = abs(pce / float(recorded) - 1)
        if gap > risk_config()["snapshot"]["nav_history_tolerance"]:
            problems.append(f"derived previous-close equity differs from the value already recorded for "
                            f"{prev_day.date()} by {gap:.2%} (a trade or cash move since the earlier run?)")
    return problems


def build_state(s: Snapshot, now: pd.Timestamp, paths: Paths, crosscheck: bool = True) -> dict:
    """Validate, evaluate breakers, and build both plans. Pure apart from reading files."""
    today = _today(now)
    if not is_trading_day(today):
        raise SystemExit(f"{today.date()} is not a trading day")
    prev_day = previous_trading_day(today)
    leds = _ledgers(paths)
    required = set(system_symbols(paths)) | {p.symbol for p in s.positions}
    refs = _reference_closes(required, prev_day) if crosscheck else None
    hist = json.loads(paths.nav_history.read_text(encoding="utf-8")) if paths.nav_history.exists() else {}
    problems = _check_previous_close_equity(s, prev_day, hist)
    problems += validate(s, now, required, refs)
    from src.execution.transfers import check_transfers
    started = leds["production"].start_date if leds["production"] else str(today.date())
    problems += check_transfers(s.bank_transfers, load_flows(paths.cash_flows_private), started)
    state = {"today": today, "prev_day": prev_day, "problems": problems, "required": sorted(required)}
    if problems:
        return state

    hist[str(prev_day.date())] = s.previous_close_equity
    nav = pd.Series({pd.Timestamp(k): v for k, v in hist.items()}).sort_index()
    flows = load_flows(paths.cash_flows_private)
    events = EventLog(paths.breakers_log).read() + EventLog(paths.reviews_log).read()
    br = evaluate(nav, today, events, intraday_nav=s.equity, flows=flows, halt_file=paths.halt.exists())
    sp500, sp_flag = _sp500(today)
    mids = {k: (q.bid + q.ask) / 2 for k, q in s.quotes.items()}
    inputs = {"snapshot_taken_at": s.taken_at.isoformat(), "nav_previous_close_date": str(prev_day.date()),
              "tiingo_crosscheck": "on" if crosscheck else "OFF (dry run)", "sp500": "ok" if not sp_flag else "unavailable"}

    prod = leds["production"] or Ledger.production_from_snapshot(s)
    new_prod = leds["production"] is None
    prod.settle(today)
    last_mark = prod.marks[-1]["date"] if prod.marks else None
    prod_flow = 0.0 if new_prod else _flows_between(flows, last_mark, today)
    if prod_flow:
        prod.apply_cash_flow(prod_flow, today)
    recon = [] if new_prod else prod.reconcile_sleeve_d(s)
    prod_h = prod.holdings(mids)
    prod_plan = build_plan(prod_h, {}, s.quotes, s.fractional_ok, br, now, sp500, inputs)

    plumb = leds["plumbing"] or Ledger.plumbing_new(today)
    plumb.settle(today)
    plumb_h = plumb.holdings(mids)
    plumb_plan = build_plan(plumb_h, plumbing_targets(plumb, today, mids), s.quotes, s.fractional_ok, br, now,
                            sp500, inputs)
    for p in (prod_plan, plumb_plan):
        if sp_flag:
            p.flags.append(sp_flag)
    state.update(hist=hist, breaker=br, sp500=sp500, mids=mids, recon=recon, prod_flow=prod_flow,
                 ledgers={"production": prod, "plumbing": plumb}, holdings={"production": prod_h, "plumbing": plumb_h},
                 plans={"production": prod_plan, "plumbing": plumb_plan})
    return state


def _write_text(path: Path, text: str, mode: str = "w") -> None:
    from src.backtest.variants import refuse_real_paths_under_pytest
    refuse_real_paths_under_pytest(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open(mode, encoding="utf-8") as f:
        f.write(text)


def _rejected(state, paths: Paths, now) -> dict:
    date = str(state["today"].date())
    entries = [{"ts": pd.Timestamp(now).isoformat(), "date": date, "ledger": led, "run": "morning",
                "kind": "no trade: snapshot rejected", "sent": "nothing to send", "fill": None,
                "blocked_or_changed_by": state["problems"]} for led in risk_config()["ledgers"]]
    for e in entries:
        text = json.dumps(e, sort_keys=True, default=str) + "\n"
        if scan_text(text):
            raise PrivacyLeak("rejection entry failed the privacy scan")
        _write_text(log_path(date, e["ledger"], paths.decisions), text, "a")
    return {"ok": False, "problems": state["problems"]}


def _load_snapshot(snapshot: Path, now, paths: Paths) -> tuple[Snapshot | None, dict | None]:
    """A missing, unreadable or incomplete snapshot is a logged "no trade", never a crash."""
    try:
        return Snapshot.load(snapshot), None
    except SnapshotError as e:
        return None, _rejected({"today": _today(now), "problems": e.problems}, paths, now)


def cmd_plan(snapshot: Path, now, paths: Paths, crosscheck: bool = True) -> dict:
    s, rejected = _load_snapshot(snapshot, now, paths)
    if rejected:
        return rejected
    state = build_state(s, now, paths, crosscheck)
    if state["problems"]:
        return _rejected(state, paths, now)
    _write_text(paths.nav_history, json.dumps(state["hist"], indent=2, sort_keys=True))
    blog = EventLog(paths.breakers_log)
    for e in state["breaker"].new_trips:
        blog.append(e, root=paths.root)
    from src.execution.planner import write_plan
    out = []
    for name, p in state["plans"].items():
        if scan_text(json.dumps(p.public_dict(), default=str)):
            raise PrivacyLeak(f"{name} plan failed the privacy scan")
        write_plan(p, paths.plans, paths.private)
        out += [{"id": o.id, "ledger": name, "symbol": o.symbol, "side": o.side, "dollars": round(o.dollars, 2),
                 "kind": o.kind} for o in p.orders if o.status == "awaiting preview"]   # plumbing: none (exempt)
    requote = sorted({o["symbol"] for o in out})
    return {"ok": True, "allowed": state["breaker"].allowed, "previews_needed": out, "requote": requote,
            "flags": state["plans"]["production"].flags}


def _load_quotes(path: Path) -> dict[str, Quote]:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    return {k: Quote(k, float(v["bid"]), float(v["ask"]), float(v.get("last", (v["bid"] + v["ask"]) / 2)),
                     pd.Timestamp(v["quote_time"]).tz_convert(ET) if pd.Timestamp(v["quote_time"]).tzinfo
                     else pd.Timestamp(v["quote_time"]).tz_localize(ET), v.get("previous_close"))
            for k, v in d.items()}


def cmd_finalize(snapshot: Path, requotes: Path, previews: Path, now, paths: Paths, crosscheck: bool = True) -> dict:
    s, rejected = _load_snapshot(snapshot, now, paths)
    if rejected:
        return rejected
    state = build_state(s, now, paths, crosscheck)
    if state["problems"]:
        return _rejected(state, paths, now)
    rq = _load_quotes(requotes)
    pv = {k: bool(v) for k, v in json.loads(Path(previews).read_text(encoding="utf-8")).items()}
    br, date = state["breaker"], str(state["today"].date())
    public: list[tuple[Path, str, str]] = []                  # (path, text, mode)
    summary = {}
    from src.execution.planner import write_plan
    for name, plan in state["plans"].items():
        led, h = state["ledgers"][name], state["holdings"][name]
        finalize_plan(plan, {**s.quotes, **rq}, pv, now, h, br, state["sp500"])
        fills = []
        for o in plan.orders:
            if o.status == "approved for shadow":
                f = simulate_fill(o, rq.get(o.symbol, s.quotes[o.symbol]), now, h.equity)
                led.apply(f, state["today"])
                fills.append(f)
        prices = {**state["mids"], **{k: (q.bid + q.ask) / 2 for k, q in rq.items()}}
        mark = led.mark(state["today"], prices, flow=state["prod_flow"] if name == "production" else 0.0)
        if name == "plumbing":
            after_plumbing_plan(led, plan, state["today"])
        entries = entries_for_plan(plan, "morning")
        entries += [{"ts": f.ts, "date": date, "ledger": name, "kind": "shadow fill", "order_id": f.order_id,
                     "sent": "not sent: BUILD stage, shadow only", "fill": f.public()} for f in fills]
        entries.append({"ts": pd.Timestamp(now).isoformat(), "date": date, "kind": "ledger mark", **mark})
        if name == "production" and state["recon"]:
            entries.append({"ts": pd.Timestamp(now).isoformat(), "date": date, "ledger": name,
                            "kind": "sleeve D reconciliation", "changes": state["recon"]})
        public.append((log_path(date, name, paths.decisions), "".join(json.dumps(e, sort_keys=True, default=str) + "\n"
                                                                      for e in entries), "a"))
        public += [(paths.memos / f"{o.id}.md", render(o, plan), "w") for o in plan.orders]
        public.append((None, json.dumps(plan.public_dict(), default=str), "plan"))
        summary[name] = {"orders": len(plan.orders), "approved_for_shadow": sum(o.status == "approved for shadow"
                                                                                for o in plan.orders),
                         "blocked": sum(o.status == "blocked" for o in plan.orders), "fills": len(fills),
                         "skipped": len(plan.skipped), "flags": plan.flags,
                         "daily_return_pct": mark["daily_return_pct"], "since_start_pct": mark["since_start_pct"]}
    leaks = [str(p) for p, text, _ in public if scan_text(text)]
    if leaks:
        raise PrivacyLeak(f"committed outputs failed the privacy scan; nothing written: {leaks}")
    for p, text, mode in public:
        if mode != "plan":
            _write_text(p, text, mode)
    for name, plan in state["plans"].items():
        write_plan(plan, paths.plans, paths.private)
        state["ledgers"][name].save(paths.private)
    return {"ok": True, "date": date, "breaker": br.allowed, "breaker_reasons": br.reasons, **summary}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="morning")
    ap.add_argument("cmd", choices=["required-symbols", "account-number", "plan", "finalize"])
    ap.add_argument("--snapshot")
    ap.add_argument("--requotes")
    ap.add_argument("--previews")
    ap.add_argument("--out-root", help="dry runs only: write everything under this folder")
    ap.add_argument("--now", help="dry runs only: ISO time")
    ap.add_argument("--no-crosscheck", action="store_true", help="dry runs only: skip the Tiingo previous-close check")
    a = ap.parse_args(argv)
    paths = Paths(Path(a.out_root)) if a.out_root else Paths()
    if (a.now or a.no_crosscheck) and paths.is_real:
        raise SystemExit("--now and --no-crosscheck are for dry runs (--out-root) only")
    now = pd.Timestamp(a.now) if a.now else pd.Timestamp.now(tz=ET)
    now = now.tz_localize(ET) if now.tzinfo is None else now.tz_convert(ET)
    if a.cmd == "required-symbols":
        print(json.dumps(system_symbols(paths)))
        return 0
    if a.cmd == "account-number":
        # For the agent's Robinhood tool arguments only. Never written to any file by this code.
        from src.config import account_number
        print(account_number())
        return 0
    if a.cmd == "plan":
        res = cmd_plan(Path(a.snapshot), now, paths, not a.no_crosscheck)
    else:
        res = cmd_finalize(Path(a.snapshot), Path(a.requotes), Path(a.previews), now, paths, not a.no_crosscheck)
    print(json.dumps(res, indent=2, default=str))
    return 0 if res.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())
