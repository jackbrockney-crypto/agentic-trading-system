"""config/data.yaml: cache ages are configured for every loader, and raw licensed price
data is never committed (Tiingo Starter licence: internal use only)."""

import subprocess
from datetime import timedelta
from pathlib import Path

import pytest

from src.config import cache_max_age, data_config

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("source", ["tiingo", "fred", "french"])
def test_every_loader_has_a_positive_max_age(source):
    assert cache_max_age(source) > timedelta(0)


def test_unconfigured_source_raises():
    with pytest.raises(KeyError):
        cache_max_age("nonexistent")


def test_loaders_do_not_hard_code_max_age():
    for f in (ROOT / "src" / "data").glob("*.py"):
        text = f.read_text(encoding="utf-8")
        assert "MAX_AGE" not in text and "timedelta(days=" not in text and "timedelta(hours=" not in text, f.name


def test_tiingo_limits_recorded():
    t = data_config()["tiingo_free_tier"]
    assert t["requests_per_day"] == 1000 and t["requests_per_hour"] == 50
    assert "Internal Use Only" in t["license"]


RAW_PRICE_MARKERS = ("adjClose", "adjOpen", "splitFactor", "close_price", "open_price")


def _tracked_files() -> list[str]:
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git not available")
    return out.splitlines()


def test_cache_dir_is_not_tracked():
    assert not [f for f in _tracked_files() if f.startswith("data/")]


def test_no_tracked_data_file_contains_raw_prices():
    offenders = []
    for f in _tracked_files():
        if Path(f).suffix.lower() in {".csv", ".json", ".parquet", ".txt", ".xlsx"}:
            path = ROOT / f
            if path.exists() and any(m in path.read_text(encoding="utf-8", errors="ignore") for m in RAW_PRICE_MARKERS):
                offenders.append(f)
    assert not offenders, f"raw price data is tracked in git: {offenders}"
