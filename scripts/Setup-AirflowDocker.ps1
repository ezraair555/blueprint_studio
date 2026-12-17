<#
.SYNOPSIS
    Optional local Dockerized Apache Airflow setup for Blueprint Studio on Windows.
.DESCRIPTION
    Apache Airflow does not run natively on Windows (POSIX-only). This optional
    helper builds and runs the bundled airflow/Dockerfile container via Docker
    Desktop (bound to 127.0.0.1:8080) with DAGs stored in $env:USERPROFILE\airflow.

    Blueprint Studio does NOT require this script. Run it only if you want a local
    Airflow instance on Windows, or pass -InstallAirflowDocker to
    launchers\Start-BlueprintStudio.ps1.

    Compatible with Windows PowerShell 5.1+ and PowerShell 7+ with no external modules.
#>

param(
    [string]$AirflowHome = '',
    [string]$ContainerName = 'airflow-standalone',
    [string]$ImageName = 'blueprint-airflow:2.10.5',
    [int]$Port = 8080,
    [switch]$Stop,
    [switch]$Status
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$AirflowBuildDir = Join-Path $RepoRoot 'airflow'
$Dockerfile = Join-Path $AirflowBuildDir 'Dockerfile'

if ([string]::IsNullOrWhiteSpace($AirflowHome)) {
    $homeRoot = if (-not [string]::IsNullOrWhiteSpace($env:USERPROFILE)) { $env:USERPROFILE } else { $HOME }
    $AirflowHome = Join-Path $homeRoot 'airflow'
}
$PasswordFile = Join-Path $AirflowHome '.admin_password'
$DagsDir = Join-Path $AirflowHome 'dags'

function Require-Docker {
    $dockerCmd = Get-Command docker -ErrorAction SilentlyContinue
    if (-not $dockerCmd) {
        Write-Error ("[Blueprint Studio] Docker Desktop is not installed or 'docker' is not on PATH. " +
            "Local Airflow on Windows requires Docker Desktop (or WSL2). " +
            "Blueprint Studio itself works without Airflow — run Start-BlueprintStudio.ps1 -NoAirflow to opt out, " +
            "or connect to a remote Airflow server via workspace\airflow_profiles.json.")
        exit 1
    }
    $null = & docker info 2>&1
    if ($LASTEXITCODE -ne 0) {
        Write-Error ("[Blueprint Studio] Docker daemon is not running. Start Docker Desktop and re-run this script, " +
            "or opt out with Start-BlueprintStudio.ps1 -NoAirflow.")
        exit 1
    }
}

function New-RandomPassword {
    $bytes = New-Object byte[] 18
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    } finally {
        $rng.Dispose()
    }
    return ([Convert]::ToBase64String($bytes) -replace '\+', '-' -replace '/', '_' -replace '=', '')
}

function Get-ContainerState {
    $running = & docker ps --format '{{.Names}}' 2>$null
    if ($running -and ($running -contains $ContainerName)) { return 'running' }
    $all = & docker ps -a --format '{{.Names}}' 2>$null
    if ($all -and ($all -contains $ContainerName)) { return 'stopped' }
    return 'absent'
}

Require-Docker

if ($Status) {
    $state = Get-ContainerState
    Write-Host "[Blueprint Studio] Airflow container '$ContainerName': $state"
    Write-Host "  UI/API : http://127.0.0.1:$Port"
    Write-Host "  DAGs   : $DagsDir"
    Write-Host "  Pass   : $PasswordFile"
    exit 0
}

if ($Stop) {
    $state = Get-ContainerState
    if ($state -eq 'running') {
        Write-Host "[Blueprint Studio] Stopping Airflow container '$ContainerName'..."
        & docker stop $ContainerName | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Error "Failed to stop container '$ContainerName'."
            exit 1
        }
        Write-Host "[Blueprint Studio] Stopped '$ContainerName'."
    } else {
        Write-Host "[Blueprint Studio] Container '$ContainerName' is not running (state: $state)."
    }
    exit 0
}

$state = Get-ContainerState
if ($state -eq 'running') {
    Write-Host "[Blueprint Studio] Airflow container '$ContainerName' is already running on http://127.0.0.1:$Port"
    exit 0
}

if (-not (Test-Path -LiteralPath $Dockerfile)) {
    Write-Error "[Blueprint Studio] Missing Airflow Dockerfile: $Dockerfile"
    exit 1
}

foreach ($sub in @('', 'dags', 'logs', 'plugins', 'config')) {
    $dir = if ($sub) { Join-Path $AirflowHome $sub } else { $AirflowHome }
    if (-not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
}

if (-not (Test-Path -LiteralPath $PasswordFile)) {
    $genPass = New-RandomPassword
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($PasswordFile, $genPass + "`n", $utf8NoBom)
    if ($env:OS -eq 'Windows_NT' -and $env:USERNAME) {
        try {
            & icacls $PasswordFile /inheritance:r /grant:r "${env:USERNAME}:(R,W)" 2>$null | Out-Null
        } catch { }
    }
}
$AdminPass = (Get-Content -LiteralPath $PasswordFile -Raw).Trim()

Write-Host "[Blueprint Studio] Building optional Airflow image ($ImageName)..."
& docker build -t $ImageName -f $Dockerfile $AirflowBuildDir
if ($LASTEXITCODE -ne 0) {
    Write-Error "[Blueprint Studio] docker build failed with exit code $LASTEXITCODE."
    exit 1
}

if ($state -eq 'stopped') {
    Write-Host "[Blueprint Studio] Starting existing Airflow container '$ContainerName'..."
    & docker start $ContainerName | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Write-Error "[Blueprint Studio] docker start failed with exit code $LASTEXITCODE."
        exit 1
    }
} else {
    Write-Host "[Blueprint Studio] Starting local Airflow container '$ContainerName' on http://127.0.0.1:$Port ..."
    $mountSpec = "${AirflowHome}:/opt/airflow"
    & docker run -d `
        --name $ContainerName `
        --restart unless-stopped `
        -p "127.0.0.1:${Port}:8080" `
        -v $mountSpec `
        -e 'AIRFLOW__CORE__LOAD_EXAMPLES=False' `
        -e 'AIRFLOW__API__AUTH_BACKENDS=airflow.api.auth.backend.basic_auth,airflow.api.auth.backend.session' `
        -e '_AIRFLOW_WWW_USER_USERNAME=admin' `
        -e "_AIRFLOW_WWW_USER_PASSWORD=$AdminPass" `
        $ImageName `
        standalone | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Write-Error "[Blueprint Studio] docker run failed with exit code $LASTEXITCODE."
        exit 1
    }
}

Write-Host "[Blueprint Studio] Local Airflow ready:"
Write-Host "  UI/API : http://127.0.0.1:$Port"
Write-Host "  User   : admin"
Write-Host "  Pass   : $PasswordFile"
Write-Host "  DAGs   : $DagsDir"
