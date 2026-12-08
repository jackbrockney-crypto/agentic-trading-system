"""Local cache for downloaded data (data/cache/, gitignored).

Each dataset is a CSV plus a JSON sidecar recording where it came from and when it was
fetched (US Eastern, ISO 8601). Loaders refetch when the cache is older than their
max_age. If a fetch fails, they raise DataError rather than silently serving stale data
(CLAUDE.md rule 3, fail safe); a caller must opt in to stale data explicitly.
"""

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = ROOT / "data" / "cache"
ET = ZoneInfo("America/New_York")

log = logging.getLogger(__name__)


class DataError(RuntimeError):
    """Data is missing, stale, or failed validation. Callers must not act on it."""


def now_et() -> datetime:
    return datetime.now(ET).replace(microsecond=0)


def _paths(source: str, name: str, cache_dir: Path | None = None) -> tuple[Path, Path]:
    base = (cache_dir or CACHE_DIR) / source
    return base / f"{name}.csv", base / f"{name}.meta.json"


def read_meta(source: str, name: str, cache_dir: Path | None = None) -> dict | None:
    _, meta_path = _paths(source, name, cache_dir)
    if not meta_path.exists():
        return None
    return json.loads(meta_path.read_text(encoding="utf-8"))


def read_cached(source: str, name: str, cache_dir: Path | None = None) -> pd.DataFrame | None:
    csv_path, _ = _paths(source, name, cache_dir)
    if not csv_path.exists():
        return None
    return pd.read_csv(csv_path, index_col=0, parse_dates=True)


def write_cached(source: str, name: str, df: pd.DataFrame, meta: dict, cache_dir: Path | None = None) -> None:
    csv_path, meta_path = _paths(source, name, cache_dir)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(csv_path)
    full_meta = {
        "fetched_at": now_et().isoformat(),
        "rows": len(df),
        "first_date": str(df.index.min().date()) if len(df) else None,
        "last_date": str(df.index.max().date()) if len(df) else None,
        **meta,
    }
    meta_path.write_text(json.dumps(full_meta, indent=2), encoding="utf-8")


def is_fresh(meta: dict | None, max_age: timedelta) -> bool:
    if not meta:
        return False
    return now_et() - datetime.fromisoformat(meta["fetched_at"]) < max_age


def load_or_fetch(
    source: str,
    name: str,
    fetch: Callable[[], tuple[pd.DataFrame, dict]],
    max_age: timedelta,
    refresh: bool = False,
    allow_stale: bool = False,
    cache_dir: Path | None = None,
) -> pd.DataFrame:
    """Return cached data if fresh; otherwise fetch, validate (inside `fetch`), and cache.

    `fetch` returns (dataframe, metadata). On fetch failure: raise DataError, unless
    allow_stale=True and a cached copy exists, in which case log a warning and return it.
    """
    meta = read_meta(source, name, cache_dir)
    if not refresh and is_fresh(meta, max_age):
        cached = read_cached(source, name, cache_dir)
        if cached is not None:
            return cached
    try:
        df, new_meta = fetch()
    except Exception as exc:  # network, HTTP, parse, or validation failure
        cached = read_cached(source, name, cache_dir)
        if allow_stale and cached is not None:
            log.warning("%s/%s fetch failed (%s); using stale cache from %s",
                        source, name, exc, meta and meta.get("fetched_at"))
            return cached
        raise DataError(f"{source}/{name}: fetch failed and no fresh cache: {exc}") from exc
    write_cached(source, name, df, new_meta, cache_dir)
    return df
