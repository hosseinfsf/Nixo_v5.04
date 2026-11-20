"""Tests for local installer artifacts (idempotent/reversible, DRY-RUN safe)."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="ignore")


def test_installer_files_exist():
    inst = ROOT / "installer"
    assert (inst / "install_local.ps1").exists()
    assert (inst / "uninstall_local.ps1").exists()
    assert (inst / "install_local.bat").exists()
    assert (inst / "uninstall_local.bat").exists()
    assert (inst / "README.md").exists()


def test_installer_scripts_are_reversible_and_safe():
    inst = ROOT / "installer"
    install = _read(inst / "install_local.ps1")
    uninstall = _read(inst / "uninstall_local.ps1")
    readme = _read(inst / "README.md")
    # reversible / idempotent markers
    assert "idempotent" in install.lower()
    assert "reversible" in install.lower() or "uninstall" in install.lower()
    assert "uninstall_local.ps1" in install
    assert "Remove-Item" in uninstall or "disable" in uninstall.lower()
    assert "data/" in uninstall or "preserved" in uninstall.lower()
    assert "Does not delete project files" in uninstall or "preserved" in uninstall
    # safety markers
    for text in (install + uninstall + readme).lower():
        pass
    blob = (install + uninstall + readme).lower()
    assert "order_send" in blob
    assert "dry-run" in blob or "dry_run" in blob
    assert "no real mt5" in blob or "no mt5" in blob
    assert "no trading" in blob or "no orders" in blob
    assert "no admin" in blob
    assert "no downloads" in blob or "no download" in blob
    # shortcuts and autostart hooks mentioned
    assert "shortcut" in install.lower()
    assert "autostart" in install.lower()
    assert "hkcu" in (install + uninstall).lower() or "nixocontrolcenter" in (install + uninstall).lower()


def test_batch_wrappers_call_powershell_scripts():
    inst = ROOT / "installer"
    assert "install_local.ps1" in _read(inst / "install_local.bat")
    assert "uninstall_local.ps1" in _read(inst / "uninstall_local.bat")
    assert "ExecutionPolicy Bypass" in _read(inst / "install_local.bat")
