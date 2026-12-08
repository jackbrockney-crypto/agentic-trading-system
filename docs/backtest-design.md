# Backtest engine design (Phase 2)

Status: **approved by owner**, 2026-11-18 (decisions in Section 12).
Governing rules: IPS Sections 2, 4, 7 and 8; CLAUDE.md hard rules 3 (fail safe) and 5 (no lookahead).

## 1. Purpose and scope

The engine answers one question honestly: *what would this rule have earned, after realistic
costs, in this account, using only information available at the time?* Three things make a
backtest dishonest, and each has a defence here:

| Problem | What it does | Defence |
| --- | --- | --- |
| Lookahead | Uses tomorrow's information today | Point-in-time data view, fixed timing, adversarial tests (Section 3) |
| Unrealistic trading | Ignores spreads, fees, minimums, settlement | Account-level cost and mechanics model (Sections 4-5) |
| Data snooping | Tries many variants and reports the best | Automatic variant log, deflated Sharpe ratio, lockbox (Sections 7-9) |

**In scope (Phase 2):** engine, point-in-time data, cost/slippage model, cash-account
mechanics, walk-forward runner, lockbox enforcement, variant log, deflated Sharpe ratio,
turnover and cost drag metrics, validation on a 200-day moving-average rule for SPY.

**Out of scope:** the volatility overlay and IPS Section 4 breakers (Phase 4), sleeve logic
(Phase 3), and Sleeve B's point-in-time S&P 500 universe (Phase 3, see data-sources.md,
Known gaps). The engine has a constraints hook so Phase 3 backtests can apply the position
caps (single ETF 35%, SH/PSQ 20%, at most 100% invested) from `limits.yaml`. The breakers
and the overlay are simulated at the portfolio level in Phase 4.

## 2. Timeline of one trading day

The master calendar is SPY's Tiingo trading days. Times are US Eastern.

```
 day t close        day t+1 open (model fill)       day t+2 open
     |                    |                               |
 signal computed  -->  SELL orders fill  -->  sale proceeds settle (T+1)
 (data through t)      BUY orders fill if         --> remaining BUYs fill
 targets -> orders     settled cash covers them
```

1. **After the close on day t (decision).** The engine marks the portfolio to market at
   close *t*. If day *t* is a decision day for the strategy, the strategy receives a data
   view ending at close *t* and returns target weights. The engine turns targets into
   dollar orders, sized on NAV at close *t*. This matches the IPS schedule: signals post-close,
   orders the next trading day (Section 2).
2. **Day t+1 (execution).** Orders fill at the **adjusted open of day t+1, plus slippage
   and costs** (owner-approved base case). A **next-day close** fill runs as a sensitivity
   case. The IPS's 9:45 rule is covered by the slippage allowance, since daily bars have no
   9:45 price. Sells fill first. Buys fill only with **settled cash** (IPS Section 2).
3. **Settlement.** Sale proceeds settle one business day later (US T+1 since May 2024).
   Buys that need them fill at the next day's open. So a typical rebalance sells on *t+1* and
   finishes buying on *t+2*. The day out of the market is a real cost, and the engine
   includes it. *To verify in step 3:* when Robinhood marks T+1 proceeds as settled. If it
   is later than the next open, the lag becomes 2 days (one config value).
4. **Returns.** Positions filled at an open earn open-to-close on their first day, then
   close-to-close. Positions held overnight earn the close-to-open gap. Dollar-based orders
   are fixed in dollars and filled in shares at the fill price, as Robinhood does.

## 3. Preventing lookahead

**3.1 Point-in-time data view.** A strategy never receives a full DataFrame. It gets a view
object bound to the decision date. Any request for data after that date raises an error.
Strategies cannot cheat by accident.

**3.2 Forward-built total-return index.** Tiingo's adjusted closes are rescaled backwards
whenever a dividend is paid, so an old adjusted price *level* reflects dividends paid later.
Returns and ratios are unaffected, but a rule that compares price levels could leak
information. The view therefore gives strategies a total-return index built **forward**
from daily returns (starting at 1.0), which only ever contains information up to the
decision date. Strategies never see raw or adjusted price levels.

**3.3 Fixed timing.** Signals use day *t*'s close and trades fill on day *t+1* or later.
The risk-free rate earned on day *t* uses day *t-1*'s yield (Phase 1). Rebalance dates
come from the calendar, which is known in advance.

**3.4 Tests that try to break it** (run automatically against every strategy):

| Test | How | Must hold |
| --- | --- | --- |
| Future scramble | Replace all data after day *t* with random noise | Every decision up to *t* unchanged |
| Planted cheater | A test strategy that reads tomorrow's price | Engine raises |
| Spike test | A strategy that buys after a jump on day *t* | Earns nothing from day *t*'s move |
| Hand-computed case | 6 made-up days, every fill and cost worked by hand | Exact match |
| Settlement test | A rebalance that needs sale proceeds | Buy fills one day after the sell |

**3.5 Publication overlap (a caveat, not a fix).** Sleeve A's rule comes from research
(Moskowitz, Ooi and Pedersen, 2012) that studied data from the same period we backtest on.
A fixed, pre-registered parameter avoids fitting, but it can't undo the fact that the idea
was chosen *because* it worked historically. The lockbox (Section 8) is the main defence.
Reports will state this caveat.

## 4. Cost and slippage model

All values live in `config/costs.yaml`, each with its source. The calibrated values and final
formula are in `docs/cost-calibration.md`; the table below was the starting proposal. Costs are charged per order,
in the order's currency amount, then expressed as a return.

| Component | Model | Initial values (calibrated in step 3) |
| --- | --- | --- |
| Half bid-ask spread | Per instrument, bps of order value, paid on every trade | ~1 bp SPY/QQQ; 1-3 bp IWM/EFA/TLT/IEF/GLD/SH/PSQ/SGOV/BIL; 3-5 bp EEM/DBC; 5 bp S&P 500 stocks |
| Timing slippage | bps of order value, all trades | 3 bp (covers open-auction noise and the 9:30-9:45 gap; deliberately on the high side) |
| Regulatory fees | SEC Section 31 fee and FINRA TAF, sells only, rounded **up to the cent per order** | Current rates looked up and cited in config |
| Commission | Robinhood equities | 0 |
| Market impact | Our orders are far too small to move prices | 0 |
| Fund expense ratios | Already inside ETF prices | Not charged again |

**Calibration (step 3).** I'll spot-check live bid/ask quotes for all 13 whitelisted ETFs
with `get_equity_quotes`, plus fractional eligibility with `get_equity_tradability`. That's
about 26 read-only MCP calls with no bulk history, so IPS Section 9 is respected. I'll set each
half-spread at or above what the quotes show.

**Why rounding matters at this size.** A regulatory fee of a fraction of a cent, rounded up
to 1 cent on a 25-dollar sale, costs 4 bp. At 25,000 dollars the same rounding costs almost
nothing. That's why the NAV sensitivity runs exist.

**Cost cases.** Every backtest reports **gross**, **net (1x)**, and **stress (2x and 3x
spread and slippage)**. An edge that vanishes at 2x costs is not an edge.

## 5. Cash-account mechanics

| Rule | Model | Source |
| --- | --- | --- |
| Settled cash only | Buys limited to settled cash; proceeds settle after the configured lag | IPS Section 2 |
| Order minimum | Fractional orders below Robinhood's dollar minimum are skipped (minimum to confirm in step 3) | Robinhood |
| Whole shares | Symbols that aren't fractional-eligible trade whole shares; the remainder goes to the cash ETF | IPS Section 2 |
| Uninvested cash | Earns the T-bill rate minus the cash ETF's expense ratio; flows into and out of the cash ETF pay its spread | IPS Section 6 |
| No margin, no shorting | Weights must be non-negative and at most 100% invested | IPS Sections 2, 4 |
| Assumed NAV | 500 dollars base case; sensitivity at 5,000 and 25,000 (owner-approved). Config only; reports show percentages | IPS Section 2 |

## 6. Metrics added

- **Turnover:** sum of absolute trade value divided by average NAV, annualized (one full
  replacement of the portfolio a year = 100%).
- **Cost drag:** gross annualized return minus net annualized return, plus the share of
  gross return lost to costs.
- All Phase 1 metrics run on net returns. Gross versions are shown alongside.

## 7. Walk-forward runner

- **Expanding window.** Train on all research data up to a cut-off, test on the next
  period (default 12 months), roll forward, repeat. Only test periods are stitched into the
  out-of-sample result. IPS Section 7: walk-forward and out-of-sample only.
- **Selection.** Within each training window, the pre-registered selection rule (default:
  highest training Sharpe net of costs) picks one parameter from the pre-registered grid.
  The chosen parameter trades the next test period unchanged.
- **Warm-up.** A test period's signal may use past data from the training period (a
  12-month lookback needs 12 months of history). That's past data, not lookahead.
- **Fixed-parameter strategies** (for example Sleeve A's 12-month lookback) have a grid of
  one. Walk-forward then simply runs the rule over the research period; nothing is fitted.
- **As built (step 4, `src/backtest/walkforward.py`).**
  - The out-of-sample result is **one continuous backtest** whose parameters switch at period
    boundaries, so holdings carry over instead of being sold and rebought each year.
  - The choice for a period starting on day T uses training data through the trading day
    before T, and governs decisions from day T's close.
  - Ties go to the first grid point in pre-registered order. A grid point whose training
    Sharpe is undefined (zero volatility) ranks last.
  - Defaults: 12-month test periods, 5 years of training before the first test
    (`config/backtest.yaml: walk_forward`).

## 8. Lockbox (IPS Section 7)

- **Boundary (IPS Section 7).** For each strategy, the lockbox is the 3 years before its
  pre-registration date. That date is written into the pre-registration and fixed from
  then on, so the lockbox doesn't drift forward with new data.
- **Pass rule (IPS Section 7).** The single lockbox run passes only if all three hold:
  1. Annualized Sharpe, net of costs, above 0 (`lifecycle.lockbox_min_sharpe`).
  2. No drawdown breaker tripped during the lockbox window.
  3. The lockbox Sharpe is no more than 2 standard errors **below** the walk-forward
     Sharpe (`lifecycle.lockbox_max_se_below_wf`).
  - More than 2 standard errors **above** the walk-forward Sharpe is not a failure, but the
    strategy needs an owner review before promotion (`lifecycle.lockbox_review_se_above_wf`).
    The engine flags it in the lockbox report.
- **Implementation details** (owner-approved at the step 2 check-in):
  - *Which standard error.* The standard error of the lockbox Sharpe estimate, because the
    3-year estimate is the noisy one. It is computed with the same skew and kurtosis
    adjustment as the deflated Sharpe ratio (Lo 2002; Mertens 2002), so fat tails widen
    the band.
  - *Which breaker.* A sleeve tested alone is held to the sleeve breaker (25% from peak,
    `breakers.sleeve_drawdown_freeze`). The NAV breakers (10% pause, 20% shutdown) apply
    to portfolio-level runs in Phase 4. Holding a single trend sleeve to the 10% NAV pause
    would fail it on the ordinary losses IPS Section 4 itself says are routine.
- **Enforcement** (step 4, `src/backtest/lockbox.py` and `research.py`).
  - All real-data runs go through `src/backtest/research.py`. A test fails if any other
    module calls the engine directly.
  - Research runs receive market data **truncated before the lockbox**, so the lockbox data
    is physically absent, not just off-limits.
  - A pre-registration must be committed with no uncommitted edits, and its `registered` date
    may not be later than the file's first commit. That stops a lockbox being moved by
    post-dating.
  - The lockbox run uses no data after the pre-registration date.
  - The opening is written to `logs/backtests/lockbox.jsonl` *before* the run starts, so even
    a crash uses up the one opening.
  - The engine refuses any research run whose data window reaches the lockbox. A lockbox run needs the owner-committed approval file
  `preregistration/<strategy>/lockbox_approval.md`. It is recorded in the variant log, and
  the engine refuses a second lockbox run for the same strategy.
- **Engine validation also stops at the boundary.** The 200-day MA rule is a close cousin
  of Sleeve A's trend rule. Running it over the last 3 years would be research on lockbox
  data in practice. So validation ends at **2023-11-17** (3 years before today), and the
  lockbox for engine validation is never opened.
- **Already seen (disclosure).** The Phase 1 benchmark tearsheet showed passive SPY and
  AGG returns through 2026. That is benchmark history, not a strategy result. It is noted
  here so the record is complete.

## 9. Variant log and the deflated Sharpe ratio

**9.1 Log.** Every engine run appends one JSON line to `logs/backtests/variants.jsonl`.
Nothing can switch this off; tests write to a temporary directory. The log is append-only
and committed to git.

| Field | Contents |
| --- | --- |
| `run_id`, `timestamp` | Unique id; US Eastern ISO 8601 |
| `strategy_id`, `family` | e.g. `sleeve_a_trend` / `sleeve_a`; or `engine_validation` |
| `prereg` | Pre-registration file and its git commit (required for real strategies) |
| `code_commit`, `dirty` | Git commit; whether uncommitted changes existed (such runs still count) |
| `mode` | `research`, `sensitivity`, or `lockbox` |
| `params`, `window`, `fill`, `cost_case`, `nav` | Everything needed to reproduce the run |
| `stats` | Per-period and annualized Sharpe, observations, skew, kurtosis, gross/net return, turnover |
| `returns_sha256` | Fingerprint of the daily net returns |
| `invalidates` | Optional: id of an earlier run this one replaces (bug fix), with a written reason |

Daily return series are saved under `data/backtests/` (gitignored). A strategy that holds
SPY has SPY's returns, which would amount to redistributing Tiingo data (licence). They are
reproducible from the logged commit and parameters.

**9.1a Never rewritten once pushed (owner rule, 2026-11-18).** Once variant-log records have been
pushed to GitHub, the log is never rewritten, reordered or truncated. Later problems (a bad
record, a wrong flag, a contaminated run) are handled by appending correction records that
reference the affected run ids and state the reason. The only reset so far was a one-time,
owner-approved exception for records that had never been pushed; see `docs/incidents.md`
(2026-11-18). `tests/test_variants.py` checks that the committed log is always a prefix of the
working log.

**9.2 What counts as a trial.**
- A trial is a distinct research configuration whose out-of-sample result was produced. That
  covers a different grid, selection rule, signal definition, or universe.
- Grid points inside one walk-forward don't count separately, because the out-of-sample
  result already pays for that selection.
- Sensitivity runs (cost stress, NAV, fill model) of the same configuration aren't new
  trials; the selection is never made over them.
- **Runs invalidated by a bug fix still count.** This is conservative and impossible to
  game. The invalidating record states the reason. (Owner-approved.)
- Trials are counted **per strategy family**. `engine_validation` never deflates a real
  strategy (owner-approved).

**9.3 Deflated Sharpe ratio** (Bailey and Lopez de Prado, 2014), computed on per-period
(daily) values. For the selected strategy:

- *Probabilistic Sharpe ratio*: the probability that the true Sharpe exceeds a benchmark
  SR0, given sample length T, skew and kurtosis. Fat tails and negative skew lower it.
- *Expected best Sharpe from luck*: SR0 = sqrt(V) x [(1 - g) x Z(1 - 1/N) + g x Z(1 - 1/(N e))],
  where N is the number of trials, V the variance of their Sharpe ratios, g the
  Euler-Mascheroni constant (0.5772), and Z the inverse normal. With one trial, SR0 = 0.
- **DSR = PSR evaluated at SR0.** IPS Section 7: pass requires DSR of at least 0.95
  (`limits.yaml: lifecycle.min_deflated_sharpe`).
- **N for pass/fail is the raw trial count** (conservative). An *effective* N, adjusted
  for correlation between trials (N_eff = r + (1 - r) x N, r = average pairwise
  correlation of trial returns), is reported beside it for information only (owner-approved).

**As built (step 5, `src/analytics/dsr.py`, `src/backtest/variants.py`).**
- The implementation reproduces the paper's numerical example: SR0 = 0.1132 per period and
  DSR = 0.9004 at N = 100, 0.9505 at N = 46, and crossing 0.95 at N = 88 for Normal returns.
  The paper's inputs (N = 100, annualized V = 1/2, skew -3, kurtosis 10) were confirmed by
  matching all three printed results; kurtosis enters as raw kurtosis (Normal = 3).
- The expected-maximum formula runs 0.3-2% above a simulation of the best of N random
  results. That's conservative: a slightly higher hurdle.
- A trial is a distinct (configuration, returns) pair. An identical rerun doesn't add a
  trial; any change in results does.
- `tests/conftest.py` redirects every log path during tests, so the test suite can never
  write to the real, committed logs.

## 10. Validation: 200-day moving average on SPY

- **Rule:** at each close, hold 100% SPY if SPY's total-return index is above its 200-day
  simple moving average, otherwise hold cash (earning the T-bill rate). Checked daily.
- **Window:** from SPY's first trading day plus 200 days of warm-up (late 1993) to
  2023-11-17 (the lockbox boundary). Family `engine_validation`, no pre-registration (it
  can never trade).
- **Done when:**
  1. With costs off, the engine matches an independent 10-line pandas implementation of
     the same rule to within 1e-12 per day.
  2. With costs on, the gap between gross and net equals the modelled costs exactly.
  3. The results look the way trend-following research says they should: a much smaller
     drawdown than SPY in 2008, similar or lower return, more trades in choppy years. A
     result that looks suspiciously good is treated as a bug to find.
  4. The lookahead suite (Section 3.4) passes.
  5. A backtest report and tearsheet are written to `reports/backtests/` (percentages only),
     showing gross/net, the 2x and 3x stresses, NAV sensitivity, the close-fill sensitivity,
     turnover, cost drag, the comparison with SPY, and the deflated Sharpe ratio from the log.

## 11. Build steps and check-ins

1. This design note (check in)
2. Point-in-time view, engine core, mechanics, lookahead suite
3. Cost model, live calibration (quotes, tradability, fee rates, settlement), turnover and
   cost drag (check in)
4. Walk-forward runner, lockbox enforcement
5. Variant log, deflated Sharpe ratio (check in)
6. 200-day MA validation, report, tearsheet; STATUS (check in)

## 12. Owner decisions (2026-11-18)

Design note approved, with:

1. **Lockbox.** Fixed at each strategy's pre-registration date. Pass rule added to IPS
   Section 7: Sharpe above 0, no drawdown breaker tripped, and Sharpe within 2 standard
   errors of the walk-forward Sharpe (Section 8 above).
2. **DSR trial count.** Pass/fail on the raw count; the effective count is for information.
3. **Bug-fix reruns.** They count as trials.
4. **Pushing.** Push to GitHub at the end of each build step.

5. **Lockbox details** (step 2 check-in). The standard error is that of the lockbox Sharpe,
   fat-tail adjusted. The test is one-sided (IPS Section 7 amended): fail only when more
   than 2 SE below the walk-forward Sharpe; more than 2 SE above triggers an owner review.
   A lone sleeve is held to the 25% sleeve breaker.
