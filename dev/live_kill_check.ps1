# Live check (Windows, headless): a REAL seat CLI timed out by consult leaves no process behind.
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File dev\live_kill_check.ps1 [-Seat sonnet]
# Spends two short model calls (the seat is killed at an 8 s cap, then retried once).
# PASS = SAMPLED_MIDRUN > 0 (the control: the seat's tree was seen running) and STILL_ALIVE_AFTER = 0.
param([string]$Seat = 'sonnet')
$root = Split-Path -Parent $PSScriptRoot
$work = Join-Path $root 'tmp\live-kill'
New-Item -ItemType Directory -Force $work | Out-Null
Set-Content -Encoding utf8 (Join-Path $work 'overlay.json') ('{"seats": {"' + $Seat + '": {"timeout_s": 8}}}')
Set-Content -Encoding utf8 (Join-Path $work 'brief.md') "# Live timeout test`n`nRead every file under scripts/ and write a 3000-word review of each, slowly and in full detail.`n"
$env:CONSULT_CONFIG = "$work\overlay.json"
$env:CONSULT_STATE = "$work\state"
$args_ = @("$root\scripts\consult.py", 'run', '--seat', $Seat, '--brief', "$work\brief.md",
           '--out-dir', "$work\out", '--repo', $root, '--yes')
$t0 = Get-Date
$p = Start-Process -FilePath 'python' -ArgumentList $args_ -NoNewWindow -PassThru `
     -RedirectStandardOutput "$work\stdout.txt" -RedirectStandardError "$work\stderr.txt"

function Get-Tree([int]$rootPid) {
    $all = Get-CimInstance Win32_Process
    $ids = New-Object System.Collections.Generic.List[int]
    $ids.Add($rootPid)
    $grew = $true
    while ($grew) {
        $grew = $false
        foreach ($x in $all) {
            if ($ids.Contains([int]$x.ParentProcessId) -and -not $ids.Contains([int]$x.ProcessId)) {
                $ids.Add([int]$x.ProcessId); $grew = $true
            }
        }
    }
    $all | Where-Object { $ids.Contains([int]$_.ProcessId) -and $_.ProcessId -ne $rootPid }
}

# Mid-run sample (the control): the seat's CLI tree must be visible while it runs.
$seen = @{}
for ($i = 0; $i -lt 120 -and -not $p.HasExited; $i++) {
    Start-Sleep -Milliseconds 400
    foreach ($x in @(Get-Tree $p.Id)) { $seen[[int]$x.ProcessId] = $x }
}
$sample = @($seen.Values | Where-Object { $_.Name -ne 'conhost.exe' })
try { $p.WaitForExit() } catch { while (-not $p.HasExited) { Start-Sleep -Milliseconds 200 } }
$took = ((Get-Date) - $t0).TotalSeconds
Start-Sleep -Seconds 3
"TOOK_S=$([math]::Round($took,1)) EXIT=$($p.ExitCode)"
"SAMPLED_MIDRUN=$($sample.Count)"
$sample | ForEach-Object { "  sampled pid=$($_.ProcessId) $($_.Name)" }
$alive = @($sample | Where-Object { Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue })
"STILL_ALIVE_AFTER=$($alive.Count)"
if ($sample.Count -gt 0 -and $alive.Count -eq 0) { "LIVE-KILL: PASS" } elseif ($sample.Count -eq 0) { "LIVE-KILL: NOT CHECKED (no seat process seen running)" } else { "LIVE-KILL: FAIL" }
$alive | ForEach-Object { "  ALIVE pid=$($_.ProcessId) $($_.Name)" }
Get-Content "$work\stdout.txt" -Tail 4
Remove-Item Env:\CONSULT_CONFIG; Remove-Item Env:\CONSULT_STATE
