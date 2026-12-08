# Sleeve B data options (draft for owner decision, 2026-11-18)

Sleeve B (IPS Section 6) buys S&P 500 stocks in the top decile of standardized unexpected
earnings (SUE) after their earnings report, holds up to 60 trading days, at most 4 positions,
subject to the Fundamental Veto. An honest backtest needs three things the current sources
don't provide.

## Gap 1: point-in-time S&P 500 membership

Without it, the backtest only sees today's members. That leaves out every company that was in
the index and later dropped out, went bankrupt or was acquired, so the results are biased
upward (survivorship bias, a form of lookahead).

| Option | What you get | Cost (to confirm with vendor) | Pros | Cons |
| --- | --- | --- | --- | --- |
| **A1. Norgate Data**, upper tiers | Historical index constituents, plus delisted-stock prices back to 1990 | Norgate's own table lists 270 / 360 / 630 / 788 dollars a year by tier; its pages disagree on which tiers include constituents | Survivorship-free membership **and** prices in one product; Windows app and Python package; widely used for exactly this | The cost exceeds the account's capital. Recurring subscription. Licence is likely personal use: check whether data may be kept after cancelling |
| **A2. Sharadar** (via Nasdaq Data Link) | S&P 500 additions and removals back to 1957; prices including delisted stocks; point-in-time fundamentals | Third-party estimate: roughly 9-39 dollars a month per dataset for personal use (unverified) | Could cover all three gaps; history to about 1998 | Pricing and bundle contents unconfirmed; recurring; licence terms to check |
| **A3. Free reconstruction** | Current members plus the public list of historical changes (Wikipedia), rolled back in time | 0 | Free; transparent | Not an official source (IPS Section 9 prefers official ones); known errors and gaps in older years; needs validation (about 500 names on every date); prices for removed names still needed (Gap 3) |
| **A4. Proxy universe** | Largest 500 US common stocks by market cap each month, from SEC share counts and prices | 0 | Rules-based, point-in-time, free | **Not the S&P 500.** The live sleeve trades S&P 500 members only (IPS Section 2), so the backtest universe wouldn't match the live one |

## Gap 2: earnings history good enough for SUE

**Key point.** Bernard and Thomas (1989), the IPS basis paper, define SUE with a *seasonal
random walk*:

    SUE = (EPS this quarter - EPS same quarter last year) / standard deviation of that change over the prior 8 quarters

That needs **actual reported EPS and announcement timestamps only. No analyst consensus.**
Consensus-based SUE needs I/B/E/S-type data, which is institutional-only and out of reach. I
propose the seasonal random walk (it matches the basis paper); this is for the Sleeve B
pre-registration to fix.

| Option | What you get | Cost | Pros | Cons |
| --- | --- | --- | --- | --- |
| **B1. SEC EDGAR (XBRL company facts + 8-K Item 2.02)** | Reported quarterly EPS, each with its filing date (point-in-time), and the earnings-release filing time (before the open vs. after the close) | 0 | Official, primary, free, listed in IPS Section 9 | XBRL data only exists from about 2009-2011. With 8 quarters needed for the standard deviation, SUE is available from about 2012-2013, so roughly 10 years of research data. Q4 EPS often has to be derived (full year minus Q1-Q3). Restatements require using the first-filed value. Real engineering and cleaning effort. Requires the owner's contact email in the User-Agent |
| **B2. Sharadar fundamentals** (with A2) | Point-in-time quarterly EPS with filing dates, from about 1998 | as A2 | Longer history; already cleaned | Paid; release timestamps may still need EDGAR 8-Ks |
| **B3. Alpha Vantage `EARNINGS`** | Reported EPS, report dates and estimates | Free tier 25 requests a day | Includes estimates | **Not compliant for bulk use.** CLAUDE.md and IPS Section 9 limit Alpha Vantage to backup and cross-checks, and 25 a day makes about 800 names a month-long download. Keep it for spot-checks |

## Gap 3: Tiingo's 500 unique symbols a month

Over about 10-15 years, the S&P 500 has had roughly 800-1,000 different members.

| Option | Cost | Pros | Cons |
| --- | --- | --- | --- |
| **C1. Stay free:** fetch over 2-3 months (500 a month), then cache permanently | 0 | No new vendor | Slow. **Tiingo only serves delisted tickers that haven't been reused**, so some removed companies would be missing, leaving survivorship gaps |
| **C2. Tiingo Power** for one or two months during the download | 30 dollars a month (tiingo.com pricing) | Removes the cap | Same reused-ticker gap as C1; confirm Power's licence and whether downloaded data may be kept |
| **C3. Delisted prices from A1 or A2** | Included | Fixes the reused-ticker problem properly | Only if A1 or A2 is chosen |

## Also needed: IPS gaps for Sleeve B (owner to define, possibly by amendment)

- **The "Fundamental Veto checklist"** is referenced in IPS Section 6 but never defined.
- **The "thesis-breaking verified event"** (the early-exit rule) is not defined.
- Both are needed before the Sleeve B pre-registration can be written.

## Recommendation

1. **Do Sleeve A first.** Its data is already in hand, and it is 60% of the portfolio.
2. **Build the EDGAR SUE pipeline (B1)** as the earnings source whatever else is chosen. It is
   free, official, and matches the basis paper's definition. It needs the owner's User-Agent email.
3. **Membership and delisted prices: decide on budget.**
   - **If honest measurement is the priority, A1 (Norgate) is the strongest.** One product fixes
     Gaps 1 and 3 together.
   - Its cost is larger than the whole account, and Sleeve B is 25% of NAV. The owner might
     reasonably **defer Sleeve B** until NAV justifies it.
   - The alternative is the free path (A3 + C1/C2), with an explicit, quantified survivorship
     caveat. It would likely still produce a biased result, and IPS Section 1's first goal is
     "measure honestly".
4. **Before paying for anything,** confirm current prices, tier contents, and licence terms
   (personal use, and keeping data after cancelling) on the vendor's own site.
