# Sleeve A v1 (`sleeve_a_trend`): failed pre-registration

**Verdict (owner decision, 2026-11-18): failed, permanently recorded.**
- Pre-registration: `preregistration/sleeve_a_trend/prereg.md` (commit 407c415).
- Results: `reports/backtests/sleeve_a_trend_research_2026-11-18.md`.
- Runs: `logs/backtests/variants.jsonl`.
- The lockbox (2023-11-18 to 2026-11-18) was never opened.

## What happened

Research window 2007-07-02 to 2023-11-17, net of costs.

| Criterion (pre-registration Section 12) | T1 (next open) | T2 (next close) |
| --- | --- | --- |
| 1. Sharpe at least 0.4 | Pass (0.56) | Pass (0.55) |
| 2. Deflated Sharpe ratio at least 0.95, N = 2 | Pass (0.988) | Pass (0.987) |
| 3. Information ratio above 0 vs. the equal-weight benchmark | **Fail (-0.19)** | **Fail (-0.19)** |
| 4. Max drawdown below the benchmark's | Pass (9.4% vs. 37.0%) | Pass (9.4% vs. 37.0%) |

No trial passed criteria 1-4, so under the pre-registered selection rule there was no lockbox
candidate.

## Why it failed: structural cash drag against a fully invested benchmark

- **Negative-trend assets go to cash** (IPS Section 6). The sleeve averaged about 34% cash and
  ran at 6.4% volatility, against the benchmark's 13.1%.
- **That protected it in crashes:** 2008 +8.6% vs. -22.4%; February-March 2020 -5.5% vs. -20.0%;
  2022 -2.3% vs. -15.3%.
- **It cost return in rising markets:** 4.4% a year vs. 6.0%, with large gaps in rebounds
  (2009: -3.2% vs. +22.9%) and through 2016-2023.
- **The information ratio is the average return gap divided by tracking error.** It is not
  adjusted for risk. A strategy that is often partly in cash has a structurally negative
  return gap against a fully invested benchmark whenever markets mostly rise, even when its
  risk-adjusted results are better:
  - Sharpe 0.56 vs. 0.44
  - M-squared +1.6% a year
  - CAPM alpha +1.9% a year (t 1.53, below the IPS threshold of 2)

**Other findings:**
- The afternoon-execution trial (T2) was no better than T1.
- Costs were negligible (0.09% a year).
- The deflated Sharpe ratio passed, but says little here: the two trials were nearly
  identical, so the luck hurdle was close to zero.

## The IPS was deliberately not amended afterwards

- Criterion 3 comes from IPS Section 3. Changing a pass rule right after a strategy fails it
  would be moving the goalposts.
- **The owner chose to keep criterion 3 unchanged and to record this pre-registration as
  failed.**
- Whether the information ratio is the right test for defensive sleeves is on the agenda for
  the next quarterly IPS review (docs/STATUS.md). Any change there would apply to future
  strategies only, never to this one.
