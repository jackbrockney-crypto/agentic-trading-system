"""The only way code reads IPS limits (CLAUDE.md hard rule 4).

    from src.config import limits
    cap = limits()["positions.max_single_etf"]   # 0.35

A missing key raises KeyError. There are no defaults, so a typo can never silently
fall back to a made-up number.
"""

import math
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
LIMITS_PATH = ROOT / "config" / "limits.yaml"
REQUIRED_FIELDS = {"value", "unit", "compare", "section", "token", "quote"}

_COMPARE = {
    "<=": lambda x, v: x <= v,
    "<": lambda x, v: x < v,
    ">=": lambda x, v: x >= v,
    ">": lambda x, v: x > v,
    "=": lambda x, v: x == v if isinstance(v, str) else math.isclose(x, v, rel_tol=1e-12, abs_tol=1e-12),
}


class Limits:
    def __init__(self, entries: dict[str, dict], ips_version: str):
        self._entries = entries
        self.ips_version = ips_version

    def __getitem__(self, key: str):
        if key not in self._entries:
            raise KeyError(f"No IPS limit named {key!r} in {LIMITS_PATH.name}")
        return self._entries[key]["value"]

    def entry(self, key: str) -> dict:
        """Full entry, including the IPS citation."""
        self[key]  # raises KeyError if missing
        return dict(self._entries[key])

    def holds(self, key: str, x) -> bool:
        """True when the IPS sentence's condition holds for x, i.e. `x <compare> value`.

        For a cap ("max 35%") that means x is allowed; for a breaker ("down 10%") it means
        the breaker trips. Times are compared as "HH:MM" strings in US Eastern time.

        Numbers are rounded to 12 decimals first, so floating-point noise can't move a value
        across an IPS boundary (0.10 + 0.05 is 0.15000000000000002 in floats; it must still be
        "at most 15%").
        """
        e = self._entries.get(key)
        if e is None:
            raise KeyError(f"No IPS limit named {key!r} in {LIMITS_PATH.name}")
        if isinstance(x, (int, float)) and not isinstance(x, bool):
            x = round(float(x), 12)
        return _COMPARE[e["compare"]](x, e["value"])

    def keys(self):
        return self._entries.keys()


def load_limits(path: Path = LIMITS_PATH) -> Limits:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    version = str(raw.pop("ips_version"))
    entries = {}
    for group, items in raw.items():
        for name, entry in items.items():
            missing = REQUIRED_FIELDS - entry.keys()
            if missing:
                raise ValueError(f"{group}.{name} is missing {sorted(missing)}")
            if entry["compare"] not in _COMPARE:
                raise ValueError(f"{group}.{name}: compare must be one of {sorted(_COMPARE)}")
            entries[f"{group}.{name}"] = entry
    return Limits(entries, version)


@lru_cache(maxsize=1)
def limits() -> Limits:
    return load_limits()


def ips_path() -> Path:
    """The current IPS file, chosen by `ips_version` in limits.yaml. Tests read the IPS through
    this, so the config and the IPS they are checked against can never be different versions."""
    p = ROOT / "ips" / f"IPS_v{limits().ips_version}.md"
    if not p.exists():
        raise FileNotFoundError(f"limits.yaml says IPS v{limits().ips_version}, but {p.name} does not exist")
    return p


DATA_PATH = ROOT / "config" / "data.yaml"


@lru_cache(maxsize=1)
def data_config() -> dict:
    return yaml.safe_load(DATA_PATH.read_text(encoding="utf-8"))


def cache_max_age(source: str) -> timedelta:
    """How old a cached dataset may be before it is refetched. KeyError if unconfigured."""
    hours = data_config()["cache_max_age_hours"][source]
    if not isinstance(hours, (int, float)) or hours <= 0:
        raise ValueError(f"cache_max_age_hours.{source} must be a positive number")
    return timedelta(hours=hours)


def account_number() -> str:
    """The Robinhood Agentic account number, read ONLY from .env (owner decision 2026-11-18).
    Never log, print, or write it anywhere; tests/test_account_number_privacy.py checks.
    Raises if it is missing, so callers fail safe."""
    from dotenv import dotenv_values
    value = (dotenv_values(ROOT / ".env").get("ROBINHOOD_ACCOUNT_NUMBER") or "").strip()
    if not value:
        raise RuntimeError("ROBINHOOD_ACCOUNT_NUMBER is not set in .env")
    return value


BACKTEST_PATH = ROOT / "config" / "backtest.yaml"


@lru_cache(maxsize=1)
def backtest_config() -> dict:
    return yaml.safe_load(BACKTEST_PATH.read_text(encoding="utf-8"))


CALENDAR_PATH = ROOT / "config" / "calendar.yaml"


def calendar_config() -> dict:
    return yaml.safe_load(CALENDAR_PATH.read_text(encoding="utf-8"))


RISK_PATH = ROOT / "config" / "risk.yaml"


def risk_config() -> dict:
    return yaml.safe_load(RISK_PATH.read_text(encoding="utf-8"))


COSTS_PATH = ROOT / "config" / "costs.yaml"


def costs_config() -> dict:
    """Fresh copy each call, so a cost model can't mutate shared config."""
    return yaml.safe_load(COSTS_PATH.read_text(encoding="utf-8"))


UNIVERSE_PATH = ROOT / "config" / "universe.yaml"


class Universe:
    def __init__(self, raw: dict):
        self.ips_version = str(raw["ips_version"])
        self.whitelist_groups: dict[str, list[str]] = raw["etf_whitelist"]
        self.inverse_map: dict[str, str] = raw["sleeve_a_inverse_map"]
        self.benchmark_tickers: list[str] = raw["benchmark_tickers"]
        self.sleeve_a: list[str] = self.whitelist_groups["sleeve_a_universe"]
        self.cash_proxy: list[str] = self.whitelist_groups["cash_proxy"]

    @property
    def etf_whitelist(self) -> frozenset[str]:
        return frozenset(t for group in self.whitelist_groups.values() for t in group)

    def is_whitelisted_etf(self, ticker: str) -> bool:
        return ticker.upper() in self.etf_whitelist


@lru_cache(maxsize=1)
def universe() -> Universe:
    return Universe(yaml.safe_load(UNIVERSE_PATH.read_text(encoding="utf-8")))
