"""Guard: anything under reports/ may become public (CLAUDE.md hard rule 6, IPS Section 10).

Reports must show percentages only: no dollar amounts, account identifiers, or
secrets. This test scans every text file under reports/ and fails on a match.
"""

import re
from pathlib import Path

import pytest

REPORTS = Path(__file__).resolve().parents[1] / "reports"
TEXT_SUFFIXES = {".md", ".txt", ".html", ".htm", ".csv", ".json", ".svg", ".tex"}

FORBIDDEN = {
    "dollar amount": re.compile(r"\$\s?\d|\d\s?(USD|usd)\b"),
    "account reference": re.compile(r"account\s*(number|no\.?|#|id)", re.IGNORECASE),
    "API key name": re.compile(r"(API_KEY|api[_-]?key|secret|token)\s*[:=]", re.IGNORECASE),
    "buying power / balance": re.compile(r"buying\s+power|cash\s+balance|account\s+balance", re.IGNORECASE),
}


def _report_files():
    return [p for p in REPORTS.rglob("*") if p.is_file() and p.suffix.lower() in TEXT_SUFFIXES]


@pytest.mark.parametrize("path", _report_files() or [None], ids=lambda p: str(p) if p else "no-reports-yet")
def test_report_has_no_private_values(path):
    if path is None:
        pytest.skip("no text reports yet")
    text = path.read_text(encoding="utf-8", errors="replace")
    for label, pattern in FORBIDDEN.items():
        m = pattern.search(text)
        assert m is None, f"{path.name}: forbidden {label} near {text[max(0, m.start() - 30):m.end() + 30]!r}"


def test_guard_catches_dollar_amounts():
    # The guard itself must work; check it against known-bad and known-good strings.
    assert FORBIDDEN["dollar amount"].search("NAV is $482.10")
    assert FORBIDDEN["dollar amount"].search("worth 500 USD")
    assert not FORBIDDEN["dollar amount"].search("Return 12.4%, Sharpe 0.81")
