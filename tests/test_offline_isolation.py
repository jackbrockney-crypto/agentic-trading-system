"""The offline suite never touches the network or the real data cache (tests/conftest.py).

Regression for 2026-12-08: the morning tests downloaded State Street's SPY holdings file and
overwrote data/cache/spy_holdings/ during a plain `pytest` run.
"""

import socket

import pandas as pd
import pytest

from src.data.cache import ROOT, DataError
from tests.conftest import REAL_CACHE_DIR


def _snapshot_of(folder):
    return {p: p.stat().st_mtime_ns for p in folder.rglob("*") if p.is_file()} if folder.exists() else {}


def test_cache_dir_is_a_temporary_folder():
    import src.data.cache as cache
    assert REAL_CACHE_DIR == ROOT / "data" / "cache"
    assert cache.CACHE_DIR != REAL_CACHE_DIR
    assert ROOT not in cache.CACHE_DIR.parents


def test_network_lookups_and_connections_are_blocked():
    with pytest.raises(RuntimeError, match="offline test suite"):
        socket.getaddrinfo("www.ssga.com", 443)
    s = socket.socket()
    try:
        with pytest.raises(RuntimeError, match="offline test suite"):
            s.connect(("93.184.215.14", 80))
    finally:
        s.close()


def test_spy_holdings_fetch_fails_safe_without_touching_the_real_cache():
    from src.data.spy_holdings import load_holdings
    before = _snapshot_of(REAL_CACHE_DIR / "spy_holdings")
    with pytest.raises(DataError, match="fetch failed"):
        load_holdings()
    assert _snapshot_of(REAL_CACHE_DIR / "spy_holdings") == before


def test_morning_membership_is_unavailable_not_downloaded():
    from src.execution.morning import _sp500
    before = _snapshot_of(REAL_CACHE_DIR / "spy_holdings")
    members, note = _sp500(pd.Timestamp("2026-11-19"))
    assert members == frozenset()
    assert "Sleeve D stock checks will block" in note
    assert _snapshot_of(REAL_CACHE_DIR / "spy_holdings") == before
