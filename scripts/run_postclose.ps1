# Scheduled post-close run (Task Scheduler: weekdays 6:30 pm ET). Python only, no agent.
# Order: HALT file -> guard (trading day, time window, lock) -> refresh data and log targets
# -> privacy-checked commit -> release lock. A skipped run exits 0 (nothing to catch up).

$ErrorActionPreference = 'Stop'
$root = 'C:\trading'
Set-Location $root
if (Test-Path "$root\HALT") { Write-Output "$(Get-Date -Format o) HALT file present: stopping before doing anything"; exit 0 }

$env:TRADING_HEADLESS = '1'
$py = "$root\.venv\Scripts\python.exe"
$date = Get-Date -Format 'yyyy-MM-dd'
$runDir = "$root\logs\private\runs\$date"
New-Item -ItemType Directory -Force $runDir | Out-Null

& $py -m src.execution.guard postclose acquire *>> "$runDir\guard.log"
if ($LASTEXITCODE -ne 0) { exit 0 }

try {
    & $py -m src.execution.postclose *> "$runDir\postclose.log"
    & $py -m src.execution.commit --message "Post-close run $date" *>> "$runDir\commit.log"
}
finally {
    & $py -m src.execution.guard postclose release *>> "$runDir\guard.log"
}
