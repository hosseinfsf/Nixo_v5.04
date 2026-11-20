"""Windows user-level autostart management (reversible, no admin).
Manages HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run entry.
DRY-RUN safe: controls UI launch only, no trading actions, no engine auto-orders.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional, Tuple

APP_NAME = "NixoControlCenter"
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _is_windows() -> bool:
    return os.name == "nt"


def default_target_command(root: Optional[Path] = None) -> str:
    """Return default command to launch Control Center (user-level)."""
    base = Path(root) if root else Path(__file__).resolve().parents[2]
    bat = base / "run_control_center.bat"
    if bat.exists():
        # Use cmd /c with quoted path for spaces
        return f'cmd.exe /c "{bat}"'
    py = base / ".venv" / "Scripts" / "pythonw.exe"
    if not py.exists():
        py = base / ".venv" / "Scripts" / "python.exe"
    if not py.exists():
        py = Path(sys.executable)
    script = base / "control_center" / "nixo_control_center.py"
    return f'"{py}" "{script}"'


def get_status(app_name: str = APP_NAME) -> dict:
    """Return autostart status. Never raises for missing key/value."""
    if not _is_windows():
        return {"supported": False, "enabled": False, "app_name": app_name, "command": None, "reason": "not_windows"}
    try:
        import winreg  # type: ignore
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_READ) as k:
            try:
                val, _ = winreg.QueryValueEx(k, app_name)
                cmd = str(val) if val is not None else None
                return {"supported": True, "enabled": bool(cmd), "app_name": app_name, "command": cmd}
            except FileNotFoundError:
                return {"supported": True, "enabled": False, "app_name": app_name, "command": None}
    except Exception as exc:
        return {"supported": True, "enabled": False, "app_name": app_name, "command": None, "error": str(exc)}


def enable(command: Optional[str] = None, app_name: str = APP_NAME, root: Optional[Path] = None) -> Tuple[bool, str]:
    """Enable user-level autostart. Reversible via disable(). No admin required."""
    if not _is_windows():
        return False, "Autostart is only supported on Windows."
    cmd = command or default_target_command(root)
    try:
        import winreg  # type: ignore
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, app_name, 0, winreg.REG_SZ, cmd)
        return True, f"Autostart enabled for {app_name}."
    except Exception as exc:
        return False, f"Failed to enable autostart: {exc}"


def disable(app_name: str = APP_NAME) -> Tuple[bool, str]:
    """Disable/remove user-level autostart entry. Safe if missing."""
    if not _is_windows():
        return False, "Autostart is only supported on Windows."
    try:
        import winreg  # type: ignore
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            try:
                winreg.DeleteValue(k, app_name)
            except FileNotFoundError:
                pass
        return True, f"Autostart disabled for {app_name}."
    except Exception as exc:
        return False, f"Failed to disable autostart: {exc}"
