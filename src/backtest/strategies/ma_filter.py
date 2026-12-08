"""Engine validation strategy (family `engine_validation`; never trades, never deflates a
real strategy). Hold `symbol` while its total-return index is above its N-day simple moving
average; otherwise hold cash (earning the T-bill rate). Checked at every close."""

from dataclasses import dataclass, field

from src.backtest.data import PointInTimeView


@dataclass
class MovingAverageFilter:
    symbol: str = "SPY"
    window: int = 200
    name: str = field(init=False)
    universe: list[str] = field(init=False)

    def __post_init__(self):
        self.name = f"ma{self.window}_{self.symbol.lower()}"
        self.universe = [self.symbol]

    def decide(self, view: PointInTimeView) -> dict[str, float] | None:
        tr = view.total_return_index(self.symbol, lookback=self.window)
        if len(tr) < self.window:
            return {}                                  # not enough history yet: cash
        return {self.symbol: 1.0} if tr.iloc[-1] > tr.mean() else {}
