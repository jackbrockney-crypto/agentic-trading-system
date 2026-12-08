# Scheduled morning run (Task Scheduler: weekdays 9:46 am ET). docs/phase4-design.md, Sections 1 and 9.
# Order: HALT file -> guard (trading day, time window, lock) -> headless agent with a scoped tool list
# -> privacy-checked commit -> release lock. A skipped run exits 0 (nothing to catch up).
# -NoCommit: do everything except the commit (first supervised run: review before anything is pushed).

param([switch]$NoCommit)

$ErrorActionPreference = 'Stop'
$root = 'C:\trading'
Set-Location $root
if (Test-Path "$root\HALT") { Write-Output "$(Get-Date -Format o) HALT file present: stopping before doing anything"; exit 0 }

$env:TRADING_HEADLESS = '1'          # owner-only events and Sleeve D instructions are refused
$py = "$root\.venv\Scripts\python.exe"
$date = Get-Date -Format 'yyyy-MM-dd'
$runDir = "$root\logs\private\runs\$date"
New-Item -ItemType Directory -Force $runDir | Out-Null

& $py -m src.execution.guard morning acquire *>> "$runDir\guard.log"
if ($LASTEXITCODE -ne 0) { exit 0 }

try {
    # Tools the headless agent may use for THIS run only (scoped on the command line, not in
    # .claude/settings.json). The order-tool deny rules in .claude/settings.json still apply and win.
    # The headless agent on this machine uses the PowerShell tool (no Bash rule needed). Claude Code
    # 2.1.x's PowerShell checker treats a backslash in the executable path as "multiple operations"
    # (backslashes in arguments are fine), so the backslash rule never matches: the prompt tells the
    # agent to use the forward-slash form only.
    # The backslash rule is kept in case a later version fixes that. Tested 2026-11-19: python -c,
    # other modules (morning_x, guard), chained write commands and pipes into Out-File are all still blocked.
    $allowed = @(
        'PowerShell(.venv/Scripts/python.exe -m src.execution.morning *)',
        'PowerShell(.venv\Scripts\python.exe -m src.execution.morning *)',
        'Read(logs/private/runs/**)',
        'Edit(logs/private/runs/**)',
        'mcp__robinhood-trading__get_accounts',
        'mcp__robinhood-trading__get_portfolio',
        'mcp__robinhood-trading__get_equity_positions',
        'mcp__robinhood-trading__get_equity_quotes',
        'mcp__robinhood-trading__get_equity_tradability',
        'mcp__robinhood-trading__get_banking_transactions',
        'mcp__robinhood-trading__review_equity_order'
    ) -join ','
    Get-Content "$root\scripts\morning_prompt.md" -Raw |
        claude -p --allowedTools $allowed --output-format text *> "$runDir\agent.log"
    "agent exit code: $LASTEXITCODE" | Out-File -Append "$runDir\guard.log"
    if ($NoCommit) { "-NoCommit: commit skipped for review" | Out-File -Append "$runDir\commit.log" }
    else { & $py -m src.execution.commit --message "Morning run $date (shadow, BUILD)" *>> "$runDir\commit.log" }
}
finally {
    & $py -m src.execution.guard morning release *>> "$runDir\guard.log"
}
