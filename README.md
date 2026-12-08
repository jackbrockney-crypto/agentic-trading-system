# Agentic Trading System

Built by Jack Brockney, Northeastern University · [LinkedIn](https://www.linkedin.com/in/jackbrockney)

A rules-based trading system for a small personal brokerage account, run by an AI agent
(Claude Code) under a written Investment Policy Statement (IPS). It's built to measure strategies
honestly, not to find one that looks good. Every strategy is written down and committed before it
is backtested. Results are judged net of costs on Sharpe, deflated Sharpe, information ratio and
drawdown, against its own benchmark. A strategy only trades real money after passing an untouched
three-year holdout ("lockbox"). So far, two strategies have been designed and both failed their
pre-registered tests. They are recorded as failures, not re-tuned until they pass.

## Architecture

Python can't call the broker's tools and the agent can't skip Python's checks. The two halves
meet at a plain JSON order plan.

```mermaid
flowchart LR
    D[Data: Ken French, FRED, daily prices] --> C[(Local cache)]
    C --> S[Signals]
    S --> P[Portfolio + IPS risk checks]
    P --> O[Order plan JSON]
    O --> A[Agent verifies vs. live broker data]
    A --> L[Logs, Trade Memos, shadow fills]
    L --> R[Analytics + reports]
```

- **Python** (`src/`): data loaders, signals, walk-forward backtests, risk limits and circuit
  breakers, the order planner, shadow fills, and analytics (Sharpe, Sortino, CAPM and
  Fama-French 5 + momentum regressions with Newey-West t-stats, tracking error, information ratio,
  Treynor, M-squared, VaR/ES).
- **Agent** (Claude Code): checks each plan against live broker data, writes the Trade Memo, and
  logs every step. Order-placing tools are denied in `.claude/settings.json`. Only the owner can
  lift that at go-live.
- **One source for limits:** every number in the IPS (`ips/IPS_v3.1.md`) lives in
  `config/limits.yaml` with its IPS section. A test checks each value against the IPS text.

## Research process

1. **Pre-registration** (`preregistration/`): hypothesis, universe, parameters, pass/fail
   criteria and the falsifying result are written down and committed before any backtest runs.
2. **Walk-forward backtest** with a calibrated cost model (spreads, slippage, regulatory fees,
   settlement lag). Lookahead tests show that each signal only uses data available at the time.
3. **Every run is logged** (`logs/backtests/variants.jsonl`), including bug-fix reruns. The log
   is append-only once pushed.
4. **Deflated Sharpe ratio** (Bailey and López de Prado): the Sharpe ratio is discounted for the
   number of trials, so trying many variants raises the bar.
5. **Lockbox:** the last three years of data are held back. They are opened once, and only for a
   strategy that has already passed every research criterion.

The engine was validated against an independent pandas version of a 200-day moving-average
strategy on SPY. They match to 2.2e-16 per day over 7,557 days.

## Results (honest)

Sleeve A is time-series momentum on 9 ETFs (Moskowitz, Ooi and Pedersen, 2012). Research window
2007-07 to 2023-11, net of costs, benchmark = equal-weight of the same 9 ETFs.

| Criterion | v1 | v2 |
| --- | --- | --- |
| Sharpe ≥ 0.4 | ✅ 0.56 | ❌ 0.36 |
| Deflated Sharpe ≥ 0.95 | ✅ 0.988 | ❌ 0.857 |
| Information ratio > 0 | ❌ −0.19 | ❌ −0.18 |
| Max drawdown < benchmark (37.0%) | ✅ 9.4% | ✅ 24.9% |
| **Verdict** | **Fail** | **Fail** |

- **v1** beat its benchmark on risk: Sharpe 0.56 vs. 0.44, 2008 +8.6% vs. −22.4%. It failed the
  information-ratio test because it averaged about 34% cash against a fully invested benchmark.
- **v2** tested one hypothesis: send that cash to assets that are trending up instead. The cash
  drag disappeared, but the information ratio didn't improve (−0.18), and concentration losses
  pushed Sharpe below the floor. The pre-registration had named this as the falsifying result.
- Neither strategy reached the lockbox, so it is still unopened. Full write-ups:
  `docs/sleeve-a-v1-results.md`, `docs/sleeve-a-v2-results.md`.

Detailed tearsheets and charts are withheld until the data vendor's licence for public display is
confirmed, so links into `reports/` in the docs won't resolve here. Commit hashes cited in the docs
refer to the private development history. That history is available on request to show that each
pre-registration was committed before its backtest.

## Current status

- Phases 1 to 3 are complete: data and analytics layer, backtest engine, Sleeve A research.
- Phase 4 (risk layer, order planner, shadow mode) is mostly built. The first supervised live run
  showed one gap that has since been fixed. Still to do: a cash reconciliation check, then
  scheduled daily shadow runs.
- No strategy is approved for live trading. Under the IPS, the idle capital sits in a T-bill ETF.
- The earnings-drift sleeve is deferred until the account is large enough to justify paying for
  survivorship-free data.

## Running the tests

Requires Python 3.13 on Windows (PowerShell).

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m pytest             # offline suite (~590 tests)
.venv\Scripts\python -m pytest -m network  # optional live-data tests; need API keys in .env
```

Tests that need cached price data or account credentials are skipped automatically.

## Disclaimer

This is a personal research and engineering project. It is not investment advice, an offer, or a
recommendation to buy or sell any security. Backtested results are hypothetical, have limitations,
and don't predict future returns. Nothing here should be used to make investment decisions.

## How this was built

I designed this system and made every decision in it. That includes the Investment Policy
Statement, the strategies and their pass/fail criteria, the risk limits, the research rules
(pre-registration, lockbox, counting every trial), and the call to record both Sleeve A designs
as failures. Claude Code (Anthropic's AI coding agent) wrote most of the code under my direction.
I reviewed and approved each step before work moved on. `CLAUDE.md` holds the operating rules
I gave the agent.
