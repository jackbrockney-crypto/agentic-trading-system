"""Committed plans and logs hold percentages of NAV only (owner decision 2026-11-18). Scans the real
committed folders, and proves the scanner catches each kind of leak."""

from pathlib import Path

import pytest

from src.execution.privacy import COMMITTED_DIRS, scan_paths, scan_text

ROOT = Path(__file__).resolve().parents[1]


def test_committed_folders_have_no_money():
    paths = [p for d in COMMITTED_DIRS if (ROOT / d).exists() for p in (ROOT / d).rglob("*")]
    assert scan_paths(paths) == {}


def test_private_folder_is_gitignored():
    import subprocess
    out = subprocess.run(["git", "check-ignore", "logs/private/plans/x.json"], cwd=ROOT, capture_output=True, text=True)
    assert out.stdout.strip() == "logs/private/plans/x.json"


@pytest.mark.parametrize("leak, label", [
    ('{"pct_nav": 0.25, "dollars": 125.0}', "money-bearing field"),
    ('{"equity": 500}', "money-bearing field"),
    ('{"shares": 1.25}', "money-bearing field"),
    ('{"bid": 100.0}', "money-bearing field"),
    ("bought $125 of SGOV", "dollar amount"),
    ("cost 125 USD", "USD amount"),
])
def test_scanner_catches_each_leak(leak, label):
    assert label in scan_text(leak)


def test_scanner_allows_percentages():
    assert scan_text('{"pct_nav": 0.25, "drawdown_pct": 3.2, "status": "approved for shadow"} 25.00% of NAV') == []
