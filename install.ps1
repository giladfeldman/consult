# Install consult into the user skill folder of Claude Code, Codex and/or OpenCode
# (Windows PowerShell 5.1 or PowerShell 7). Copies files; never creates symlinks, so no
# administrator rights or Developer Mode are needed.
#
# User skill folders, as documented (checked 2026-12-03):
#   Claude Code  $HOME\.claude\skills           https://code.claude.com/docs/en/skills
#   Codex        $HOME\.agents\skills           https://learn.chatgpt.com/docs/build-skills
#                                               (formerly developers.openai.com/codex/skills)
#   OpenCode     $HOME\.config\opencode\skills  https://opencode.ai/docs/skills
#                OpenCode also reads $HOME\.claude\skills and $HOME\.agents\skills, so when
#                Claude Code or Codex is installed too, OpenCode uses that copy (no duplicate).
#
# Usage:  powershell -ExecutionPolicy Bypass -File install.ps1 [-Agents claude,codex,opencode] [-HomeDir DIR] [-Replace]
#   default -Agents: every agent found on this machine (names in any case, comma or space separated)
# Exit: 0 installed; 1 not installed for at least one agent (each reason is printed);
#       2 a usage error; 3 installed, but Python 3.9 or newer was not found.
#
# Updating an earlier install moves the old copy to <agent folder>\consult-backups\
# (named in the output). A folder called consult that this installer did NOT create
# (another skill with the same name) is left alone unless you pass -Replace; then it is
# moved to that backup folder too. Nothing is ever deleted: if a folder cannot be moved,
# the installer stops and changes nothing; if the new copy cannot be moved into place after the
# old one went to the backups, the old one is put back (or, when something else took the name
# meanwhile, the installer says where the old one is). Re-running is safe, also after an
# interrupted install.
param(
    [string[]]$Agents = @(),
    [string]$HomeDir = $HOME,
    [switch]$Replace
)
$ErrorActionPreference = 'Stop'
$Src = Split-Path -Parent $MyInvocation.MyCommand.Path
$Name = 'consult'
$Marker = '.consult-install'
$StageMarker = '.consult-staging'   # marks a staging folder as this installer's own
$script:Status = 0
# A relative -HomeDir is recorded as an absolute SKILL_DIR, like install.sh. Resolved against
# PowerShell's current folder, which .NET calls do not see.
if (-not [System.IO.Path]::IsPathRooted($HomeDir)) {
    $HomeDir = Join-Path (Get-Location -PSProvider FileSystem).ProviderPath $HomeDir
}

# PowerShell drops a no-break space (and the other space-like characters) at the end of a folder
# name in some calls and keeps it in others, so the copy landed and the clean-up then failed.
if ($HomeDir.TrimEnd('\', '/') -match '[^\S ][ .]*$') {
    [Console]::Error.WriteLine("-HomeDir ends in a space-like character (for example a no-break space), which PowerShell does not handle reliably. Nothing was installed. Use install.sh in Git Bash, or a folder without that character.")
    exit 2
}

function Test-Command($cmd) { return [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }

function Get-TreeHash($dir) {
    # Python's own cache (written when the skill runs) is not a change to the skill.
    # Hidden files and empty folders count, as they do for install.sh's `diff -r`.
    $items = Get-ChildItem -LiteralPath $dir -Recurse -Force |
        Where-Object { ($_.FullName + '\') -notmatch '[\\/]__pycache__[\\/]' -and $_.Name -ne $StageMarker } |
        Sort-Object FullName
    $lines = foreach ($f in $items) {
        $rel = $f.FullName.Substring($dir.Length).TrimStart('\', '/')
        if ($f.PSIsContainer) { $rel + ' <folder>' }
        else { $rel + ' ' + (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash }
    }
    return ($lines -join "`n")
}

$Agents = @($Agents | ForEach-Object { $_ -split '[,\s]+' } | Where-Object { $_ } | ForEach-Object { $_.Trim().ToLower() })
if ($Agents.Count -eq 0) {
    if ((Test-Path (Join-Path $HomeDir '.claude')) -or (Test-Command 'claude')) { $Agents += 'claude' }
    if ((Test-Path (Join-Path $HomeDir '.codex')) -or (Test-Path (Join-Path $HomeDir '.agents')) -or (Test-Command 'codex')) { $Agents += 'codex' }
    if ((Test-Path (Join-Path $HomeDir '.config\opencode')) -or (Test-Command 'opencode')) { $Agents += 'opencode' }
    if ($Agents.Count -eq 0) {
        Write-Error 'No Claude Code, Codex or OpenCode found. Choose explicitly, e.g. -Agents opencode'
        exit 1
    }
}

foreach ($a in $Agents) {
    if ($a -notin 'claude', 'codex', 'opencode') {
        [Console]::Error.WriteLine("unknown agent '$a'. Choose from: claude, codex, opencode")
        exit 2
    }
}

$script:Landed = $false   # set by Install-Into: a copy is in place (installed or already up to date)
function Install-Into($label, $skills) {
    $script:Landed = $false
    $target = Join-Path $skills $Name
    $parent = Split-Path -Parent $skills
    New-Item -ItemType Directory -Force -Path $skills | Out-Null
    # Leftovers of an interrupted run: only a folder that carries this installer's staging
    # marker AND is over an hour old. A folder that merely has the name, or one a concurrent
    # run is still filling, is left alone.
    $cutoff = (Get-Date).ToUniversalTime().AddHours(-1)
    Get-ChildItem -LiteralPath $parent -Directory -Force -Filter '.consult-staging-*' |
        ForEach-Object {
            $m = Join-Path $_.FullName $StageMarker
            if ((Test-Path -LiteralPath $m -PathType Leaf) -and
                ((Get-Item -LiteralPath $m -Force).LastWriteTimeUtc -lt $cutoff)) {
                Remove-Item -LiteralPath $_.FullName -Recurse -Force
            }
        }
    $stage = Join-Path $parent ('.consult-staging-' + $PID + '-' + (Get-Random))
    New-Item -ItemType Directory -Path $stage | Out-Null
    Set-Content -LiteralPath (Join-Path $stage $StageMarker) -Encoding ASCII `
        -Value 'Staging folder of a consult installer run; removed by a later run after an hour.'
    foreach ($f in 'README.md', 'LICENSE', 'CHANGELOG.md', 'seats.json') {
        Copy-Item -LiteralPath (Join-Path $Src $f) -Destination $stage
    }
    foreach ($d in 'scripts', 'references', 'examples') {
        Copy-Item -LiteralPath (Join-Path $Src $d) -Destination $stage -Recurse
    }
    Set-Content -LiteralPath (Join-Path $stage $Marker) -Encoding ASCII `
        -Value "Installed by consult's installer. Re-running the installer replaces this folder."
    Get-ChildItem -LiteralPath $stage -Recurse -Directory -Filter '__pycache__' |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force }
    $abs = $target -replace '\\', '/'
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    $text = [System.IO.File]::ReadAllText((Join-Path $Src 'SKILL.md'), $utf8)
    $lines = $text -split "`n"
    $done = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if (-not $done -and $lines[$i].StartsWith('SKILL_DIR: ')) {
            $lines[$i] = 'SKILL_DIR: ' + $abs
            $done = $true
        }
    }
    [System.IO.File]::WriteAllText((Join-Path $stage 'SKILL.md'), ($lines -join "`n"), $utf8)

    $moved = $null
    $backup = $null
    if (Test-Path -LiteralPath $target) {
        if ((Get-TreeHash $target) -eq (Get-TreeHash $stage)) {
            Remove-Item -LiteralPath $stage -Recurse -Force
            Write-Output "${label}: already up to date at $abs"
            $script:Landed = $true
            return
        }
        if (-not (Test-Path -LiteralPath (Join-Path $target $Marker)) -and -not $Replace) {
            Remove-Item -LiteralPath $stage -Recurse -Force
            Write-Output "${label}: NOT INSTALLED. $abs is a different skill called $Name, not one"
            Write-Output '  this installer made. Nothing was changed. To move it to a backup folder and install'
            Write-Output '  consult in its place, run the installer again with -Replace.'
            $script:Status = 1
            return
        }
        # A backup folder of its own: a re-run in the same second finds the name taken, and an
        # earlier backup is never merged into. Creating the folder IS the check (it fails when
        # the name is taken), so a folder made by someone else in between is not an abort.
        $stamp = Join-Path $parent ('consult-backups\' + $label + '-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
        New-Item -ItemType Directory -Force -Path (Join-Path $parent 'consult-backups') | Out-Null
        $backup = $stamp
        $tries = 0
        while ($true) {
            try {
                if (Test-Path -LiteralPath $backup) { throw "$backup exists" }
                New-Item -ItemType Directory -Path $backup -ErrorAction Stop | Out-Null
                break
            } catch {
                $tries++
                if ($tries -gt 20) {
                    Remove-Item -LiteralPath $stage -Recurse -Force
                    Write-Output "${label}: NOT INSTALLED. Could not create a backup folder in $(Join-Path $parent 'consult-backups')."
                    Write-Output '  Nothing was deleted or changed.'
                    $script:Status = 1
                    return
                }
                $backup = $stamp + '-' + $PID + '-' + (Get-Random)
            }
        }
        $moved = Join-Path $backup $Name
        try {
            # Same folder tree, so this is a rename. Never copy-then-delete.
            # Directory.Move is one rename: all or nothing. (Move-Item moves file by file and
            # leaves a split folder behind when one file is in use.)
            [System.IO.Directory]::Move($target, $moved)
        } catch {
            Remove-Item -LiteralPath $backup -Force   # the empty backup folder made just above
            Remove-Item -LiteralPath $stage -Recurse -Force
            Write-Output "${label}: NOT INSTALLED. Could not move $abs aside (a file in it may be in use)."
            Write-Output '  Nothing was deleted or changed. Close programs using it and run the installer again.'
            $script:Status = 1
            return
        }
        Write-Output "${label}: the previous $Name was moved to $moved"
    }
    # The old copy is in the backups (or there was none). Directory.Move is one rename that
    # never merges: it fails, and changes nothing, when anything took the name meanwhile. The
    # staging marker stays until the move succeeded, so a staging folder left by a failure here
    # is still recognised (and removed) as this installer's own.
    try {
        [System.IO.Directory]::Move($stage, $target)
    } catch {
        $why = $_.Exception.Message
        try { Remove-Item -LiteralPath $stage -Recurse -Force } catch { }   # our own marked folder
        Write-Output "${label}: NOT INSTALLED. Could not move the new copy into place at ${abs}: $why"
        if ($moved) {
            $back = $false
            if (-not (Test-Path -LiteralPath $target)) {
                try { [System.IO.Directory]::Move($moved, $target); $back = $true } catch { }
            }
            if ($back) {
                try { Remove-Item -LiteralPath $backup -Force } catch { }   # now empty
                Write-Output '  The previous copy was put back; nothing was changed. Run the installer again.'
            } else {
                Write-Output "  The previous copy is kept at $moved; $abs was left as it is"
                Write-Output '  (another installer or program made it). Close what uses it and run the installer again.'
            }
        } else {
            Write-Output "  $abs was left as it is. Close what uses it and run the installer again."
        }
        $script:Status = 1
        return
    }
    Remove-Item -LiteralPath (Join-Path $target $StageMarker) -Force
    Write-Output "${label}: installed to $abs"
    $script:Landed = $true
}

$shared = $false   # a copy OpenCode also reads (.claude/skills or .agents/skills) is in place
if ($Agents -contains 'claude') { Install-Into 'claude-code' (Join-Path $HomeDir '.claude\skills'); $shared = $shared -or $script:Landed }
if ($Agents -contains 'codex') { Install-Into 'codex' (Join-Path $HomeDir '.agents\skills'); $shared = $shared -or $script:Landed }
if ($Agents -contains 'opencode') {
    if ($shared) {
        Write-Output 'opencode: uses the copy above (OpenCode also reads .claude/skills and .agents/skills)'
    } elseif (($Agents -contains 'claude') -or ($Agents -contains 'codex')) {
        # Not a copy of its own: OpenCode reads those folders too, so a second copy would sit
        # beside whatever stopped the one above.
        Write-Output 'opencode: NOT INSTALLED. It reads the copy above, which was not installed (see above).'
        $script:Status = 1
    } else {
        Install-Into 'opencode' (Join-Path $HomeDir '.config\opencode\skills')
    }
}
# consult needs Python 3.9+ and at least one model CLI besides the agent that calls it.
# CONSULT_PYTHON / CONSULT_CLIS name what to look for (tests use them to simulate absence).
$pyNames = if ($env:CONSULT_PYTHON) { $env:CONSULT_PYTHON -split ' ' } else { @('python', 'py', 'python3') }
$pyOk = $false
foreach ($py in $pyNames) {
    if (Test-Command $py) {
        & $py -c "import sys; sys.exit(sys.version_info < (3, 9))" 2>$null
        if ($LASTEXITCODE -eq 0) { $pyOk = $true; break }
    }
}
if (-not $pyOk) {
    Write-Output ''
    Write-Output 'WARNING: Python 3.9 or newer was not found. consult runs on Python; install it from'
    Write-Output '  https://www.python.org/downloads/  then open a new terminal.'
    Write-Output ''
}
$cliNames = if ($env:CONSULT_CLIS) { $env:CONSULT_CLIS -split ' ' } else { @('claude', 'codex', 'opencode') }
$found = @($cliNames | Where-Object { Test-Command $_ })
if ($found.Count -eq 0) {
    Write-Output ''
    Write-Output 'WARNING: none of the model command-line tools consult calls was found (claude, codex,'
    Write-Output 'opencode). Install and sign in to at least one that is NOT the agent you work in.'
    Write-Output ''
} else {
    Write-Output ('model command-line tools found: ' + ($found -join ' '))
}
if ($script:Status -ne 0) { exit $script:Status }
if (-not $pyOk) { exit 3 }   # installed, but consult cannot run yet
Write-Output 'Restart the agent, then ask it for a second opinion, e.g. ''consult another model on this change''.'
