# Incidents

A record of anything that went wrong with the system's own records or safeguards, what was
done about it, and why. Newest first.

## 2026-11-18: test runs written to the real variant log

**What leaked.** Two synthetic backtest runs from the test suite were appended to the real
variant log (`logs/backtests/variants.jsonl`):
- strategy `ma50_spy`, family `engine_validation`, 1,449 days of random data
- annualized Sharpe 4.99
- registration source "test"

They were committed locally in commit `fc3ab3d` and never pushed. Their return files were also
written to `data/backtests/`, which is gitignored and local only.

**How it was found.** In the first real-data run (Phase 2 step 6), the engine-validation report
showed a deflated Sharpe ratio of 0.000 for a 30-year Sharpe of 0.48. The two synthetic records
counted as extra trials in the family. Their very high Sharpe inflated the spread of trial
Sharpe ratios, which raised the luck hurdle above the real result.

**Root cause.**
- `tests/conftest.py` redirected the log paths with a *function-scoped* autouse fixture.
- `tests/test_validation.py` builds its backtest in a *module-scoped* fixture. Pytest sets up
  module-scoped fixtures before function-scoped ones, so that backtest ran against the real
  paths.
- It ran twice (once alone, once in the full suite), which produced two records.

**Second bug, found at the same time.**
- `git_state()` stripped the whole `git status --porcelain` output before parsing it. That
  removed the leading space of the first line and mangled its path (`logs/...` became `ogs/...`).
- The mangled path no longer matched the exclusion for `logs/`, so the 6 sensitivity runs were
  wrongly flagged `dirty: True`.
- The research run was correctly flagged clean.

**Safeguards added** (commit "Fix test-log isolation...").
1. **Session-scoped isolation.** `tests/conftest.py` now redirects every log path for the whole
   test session, before any fixture of any scope is set up.
2. **Write guard in the code itself.** `src/backtest/variants.py` and `src/backtest/lockbox.py`
   refuse to write the real log, returns folder, or lockbox ledger while pytest is running,
   whatever the paths have been patched to. Tests prove both refusals.

The porcelain parsing was fixed and has its own test. A full suite run afterwards left the
real log untouched.

**Why the log was reset (one-time exception, owner-approved).** The log is meant to be
append-only. Here it was reset instead of corrected:
- The two records were not research. They were test artifacts from a bug.
- They had never left the owner's machine.
- Leaving them would have permanently distorted the engine-validation family's trial count.

**What was done:**
1. The unpushed commit `fc3ab3d` was rewritten without the two records.
2. The working log and the local return files were cleared.
3. The 7 approved validation runs were rerun once on the fixed code, from a clean commit.

The log on GitHub has never contained the bad records.

**Rule from now on** (in `docs/backtest-design.md`, Section 9). Once variant-log records are
pushed, the log is never rewritten. Later problems are handled with correction records
appended to the log.
