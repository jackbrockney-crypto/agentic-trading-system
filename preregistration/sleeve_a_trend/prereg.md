---
strategy_id: sleeve_a_trend
family: sleeve_a
registered: 2026-11-18   # lockbox 2023-11-18 to 2026-11-18; research ends 2023-11-17
---

# Pre-registration: Sleeve A, time-series momentum (trend)

> Status: approved by the owner 2026-11-18; frozen once committed. Any change requires a new
> pre-registration (see preregistration/TEMPLATE.md), and both trials below still count.

## 1. Hypothesis

Across asset classes, an asset whose return over the past 12 months exceeded T-bills tends to
keep outperforming T-bills over the next month, and vice versa: time-series momentum.
Moskowitz, Ooi and Pedersen (2012) document this in 58 futures markets from 1985 to 2009 and
attribute it to initial under-reaction and delayed over-reaction. Holding assets only while
their trend is positive should give a Sharpe ratio comparable to holding them all, with much
smaller drawdowns, because sustained bear markets are mostly sat out in cash.

## 2. IPS basis

IPS Section 6, Sleeve A (quoted):
> Universe: SPY, QQQ, IWM, EFA, EEM, TLT, IEF, GLD, DBC. Hold an ETF when its 12-month return
> minus the T-bill return is positive; otherwise hold cash in its place, or, once shorting is
> unlocked, short it at half weight. Until direct shorting unlocks, when SPY or QQQ trends
> negative, Sleeve A may hold SH or PSQ (respectively) at half weight instead of cash; other
> negative-trend ETFs go to cash. SH and PSQ combined are capped at 20% of NAV and are
> re-evaluated at every monthly rebalance. Each holding is sized so it contributes roughly
> equal volatility.

Rebalance: monthly (Section 6 table). Target share of NAV: 60%. Shorting is locked (Section 4),
so the short variant is not tested.

IPS Section 3, Sleeve A row (quoted):
> Benchmark: Equal-weight portfolio of the 9 Sleeve A universe ETFs, rebalanced monthly.
> Success: Positive information ratio; smaller drawdowns than benchmark.

**Details the IPS leaves open, filled here (owner-approved 2026-11-18):**
- (a) The volatility estimator for "roughly equal volatility": EWMA with a 60-day center of
  mass (Section 5).
- (b) "Half weight" means half of the parent ETF's equal-volatility slot (Section 5).
- (c) The benchmark is rebalanced monthly. This is now explicit in IPS Section 3 (amended
  2026-11-18).

## 3. Universe

- **Risk assets:** SPY, QQQ, IWM, EFA, EEM, TLT, IEF, GLD, DBC (config/universe.yaml,
  `sleeve_a_universe`).
- **Inverse substitutes:** SH for SPY, PSQ for QQQ (`sleeve_a_inverse_map`).
- **Cash:** uninvested sleeve capital earns the T-bill rate less the SGOV expense ratio. This is
  the engine's cash model (config/backtest.yaml), not a traded SGOV position.
- **Inception:** the strategy starts only once every risk asset and both inverse ETFs have at
  least 12 months of prices (Section 9). No partial-universe history is used.

## 4. Signal

At the close of the last trading day of each month (the decision date), for each risk asset i:

- `R_i` = total return over the prior 12 calendar months: the forward-built total-return index
  on the decision date, divided by its value on the last trading day on or before the same
  date 12 months earlier, minus 1.
- `RF` = compounded daily T-bill return over the same dates (engine rf series: prior-day DTB3).
- **Trend is positive if `R_i - RF > 0`** (strictly).

## 5. Portfolio construction (sleeve tested alone, as 100% of its own capital)

1. **Volatility estimate.**
   - `sigma_i` is the exponentially weighted standard deviation of daily total returns, with a
     center of mass of 60 trading days (the estimator in Moskowitz, Ooi and Pedersen 2012),
     annualized, as of the decision close.
   - At least 60 trading days of returns are required.
2. **Base weights, equal volatility.** `w_i = (1 / sigma_i) / sum_j (1 / sigma_j)` over all
   9 risk assets, so the weights sum to 100% when every trend is positive.
3. **Positive trend:** hold asset i at `w_i`.
4. **Negative trend:**
   - SPY: hold SH at `0.5 x w_SPY`; the other half goes to cash.
   - QQQ: hold PSQ at `0.5 x w_QQQ`; the other half goes to cash.
   - All others: `w_i` goes to cash.

   **"Half weight" is half of the asset's equal-volatility slot.** An inverse ETF's volatility
   is close to its parent's, so half the slot is about half the risk.
5. **Caps** (config/limits.yaml, converted from NAV to sleeve terms at the 60% sleeve target):
   - SH + PSQ combined at most 20% of NAV, which is **33.3% of the sleeve**. If exceeded, both
     are scaled down pro rata and the excess goes to cash.
   - Any single ETF at most 35% of NAV, which is **58.3% of the sleeve**. It can't bind with 9
     assets, but it is checked anyway.
6. **Rebalance:** every month to these targets, with no tolerance band. The engine skips orders
   below the 1-dollar minimum.

The volatility overlay (IPS Section 6) and the NAV breakers are Phase 4 portfolio-level layers.
They are not part of this sleeve test.

## 6. Execution

- **Decision** at the month-end close. **Orders** on the next trading day.
- **Fill model** by trial (Section 8): next-day open plus slippage, or next-day close.
- **Settlement:** sells fill first; buys use settled cash only (1-day lag), so a rebalance can
  take two days.
- **Fractional dollar orders:** all 13 ETFs are fractional-eligible (checked 2026-11-18).
- **Engine settings:** config/backtest.yaml as of the registration commit. Base account size
  500 dollars.

## 7. Costs

config/costs.yaml as of the registration commit. Half-spread floors of 2 bp, or 3 bp for EEM,
DBC, SH and PSQ, plus the historical tick floor, 3 bp slippage, and Robinhood fee rules. The
base case is 1x, with 2x and 3x reported.

## 8. Trials

| Trial | Signal and construction | Execution | Why it is included |
| --- | --- | --- | --- |
| **T1** | As above | Next-day **open** plus slippage (engine `fill: open`) | Base case: the IPS schedule (orders the next trading day after 9:45 ET) |
| **T2** | As above (identical) | Next-day **close** (engine `fill: close`), standing in for afternoon execution | In Phase 2 engine validation, close fills beat open fills by about 0.6% a year for the 200-day MA on SPY |

- **Planned trial count: N = 2.** Both are research-mode runs with the same strategy_id. They
  differ only in fill timing, so they are distinct trials in the variant log. Both count toward
  the deflated Sharpe ratio, whatever their results. Each is a grid of one (no fitted
  parameters).
- **Selection rule (fixed now).** Among the trials that pass every Section 12 criterion, the
  candidate for promotion is the one with the higher out-of-sample Sharpe. If neither passes,
  Sleeve A fails this pre-registration. This choice between two is exactly what the DSR with
  N = 2 accounts for.
- **No other configuration is run** under this registration. Another lookback, estimator,
  universe, or execution time needs a new pre-registration, and these 2 trials still count.

## 9. Backtest window

- **Start:** the first month-end on which all 9 risk assets and SH and PSQ have at least 12
  months of prices. That also covers the 60 trading days the volatility estimate needs.
  - Expected around early 2007, since DBC listed in February 2006 and SH and PSQ in mid-2006.
  - The exact date is computed from the data on the first run and recorded in the variant log.
- **End:** the day before the lockbox starts (registered date minus 3 years minus 1 day).
- **Walk-forward:** no parameters are fitted (each trial is a grid of one), so each trial is
  one continuous run over the window. Every month is out-of-sample in the sense that nothing
  was tuned on it. The publication-overlap caveat (Section 15) still applies.

## 10. Lockbox

- **Window:** the 3 years before the registered date. Research ends the day before.
- **Level:** sleeve. A drawdown of 25% or more trips `breakers.sleeve_drawdown_freeze`.
- **One run, for the selected trial only,** after the owner commits
  `preregistration/sleeve_a_trend/lockbox_approval.md`.
- **Pass:** IPS Section 7 (Sharpe above 0; no breaker tripped; no more than 2 standard errors
  below the walk-forward Sharpe; more than 2 above triggers an owner review).

## 11. Benchmark (IPS Section 3: "Equal-weight portfolio of the 9 Sleeve A universe ETFs, rebalanced monthly")

- **Construction:** SPY, QQQ, IWM, EFA, EEM, TLT, IEF, GLD and DBC, each at 1/9.
- Total return (adjusted prices), no costs, as for the 60/40 benchmark.
- Rebalanced to equal weight at each month-end close, with weights drifting in between.
- Same window and dates as the strategy.
- **Measured against:** information ratio (daily returns, annualized) and max drawdown.

## 12. Pass/fail criteria (base case, 1x costs, research window)

All must hold:
1. **Out-of-sample Sharpe at least 0.4,** annualized, net of costs (IPS Section 7).
2. **Deflated Sharpe ratio at least 0.95** with N = the raw count of sleeve_a trials logged
   (2 planned) (IPS Section 7).
3. **Information ratio above 0** against the Section 11 benchmark (IPS Section 3).
4. **Max drawdown smaller** than the benchmark's over the same window (IPS Section 3).
5. **Lockbox pass** (Section 10).

Reported but not gating: 2x and 3x costs; account size at 10x and 50x the base; 2-day
settlement lag; CAPM and FF5 + momentum regressions (HAC headline t-stats); turnover; cost
drag; calendar years; stress periods (2008, March 2020, 2022).

## 13. Sensitivity runs (not trials)

The owner-approved list, applied to each trial:
- 2x and 3x costs
- 5,000 and 25,000 dollar accounts (10x and 50x the base)
- 2-day settlement lag

The open and close fills are trials here, not sensitivities.

## 14. Data

- **Prices:** Tiingo adjusted daily prices for the 13 ETFs, well under the 500-symbol monthly cap.
- **T-bills:** FRED DTB3.
- **Factors:** the Ken French library, for regressions.
- All cached locally. Licence: Tiingo internal use (docs/data-sources.md).

## 15. Known risks and caveats

- **Publication overlap.** The hypothesis comes from a paper whose sample (1985-2009) overlaps
  this research window, so the idea was chosen partly because it worked over this history.
  The lockbox is the clean test.
- **T2 is data-informed.** The afternoon-execution idea came from Phase 2 engine-validation
  results on SPY from 1993 to 2023, which overlaps this window. Listing it as a counted trial
  pays the multiple-testing cost, but the hypothesis is not independent of the data.
- **Short history.** About 16-17 years of research data (2007-2023), with a few long trends.
  Results are dominated by a handful of regimes (2008, 2020, 2022).
- **ETF proxies.** These are ETFs, not the futures in the paper. DBC's roll costs and GLD's
  structure differ from the underlying futures.
- **No volatility targeting at sleeve level.** Moskowitz, Ooi and Pedersen scale each position
  to 40% volatility. This sleeve uses relative (equal-risk) weights within 100% invested, per
  the IPS, and the portfolio-level overlay comes in Phase 4.
- **What would falsify the hypothesis:** an out-of-sample Sharpe below 0.4, or no improvement
  in drawdown or information ratio over the equal-weight benchmark, with costs that are only
  modest.
