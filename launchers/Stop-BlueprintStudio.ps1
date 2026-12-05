<#
.SYNOPSIS
    Stop the local Blueprint Studio server started by Start-BlueprintStudio.ps1.
.DESCRIPTION
    Compatible with Windows PowerShell 5.1+ and PowerShell 7+ without external modules.
    Delegates to Start-BlueprintStudio.ps1 -Stop so only the verified run_studio.py
    process recorded in workspace/blueprint-studio.pid is stopped.
#>
[CmdletBinding()]
param(
    [int]$Port = 8050,
    [string]$HostName = '127.0.0.1'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$StartScript = Join-Path $PSScriptRoot 'Start-BlueprintStudio.ps1'
if (-not (Test-Path -LiteralPath $StartScript)) {
    Write-Error "Launcher script not found: $StartScript"
    exit 1
}

& $StartScript -Stop -Port $Port -HostName $HostName
exit $LASTEXITCODE
