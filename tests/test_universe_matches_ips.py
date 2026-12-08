"""config/universe.yaml must match the IPS whitelist exactly (IPS Section 6)."""

import re
from pathlib import Path

from src.config import universe

from src.config import ips_path, limits  # noqa: E402

IPS = ips_path().read_text(encoding="utf-8")
U = universe()

ROW_FOR_GROUP = {
    "sleeve_a_universe": "Sleeve A universe",
    "sleeve_a_inverse": "Sleeve A inverse substitutes",
    "cash_proxy": "Cash proxy",
}


def whitelist_table() -> dict[str, list[str]]:
    section6 = IPS.split("## 6.")[1].split("## 7.")[0]
    table = section6.split("**ETF whitelist.**")[1]
    rows = {}
    for line in table.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 2 and cells[0] not in ("Use", "---"):
            rows[cells[0]] = [t.strip() for t in cells[1].split(",")]
    return rows


def test_version_matches():
    assert f"Investment Policy Statement v{U.ips_version}" in IPS
    assert U.ips_version == limits().ips_version          # universe.yaml and limits.yaml agree


def test_whitelist_matches_ips_table_exactly():
    table = whitelist_table()
    assert set(table) == set(ROW_FOR_GROUP.values()), f"IPS table rows changed: {sorted(table)}"
    assert set(U.whitelist_groups) == set(ROW_FOR_GROUP), "config groups changed"
    for group, row in ROW_FOR_GROUP.items():
        assert U.whitelist_groups[group] == table[row], f"{group} != IPS row {row!r}"


def test_inverse_map_matches_sleeve_a_rule():
    m = re.search(r"when (\w+) or (\w+) trends negative, Sleeve A may hold (\w+) or (\w+) \(respectively\)", IPS)
    assert m, "Sleeve A inverse sentence not found in IPS"
    assert U.inverse_map == {m.group(1): m.group(3), m.group(2): m.group(4)}
    assert set(U.inverse_map.values()) == set(U.whitelist_groups["sleeve_a_inverse"])


def test_sleeve_a_benchmark_count_matches_universe():
    # IPS Section 3: "Equal-weight portfolio of the 9 Sleeve A universe ETFs, rebalanced monthly"
    m = re.search(r"Equal-weight portfolio of the (\d+) Sleeve A universe ETFs, rebalanced monthly", IPS)
    assert m, "Sleeve A benchmark sentence not found in IPS Section 3"
    assert int(m.group(1)) == len(U.sleeve_a)


def test_cash_proxy_matches_section_2():
    m = re.search(r"Cash proxy: a Treasury bill ETF \((\w+) or (\w+)\)", IPS)
    assert m and set(U.cash_proxy) == {m.group(1), m.group(2)}


def test_benchmark_tickers_match_section_3_and_are_not_tradable():
    m = re.search(r"\d+% (\w+) / \d+% (\w+), rebalanced monthly", IPS)
    assert m and U.benchmark_tickers == [m.group(1), m.group(2)]
    assert not U.is_whitelisted_etf("AGG")


def test_whitelist_helper():
    assert U.is_whitelisted_etf("spy")
    assert not U.is_whitelisted_etf("TQQQ")
    assert len(U.etf_whitelist) == 13
