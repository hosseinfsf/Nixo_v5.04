# Nixo Local Installer (Phase 6)

Local, **idempotent and reversible** setup helpers. No binary bundling, no downloads, no admin required.
Safe defaults preserved: **DRY-RUN**, **order_send disabled**, no real MT5/Telethon/trading actions.

## Install (current user)

From project root (PowerShell):

```powershell
powershell -ExecutionPolicy Bypass -File .\installer\install_local.ps1
```

Options:
- `-CreateShortcuts:$false` — skip Desktop shortcuts
- `-EnableAutostart` — enable user-level autostart for Control Center (reversible, HKCU Run)
- `-SkipVenvCheck` — skip `.venv` presence check

Creates Desktop shortcuts (if present): **Nixo Control Center**, **Nixo Engine API (DRY-RUN)**.

## Uninstall / Revert

```powershell
powershell -ExecutionPolicy Bypass -File .\installer\uninstall_local.ps1
```

- Removes installer-created Desktop shortcuts
- Disables user autostart entry (unless `-KeepAutostart`)
- **Does not** delete project files, `data/`, user configs, bridge state, or any trading/EA files

## Notes
- Ensure `.venv` exists and dependencies are installed for full functionality (`run_control_center.bat`, `run_engine_api.bat`).
- Autostart can also be toggled from Control Center (Engine panel) or via `engine.autostart` (`enable`/`disable`).
- No network downloads, no system-wide/admin changes, no MT5/Telethon connectivity, no orders.
