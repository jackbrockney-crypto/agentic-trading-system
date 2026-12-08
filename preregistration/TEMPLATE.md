---
# Read by src/backtest/lockbox.py. The owner commits this file BEFORE any backtest (IPS Section 7, stage 1).
strategy_id: <snake_case_id>          # one id per strategy; the lockbox opens once per id
family: <family>                      # trials are counted (and deflated) within a family
registered: YYYY-MM-DD                # the commit date; must not be later than the file's first commit
---

# Pre-registration: <strategy name>

> Status: DRAFT until committed by the owner. After that commit, this file is frozen. Any change
> to the hypothesis, universe, signal, parameters, trials, or pass/fail criteria is a NEW
> pre-registration (new file, new commit, new registration date, new lockbox), and every trial
> already run still counts.

## 1. Hypothesis
What return pattern exists, why it should exist (economic reason), and why it should persist.
State the source (paper, IPS section).

## 2. IPS basis
The IPS sections that define this strategy, quoted, and any IPS gaps the specification below
fills (each flagged to the owner).

## 3. Universe
Exact tickers, or the exact rule that selects them as of each decision date (point-in-time).
Inception dates and how instruments that don't exist yet are handled.

## 4. Signal
The exact formula, computed only from data available at the decision close. Lookbacks in
trading days or calendar months, with the precise convention.

## 5. Portfolio construction
Weights, sizing, caps (from config/limits.yaml, converted to sleeve terms if the sleeve is
tested alone), cash handling.

## 6. Execution
Decision time, order timing (engine fill model), rebalance frequency, settlement, order minimum,
fractional handling. Engine settings come from config/backtest.yaml as of the registration commit.

## 7. Costs
config/costs.yaml as of the registration commit (its sha256 is logged with every run). The base
case is 1x. 2x and 3x stress cases are reported.

## 8. Trials (every configuration that will be run)
| Trial | Parameters | Execution | Why it is included |
| --- | --- | --- | --- |
| T1 | ... | ... | ... |

Selection rule between trials, fixed in advance. Every trial is logged and counts toward the
deflated Sharpe ratio, whatever its result. Adding a trial later means a new pre-registration.

## 9. Backtest window and walk-forward
Research window start (rule or date) and end (the day before the lockbox starts). Walk-forward
settings: test period, minimum training, grid, selection metric.

## 10. Lockbox
Registered date, lockbox window (the 3 years before it), and the level of breaker that applies
(sleeve or portfolio). One run, after the owner commits lockbox_approval.md.

## 11. Benchmark
From IPS Section 3, with the exact construction.

## 12. Pass/fail criteria
All must hold, and they are judged on the base case:
- IPS Section 7: out-of-sample Sharpe >= 0.4, annualized, net of costs; deflated Sharpe ratio
  >= 0.95 on the raw trial count.
- IPS Section 3 success criteria for this sleeve.
- IPS Section 7 lockbox rule.
Reported but not gating: cost stress, account size, settlement lag, factor regressions.

## 13. Sensitivity runs
The owner-approved list from config/backtest.yaml. They are not trials.

## 14. Data
Sources, licences, coverage, and known gaps.

## 15. Known risks and caveats
Ways the result could mislead (publication overlap, short history, data-informed ideas,
regime dependence). What would falsify the hypothesis.
