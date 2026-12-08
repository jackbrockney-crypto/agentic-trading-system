"""Where a run reads and writes. The real root is C:\\trading; a dry run passes a scratch root so
nothing touches the real plans and logs."""

from dataclasses import dataclass
from pathlib import Path

from src.config import ROOT, risk_config


@dataclass(frozen=True)
class Paths:
    root: Path = ROOT

    def _p(self, rel: str) -> Path:
        return self.root / rel

    @property
    def is_real(self) -> bool:
        return self.root.resolve() == ROOT.resolve()

    @property
    def plans(self) -> Path:
        return self._p(risk_config()["paths"]["plans"])

    @property
    def decisions(self) -> Path:
        return self._p(risk_config()["paths"]["decisions"])

    @property
    def memos(self) -> Path:
        return self._p(risk_config()["paths"]["memos"])

    @property
    def private(self) -> Path:
        return self._p(risk_config()["paths"]["private"])

    @property
    def breakers_log(self) -> Path:
        return self._p(risk_config()["events"]["breakers"])

    @property
    def reviews_log(self) -> Path:
        return self._p(risk_config()["events"]["reviews"])

    @property
    def cash_flows_private(self) -> Path:
        return self._p(risk_config()["cash_flows"]["private_log"])

    @property
    def cash_flows_committed(self) -> Path:
        return self._p(risk_config()["cash_flows"]["committed_log"])

    @property
    def nav_history(self) -> Path:
        return self._p(risk_config()["nav_history"])

    @property
    def lock(self) -> Path:
        return self._p(risk_config()["lock_file"])

    @property
    def halt(self) -> Path:
        return self._p(risk_config()["halt_file"])

    def run_dir(self, date: str) -> Path:
        return self.private / "runs" / date
