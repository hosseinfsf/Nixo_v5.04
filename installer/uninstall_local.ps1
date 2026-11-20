<#
.SYNOPSIS
Reversible uninstall/cleanup for local Nixo installer artifacts.
Removes Desktop shortcuts created by install_local.ps1 and disables user autostart entry.
No admin required. Does not delete project files, user data, or data/ folder.
#>
[CmdletBinding()]
param(
  [switch]$KeepAutostart
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Desktop = [Environment]::GetFolderPath('Desktop')

$shortcuts = @(
  (Join-Path $Desktop 'Nixo Control Center.lnk'),
  (Join-Path $Desktop 'Nixo Engine API (DRY-RUN).lnk')
)
foreach ($s in $shortcuts) {
  if (Test-Path $s) { Remove-Item -Force $s; Write-Host "Removed shortcut: $s" } else { Write-Host "Shortcut not present: $s" }
}

if (-not $KeepAutostart) {
  $venvPy = Join-Path $Root '.venv\Scripts\python.exe'
  if (Test-Path $venvPy) {
    & $venvPy -c "import sys; sys.path.insert(0,r'$Root'); import engine.autostart as a; ok,msg=a.disable(); print(msg)"
  } else {
    # fallback: remove HKCU Run value directly
    $reg = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
    try {
      if (Get-ItemProperty -Path $reg -Name 'NixoControlCenter' -ErrorAction SilentlyContinue) {
        Remove-ItemProperty -Path $reg -Name 'NixoControlCenter' -ErrorAction SilentlyContinue
        Write-Host "Autostart entry removed (registry fallback)."
      } else { Write-Host "Autostart entry not present." }
    } catch { Write-Warning "Could not modify autostart: $_" }
  }
}

Write-Host "Uninstall complete (local artifacts removed). Project files and data/ preserved."
