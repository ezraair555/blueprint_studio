<#
.SYNOPSIS
    Start, stop, restart, or inspect the local Blueprint Studio server on Windows.
.DESCRIPTION
    Compatible with Windows PowerShell 5.1+ and PowerShell 7+ without external modules.
    Manages the repository .venv, installs requirements.txt on first run or -Install,
    starts run_studio.py hidden in the background with logs and a PID file in workspace/,
    waits for workspace/.studio-token and authenticated /api/health, and opens the
    authenticated Studio UI in the default browser unless -NoBrowser is passed.
#>
[CmdletBinding()]
param(
    [int]$Port = 8050,
    [string]$HostName = '127.0.0.1',
    [switch]$NoBrowser,
    [switch]$Install,
    [switch]$Restart,
    [switch]$Stop,
    [switch]$Status,
    [switch]$NoAirflow,
    [switch]$WithAirflow,
    [switch]$InstallAirflowDocker,
    [string]$Python = ''
)

if ($NoAirflow -and ($WithAirflow -or $InstallAirflowDocker)) {
    Write-Error 'Cannot combine -NoAirflow with -WithAirflow or -InstallAirflowDocker.'
    exit 2
}
if ($InstallAirflowDocker) {
    $WithAirflow = $true
}

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$WorkspaceDir = Join-Path $RepoRoot 'workspace'
$IsWindowsOs = ($env:OS -eq 'Windows_NT')
$VenvDir = Join-Path $RepoRoot '.venv'
if ($IsWindowsOs) {
    $VenvScriptsDir = Join-Path $VenvDir 'Scripts'
    $VenvPython = Join-Path $VenvScriptsDir 'python.exe'
} else {
    $VenvScriptsDir = Join-Path $VenvDir 'bin'
    $VenvPython = Join-Path $VenvScriptsDir 'python'
}
$InstallStamp = Join-Path $VenvDir '.requirements-installed'
$RequirementsFile = Join-Path $RepoRoot 'requirements.txt'
$RunStudioScript = Join-Path $RepoRoot 'run_studio.py'

$TokenFile = Join-Path $WorkspaceDir '.studio-token'
$PidFile = Join-Path $WorkspaceDir 'blueprint-studio.pid'
$StdoutLog = Join-Path $WorkspaceDir 'studio.stdout.log'
$StderrLog = Join-Path $WorkspaceDir 'studio.stderr.log'

$BaseUrl = "http://${HostName}:${Port}"

if (-not (Test-Path -LiteralPath $WorkspaceDir)) {
    New-Item -ItemType Directory -Path $WorkspaceDir -Force | Out-Null
}

function Get-StudioToken {
    if (-not (Test-Path -LiteralPath $TokenFile)) {
        return $null
    }
    try {
        $raw = Get-Content -LiteralPath $TokenFile -Raw -ErrorAction Stop
        if ($null -eq $raw) {
            return $null
        }
        $trimmed = $raw.Trim()
        if ([string]::IsNullOrWhiteSpace($trimmed)) {
            return $null
        }
        return $trimmed
    } catch {
        return $null
    }
}

function Test-TcpPortOpen {
    param(
        [string]$TargetHost,
        [int]$TargetPort,
        [int]$TimeoutMs = 400
    )
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect($TargetHost, $TargetPort, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne($TimeoutMs, $false)) {
            return $false
        }
        $client.EndConnect($async)
        return $true
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Test-StudioHealth {
    param(
        [string]$Url,
        [string]$Token
    )
    if ([string]::IsNullOrWhiteSpace($Token)) {
        return $false
    }
    try {
        $headers = @{ 'Authorization' = "Bearer $Token" }
        $resp = Invoke-RestMethod -Uri "$Url/api/health" -Method Get -Headers $headers -TimeoutSec 3 -UseBasicParsing -ErrorAction Stop
        if ($null -ne $resp -and $resp.ok -eq $true) {
            return $true
        }
        return $false
    } catch {
        return $false
    }
}

function Get-RecordedPid {
    if (-not (Test-Path -LiteralPath $PidFile)) {
        return $null
    }
    try {
        $raw = (Get-Content -LiteralPath $PidFile -Raw -ErrorAction Stop).Trim()
        $parsed = 0
        if ([int]::TryParse($raw, [ref]$parsed) -and $parsed -gt 0) {
            return $parsed
        }
        return $null
    } catch {
        return $null
    }
}

function Get-ProcessCommandLine {
    param([int]$ProcessId)
    try {
        if (-not $IsWindowsOs -and (Test-Path -LiteralPath "/proc/$ProcessId/cmdline")) {
            return ((Get-Content -LiteralPath "/proc/$ProcessId/cmdline" -Raw -ErrorAction Stop) -replace "`0", ' ')
        }
        if (Get-Command Get-CimInstance -ErrorAction SilentlyContinue) {
            $proc = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
            if ($null -ne $proc) {
                return [string]$proc.CommandLine
            }
        } elseif (Get-Command Get-WmiObject -ErrorAction SilentlyContinue) {
            $proc = Get-WmiObject -Class Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
            if ($null -ne $proc) {
                return [string]$proc.CommandLine
            }
        }
    } catch {
        return ''
    }
    return ''
}

function Test-IsOurStudioProcess {
    param([int]$ProcessId)
    $live = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    if ($null -eq $live) {
        return $false
    }
    $cmdLine = Get-ProcessCommandLine -ProcessId $ProcessId
    if ([string]::IsNullOrWhiteSpace($cmdLine)) {
        return $false
    }
    return ($cmdLine -like '*run_studio.py*')
}

function Stop-StudioInstance {
    $recordedPid = Get-RecordedPid
    if ($null -eq $recordedPid) {
        Write-Host "[Blueprint Studio] Not running (no PID file at $PidFile)."
        return $true
    }

    $live = Get-Process -Id $recordedPid -ErrorAction SilentlyContinue
    if ($null -eq $live) {
        Write-Host "[Blueprint Studio] Recorded PID $recordedPid is no longer running; removing stale PID file."
        Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
        return $true
    }

    $cmdLine = Get-ProcessCommandLine -ProcessId $recordedPid
    if ([string]::IsNullOrWhiteSpace($cmdLine) -or ($cmdLine -notlike '*run_studio.py*')) {
        Write-Warning "[Blueprint Studio] Refusing to stop PID ${recordedPid}: command line does not contain 'run_studio.py'. Never killing unrelated processes."
        Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
        return $false
    }

    Write-Host "[Blueprint Studio] Stopping Blueprint Studio (PID $recordedPid)..."
    Stop-Process -Id $recordedPid -ErrorAction Stop

    $deadline = (Get-Date).AddSeconds(10)
    while ((Get-Date) -lt $deadline) {
        if ($null -eq (Get-Process -Id $recordedPid -ErrorAction SilentlyContinue)) {
            break
        }
        Start-Sleep -Milliseconds 200
    }

    if ($null -ne (Get-Process -Id $recordedPid -ErrorAction SilentlyContinue)) {
        Write-Warning "[Blueprint Studio] Process $recordedPid did not exit gracefully; forcing termination."
        Stop-Process -Id $recordedPid -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 300
    }

    Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
    Write-Host "[Blueprint Studio] Stopped."
    return $true
}

function Show-StudioStatus {
    $recordedPid = Get-RecordedPid
    $pidAlive = $false
    $pidVerified = $false
    if ($null -ne $recordedPid) {
        $pidAlive = ($null -ne (Get-Process -Id $recordedPid -ErrorAction SilentlyContinue))
        if ($pidAlive) {
            $pidVerified = Test-IsOurStudioProcess -ProcessId $recordedPid
        }
    }
    $portOpen = Test-TcpPortOpen -TargetHost $HostName -TargetPort $Port
    $token = Get-StudioToken
    $healthy = Test-StudioHealth -Url $BaseUrl -Token $token

    Write-Host "Blueprint Studio Status"
    Write-Host "  Repo Root   : $RepoRoot"
    Write-Host "  Endpoint    : $BaseUrl"
    Write-Host "  PID File    : $PidFile"
    if ($null -ne $recordedPid) {
        Write-Host "  Recorded PID: $recordedPid (alive=$pidAlive, verified_run_studio=$pidVerified)"
    } else {
        Write-Host "  Recorded PID: none"
    }
    Write-Host "  Port Open   : $portOpen"
    Write-Host "  API Health  : $healthy"
    Write-Host "  Token File  : $TokenFile (present=$(Test-Path -LiteralPath $TokenFile))"
    Write-Host "  Logs        : $StdoutLog | $StderrLog"

    if ($healthy) {
        Write-Host "  State       : RUNNING (healthy)"
        return 0
    }
    if ($portOpen -and -not $healthy) {
        Write-Host "  State       : PORT CONFLICT (something else is listening on ${HostName}:${Port})"
        return 1
    }
    Write-Host "  State       : STOPPED"
    return 0
}

function Test-PythonCandidate {
    param(
        [string]$Exe,
        [string[]]$PrefixArgs
    )
    try {
        $allArgs = @()
        if ($null -ne $PrefixArgs) {
            $allArgs += $PrefixArgs
        }
        $allArgs += @('-c', 'import sys; print(sys.version_info[0]); print(sys.executable)')
        $out = & $Exe @allArgs 2>$null
        if ($LASTEXITCODE -ne 0 -or $null -eq $out) {
            return $null
        }
        $lines = @($out | ForEach-Object { $_.ToString().Trim() } | Where-Object { $_ -ne '' })
        if ($lines.Count -ge 2 -and [int]$lines[0] -ge 3) {
            return $lines[1]
        }
        return $null
    } catch {
        return $null
    }
}

function Resolve-BasePython {
    param([string]$Requested)

    if (-not [string]::IsNullOrWhiteSpace($Requested)) {
        $resolved = Test-PythonCandidate -Exe $Requested -PrefixArgs @()
        if ($null -eq $resolved) {
            throw "Requested -Python '$Requested' is not a valid Python 3 interpreter."
        }
        return $resolved
    }

    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($null -ne $pyLauncher) {
        $resolved = Test-PythonCandidate -Exe $pyLauncher.Source -PrefixArgs @('-3')
        if ($null -ne $resolved) {
            return $resolved
        }
    }

    foreach ($candidate in @('python', 'python3')) {
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
        if ($null -ne $cmd) {
            $resolved = Test-PythonCandidate -Exe $cmd.Source -PrefixArgs @()
            if ($null -ne $resolved) {
                return $resolved
            }
        }
    }

    throw "Python 3 was not found. Install Python 3.10+ from python.org or pass -Python <path-to-python.exe>."
}

function Ensure-VenvAndDependencies {
    $createdVenv = $false
    if (-not (Test-Path -LiteralPath $VenvPython)) {
        $basePy = Resolve-BasePython -Requested $Python
        Write-Host "[Blueprint Studio] Creating virtual environment at $VenvDir using $basePy..."
        & $basePy -m venv $VenvDir
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $VenvPython)) {
            throw "Failed to create virtual environment at $VenvDir."
        }
        $createdVenv = $true
    }

    $needsInstall = $createdVenv -or $Install.IsPresent -or (-not (Test-Path -LiteralPath $InstallStamp))
    if ($needsInstall) {
        if (-not (Test-Path -LiteralPath $RequirementsFile)) {
            throw "Requirements file not found: $RequirementsFile"
        }
        Write-Host "[Blueprint Studio] Installing Python dependencies from requirements.txt..."
        & $VenvPython -m pip install --upgrade pip
        & $VenvPython -m pip install -r $RequirementsFile
        if ($LASTEXITCODE -ne 0) {
            throw "pip install failed with exit code $LASTEXITCODE."
        }
        Set-Content -LiteralPath $InstallStamp -Value ((Get-Date).ToUniversalTime().ToString('o')) -Encoding UTF8
    }
}

# --- Command dispatch ---

if ($Status.IsPresent) {
    $code = Show-StudioStatus
    exit $code
}

if ($Stop.IsPresent) {
    $stopped = Stop-StudioInstance
    if ($stopped) {
        exit 0
    }
    exit 1
}

if ($Restart.IsPresent) {
    $stopped = Stop-StudioInstance
    if (-not $stopped) {
        exit 1
    }
}

# Check for existing healthy instance on the requested port
$existingToken = Get-StudioToken
if ((-not $Restart.IsPresent) -and (Test-StudioHealth -Url $BaseUrl -Token $existingToken)) {
    Write-Host "[Blueprint Studio] Reusing healthy Blueprint Studio instance at $BaseUrl."
    if (-not $NoBrowser.IsPresent) {
        Start-Process "${BaseUrl}/?token=${existingToken}"
    }
    exit 0
}

# Detect port conflict before starting
if (Test-TcpPortOpen -TargetHost $HostName -TargetPort $Port) {
    Write-Error ("[Blueprint Studio] Port conflict: ${HostName}:${Port} is already in use by another process that did not pass Blueprint Studio /api/health. " +
        "Stop that service or launch Blueprint Studio on another port with -Port <number>. Never killing unrelated processes.")
    exit 1
}

Ensure-VenvAndDependencies

if (-not (Test-Path -LiteralPath $RunStudioScript)) {
    Write-Error "Server entry point not found: $RunStudioScript"
    exit 1
}

if ($NoAirflow -or $WithAirflow) {
    $afVal = if ($NoAirflow) { 'false' } else { 'true' }
    $prevPyPath = $env:PYTHONPATH
    $env:PYTHONPATH = Join-Path $RepoRoot 'engine'
    try {
        & $VenvPython -m blueprint_studio.studio_config --workspace $WorkspaceDir --set-airflow $afVal | Out-Null
    } finally {
        $env:PYTHONPATH = $prevPyPath
    }
}

if ($InstallAirflowDocker) {
    $afDockerScript = Join-Path $RepoRoot 'scripts\Setup-AirflowDocker.ps1'
    if (-not (Test-Path -LiteralPath $afDockerScript)) {
        Write-Error "Optional Airflow Docker script not found: $afDockerScript"
        exit 1
    }
    & $afDockerScript
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}

Write-Host "[Blueprint Studio] Starting local server on $BaseUrl..."
$procArgs = @($RunStudioScript, '--host', $HostName, '--port', "$Port")
if ($NoAirflow) {
    $procArgs += '--no-airflow'
} elseif ($WithAirflow) {
    $procArgs += '--with-airflow'
}
$startParams = @{
    FilePath = $VenvPython
    ArgumentList = $procArgs
    WorkingDirectory = $RepoRoot
    RedirectStandardOutput = $StdoutLog
    RedirectStandardError = $StderrLog
    PassThru = $true
}
if ($IsWindowsOs) {
    $startParams['WindowStyle'] = 'Hidden'
}
$proc = Start-Process @startParams

Set-Content -LiteralPath $PidFile -Value "$($proc.Id)" -Encoding ASCII

$readyToken = $null
$deadline = (Get-Date).AddSeconds(30)
while ((Get-Date) -lt $deadline) {
    if ($proc.HasExited) {
        Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
        Write-Error "[Blueprint Studio] Server process exited prematurely (exit code $($proc.ExitCode)). Check logs: $StderrLog"
        if (Test-Path -LiteralPath $StderrLog) {
            Get-Content -LiteralPath $StderrLog -Tail 25 | ForEach-Object { Write-Host $_ }
        }
        exit 1
    }

    $candidateToken = Get-StudioToken
    if (Test-StudioHealth -Url $BaseUrl -Token $candidateToken) {
        $readyToken = $candidateToken
        break
    }
    Start-Sleep -Milliseconds 250
}

if ([string]::IsNullOrWhiteSpace($readyToken)) {
    Write-Error "[Blueprint Studio] Timed out waiting for $BaseUrl/api/health and $TokenFile. Check logs: $StdoutLog and $StderrLog"
    exit 1
}

Write-Host "[Blueprint Studio] Ready (PID $($proc.Id)) at $BaseUrl"
Write-Host "[Blueprint Studio] Token file : $TokenFile"
Write-Host "[Blueprint Studio] Logs       : $StdoutLog | $StderrLog"

if (-not $NoBrowser.IsPresent) {
    Start-Process "${BaseUrl}/?token=${readyToken}"
}
exit 0
