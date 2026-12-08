"""Append-only risk event logs (docs/phase4-design.md, Section 3.1).

Breaker state is never stored directly. It is rebuilt every run from these events, so the state
can always be audited. Two rules are enforced in code:

1. **Owner-only events** (review sign-offs, clearing a pause / shutdown / sleeve freeze, HALT,
   RESUME) are refused when the headless flag is set (the scheduled scripts set it). Headless
   runs can only ADD restrictions (trip events), never remove them. A second layer: the owner
   CLI is not on the headless allow-list in .claude/settings.json.
2. **RESUME is refused while the HALT file exists.** Deleting the file is necessary but not
   sufficient; resuming still needs a live-session RESUME.
"""

import json
import os
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from src.config import ROOT, risk_config

TRIP_TYPES = {"TRIP_DAY_HALT", "TRIP_PAUSE", "TRIP_SHUTDOWN", "TRIP_CLOSE_ONLY", "TRIP_SLEEVE_FREEZE"}
OWNER_TYPES = {"OWNER_REVIEW", "CLEAR_PAUSE", "CLEAR_SHUTDOWN", "CLEAR_SLEEVE_FREEZE", "HALT", "RESUME", "CASH_FLOW"}
ALL_TYPES = TRIP_TYPES | OWNER_TYPES


class OwnerOnlyError(PermissionError):
    """An owner-only event was attempted from a headless (scheduled) run."""


def is_headless() -> bool:
    return os.environ.get(risk_config()["headless_env_var"], "") == "1"


def halt_file_present(root: Path = ROOT) -> bool:
    return (root / risk_config()["halt_file"]).exists()


@dataclass(frozen=True)
class Event:
    ts: pd.Timestamp          # US Eastern
    type: str
    detail: dict

    def to_json(self) -> str:
        return json.dumps({"ts": self.ts.isoformat(), "type": self.type, "detail": self.detail}, sort_keys=True)


class EventLog:
    def __init__(self, path: Path):
        self.path = Path(path)

    def read(self) -> list[Event]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                d = json.loads(line)
                out.append(Event(pd.Timestamp(d["ts"]), d["type"], d["detail"]))
        return out

    def append(self, event: Event, root: Path = ROOT) -> None:
        if event.type not in ALL_TYPES:
            raise ValueError(f"unknown event type {event.type}")
        if event.type in OWNER_TYPES and is_headless():
            raise OwnerOnlyError(f"{event.type} is owner-only and can't be written by a scheduled run")
        if event.type == "RESUME" and halt_file_present(root):
            raise OwnerOnlyError("remove the HALT file before RESUME")
        from src.backtest.variants import refuse_real_paths_under_pytest
        refuse_real_paths_under_pytest(self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:           # append only, never rewritten
            f.write(event.to_json() + "\n")
