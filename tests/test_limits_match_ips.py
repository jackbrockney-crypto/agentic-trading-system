"""config/limits.yaml must match the IPS exactly (CLAUDE.md hard rule 4).

Three checks:
1. Each entry's quote appears exactly once in its cited IPS section, the token is in
   the quote, and the token converts to the entry's value.
2. Coverage: every number in the IPS is claimed by an entry on the same line, or is
   on the short NOT_LIMITS list below with a reason. A new number in an amendment
   fails this test until limits.yaml covers it.
3. The loader fails loudly on unknown keys.
"""

import re
from pathlib import Path

import pytest

from src.config import load_limits

ROOT = Path(__file__).resolve().parents[1]
from src.config import ips_path  # noqa: E402

IPS_PATH = ips_path()

WORD_VALUES = {"half": 0.5, "decile": 0.10}

# Numbers in the IPS that are not limits. (section, text on the line, number, reason)
NOT_LIMITS = [
    (2, "Starting capital is under $500", "500", "Context only. Every limit is a % of NAV."),
    (2, "1x inverse ETFs", "1", "Describes the instrument (non-leveraged)."),
    (4, "Drawdown is a two-stage breaker", "10", "Rationale that restates the breaker table."),
    (4, "Drawdown is a two-stage breaker", "20", "Rationale that restates the breaker table."),
    (3, "than a 60/40 portfolio", "60", "Names the benchmark defined in the table below it."),
    (3, "than a 60/40 portfolio", "40", "Names the benchmark defined in the table below it."),
    (4, "plus the 10% drawdown breaker's pause", "10", "Refers to the 10% breaker in the table."),
    (3, "Equal-weight portfolio of the 9 Sleeve A universe ETFs", "9",
     "Size of the Sleeve A universe; checked against universe.yaml in test_universe_matches_ips.py."),
    (11, "30-trading-day system shadow period", "30", "Go-live checklist restating Section 5."),
]

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
STRIP = [
    re.compile(r"Sections? \d+"),           # cross-references
    re.compile(r"Tier \d+"),                # authority tier labels
    re.compile(r"\bv\d+(?:\.(?:\d+|x))?"),  # IPS version strings
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),   # ISO dates (e.g. sign-off dates), before years
    re.compile(r"\b(?:19|20)\d{2}\b"),      # years (citations, dates)
    re.compile(r"^\s*\d+\.\s"),             # numbered-list markers
    re.compile(r"S&P 500|\b8-Ks?\b|\b5-factor"),  # names: index, SEC form, factor model
]


def ips_sections() -> dict[int, list[str]]:
    sections: dict[int, list[str]] = {}
    current = None
    for line in IPS_PATH.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^## (\d+)\.", line)
        if m:
            current = int(m.group(1))
            sections[current] = []
        elif current is not None and not line.startswith("#"):
            sections[current].append(line)
    return sections


def numbers_in(text: str) -> set[str]:
    for pattern in STRIP:
        text = pattern.sub(" ", text)
    return {n.replace(",", "") for n in NUMBER.findall(text)}


def token_value(token: str, unit: str):
    if unit == "time":
        h, m = re.fullmatch(r"(\d{1,2}):(\d{2})", token).groups()
        return f"{int(h):02d}:{m}"
    if token in WORD_VALUES:
        return WORD_VALUES[token]
    num = float(re.search(r"-?\d[\d,]*(?:\.\d+)?", token).group().replace(",", ""))
    if unit == "fraction":
        assert token.strip().endswith("%"), f"fraction token {token!r} must be a percentage"
        return num / 100
    return num


LIMITS = load_limits()
SECTIONS = ips_sections()


def test_ips_version_matches():
    assert f"Investment Policy Statement v{LIMITS.ips_version}" in IPS_PATH.read_text(encoding="utf-8")


@pytest.mark.parametrize("key", sorted(LIMITS.keys()))
def test_entry_matches_ips_text(key):
    e = LIMITS.entry(key)
    section_text = "\n".join(SECTIONS[e["section"]])
    count = section_text.count(e["quote"])
    assert count == 1, f"{key}: quote found {count} times in Section {e['section']}: {e['quote']!r}"
    assert e["token"] in e["quote"], f"{key}: token {e['token']!r} not in quote"
    expected = token_value(e["token"], e["unit"])
    if isinstance(expected, str):
        assert e["value"] == expected, f"{key}: config {e['value']!r} vs IPS {expected!r}"
    else:
        assert e["value"] == pytest.approx(expected), f"{key}: config {e['value']} vs IPS {expected}"


def test_every_ips_number_is_covered():
    claimed: dict[tuple[int, int], set[str]] = {}
    for key in LIMITS.keys():
        e = LIMITS.entry(key)
        for i, line in enumerate(SECTIONS[e["section"]]):
            if e["quote"] in line:
                claimed.setdefault((e["section"], i), set()).update(numbers_in(e["token"]) or {"word"})

    uncovered = []
    for sec, lines in SECTIONS.items():
        for i, line in enumerate(lines):
            for n in numbers_in(line) - claimed.get((sec, i), set()):
                if not any(s == sec and text in line and num == n for s, text, num, _ in NOT_LIMITS):
                    uncovered.append(f"Section {sec}: {n!r} in {line.strip()[:90]!r}")
    assert not uncovered, "IPS numbers missing from limits.yaml:\n" + "\n".join(uncovered)


def test_not_limits_list_is_not_stale():
    for sec, text, num, _ in NOT_LIMITS:
        assert any(text in line and num in numbers_in(line) for line in SECTIONS[sec]), (sec, text, num)


# Wording in the IPS that fixes the comparison. Longer phrases are tried first at each
# position, so "never above" wins over "above".
COMPARE_CUES = {
    "never above": "<=", "at most": "<=", "up to": "<=", "capped at": "<=", "hard ceiling": "<=",
    "max": "<=", "within": "<=", "allows": "<=", "first": "<=", "no more than": "<=",
    "under": "<", "below": "<",
    "no earlier than": ">=", "at least": ">=", "down": ">=", "moves": ">=",
    "above": ">", "after": ">", "more than": ">",
}
CUE_RE = re.compile(r"\b(" + "|".join(sorted(map(re.escape, COMPARE_CUES), key=len, reverse=True)) + r")\b")


@pytest.mark.parametrize("key", sorted(LIMITS.keys()))
def test_compare_matches_ips_wording(key):
    """`compare` must follow the first comparison word in the quote (or "=" if there is
    none). Any departure needs a written note in limits.yaml."""
    e = LIMITS.entry(key)
    m = CUE_RE.search(e["quote"].lower())
    implied = COMPARE_CUES[m.group(1)] if m else "="
    if e["compare"] != implied:
        assert e.get("note"), (
            f"{key}: compare {e['compare']!r} but the wording implies {implied!r} "
            f"({m.group(1) if m else 'no comparison word'!r}). Fix it or add a note."
        )


@pytest.mark.parametrize("key, x, expected", [
    ("positions.max_single_etf", 0.35, True),        # "max 35%": exactly at the cap is allowed
    ("positions.max_single_etf", 0.3501, False),
    ("positions.fractional_max_spread", 0.002, False),  # "under 0.2%": exactly 0.2% is not
    ("positions.fractional_max_spread", 0.0019, True),
    ("breakers.drawdown_pause", 0.10, True),         # touching 10% trips the pause
    ("breakers.drawdown_pause", 0.0999, False),
    ("lifecycle.min_oos_sharpe", 0.4, True),         # "at least 0.4"
    ("lifecycle.min_deflated_sharpe", 0.95, True),   # "at least 0.95": exactly 0.95 passes
    ("lifecycle.min_deflated_sharpe", 0.9499, False),
    ("lifecycle.lockbox_min_sharpe", 0.0, False),     # "above 0": exactly 0 fails
    ("lifecycle.lockbox_max_se_below_wf", 2.0, True),     # "no more than 2 below": exactly 2 SE passes
    ("lifecycle.lockbox_max_se_below_wf", 2.01, False),
    ("lifecycle.lockbox_review_se_above_wf", 2.0, False), # "more than 2 above": exactly 2 SE needs no review
    ("lifecycle.lockbox_review_se_above_wf", 2.01, True),
    ("lifecycle.retire_ir_threshold", -0.5, False),  # "below -0.5": exactly -0.5 does not retire
    ("measurement.alpha_t_stat_threshold", 2.0, False),
    ("account.earliest_order_time_et", "09:45", True),
    ("account.earliest_order_time_et", "09:44", False),
    ("positions.fractional_earliest_time_et", "09:45", False),  # "only after 9:45"
    ("positions.fractional_earliest_time_et", "09:46", True),
])
def test_holds_boundaries(key, x, expected):
    assert LIMITS.holds(key, x) is expected


def test_holds_is_safe_from_float_noise():
    # 0.10 + 0.05 is 0.15000000000000002 in floats: still "at most 15%"
    assert LIMITS.holds("sleeves.sleeve_d_max", 0.10 + 0.05)
    assert LIMITS.holds("breakers.drawdown_pause", 1 - 90 / 100)       # 0.09999999999999998: still trips
    assert not LIMITS.holds("sleeves.sleeve_d_max", 0.1500001)


def test_unknown_key_raises():
    with pytest.raises(KeyError):
        LIMITS["positions.max_single_etff"]


def test_known_key_reads_value():
    assert LIMITS["positions.max_single_etf"] == 0.35
    assert LIMITS["breakers.drawdown_shutdown"] == 0.20
