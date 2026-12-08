# Data sources

Last updated: 2026-11-18 (Phase 1). Governing rules: IPS Section 9, CLAUDE.md "Data sources".

All research data is downloaded by Python into `data/cache/` (gitignored) as a CSV plus a
`.meta.json` sidecar recording source, row count, date range, and fetch time (US Eastern,
ISO 8601). Bulk history never goes through MCP (IPS Section 9).

## Summary

| Source | Used for | Loader | Max cache age | Coverage (as of 2026-11-18) |
| --- | --- | --- | --- | --- |
| Tiingo EOD | Daily prices and total returns for backtests and benchmarks | `src/data/tiingo.py` | 12 h | SPY 1993-01-29 on, AGG 2003-09-26 on |
| FRED DTB3 | Risk-free rate (IPS Section 3) | `src/data/fred.py` | 24 h | 1954-01-04 on |
| Ken French Data Library | FF5 + momentum factors for alpha regressions | `src/data/french.py` | 168 h | 1963-07 to 2026-09-30 |
| Robinhood MCP (agent only) | Live verification, spot-checks; holdings source of truth | n/a (MCP) | n/a | SPY real bars from 1999-09 |
| Alpha Vantage MCP | Backup/cross-check for earnings and fundamentals (25 requests/day) | not used in Phase 1 | n/a | n/a |
| SEC EDGAR | Filings for Sleeve B verification and Sleeve R | not built until Phase 3 | n/a | n/a |

Max cache ages live in `config/data.yaml`. When a cached dataset is older than its max age,
the loader refetches it. **If the refetch fails, the loader raises `DataError` instead of
serving stale data** (CLAUDE.md rule 3). A caller must pass `allow_stale=True` to accept a
stale copy, and that logs a warning. Data that fails validation is never written to the cache.

## Price history decision: Tiingo, with Robinhood for spot-checks only

**Decision (owner-approved 2026-11-18):** Tiingo end-of-day prices are the source for all
backtests, benchmarks, and volatility estimates. Robinhood is used only to spot-check.

Why not Robinhood's `get_equity_historicals`, even apart from IPS Section 9's ban on routing
bulk history through MCP:

1. **No total returns.** Daily bars come raw or split-adjusted only; dividend adjustment
   (`adjustment_type: all`) is intraday-only. Total return matters: over 2015-2024, SPY
   returned 11.05% a year on price alone and 13.01% including dividends. For AGG, nearly
   all of the return is income.
2. **Shorter history.** Real SPY bars start in 1999-09; Tiingo goes back to 1993-01-29.
3. **Synthetic bars.** Before a fund existed, Robinhood returns flat bars flagged
   `interpolated: true` (SPY back to 1993-01, AGG before 2003-09). A naive loader would read
   these as real zero-return history.
4. **The latest daily bar can be synthetic.** On 2026-11-18, the 2026-11-17 SPY bar was an
   interpolated copy of 11-16 (739.95). The real close was 732.44, about 1% lower.

### Spot-check (2026-11-18)

Raw (unadjusted) daily closes from Robinhood vs. Tiingo `close`, SPY and AGG, 10 trading
days 2026-11-03 to 2026-11-16: **identical to the cent** (max absolute difference 0.00).

### Rules for Robinhood data at verify time (Phase 4)

- Drop any bar with `interpolated: true`. It carries no information.
- For the current price, use `get_equity_quotes`, never the most recent historical bar.
- Robinhood bars are labelled at the left edge in UTC; convert to US Eastern before comparing.
- If Robinhood and Tiingo disagree on a past close by more than a rounding difference, do
  not trade; log the conflict (CLAUDE.md rule 3).

## Tiingo

- **Endpoint:** `https://api.tiingo.com/tiingo/daily/{ticker}/prices?startDate=...`
- **Key:** `TIINGO_API_KEY` in `.env`, sent in the `Authorization` header (never in the URL,
  so it cannot appear in logs or error messages).
- **Fields kept:** open, high, low, close, volume; adjusted OHLCV; `divCash`; `splitFactor`.
- **Convention:** `adjClose` is split- and dividend-adjusted, so `adjClose.pct_change()` is
  the daily total return (`total_returns()`).
- **Validation:** strictly increasing unique dates, no missing or non-positive closes, no gap
  over 7 calendar days (the longest normal closure, after 9/11, was 6).
- **Free (Starter) tier limits**, from tiingo.com/about/pricing, checked 2026-11-18, recorded
  in `config/data.yaml`: 50 requests/hour, 1,000 requests/day, 500 unique symbols/month,
  1 GB bandwidth/month. One request returns a ticker's full history, so Phase 1 uses
  2 requests per refresh. Sleeve B's S&P 500 universe will run into the 500-symbol monthly
  cap; see Known gaps.

### Licensing

- The Starter tier licence is **"Internal Use Only"**. Tiingo's footnote: internal use means
  personal use only, and the data may not be displayed or shared with another person or
  organization.
- **Owner rule (2026-11-18): raw price data is never committed**, even if the repo goes
  public. `data/cache/` is gitignored, and `tests/test_data_config.py` fails if any tracked
  data file contains raw price columns.
- **Derived results in reports are fine** (owner decision): portfolio returns, risk metrics,
  and tearsheet charts of strategy and benchmark performance, in percentages.
- Reports must not reproduce price series or tables of raw prices.

## FRED DTB3 (risk-free rate)

- **Endpoint:** `https://fred.stlouisfed.org/graph/fredgraph.csv?id=DTB3` (public CSV, no key).
- **Series:** 3-month Treasury bill, secondary market rate, annualized percent, discount basis,
  one value per business day. FRED marks missing days with `.`; these are dropped.
- **Daily rate:** `rf_t = (1 + DTB3_{t-1} / 100) ** (1/252) - 1`.
- **No lookahead:** day *t* earns the yield observed at day *t-1*'s close. Holidays are
  forward-filled from the last yield, never back-filled. A test proves day *t*'s return is
  unaffected by a change in day *t*'s yield.
- **Known simplification:** discount-basis yield is used as-is. Converting to a
  bond-equivalent yield would add about 0.05-0.1 percentage points a year at current rates.
- **IPS Section 3:** DTB3 is the risk-free rate for *all* excess-return math.

## Ken French Data Library

- **Files:** `F-F_Research_Data_5_Factors_2x3[_daily]_CSV.zip` and
  `F-F_Momentum_Factor[_daily]_CSV.zip` from
  `https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/`.
- **Columns:** Mkt-RF, SMB, HML, RMW, CMA, RF, Mom, converted from percent to decimals.
  Monthly data is indexed by month-end. Only the first table in each file is read (monthly
  files also contain annual figures).
- **Update lag:** about 1-2 months; the current data ends 2026-09-30. **Factor regressions
  stop at the last month the library has published**, and tearsheets state that end date.
- **Quirk: daily RF is rounded to 0.01% per day.** Compounding it overstates the annual
  T-bill return (2019: 2.55% from daily vs. 2.14% from monthly). We never use French RF.
  Portfolio excess returns use DTB3 (IPS Section 3). That leaves a small, known mismatch:
  French's Mkt-RF uses a 1-month bill. The gap is about 0.1-0.3 percentage points a year
  (2019: French 1-month 2.14% vs. DTB3 2.06%).
- **Sanity check:** SPY daily total return vs. French (Mkt-RF + RF): correlation 0.979 over
  8,474 days. It isn't 1.0 because French's market is all US stocks, not just the S&P 500.

## Known gaps (Phase 3, Sleeve B)

None of the current sources cover these. Each needs a source decision before Sleeve B's
pre-registration.

1. **Point-in-time S&P 500 membership.** Sleeve B may only trade S&P 500 members (IPS
   Section 2). A backtest on today's members would include only the survivors, which biases
   results upward (survivorship bias) and is a form of lookahead. We need membership as of
   each historical date, including companies later removed, delisted, or acquired, plus
   price history for those removed names.
2. **Earnings history good enough for SUE.** Standardized unexpected earnings needs, for
   each report: actual EPS, a consensus estimate or a seasonal-random-walk baseline, the
   history to estimate the surprise's standard deviation, and the **announcement timestamp**
   (before or after the open) so the signal uses only information public at decision time.
   Robinhood and Alpha Vantage give recent earnings. Neither has been checked for deep,
   point-in-time history, and Alpha Vantage's 25 requests/day rules it out for bulk use.
3. **Tiingo symbol cap.** The free tier's 500 unique symbols per month is about the size of
   the S&P 500 alone, before counting removed names. We may need a paid tier or another
   source for Sleeve B's universe.

## Rerunning the live checks

```
.venv\Scripts\python.exe -m pytest -m network
```

This refetches every source, then checks columns, start dates, and recency (prices within 7
days, DTB3 within 10, French within 150). Ordinary `pytest` runs stay offline.
