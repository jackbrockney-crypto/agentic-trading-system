# Sleeve A v2 (`sleeve_a_v2`): failed pre-registration

**Verdict (owner decision, 2026-11-18): failed, permanently recorded.**
- Pre-registration: `preregistration/sleeve_a_v2/prereg.md` (commit c6b0151; allowed by IPS v3.1
  Section 6).
- Results: `reports/backtests/sleeve_a_v2_research_2026-11-18.md`.
- Runs: `logs/backtests/variants.jsonl`.
- The lockbox (2023-11-18 to 2026-11-18) was never opened.

## What happened

Research window 2007-07-02 to 2023-11-17, net of costs.

| Criterion (pre-registration Section 12) | V2-T1 | v1 T1, for reference |
| --- | --- | --- |
| 1. Sharpe at least 0.4 | **Fail (0.36)** | 0.56 |
| 2. Deflated Sharpe ratio at least 0.95, N = 3 raw | **Fail (0.857; luck hurdle 0.10 annualized)** | n/a |
| 3. Information ratio above 0 vs. the equal-weight benchmark | **Fail (-0.18)** | -0.19 |
| 4. Max drawdown below the benchmark's (37.0%) | Pass (24.9%) | 9.4% |

## Hypothesis falsified: removing cash drag caused concentration losses, not a better information ratio

- **v2's hypothesis.** v1 failed criterion 3 because of structural cash drag. Redistributing
  negative-trend capital to the positive-trend assets would raise the information ratio while
  keeping most of the crash protection.
- **The cash drag was removed.** Average cash fell from about 34% to 3.3%, with about 6 ETFs held.
- **The information ratio barely moved:** -0.18 vs. -0.19. Pre-registration Section 15 named
  exactly this as a falsifying result.
- **The money went into concentration.** The sleeve was fully invested in whatever had been
  trending, so trend reversals hit harder:
  - 2018: -15.5% (benchmark -6.2%)
  - 2022: -13.6% (v1 -2.3%)
  - 2023 to the window end: -5.4%
  - The worst drawdown ran from 2021-11-08 to 2023-10-26.
- **Volatility rose and return fell.** Volatility went from 6.4% to 10.0% while annual return
  fell from 4.44% to 4.17%. So the Sharpe ratio dropped from 0.56 to 0.36.
- **Risk-adjusted, v2 trails the benchmark:** M-squared 1.0% a year below it; FF6 alpha -0.93% a
  year (t -0.46).
- **What remains is factor exposure, not skill:** momentum loading 0.21 (t 6.8).
- **It still protected in crashes, less than v1:** 2008 +14.0% vs. the benchmark's -22.4%;
  February-March 2020 -7.4% vs. -20.0%.
- **It isn't a cost artifact.** Costs took 0.19% a year, and the 3x-cost Sharpe was 0.33.

## What follows

- **The `sleeve_a` family now holds 3 trials** (v1 T1, v1 T2, V2-T1). Any future Sleeve A design
  faces a luck hurdle based on at least 4.
- **No new Sleeve A designs (owner decision)** until the quarterly IPS review decides whether the
  information ratio is the right test for defensive sleeves (docs/STATUS.md).
- **v2 was itself data-informed,** designed after v1's result. A third design shaped by the same
  history would be weak evidence even if it passed.
