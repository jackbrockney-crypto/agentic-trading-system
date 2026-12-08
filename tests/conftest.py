"""Test-suite safety: no test may write to the real, committed logs, and the offline suite may
neither touch the network nor write to the real data cache.

Logs, layer 1 (here): every default log path is redirected for the WHOLE SESSION, before any
fixture of any scope runs. A function-scoped redirect is not enough: module- and session-scoped
fixtures are set up before it (that gap let tests/test_validation.py write to the real log,
2026-11-18). Layer 2 (src/backtest/variants.py, lockbox.py): writing to the real log paths raises
while pytest is running, whatever the paths were patched to.

Data (offline runs only): the data cache is redirected to an empty temporary folder and every
non-loopback socket connection raises, for the whole session. Before this (found 2026-12-08), the
morning tests reached src.data.spy_holdings through morning._sp500, downloaded State Street's
holdings file and overwrote data/cache/spy_holdings/. A blocked fetch surfaces as DataError
(src.data.cache.load_or_fetch), which callers already treat as "data unavailable". Tests that read
the real cache on purpose pass cache_dir=REAL_CACHE_DIR explicitly (read-only). When any
`network`-marked test is selected (pytest -m network), neither guard is applied.
"""

import socket

import pytest

from src.data.cache import CACHE_DIR as REAL_CACHE_DIR

LOOPBACK = {"localhost", "127.0.0.1", "::1"}


class NetworkBlocked(RuntimeError):
    pass


def _host(address) -> str:
    return str(address[0]) if isinstance(address, tuple) and address else str(address)


@pytest.fixture(autouse=True, scope="session")
def _offline_data(request, tmp_path_factory):
    if any(item.get_closest_marker("network") for item in request.session.items):
        yield
        return
    import src.data.cache as cache

    real_getaddrinfo, real_connect, real_connect_ex = socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex

    def getaddrinfo(host, *a, **kw):
        if host not in LOOPBACK and host is not None:
            raise NetworkBlocked(f"offline test suite: network lookup of {host!r} blocked")
        return real_getaddrinfo(host, *a, **kw)

    def connect(self, address):
        if _host(address) not in LOOPBACK:
            raise NetworkBlocked(f"offline test suite: connection to {_host(address)!r} blocked")
        return real_connect(self, address)

    def connect_ex(self, address):
        if _host(address) not in LOOPBACK:
            raise NetworkBlocked(f"offline test suite: connection to {_host(address)!r} blocked")
        return real_connect_ex(self, address)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(cache, "CACHE_DIR", tmp_path_factory.mktemp("isolated_cache"))
        mp.setattr(socket, "getaddrinfo", getaddrinfo)
        mp.setattr(socket.socket, "connect", connect)
        mp.setattr(socket.socket, "connect_ex", connect_ex)
        yield


@pytest.fixture(autouse=True, scope="session")
def _isolate_logs(tmp_path_factory):
    import src.backtest.lockbox as lockbox
    import src.backtest.research as research
    import src.backtest.variants as variants

    tmp = tmp_path_factory.mktemp("isolated_logs")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(variants, "default_log_path", lambda: tmp / "variants.jsonl")
        mp.setattr(variants, "default_returns_dir", lambda: tmp / "returns")
        mp.setattr(lockbox, "ledger_path", lambda: tmp / "lockbox.jsonl")
        mp.setattr(research, "ledger_path", lambda: tmp / "lockbox.jsonl")
        yield


@pytest.fixture(autouse=True)
def _fresh_logs_per_test(tmp_path, monkeypatch):
    """On top of the session redirect: each test function gets its own empty logs, so one
    test's runs can't count as another test's trials. Module-scoped fixtures still see the
    session redirect (they are set up first) and should pass their own log explicitly."""
    import src.backtest.lockbox as lockbox
    import src.backtest.research as research
    import src.backtest.variants as variants
    monkeypatch.setattr(variants, "default_log_path", lambda: tmp_path / "logs" / "variants.jsonl")
    monkeypatch.setattr(variants, "default_returns_dir", lambda: tmp_path / "logs" / "returns")
    monkeypatch.setattr(lockbox, "ledger_path", lambda: tmp_path / "logs" / "lockbox.jsonl")
    monkeypatch.setattr(research, "ledger_path", lambda: tmp_path / "logs" / "lockbox.jsonl")
