"""Tests for user-level autostart helper (mocked registry, no real system changes)."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import engine.autostart as autostart


def test_default_target_command_prefers_run_bat(tmp_path):
    bat = tmp_path / "run_control_center.bat"
    bat.write_text("@echo off\n", encoding="utf-8")
    cmd = autostart.default_target_command(tmp_path)
    assert "run_control_center.bat" in cmd
    assert cmd.lower().startswith("cmd.exe")


def test_get_status_non_windows():
    with mock.patch.object(autostart, "_is_windows", return_value=False):
        st = autostart.get_status("NixoControlCenter")
    assert st["supported"] is False
    assert st["enabled"] is False


def test_enable_disable_roundtrip_via_mocked_winreg(tmp_path):
    store = {}

    class FakeKey:
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def OpenKey(root, subkey, reserved, access):
        return FakeKey()

    def QueryValueEx(k, name):
        if name in store:
            return store[name], 1
        raise FileNotFoundError()

    def SetValueEx(k, name, reserved, typ, value):
        store[name] = value

    def DeleteValue(k, name):
        if name in store:
            del store[name]
        else:
            raise FileNotFoundError()

    fake = SimpleNamespace(
        HKEY_CURRENT_USER=object(),
        KEY_READ=1, KEY_SET_VALUE=2, REG_SZ=1,
        OpenKey=OpenKey, QueryValueEx=QueryValueEx,
        SetValueEx=SetValueEx, DeleteValue=DeleteValue,
    )
    bat = tmp_path / "run_control_center.bat"; bat.write_text("x", encoding="utf-8")

    with mock.patch.object(autostart, "_is_windows", return_value=True), \
         mock.patch.dict(sys.modules, {"winreg": fake}):
        ok, msg = autostart.enable(root=tmp_path, app_name="NixoControlCenter")
        assert ok is True
        st = autostart.get_status("NixoControlCenter")
        assert st["supported"] is True and st["enabled"] is True
        assert "run_control_center.bat" in (st.get("command") or "")

        ok2, _ = autostart.disable("NixoControlCenter")
        assert ok2 is True
        st2 = autostart.get_status("NixoControlCenter")
        assert st2["enabled"] is False
        # disable again is safe/reversible idempotent
        ok3, _ = autostart.disable("NixoControlCenter")
        assert ok3 is True
