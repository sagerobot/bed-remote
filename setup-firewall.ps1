# Bed Remote firewall setup. Run once, as administrator:
#   Right-click this file > "Run with PowerShell" won't elevate, so instead open
#   PowerShell as administrator and run:  .\setup-firewall.ps1
# To undo:  .\setup-firewall.ps1 -Remove
param([switch]$Remove)

#Requires -RunAsAdministrator
$ErrorActionPreference = 'Stop'
$RuleName = 'Bed Remote'
$Port = 8765
$ConfigFile = Join-Path $PSScriptRoot 'config.json'
if (Test-Path $ConfigFile) {
    $cfg = Get-Content $ConfigFile -Raw | ConvertFrom-Json
    if ($cfg.port) { $Port = [int]$cfg.port }
}

Get-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule

if ($Remove) {
    Write-Host "Removed the '$RuleName' firewall rule."
    return
}

# The remote is only allowed on Private networks, so the home network must be Private.
$public = Get-NetConnectionProfile | Where-Object NetworkCategory -eq 'Public'
foreach ($p in $public) {
    $answer = Read-Host "Network '$($p.Name)' ($($p.InterfaceAlias)) is set to Public. Is this your home network? Set it to Private? (y/n)"
    if ($answer -match '^[yY]') {
        Set-NetConnectionProfile -InterfaceIndex $p.InterfaceIndex -NetworkCategory Private
        Write-Host "  '$($p.Name)' is now Private."
    } else {
        Write-Host "  Left '$($p.Name)' as Public. The remote won't be reachable over it."
    }
}

New-NetFirewallRule -DisplayName $RuleName -Description 'Phone remote for YouTube (remote.py). Home networks only.' `
    -Direction Inbound -Protocol TCP -LocalPort $Port -Action Allow -Profile Private | Out-Null

Write-Host ""
Write-Host "Done. Port $Port is open on Private (home) networks only."
Write-Host "If Windows later asks whether Python may use networks, tick only 'Private' and click Allow."
