# Phase 4 design: risk layer, order planner, shadow mode

Status: **approved by owner**, 2026-11-18 (decisions in Sections 0 and 12). Governing rules: IPS v3.1 Sections 2, 4, 5, 6, 7,
10; CLAUDE.md (BUILD stage: every order tool denied).

## 0. Owner decisions this design rests on (2026-11-18)

1. **Two shadows.**
   - *Production:* the all-cash plan. Sleeves A and B are not promoted, so 85% goes to the cash
     ETF, plus Sleeve D as it actually is.
   - *Plumbing test:* a test-only portfolio, **35% SPY / 25% QQQ / 35% IEF / 5% TLT** (owner decision at
     the step 5 check-in; the first mix, 60% SPY / 40% IEF, broke the IPS 35% single-ETF cap). AGG
     isn't whitelisted, so the 60/40 benchmark itself can't be shadowed. Plumbing orders need no
     real-account preview ("preview not required: test ledger").
2. **Privacy.**
   - Committed logs and plans use **percentages of NAV only**.
   - Dollars, share counts and balances go to gitignored `logs/private/`.
   - "No dollar values in committed logs" is on the before-going-public checklist.
3. **The all-cash shadow counts** toward the IPS Section 5 30-trading-day system shadow. Any strategy
   promoted later still needs its own IPS Section 7 stage-3 shadow.
4. **Sleeve D before go-live.**
   - Preview and log only. The owner places trades manually in the Robinhood app.
   - The system reconciles any position it didn't create as Sleeve D.
   - The morning run **flags Sleeve D above 15% of NAV.**
5. **Owner review sign-off only in a live session,** never in a headless run.
6. **Current S&P 500 members** (for Sleeve D stock checks) come from State Street's daily SPY
   holdings file.
7. **Runs are skipped when the PC is asleep.** It is never woken.

## 1. What runs, when

| When (ET, weekdays) | Who | Does |
| --- | --- | --- |
| **6:30 pm**, post-close | Python only (Task Scheduler) | Refresh Tiingo, FRED and SPY holdings. Compute each sleeve's targets. Update the plumbing-test signals. Write decision-log entries. Commit and push the committed logs |
| **9:46 am**, morning | Headless Claude Code, `claude -p`, fixed prompt (Task Scheduler) | Read-only Robinhood snapshot. Python builds the plan and runs the risk checks. The agent re-quotes, previews, and writes the Trade Memos. Shadow fills are recorded. Commit and push |

**Morning run at 9:46 (owner-approved).** Starting after 9:45 means the snapshot
quotes are already valid for the IPS rule "fractional orders only after 9:45 ET". The agent never has
to wait or sleep mid-run, which is simpler and less fragile.

**Guards in every script,** each logged with its reason:
- Exit unless today is an NYSE trading day (holiday list in `config/calendar.yaml`).
- Exit if outside the run's window: post-close 6:00-11:00 pm; morning 9:46-10:30 am.
- Exit if a lock file shows another run in progress.
- **Missed runs are skipped, never caught up** (IPS Section 2).

## 2. The live snapshot (agent, read-only MCP)

The morning run's agent writes `logs/private/snapshots/YYYY-MM-DD.json`, gitignored because it
holds dollar values. It contains:
- timestamp
- the tools called
- account equity, previous-close equity, cash split into settled and unsettled
- positions: symbol, quantity, market value
- quotes for every symbol involved: bid, ask, last, quote time
- fractional eligibility

**Exact Robinhood field names are verified at build time.** In particular, I need to confirm that
settled cash and previous-close equity are reported. If either is missing, that input counts as
"missing" and the fail-safe applies.

**Validation.** No orders, and the reason logged, if any of these holds:
- the snapshot is more than 15 minutes old
- a required field is missing
- a bid or ask is zero, or the bid is not below the ask
- a quote is stale
- equity differs from cash plus positions by more than 0.5%
- yesterday's Tiingo close disagrees with Robinhood's previous close by more than a rounding amount

## 3. Risk layer (`src/portfolio/`)

**3.1 Breakers** (IPS Section 4). A state machine over the daily NAV history. NAV is Robinhood's
previous-close equity, recorded each morning in the private ledger. Every threshold comes from
`limits.yaml` through `holds()`.

| State | Trigger | Allowed | Cleared by |
| --- | --- | --- | --- |
| Normal | none | everything within limits | n/a |
| Day halt | NAV down 3% or more vs. the previous close, at the previous close or at the morning snapshot | no orders today | the next trading day, automatically |
| Paused | NAV down 10% or more from its peak | risk-reducing exits only | owner's written sign-off (live session) |
| Shutdown | NAV down 20% or more from its peak | sell everything to the cash ETF; autonomy revoked | owner post-mortem plus an IPS amendment |
| Close-only | no owner review for 10 or more days | exits only | owner review (live session) |
| HALT | owner sends "HALT" | nothing | owner sends "RESUME" (live session) |
| Sleeve frozen | a sleeve down 25% or more from its peak | that sleeve moves to shadow | owner review |

- **State is never stored directly.** It is rebuilt each run from append-only event logs:
  `logs/events/breakers.jsonl` (committed, with drawdowns in %) and `logs/events/reviews.jsonl`
  (owner sign-offs).
- **Headless runs can only *add* restrictions.** They can trip breakers but never clear them, and
  they can't write review, sign-off or RESUME events. This is enforced in code, which refuses those
  event types unless the run is interactive, and tested.
- **Emergency stop (owner-approved; `HALT` is in .gitignore):**
  - If the file `C:\trading\HALT` exists, every script stops before doing anything.
  - The owner can create it from anywhere without Claude. Deleting it doesn't resume; RESUME
    still needs a live session.
  - It can only make the system do less, never more.

**3.2 Order and position checks.** Every proposed order is checked against:
- single ETF at most 35%; single stock at most 10%; Sleeve D at most 15%
- single order at most 25%; daily turnover at most 50%; at most 10 orders a day
- whitelist (`universe.yaml`), or S&P 500 membership for Sleeve D stocks
- no shorting and no leverage
- settled cash only
- fractional orders: market only, after 9:45, spread under 0.2%, and a `review_equity_order`
  preview that passes
- whole-share orders: limit orders within 0.5% of the quote

Each check is a small function with a boundary test. The plan records each check's value,
threshold and result.

**3.3 Volatility overlay** (IPS Section 6).
- Target 12% annualized volatility, measured over the last 20 trading days.
- It scales Sleeves A and B down proportionally, and never takes the portfolio above 100% invested.
- **With nothing promoted, it has nothing to scale.** It is built and tested on synthetic portfolios,
  and the plan reports its value anyway.

**3.1a Owner decisions (step 2 check-in, 2026-11-18).**
- **The reference peak resets** when the owner clears a pause or shutdown. Drawdown is then
  measured from the NAV at clearance.
- **Overlay estimator:** today's proposed weights applied to the last 20 trading days of returns.
- **Shutdown and a day halt on the same day:** the day halt wins (no orders that day), and the
  liquidation happens the next morning.

**3.4 Proof on real history.** Replay the breakers over the 60/40 benchmark from 2003 to 2023. They
must trip the 10% pause, and then the 20% shutdown, in 2008. The test records the exact dates.

## 4. Order planner (`src/execution/planner.py`)

**Targets per sleeve:**
- Sleeve A: 0% (no promoted strategy)
- Sleeve B: 0% (deferred)
- Sleeve D: the owner's actual positions (reconciled), with nothing new proposed
- **Everything else goes to the cash ETF, SGOV** (the cheaper of IPS Section 2's two choices)

Promoting a strategy later only adds its targets.

**How a plan is built:**
1. Compare targets with the snapshot.
2. Run every check.
3. Write the plan files:
   - **`plans/YYYY-MM-DD.json`** (committed, percentages only). It holds the inputs and their as-of
     times; code and config fingerprints (limits, costs, universe); the breaker state; the targets;
     and every proposed order. Each order has an id, sleeve, symbol, side, % of NAV, order type,
     every check with its value, and a status: proposed or blocked, with the reason.
   - **`logs/private/plans/YYYY-MM-DD.json`** (gitignored). The same orders in dollars and shares.
4. If nothing needs to trade, the plan still exists and says so. IPS Section 10 requires
   decisions *not* to trade to be logged too.

**As built (step 3).**
- **Large moves are split** into orders of at most 25% of NAV (IPS Section 4).
- **Planning stops** at the 50% daily turnover cap or 10 orders a day, and the rest waits for the
  next run. So **funding a portfolio from cash takes at least two trading days** (relevant at
  go-live).
- Buying the cash ETF counts as risk-reducing, so it is allowed when paused, close-only or in
  shutdown. It is never allowed in a day halt or HALT.
- Owner (Sleeve D) positions are never sold by the system; they keep their current weight as the target.

## 5. Shadow mode (`src/execution/shadow.py`)

**Simulated fill, written at decision time and never back-filled:**
- Buys at the **ask** and sells at the **bid** of the verification re-quote.
- Plus Robinhood's regulatory fees.
- No extra slippage, because this is the real decision-time quote.
- **Bonus:** comparing these fills with the backtest cost model calibrates `costs.yaml` against
  real quotes.

**Two separate ledgers:**

| Ledger | Starts from | Targets | Counts as |
| --- | --- | --- | --- |
| Production | the real account snapshot on day 1 | all-cash plan (85% SGOV) plus Sleeve D as reconciled | the IPS Section 5 system shadow (owner decision 3) |
| Plumbing test | the base account size (config) | 60% SPY / 40% IEF, rebalanced monthly | **test only**: never a strategy, never reported as performance |

- **Production ledger:** its returns are tracked in % (committed) and dollars (private).
- **Plumbing ledger:** exercises multiple orders, fractional rules, rebalancing and settlement.
  Its records live under `logs/decisions/plumbing/` and `plans/plumbing/`.

**As built (step 4).**
- **Fills** are at the re-quote ask (buys) and bid (sells) plus regulatory fees. Each committed
  fill record includes the actual cost versus the midpoint and the `costs.yaml` model cost, both
  in bp: cost-model calibration data.
- **Production ledger:** it mirrors the owner's Sleeve D quantities from each snapshot. A quantity
  change is an owner trade, and the shadow cash moves by quantity x mid.
  - **The morning snapshot must quote every symbol the shadow ledgers hold, plus SPY and IEF for
    the plumbing ledger.** Otherwise a ledger can't be valued and the run stops (fail safe).
  - **Known limitation:** the ledger can't see owner deposits or withdrawals.
- **Plumbing ledger:** rebalances to 60/40 at the first run of each month, and continues on the
  next runs if the turnover cap cut it short.
- **Sleeve D orders never get shadow fills.** The owner's manual trade is picked up by
  reconciliation instead, so nothing is counted twice.
- **Instrument rule:** anything not on the ETF whitelist is treated as a stock request and must
  be a current S&P 500 member. SPY holdings as of 2026-11-17: 503 members.
- **`limits().holds()` rounds numbers to 12 decimals** before every comparison, so float noise
  can't cross an IPS boundary (10% + 5% must be "at most 15%").

**Step 5 additions (owner decisions 2026-11-18).**
- **Unrecorded bank transfers block trading.** The agent reads `get_banking_transactions` (read-only,
  last 30 days). Every live transfer since the system started must match a recorded cash flow: same
  direction, same amount, within 5 days. Otherwise there are no orders that day. A snapshot without
  the field is rejected ("not checked"). Committed messages show the date and direction only, never
  the amount.
- **Breakers and ledger returns are flow-adjusted (time-weighted).**

## 6. Logs, memos, privacy

- **Decision log** `logs/decisions/YYYY-MM.jsonl`: append-only, committed daily. Each entry follows
  IPS Section 10:
  - timestamp
  - inputs and their as-of times
  - signal and the rule applied
  - order "sent" (in BUILD always "not sent: shadow" or "preview only")
  - the simulated fill
  - any limit that blocked or changed the trade

  Amounts are in % of NAV only.
- **Trade Memos** `logs/memos/YYYY-MM-DD-<order id>.md`: one per proposed order, shadow or Sleeve D,
  in the five IPS Section 10 parts. Percentages only.
- **Private** `logs/private/` (gitignored): snapshots, dollar plans, the NAV ledger, shadow ledgers in
  dollars, and the run transcripts.
- **Privacy test** (extends `tests/test_public_outputs.py`). It scans `plans/`, `logs/decisions/`,
  `logs/events/` and `logs/memos/` and fails on:
  - dollar amounts
  - share counts
  - fields named like `equity`, `balance` or `cash_usd`
  - account identifiers

## 7. Sleeve D flow (owner-directed)

1. **Instruction.** The owner gives it in a live session, e.g. "buy 20 dollars of QQQ".
2. **Confirm back** (IPS Section 5): symbol, side, amount, order type. Nothing happens until the
   owner confirms.
3. **Checks:**
   - instrument: whitelisted ETF, or an S&P 500 stock per the latest SPY holdings file. If that
     file is more than 5 trading days old, stock instructions are refused (fail-safe).
   - Sleeve D at most 15%; every Section 4 limit; the breaker state including HALT; settled cash
4. **Preview and record:** a `review_equity_order` preview, a Trade Memo, and a plan entry marked
   "owner-directed, preview passed, not sent (BUILD)".
5. **The owner places the trade** in the Robinhood app.
6. **Reconciliation.** The next morning's snapshot finds the change, and the system tags every
   position it didn't create as Sleeve D. SGOV and BIL count as system cash, not Sleeve D.
7. **Morning flags:** Sleeve D above 15% of NAV, or any Sleeve D position breaching a Section 4
   limit (e.g. a stock above 10%), appears in the decision log, the run summary, and a "flags"
   section of the plan.
8. **Reporting:** Sleeve D results are reported separately and never blended into system results
   (IPS Section 3).

## 8. S&P 500 membership (`src/data/spy_holdings.py`)

- **Source:** State Street's official daily SPY holdings file (spreadsheet), cached locally. Stale
  after 5 trading days.
- **Needs `openpyxl`** to read the spreadsheet (owner-approved; pinned at 3.1.5 in `requirements.txt`).
- **Current membership only,** which is all live checks need. It doesn't close the Sleeve B
  historical gap.

## 9. Headless runs and permissions

- **The morning prompt** `scripts/morning_prompt.md` is fixed and committed. The agent's job is
  narrow:
  1. take the snapshot with read-only tools
  2. run `python -m src.execution.morning`
  3. re-quote and preview the proposed orders
  4. write the memos
  5. commit

  **Every decision comes from Python's plan.** The agent never chooses trades.
- **Allow-list (owner adds to `.claude/settings.json`; I draft the exact lines):**
  - the read-only Robinhood tools used: quotes, positions, portfolio, accounts, tradability, and
    `review_equity_order`
  - running `.venv\Scripts\python.exe -m src.*` in `C:\trading`
  - `git add`, `commit` and `push` in `C:\trading`

  **The deny rules on order tools stay exactly as they are.**
- **Account number (owner-approved option a).** The owner added `ROBINHOOD_ACCOUNT_NUMBER` to
  `.env` (gitignored). Code reads it **only** from there (`src/config.account_number()`; the
  environment is ignored) and passes it to the agent at run time.
  `tests/test_account_number_privacy.py` fails if it appears in any tracked file, any log, plan,
  memo or report (including `logs/private/`), or any commit's content or message. The test never
  prints it.

## 10. Owner setup (when the scripts exist; exact commands come at that step)

1. **Allow-list:** add the drafted lines to `.claude/settings.json`.
2. **Account number:** done (owner, 2026-11-18).
3. **Create two tasks** with my `schtasks` commands, or the click-through steps in `taskschd.msc`:
   - `trading-postclose`: weekdays 6:30 pm, runs `scripts\run_postclose.ps1`.
   - `trading-morning`: weekdays 9:46 am, runs `scripts\run_morning.ps1`.
   - For both tasks:
     - "Run only when user is logged on"
     - **"Run task as soon as possible after a scheduled start is missed" UNCHECKED**
     - **"Wake the computer to run this task" UNCHECKED**
     - stop if running longer than 30 minutes
     - do not start a new instance if one is running
4. **One supervised run of each** from your terminal, with me checking the output, before relying
   on the schedule.

## 11. Build steps and check-ins

1. This design note **(check in)**.
2. Risk layer: limit checks, breaker state machine and events, the 2008 replay **(check in)**.
3. Snapshot format and validation, planner, plan files, decision log, Trade Memo template, privacy test.
4. Shadow fills and both ledgers; Sleeve D reconciliation and flags; SPY holdings loader **(check in)**.
5. Scripts, the morning prompt, the allow-list draft; a supervised dry run with a fixture snapshot,
   then a live one with you **(check in)**.
6. The owner sets up Task Scheduler; one full scheduled shadow day end to end **(check in; Phase 4
   done)**. The 30-trading-day system shadow starts from that day.

**Done (CLAUDE.md):** the full system runs end to end in shadow mode for one trading day, from the
scheduled tasks rather than by hand, with complete logs; and all tests pass, including the
fail-safe, privacy and headless-restriction tests.

## 12. Owner decisions (2026-11-18)

1. Morning run at **9:46** ET.
2. Emergency-stop file **`C:\trading\HALT`** (gitignored). It stops every script; resuming needs a
   live-session RESUME.
3. **`openpyxl`** added, pinned at 3.1.5.
4. **Account number** in `.env` (added by the owner), read only from there, guarded by the privacy test.
