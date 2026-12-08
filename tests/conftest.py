"""Test-suite safety: no test may write to the real, committed logs.

Layer 1 (here): every default log path is redirected for the WHOLE SESSION, before any fixture
of any scope runs. A function-scoped redirect is not enough: module- and session-scoped fixtures
are set up before it (that gap let tests/test_validation.py write to the real log, 2026-11-18).
Layer 2 (src/backtest/variants.py, lockbox.py): writing to the real log paths raises while
pytest is running, whatever the paths were patched to.
"""

import pytest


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
