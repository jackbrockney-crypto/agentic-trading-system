---
strategy_id: sleeve_a_v2
family: sleeve_a
registered: 2026-11-18   # lockbox 2023-11-18 to 2026-11-18; research ends 2023-11-17
---

# Pre-registration: Sleeve A v2, time-series momentum, fully invested

> Status: approved by the owner 2026-11-18 under IPS v3.1; frozen once committed. Any change
> requires a new pre-registration (see preregistration/TEMPLATE.md), and every sleeve_a trial
> still counts.

## 1. Hypothesis, and where it came from

**Origin (disclosed).** This design came directly from the failure of Sleeve A v1
(`preregistration/sleeve_a_trend/prereg.md`; `docs/sleeve-a-v1-results.md`).
- v1 failed IPS Section 3's information-ratio test (-0.19) because it held about 34% cash
  against a fully invested benchmark.
- v2 removes that cash drag. It was designed **after** seeing v1's research-window results,
  so it is data-informed: the change targets exactly the criterion v1 failed.
- The research-window evidence for v2 is therefore weaker than for a design fixed in advance.
  The lockbox is the clean test.

**Hypothesis.** The 12-month trend signal identifies which assets to hold (Moskowitz, Ooi and
Pedersen 2012). Concentrating the whole sleeve in the positive-trend assets keeps most of v1's
crash protection, because rotation out of falling assets still happens. It also removes the
structural shortfall against a fully invested benchmark in rising markets, so the information
ratio should be higher than v1's.

**Expected cost of the change.** Volatility and drawdowns will be higher than v1's, because the
sleeve is fully invested in whatever is trending, often a few assets.

## 2. IPS basis

- **Same as v1 (IPS Sections 3 and 6),** except construction step 4 (Section 5 below).
- **IPS v3.1, Section 6 (quoted), permits this design:**
  > A pre-registration may instead specify that negative-trend capital is redistributed among
  > positive-trend assets, within all Section 4 caps; capital then goes to cash only when no
  > positive-trend asset can take it.
- **Origin of v3.1, disclosed.** The amendment was made after v1 failed, and was prompted by
  that result. It changes the strategy rule only; no pass criterion changed (ips/CHANGELOG.md,
  v3.1). Under v3.0 this design would not have been allowed.
- **Unchanged from v1:**
  - the signal (Section 4)
  - the volatility estimator (EWMA, 60-day center of mass)
  - "half weight" for SH and PSQ (half the parent's equal-volatility slot)
  - the caps
  - the benchmark (equal-weight 9 ETFs, rebalanced monthly)
  - all pass/fail criteria, **including criterion 3, unchanged**

## 3. Universe

Same as v1: SPY, QQQ, IWM, EFA, EEM, TLT, IEF, GLD, DBC; SH for SPY and PSQ for QQQ; cash at
the T-bill rate less the SGOV fee. Same inception rule.

## 4. Signal

Same as v1. At each month-end close, trend_i is positive if the 12-month total return minus
the compounded T-bill return over the same dates is above 0.

## 5. Portfolio construction (sleeve tested alone, as 100% of its own capital)

1. **Volatility and base weights** as in v1: `sigma_i` is the EWMA (60-day center of mass)
   annualized volatility, and `b_i = (1/sigma_i) / sum over all 9 of (1/sigma_j)`.
2. **Inverse substitutes** as in v1:
   - If SPY's trend is negative, hold SH at `0.5 x b_SPY`.
   - If QQQ's trend is negative, hold PSQ at `0.5 x b_QQQ`.
   - The SH + PSQ cap (20% of NAV, which is 33.3% of the sleeve) applies as in v1.
3. **Positive-trend set P** = the risk assets whose trend is positive.
4. **Redistribution (the only change).**
   - All sleeve capital not in SH or PSQ is spread across P in proportion to `1/sigma_i`:
     `w_i = (1 - w_SH - w_PSQ) x (1/sigma_i) / sum over j in P of (1/sigma_j)` for each i in P.
   - The held assets keep equal volatility relative to each other.
5. **Caps.**
   - Any single ETF is capped at 35% of NAV, which is 58.3% of the sleeve.
   - Capital above a cap goes to the other members of P, again in proportion to `1/sigma_i`,
     repeated until no cap binds.
   - **Only** if every member of P is at its cap, or P is empty, does the remainder go to cash.
   - Examples:
     - P has a single asset: it holds 58.3% and the rest is cash.
     - P is empty: the sleeve holds only SH or PSQ, if any, plus cash.
6. **Never above 100% invested.** No leverage (IPS Sections 4 and 6).
7. **Rebalance** monthly to these targets, with no band, as in v1.

## 6. Execution

Same as v1 T1: decision at the month-end close; orders filled at the **next-day open plus
slippage** (engine `fill: open`); settled cash only (1-day lag); fractional dollar orders;
engine settings from config/backtest.yaml as of the registration commit; base account size 500
dollars.

## 7. Costs

config/costs.yaml as of the registration commit, the same as v1's. Base case 1x; 2x and 3x reported.

## 8. Trials and the family count

| Trial | Construction | Execution | Why |
| --- | --- | --- | --- |
| **V2-T1** | Sections 4-5 above | Next-day open plus slippage | The single v2 configuration |

- **One trial only.** The afternoon-execution variant is not repeated: in v1 it was no better
  than the open (Sharpe 0.55 vs. 0.56). Adding it back would raise the trial count for no
  expected gain.
- **Family count: N = 3 raw.** These trials, all in family `sleeve_a`, count toward the deflated
  Sharpe ratio:
  - v1 T1 and v1 T2, already logged
  - V2-T1
  - any later sleeve_a trial
- **Why the hurdle rises.** v1's two trials were nearly identical, so their Sharpe ratios barely
  differed. V2-T1 is a genuinely different design, so the spread of trial Sharpe ratios, and
  with it the luck hurdle, will rise.
- **Selection rule:** V2-T1 is the lockbox candidate if it passes criteria 1-4. v1 can't be the
  candidate, because it failed.

## 9. Backtest window

Same rule as v1: start at the first month-end on which all 11 ETFs have at least 12 months of
prices (2007-06-29 in v1's data); end the day before the lockbox starts.

## 10. Lockbox

- **Window:** the 3 years before the registered date. If committed 2026-11-18, that is
  2023-11-18 to 2026-11-18, the same window as v1's.
  - **v1's lockbox was never opened** (logs/backtests/lockbox.jsonl is empty), so that window is
    still unseen by any Sleeve A result.
  - If registered later, the window moves with the registration date.
- **Level:** sleeve (25% breaker).
- **One run**, after the owner commits `preregistration/sleeve_a_v2/lockbox_approval.md`.
- **Pass:** the IPS Section 7 lockbox rule.

## 11. Benchmark

Unchanged (IPS Section 3): an equal-weight portfolio of the 9 Sleeve A universe ETFs,
rebalanced monthly, total return, no costs.

## 12. Pass/fail criteria (base case, research window). All must hold.

Unchanged from v1:
1. Out-of-sample Sharpe at least 0.4, annualized, net of costs.
2. Deflated Sharpe ratio at least 0.95 with N = all logged sleeve_a trials (3 planned).
3. **Information ratio above 0 against the benchmark** (unchanged; not relaxed after v1).
4. Max drawdown smaller than the benchmark's.
5. Lockbox pass.

## 13. Sensitivity runs (not trials)

2x and 3x costs; 5,000 and 25,000 dollar accounts (10x and 50x the base); 2-day settlement lag.

## 14. Data

Same as v1: Tiingo (11 ETFs, already cached), FRED DTB3, Ken French factors.

## 15. Known risks and caveats

- **Data-informed design (Section 1).** It was built after v1's failure and aimed at the
  criterion v1 failed. The research window can't fully test it; the lockbox can.
- **Concentration.** When few assets trend up, the sleeve concentrates in them, often bonds or
  gold. Drawdowns could approach the benchmark's, which would fail criterion 4. **Criteria 3 and
  4 now pull in opposite directions:** more invested helps the information ratio and hurts
  drawdown.
- **Same caveats as v1:** publication overlap, about 17 years and a few regimes, ETF proxies for
  futures.
- **What would falsify it:** the information ratio still not positive, or drawdown no better
  than the benchmark's, or a Sharpe below 0.4.
