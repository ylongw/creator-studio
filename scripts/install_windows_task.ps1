<#
.SYNOPSIS
  Install Creator Studio Review Server as a background Windows Scheduled Task (auto-starts at boot, no desktop login required)
  and optionally restrict Windows Firewall port 8765 to a trusted reverse-proxy / LAN subnet.

.EXAMPLE
  .\scripts\install_windows_task.ps1 -PythonExe "C:\ContentCreator\.venv\Scripts\python.exe" -ConfigPath "C:\ContentCreator\review.config.json" -AllowedRemoteIPs @("192.0.2.1")
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$PythonExe,

    [Parameter(Mandatory = $true)]
    [string]$ConfigPath,

    [string]$TaskName = "Creator-Review-Server",
    [int]$Port = 8765,
    [string[]]$AllowedRemoteIPs = @(),
    [string]$LogFile = ""
)

$ErrorActionPreference = "Stop"
$RepoDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$ServerScript = Join-Path $RepoDir "review_server.py"
$WrapperScript = Join-Path (Split-Path $ConfigPath -Parent) "start-review-server.ps1"

if (-not $LogFile) {
    $LogFile = Join-Path (Split-Path $ConfigPath -Parent) "review-server.log"
}

$WrapperBody = @"
`$env:PYTHONUNBUFFERED = "1"
Set-Location "$RepoDir"
& "$PythonExe" "$ServerScript" --config "$ConfigPath" *>> "$LogFile"
"@
Set-Content -Path $WrapperScript -Value $WrapperBody -Encoding UTF8

$Action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$WrapperScript`""
$Trigger = New-ScheduledTaskTrigger -AtStartup
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit (New-TimeSpan -Days 0)
$Principal = New-ScheduledTaskPrincipal -UserId "NT AUTHORITY\SYSTEM" -LogonType ServiceAccount -RunLevel Highest

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Principal $Principal -Force | Out-Null

if ($AllowedRemoteIPs.Count -gt 0) {
    $RuleName = "Creator-Review-Server-In"
    Get-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule `
        -DisplayName $RuleName `
        -Direction Inbound `
        -Protocol TCP `
        -LocalPort $Port `
        -RemoteAddress $AllowedRemoteIPs `
        -Action Allow `
        -Profile Private,Domain | Out-Null
    Write-Output "Firewall rule '$RuleName' updated for TCP:$Port from $($AllowedRemoteIPs -join ', ')"
}

Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 2
$State = (Get-ScheduledTask -TaskName $TaskName).State
Write-Output "Task '$TaskName' installed & started (State=$State). Log: $LogFile"
