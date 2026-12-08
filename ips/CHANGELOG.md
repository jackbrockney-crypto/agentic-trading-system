# IPS Changelog

| Version | Effective | Change |
| --- | --- | --- |
| v3.0 | 2026-11-18 | Initial version, replacing all v2.x versions in full. |
| v3.0 (pre-sign-off edit) | 2026-11-18 | Section 6: explicit ETF whitelist table (Sleeve A universe, SH/PSQ, SGOV/BIL); adding a ticker requires an amendment. |
| v3.0 (pre-sign-off edit) | 2026-11-18 | Section 7: deflated Sharpe ratio must be at least 0.95 (was "above 0", which a probability always meets), with a plain-language definition; the 0.4 Sharpe floor is annualized and net of costs; new 3-year lockbox rule (most recent 3 years excluded from research, run once per strategy after the owner approves its final specification). |
| v3.0 (pre-sign-off edit) | 2026-11-18 | Section 7: lockbox window fixed at the strategy's pre-registration date; lockbox pass rule = Sharpe above 0, no drawdown breaker tripped, and Sharpe within 2 standard errors of the walk-forward Sharpe. |
| v3.0 (pre-sign-off edit) | 2026-11-18 | Section 7: lockbox Sharpe test made one-sided. Fail only if more than 2 standard errors below the walk-forward Sharpe; more than 2 standard errors above is not a failure but requires an owner review before promotion. |
| v3.0 (pre-sign-off edit) | 2026-11-18 | Section 3: Sleeve A benchmark defined as "Equal-weight portfolio of the 9 Sleeve A universe ETFs, rebalanced monthly" (was "Equal-weight buy-and-hold of the Sleeve A ETF universe", which was ambiguous about rebalancing). |
| v3.0 signed off | 2026-11-18 | Owner sign-off. Later changes are versioned amendments. |
| v3.1 | 2026-11-18 | Section 6, Sleeve A: a pre-registration may specify that negative-trend capital is redistributed among positive-trend assets, within all Section 4 caps, going to cash only when no positive-trend asset can take it. **Prompted by Sleeve A v1's failed result** (`docs/sleeve-a-v1-results.md`: it failed the Section 3 information-ratio test because of structural cash drag). **Changes the strategy rule only; no pass criterion changed** (Sections 3 and 7 untouched). Sleeve A v1 stays recorded as failed. |
