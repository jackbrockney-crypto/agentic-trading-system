"""Scanner for committed outputs: percentages of NAV only (owner decision 2026-11-18).

Used by tests/test_committed_privacy.py and by the morning run before it commits. Finds dollar
amounts, currency markers, and JSON fields that carry dollars, share counts, balances or prices.
(The account number has its own guard: tests/test_account_number_privacy.py.)
"""

import re
from pathlib import Path

FORBIDDEN_KEYS = ("equity", "equity_usd", "balance", "cash_settled", "cash_unsettled", "cash_usd", "dollars",
                  "notional", "shares", "quantity", "market_value", "limit_price", "bid", "ask", "last", "price",
                  "previous_close", "amount_usd", "nav_usd")
PATTERNS = {
    "dollar amount": re.compile(r"\$\s?\d"),
    "USD amount": re.compile(r"\d\s?USD\b|\bUSD\s?\d"),
    "money-bearing field": re.compile(r'"(' + "|".join(FORBIDDEN_KEYS) + r')"\s*:'),
}
COMMITTED_DIRS = ("plans", "logs/decisions", "logs/events", "logs/memos")


def scan_text(text: str) -> list[str]:
    return [label for label, rx in PATTERNS.items() if rx.search(text)]


def scan_paths(paths) -> dict[str, list[str]]:
    out = {}
    for p in paths:
        p = Path(p)
        if p.is_file() and p.suffix in (".json", ".jsonl", ".md", ".txt", ".csv"):
            hits = scan_text(p.read_text(encoding="utf-8", errors="ignore"))
            if hits:
                out[str(p)] = hits
    return out
