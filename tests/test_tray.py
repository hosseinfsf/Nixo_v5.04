"""Tests for tray helper (no GUI side effects, safe on non-Windows/mocked)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import engine.tray as tray


def test_tray_available_flag_matches_platform():
    t = tray.TrayIcon()
    # available is Windows-only by design
    assert t.available == (sys.platform.startswith("win"))


def test_tray_set_callbacks_and_tooltip_no_crash():
    t = tray.TrayIcon("Nixo")
    called = {"x": 0}
    t.set_callbacks(on_show=lambda: called.__setitem__("x", 1))
    t.update_tooltip("Nixo DRY-RUN")
    # start/stop should be safe no-op or best-effort; avoid hanging in CI-less env
    if not t.available:
        assert t.start() in (False, True)
    t.stop()


def test_tray_start_graceful_failure_does_not_raise(monkeypatch):
    # force unavailable path behavior
    monkeypatch.setattr(tray.os, "name", "posix", raising=False)
    t = tray.TrayIcon()
    assert t.available is False
    assert t.start() in (False, None)
    t.stop()
