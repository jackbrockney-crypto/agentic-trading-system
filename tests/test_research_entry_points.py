"""Real-data backtests must go through src/backtest/research.py, which enforces the lockbox
(and, from step 5, the variant log). No other module in src/ may call the engine or the
walk-forward runner directly."""

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
ALLOWED = {
    "run_backtest(": {"backtest/engine.py", "backtest/walkforward.py", "backtest/research.py"},
    "walk_forward(": {"backtest/walkforward.py", "backtest/research.py"},
}


def test_engine_only_called_from_allowed_modules():
    offenders = []
    for f in SRC.rglob("*.py"):
        rel = f.relative_to(SRC).as_posix()
        text = f.read_text(encoding="utf-8")
        for call, allowed in ALLOWED.items():
            if re.search(r"(?<![\w.])" + re.escape(call), text) and rel not in allowed:
                offenders.append(f"{rel} calls {call}")
    assert not offenders, offenders
