<#
.SYNOPSIS
Local, idempotent installer helpers for Nixo (DRY-RUN safe product setup).
No downloads, no bundling, no admin required, no trading/MT5/Telethon actions.

Actions:
  - Ensure .venv exists (optional) and show dependency hints
  - Create Desktop shortcuts (Control Center, Engine API read-only) - current user
  - Optional: enable user autostart for Control Center (reversible)

Uninstall/revert via installer\uninstall_local.ps1
#>
[CmdletBinding()]
param(
  [switch]$CreateShortcuts = $true,
  [switch]$EnableAutostart,
  [switch]$SkipVenvCheck
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Desktop = [Environment]::GetFolderPath('Desktop')
$Wsh = New-Object -ComObject WScript.Shell

function New-ShortcutSafe([string]$Path, [string]$Target, [string]$Arguments, [string]$WorkDir, [string]$Desc) {
  $sc = $Wsh.CreateShortcut($Path)
  $sc.TargetPath = $Target
  $sc.Arguments = $Arguments
  $sc.WorkingDirectory = $WorkDir
  $sc.Description = $Desc
  $sc.Save()
  Write-Host "Shortcut: $Path"
}

Write-Host "Nixo local installer (idempotent, reversible). Root: $Root"

if (-not $SkipVenvCheck) {
  $venvPy = Join-Path $Root '.venv\Scripts\python.exe'
  if (-not (Test-Path $venvPy)) {
    Write-Warning ".venv not found at $venvPy. Create with: python -m venv .venv ; .venv\Scripts\pip install -r bridge/requirements.txt (as applicable). No downloads performed."
  } else {
    Write-Host ".venv present: $venvPy"
  }
}

if ($CreateShortcuts) {
  $ccBat = Join-Path $Root 'run_control_center.bat'
  $engBat = Join-Path $Root 'run_engine_api.bat'
  if (Test-Path $ccBat) {
    New-ShortcutSafe -Path (Join-Path $Desktop 'Nixo Control Center.lnk') -Target 'cmd.exe' -Arguments "/c `"$ccBat`"" -WorkDir $Root -Desc 'Nixo Control Center (DRY-RUN safe UI)'
  } else { Write-Warning "Missing $ccBat" }
  if (Test-Path $engBat) {
    New-ShortcutSafe -Path (Join-Path $Desktop 'Nixo Engine API (DRY-RUN).lnk') -Target 'cmd.exe' -Arguments "/c `"$engBat`"" -WorkDir $Root -Desc 'Nixo Engine read-only API/UI (localhost, DRY-RUN, no order_send)'
  } else { Write-Warning "Missing $engBat" }
}

if ($EnableAutostart) {
  $venvPy = Join-Path $Root '.venv\Scripts\python.exe'
  if (Test-Path $venvPy) {
    & $venvPy -c "import sys; sys.path.insert(0,r'$Root'); import engine.autostart as a; ok,msg=a.enable(root=r'$Root'); print(msg); raise SystemExit(0 if ok else 1)"
    if ($LASTEXITCODE -ne 0) { Write-Warning "Autostart enable failed (non-fatal)." }
  } else {
    Write-Warning "Cannot enable autostart: .venv python not found."
  }
}

Write-Host "Done. Reversible via installer\uninstall_local.ps1. No order_send, no MT5/Telethon/trading actions."
