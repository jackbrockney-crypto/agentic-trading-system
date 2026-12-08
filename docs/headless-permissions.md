# Headless run permissions (draft for owner review)

Phase 4 step 5. The scheduled morning run calls Claude Code headless (`claude -p`). A headless run
can't ask for permission, so every tool it uses must be allowed in advance.

## Recommendation: scope the allow-list to the morning run, on the command line

`scripts/run_morning.ps1` passes the list with `--allowedTools` (confirmed in the local
`claude --help`). It then applies **only to that scheduled run**: interactive sessions keep asking
as they do now, and `.claude/settings.json` doesn't change. The order-tool **deny** rules in
`.claude/settings.json` still apply to the headless run, and deny wins.

| Tool | Why the morning run needs it |
| --- | --- |
| `Bash(.venv\Scripts\python.exe -m src.execution.morning:*)` and the `PowerShell(...)` equivalent | Run the morning module: required symbols, account number, plan, finalize. Nothing else: not `owner`, not `git`, not arbitrary Python |
| `Read(logs/private/runs/**)`, `Write(logs/private/runs/**)` | Write `snapshot.json`, `requotes.json` and `previews.json` in today's private run folder |
| `mcp__robinhood-trading__get_accounts`, `get_portfolio`, `get_equity_positions` | Equity, cash, positions (read-only) |
| `mcp__robinhood-trading__get_equity_quotes`, `get_equity_tradability` | Quotes and fractional eligibility (read-only) |
| `mcp__robinhood-trading__get_banking_transactions` | Bank transfers of the last 30 days (read-only), so an unrecorded deposit or withdrawal blocks trading that day |
| `mcp__robinhood-trading__review_equity_order` | Order **preview** (IPS Section 4) for production orders; places nothing |

**Deliberately not allowed:**
- `git`: the PowerShell script commits through `src.execution.commit`, after the privacy checks.
- `src.portfolio.owner`: owner actions are live-session only.
- Any order tool: they are denied anyway.
- Web access.
- Any other file paths.

## Alternative: lines in `.claude/settings.json`

The same entries could go in an `"allow"` array. They would then also apply to interactive
sessions, so the agent would stop asking before those calls. **Not recommended.**

## To verify in the supervised live run (step 5 check-in)

- **Rule syntax on Windows.** Confirm that the `Bash(...)` / `PowerShell(...)` prefix rules match how
  the headless agent invokes Python, and that the path-scoped `Read` / `Write` rules match. A wrong
  rule fails closed: the agent is refused, the run stops, and nothing trades.
- **Which Robinhood tools need `account_number`.** It comes from `.env` through `morning
  account-number`. It appears in the agent's tool output, which sits in Claude Code's own session
  transcript under `C:\Users\<you>\.claude\projects\`, outside the repo. It is never written to any
  file in the repo; the privacy tests and the commit check guard that.
- **Robinhood field names** for equity, previous-close equity, and settled / unsettled cash.
- **Deposit settlement.** How long Robinhood treats a deposit as unsettled.
  `config/risk.yaml: cash_flows.deposit_settlement_business_days` is 5 until confirmed.
