"""The live account snapshot the morning agent writes (docs/phase4-design.md, Section 2).

The agent calls read-only Robinhood tools and writes logs/private/snapshots/YYYY-MM-DD.json
(gitignored: it holds dollar values). Python only ever reads files. `validate` returns a list of
problems; any problem means no orders that day, with the reasons logged (CLAUDE.md rule 3).

Previous-close equity is not reported by any Robinhood tool, so Python derives it (owner decision
2026-11-19): settled cash + unsettled cash + each position's quantity x its quote's previous close,
falling back to the Tiingo close when the quote has none. See `derive_previous_close_equity`.
"""

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pandas as pd

from src.config import risk_config

ET = "America/New_York"


@dataclass
class Quote:
    symbol: str
    bid: float
    ask: float
    last: float
    quote_time: pd.Timestamp
    previous_close: float | None = None


@dataclass
class Position:
    symbol: str
    quantity: float
    market_value: float


class SnapshotError(ValueError):
    """The snapshot file can't be read into a Snapshot. `problems` name fields only, never values
    (they go into the committed decision log)."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


REQUIRED = ("taken_at", "equity", "cash_settled", "cash_unsettled", "positions", "quotes")
POSITION_REQUIRED = ("symbol", "quantity", "market_value")
QUOTE_REQUIRED = ("symbol", "bid", "ask", "last", "quote_time")


@dataclass
class Snapshot:
    taken_at: pd.Timestamp                     # US Eastern
    equity: float
    cash_settled: float
    cash_unsettled: float
    positions: list[Position]
    quotes: dict[str, Quote]
    previous_close_equity: float | None = None  # derived by Python, never read from the agent's file
    fractional_ok: dict[str, bool] = field(default_factory=dict)
    source_tools: list[str] = field(default_factory=list)
    bank_transfers: list[dict] | None = None   # get_banking_transactions, last 30 days; None = not checked

    @property
    def positions_value(self) -> float:
        return sum(p.market_value for p in self.positions)

    def weights(self) -> dict[str, float]:
        """Positions as fractions of equity."""
        return {p.symbol: p.market_value / self.equity for p in self.positions if p.market_value}

    # --- (de)serialisation -------------------------------------------------------------------

    def to_json(self) -> str:
        d = asdict(self)
        d["taken_at"] = self.taken_at.isoformat()
        d["quotes"] = {k: {**asdict(q), "quote_time": q.quote_time.isoformat()} for k, q in self.quotes.items()}
        return json.dumps(d, indent=2, sort_keys=True)

    @classmethod
    def from_dict(cls, d) -> "Snapshot":
        """Parse the agent's file. Any missing or malformed required field raises SnapshotError listing
        every problem found (never a bare KeyError). A `previous_close_equity` in the file is ignored:
        Python derives it."""
        if not isinstance(d, dict):
            raise SnapshotError(["snapshot is not a JSON object"])
        problems = [f"missing required field: {k}" for k in REQUIRED if d.get(k) is None]

        def num(x, label):
            try:
                v = float(x)
            except (TypeError, ValueError):
                v = float("nan")
            if v != v or isinstance(x, bool):            # NaN, or a JSON true/false
                problems.append(f"{label} is not a number")
                return None
            return v

        def when(x, label):
            try:
                return _et(x)
            except (TypeError, ValueError):
                problems.append(f"{label} is not a valid time")
                return None

        taken_at = when(d["taken_at"], "taken_at") if d.get("taken_at") is not None else None
        equity, settled, unsettled = (num(d[k], k) if d.get(k) is not None else None
                                      for k in ("equity", "cash_settled", "cash_unsettled"))

        positions = []
        raw_pos = d.get("positions")
        if raw_pos is not None and not isinstance(raw_pos, list):
            problems.append("positions is not a list")
            raw_pos = []
        for i, p in enumerate(raw_pos or []):
            if not isinstance(p, dict):
                problems.append(f"positions[{i}] is not an object")
                continue
            label = f"positions[{i}] ({p['symbol']})" if isinstance(p.get("symbol"), str) else f"positions[{i}]"
            miss = [k for k in POSITION_REQUIRED if p.get(k) is None]
            problems += [f"{label}: missing required field: {k}" for k in miss]
            if not miss:
                qty, mv = num(p["quantity"], f"{label}.quantity"), num(p["market_value"], f"{label}.market_value")
                if qty is not None and mv is not None:
                    positions.append(Position(str(p["symbol"]), qty, mv))

        quotes = {}
        raw_q = d.get("quotes")
        if raw_q is not None and not isinstance(raw_q, dict):
            problems.append("quotes is not an object")
            raw_q = {}
        for k, q in (raw_q or {}).items():
            if not isinstance(q, dict):
                problems.append(f"quotes[{k}] is not an object")
                continue
            miss = [f for f in QUOTE_REQUIRED if q.get(f) is None]
            problems += [f"quotes[{k}]: missing required field: {f}" for f in miss]
            if miss:
                continue
            vals = [num(q[f], f"quotes[{k}].{f}") for f in ("bid", "ask", "last")]
            qt = when(q["quote_time"], f"quotes[{k}].quote_time")
            prev = None if q.get("previous_close") is None else num(q["previous_close"], f"quotes[{k}].previous_close")
            if None not in vals and qt is not None:
                quotes[k] = Quote(str(q["symbol"]), *vals, qt, prev)

        if problems:
            raise SnapshotError(problems)
        return cls(
            taken_at=taken_at, equity=equity, cash_settled=settled, cash_unsettled=unsettled,
            positions=positions, quotes=quotes,
            fractional_ok={k: bool(v) for k, v in (d.get("fractional_ok") or {}).items()},
            source_tools=list(d.get("source_tools") or []),
            bank_transfers=None if d.get("bank_transfers") is None else list(d["bank_transfers"]),
        )

    @classmethod
    def load(cls, path: Path) -> "Snapshot":
        try:
            d = json.loads(Path(path).read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise SnapshotError(["snapshot file not found"]) from None
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise SnapshotError(["snapshot file is not valid JSON"]) from None
        return cls.from_dict(d)


def derive_previous_close_equity(s: Snapshot, fallback_closes: dict[str, float] | None = None
                                 ) -> tuple[float | None, list[str]]:
    """Settled cash + unsettled cash + sum(quantity x previous close) (owner decision 2026-11-19).

    Each position uses its quote's `previous_close`, or the Tiingo close in `fallback_closes` when
    the quote has none. A held symbol with neither -> (None, [problem]). Assumes no trades or cash
    moves between the previous close and the snapshot; the morning run's same-date nav_history check
    catches a rerun after one.
    """
    total = s.cash_settled + s.cash_unsettled
    problems = []
    for p in s.positions:
        if not p.quantity:
            continue
        q = s.quotes.get(p.symbol)
        close = q.previous_close if q is not None and q.previous_close is not None else (fallback_closes or {}).get(p.symbol)
        if close is None or not close > 0:
            problems.append(f"{p.symbol}: no previous close (Robinhood or Tiingo) to value the position, "
                            "so previous-close equity can't be derived")
            continue
        total += p.quantity * close
    return (None, problems) if problems else (total, [])


def _et(x) -> pd.Timestamp:
    t = pd.Timestamp(x)
    return t.tz_localize(ET) if t.tzinfo is None else t.tz_convert(ET)


def validate(s: Snapshot, now: pd.Timestamp, required_symbols: set[str],
             reference_closes: dict[str, float] | None = None) -> list[str]:
    """Problems that make the snapshot unusable. Empty list = OK to plan."""
    cfg = risk_config()["snapshot"]
    now = _et(now)
    problems = []
    age = (now - s.taken_at).total_seconds() / 60
    if age > cfg["max_age_minutes"] or age < -1:
        problems.append(f"snapshot is {age:.1f} minutes old (limit {cfg['max_age_minutes']})")
    if not s.equity > 0:
        problems.append("equity missing or not positive")
    if s.previous_close_equity is not None and not s.previous_close_equity > 0:
        problems.append("previous-close equity not positive")
    if s.cash_settled < 0 or s.cash_unsettled < 0:
        problems.append("negative cash")
    implied = s.cash_settled + s.cash_unsettled + s.positions_value
    if s.equity > 0 and abs(s.equity - implied) / s.equity > cfg["equity_tolerance"]:
        problems.append(f"equity differs from cash + positions by {abs(s.equity - implied) / s.equity:.2%}")
    for sym in sorted(required_symbols):
        q = s.quotes.get(sym)
        if q is None:
            problems.append(f"{sym}: no quote")
            continue
        if not (0 < q.bid < q.ask):
            problems.append(f"{sym}: invalid quote (need 0 < bid < ask)")
        q_age = (s.taken_at - q.quote_time).total_seconds() / 60
        if q_age > cfg["quote_max_age_minutes"]:
            problems.append(f"{sym}: quote is {q_age:.1f} minutes older than the snapshot")
        ref = (reference_closes or {}).get(sym)
        if ref is not None:
            if q.previous_close is None:
                problems.append(f"{sym}: no previous close to cross-check")
            elif abs(q.previous_close / ref - 1) > cfg["prev_close_tolerance"]:
                problems.append(f"{sym}: Robinhood previous close disagrees with Tiingo by "
                                f"{abs(q.previous_close / ref - 1):.2%}")
        if sym not in s.fractional_ok:
            problems.append(f"{sym}: fractional eligibility unknown")
    held = {p.symbol for p in s.positions}
    for sym in sorted(held - set(s.quotes)):
        problems.append(f"{sym}: held but not quoted")
    return problems
