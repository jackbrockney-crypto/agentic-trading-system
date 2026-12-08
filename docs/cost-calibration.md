# Cost calibration (Phase 2, step 3)

Collected 2026-11-18, 13:58 ET (market open, Wednesday). Feeds `config/costs.yaml` and
`config/backtest.yaml`. Basis points (bp) only; no prices are stored here.

## 1. Bid-ask spreads: live snapshot (Robinhood `get_equity_quotes`, one call)

| ETF | Spread (bp) | Half-spread (bp) | Note |
| --- | ---: | ---: | --- |
| SPY | 0.41 | 0.20 | 3 cents wide |
| QQQ | 0.91 | 0.45 | 6 cents wide |
| IWM | 0.74 | 0.37 | |
| EFA | 0.99 | 0.50 | one tick (1 cent) |
| EEM | 1.72 | 0.86 | one tick |
| TLT | 1.25 | 0.62 | one tick |
| IEF | 1.10 | 0.55 | one tick |
| GLD | 0.29 | 0.15 | one tick |
| DBC | 3.38 | 1.69 | one tick; low share price |
| SH | 2.95 | 1.48 | one tick; low share price |
| PSQ | 3.61 | 1.81 | one tick; low share price |
| SGOV | 0.99 | 0.50 | one tick |
| BIL | 1.09 | 0.55 | one tick |

**What the snapshot can't show:**
- **Time of day.** It was taken midday. Our fills are modelled at the open, when spreads are usually wider.
- **History.** Spreads were far wider before decimalization. The minimum price step was 1/8 of a dollar until 1997 and 1/16 until 2001, and the backtest window starts in 1993.
- **Stress.** Spreads widen in crises (2008, March 2020), especially for EEM and DBC.
- **Sample size.** It's one snapshot, not an average.

Most of these ETFs are quoted one tick (1 cent) wide, so their spread is mainly set by share price. That is why DBC, SH and PSQ, at under 35 dollars a share, cost the most.

## 2. Fees (Robinhood support pages, read 2026-11-18)

| Fee | Rate | Applies to | Rounding | Small-trade exemption |
| --- | --- | --- | --- | --- |
| SEC Section 31 | 20.60 dollars per 1 million of principal (from 2026-04-04) | Sells | Up to the nearest cent | **Not passed on for sales of 500 dollars or less** |
| FINRA TAF | 0.000195 dollars per share (2026), at most 9.79 dollars per trade | Sells | Nearest cent | Not passed on for sales of 50 shares or less. **Paused 2026-10-01 to 2026-12-31** |
| CAT | 0.000003 dollars per share | All orders | Below 1 cent: rounds to 0 | none |
| Commission | 0 | | | |

**Effect by account size.** At 500 dollars, every sale is at or below 500 dollars and far below 50 shares, so **regulatory fees are zero**. At 25,000 dollars, a 5,000-dollar SPY sale pays an SEC fee of about 11 cents (0.2 bp). TAF only applies to sales over 50 shares, for example a large DBC sale. CAT fees need more than 3,333 shares to reach one cent.

**History.** The SEC rate is reset every year, and was 0 from late 2025 to April 2026. The model applies the current rate to all history. The effect is under 0.3 bp per sale, so this simplification doesn't change any conclusion.

## 3. Account mechanics

| Item | Finding | Source | Effect on the model |
| --- | --- | --- | --- |
| Settlement | "stock, ETF, and options sales settle 1 trading day after the trade date (T+1)". No time of day given | Robinhood T+1 page | Base case: lag of 1 (usable for buys the next trading day). **Sensitivity: lag of 2** (owner-approved), in case proceeds aren't usable by 9:45. Confirm in shadow mode (Phase 4) from the account's settled-cash figure |
| Fractional minimum | "you must enter an amount of at least $1"; "Sell All" allowed below 1 dollar | Robinhood fractional page | Keep the 1-dollar minimum; full exits are always allowed (already in the engine) |
| Fractional eligibility | **All 13 whitelisted ETFs: `fractional_tradability: tradable`** (Robinhood `get_equity_tradability`, 2026-11-18, the Agentic account) | Robinhood MCP | `fractional_ineligible: []` in config/backtest.yaml. Recheck before go-live (IPS Section 2 requires a per-symbol check before trading) |
| Cash ETF expense ratio | **SGOV 0.09%** ("Expense Ratio", ishares.com); **BIL 0.1352%** ("Gross Expense Ratio", ssga.com, no waiver stated). Both read 2026-11-18 | Issuer pages | Cash earns the T-bill rate minus 0.09% a year (SGOV, the cheaper of the two the IPS allows) |

## 4. Cost model (owner-approved 2026-11-18; `config/costs.yaml`, `src/backtest/costs.py`)

For each order:

```
half_spread_bp = max(floor_bp[symbol], half_tick_bp(date, raw_price))
cost = notional x (half_spread_bp + timing_slippage_bp) / 10,000 x stress
       + regulatory fees (sells; with Robinhood's exemptions and rounding)
```

- **Floors** cover the opening-spread risk. Each is 4-10x the midday snapshot:
  - 2 bp: SPY, QQQ, IWM, EFA, TLT, IEF, GLD, SGOV, BIL
  - 3 bp: EEM, DBC, SH, PSQ
  - 5 bp: S&P 500 stocks (Sleeve B, Phase 3)
- **Historical tick floor:** half of the minimum price step divided by the raw share price on the
  fill date. The step was 1/8 dollar before 1997-06-24 and 1/16 before 2001-01-29 (approximate
  exchange-wide dates), then 1 cent. Raw prices on the fill date are known then, so this is not
  lookahead. Example: SPY at about 45 dollars in 1993 had a half-tick of about 14 bp, so early-1990s
  results carry much higher costs, as they should.
- **Timing slippage:** 3 bp on every order (approved in the design note).
- **Stress cases:** 2x and 3x the spread and slippage. Fees are not multiplied.

**Resulting one-way cost, base case:** SPY today about 5 bp (about 10 bp per round trip); DBC
about 6 bp; SPY in 1993 about 17 bp.
