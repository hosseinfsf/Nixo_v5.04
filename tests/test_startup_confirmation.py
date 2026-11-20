"""Phase 7 startup confirmation and safe degradation tests.

Offline mocks for startup confirmation dialog, profile loading, and status reporting.
"""
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.main import NixoEngine
from engine.core.config import DictConfigLayer, JsonFileConfigLayer
from engine.core.errors import NixoError


# Helper to simulate local JSON profile
def test_profile_layer_read_write(tmp_path):
    p = tmp_path / "engine.local.json"
    layer = JsonFileConfigLayer(p)
    layer.set("engine.mode", "demo")
    assert layer.get("engine.mode") == "demo"
    layer.set("mt5.enabled", True)
    assert layer.get("mt5.enabled") is True
    # Ensure other fields default
    layer.set("mt5.symbol_whitelist", ["XAUUSD"])
    layer.set("telegram.enabled", False)


def test_startup_confirmation_simulation():
    # Simulate the control center prompt: a DEMO profile should require confirmation.
    # We'll instantiate NixoEngine with a dummy data_dir and mock profile layer.
    import tempfile
    import os

    data_dir = Path(tempfile.mkdtemp())
    # Write a DEMO profile
    profile_path = data_dir / "engine.local.json"
    profile_path.write_text('{"engine.mode": "demo", "engine.allow_demo_orders": true, "mt5.enabled": true, "mt5.symbol_whitelist": ["XAUUSD"], "telegram.enabled": false, "engine.signal_processing_enabled": false}')
    # Instantiate engine
    engine = NixoEngine(data_dir, profile_path=str(profile_path))
    # Mode should be from profile
    assert engine.requested_mode == "demo"
    # Startup without confirmation should block (effective_mode = dry_run, blocked)
    import asyncio
    async def start_no_confirm():
        await engine.start(confirmed=False, real_confirmed=False)
    asyncio.run(start_no_confirm())
    assert engine.startup.get("blocked") == "explicit startup confirmation required; running read-only"
    assert engine.execution_mode == "dry_run"
    # With confirmation, should become DEMO
    async def start_confirmed():
        await engine.stop()  # clean up before restart
        await engine.start(confirmed=True, real_confirmed=False)
    asyncio.run(start_confirmed())
    assert engine.execution_mode == "demo"
    # order_send_enabled should be true because allow_demo_orders true, mt5.enabled true
    assert engine.startup.get("order_send_enabled") is True
    # Cleanup
    import shutil
    shutil.rmtree(data_dir)


def test_startup_real_requires_explicit_real_confirmation():
    data_dir = Path(tempfile.mkdtemp())
    profile_path = data_dir / "engine.local.json"
    profile_path.write_text('{"engine.mode": "real", "engine.allow_real_orders": true, "mt5.enabled": true, "mt5.symbol_whitelist": ["XAUUSD"], "telegram.enabled": false, "engine.signal_processing_enabled": false}')
    engine = NixoEngine(data_dir, profile_path=str(profile_path))
    # REAL without real_confirmed should be blocked
    import asyncio
    async def start_no_real_confirmed():
        await engine.start(confirmed=True, real_confirmed=False)
    asyncio.run(start_no_real_confirmed())
    assert engine.startup.get("blocked") == "REAL execution not authorized (needs allow_real_orders + explicit real confirmation)"
    assert engine.execution_mode == "dry_run"
    # With real_confirmed, proceed to REAL
    async def start_real_confirmed():
        await engine.stop()
        await engine.start(confirmed=True, real_confirmed=True)
    asyncio.run(start_real_confirmed())
    assert engine.execution_mode == "real"
    assert engine.startup.get("order_send_enabled") is True
    # Cleanup
    import shutil
    shutil.rmtree(data_dir)


def test_startup_profile_defaults_to_dry_run_when_mode_unknown():
    data_dir = Path(tempfile.mkdtemp())
    profile_path = data_dir / "engine.local.json"
    profile_path.write_text('{"engine.mode": "unknown_mode"}')
    engine = NixoEngine(data_dir, profile_path=str(profile_path))
    import asyncio
    async def start():
        await engine.start(confirmed=False, real_confirmed=False)
    asyncio.run(start())
    assert engine.startup.get("blocked") == "unknown mode 'unknown_mode'; falling back to dry_run"
    assert engine.execution_mode == "dry_run"
    shutil.rmtree(data_dir)


def test_startup_confirmation_with_real_blocked_by_missing_allow_real_orders():
    data_dir = Path(tempfile.mkdtemp())
    profile_path = data_dir / "engine.local.json"
    profile_path.write_text('{"engine.mode": "real", "engine.allow_real_orders": false, "mt5.enabled": true}')
    engine = NixoEngine(data_dir, profile_path=str(profile_path))
    import asyncio
    async def start():
        await engine.start(confirmed=True, real_confirmed=False)
    asyncio.run(start())
    # Should be blocked because allow_real_orders false, even with confirmed start
    assert engine.startup.get("blocked") == "REAL execution not authorized (needs allow_real_orders + explicit real confirmation)"
    assert engine.execution_mode == "dry_run"
    shutil.rmtree(data_dir)


def test_engine_status_includes_phase7_fields():
    data_dir = Path(tempfile.mkdtemp())
    profile_path = data_dir / "engine.local.json"
    profile_path.write_text('{"engine.mode": "demo", "engine.allow_demo_orders": true, "mt5.enabled": true, "mt5.symbol_whitelist": ["XAUUSD"], "telegram.enabled": false}')
    engine = NixoEngine(data_dir, profile_path=str(profile_path))
    import asyncio
    async def start():
        await engine.start(confirmed=True, real_confirmed=False)
    asyncio.run(start())
    status = engine.health()
    assert "engine" in status
    assert "mode" in status
    assert "effective_mode" in status
    assert "adapter" in status
    # fields added in Phase 7 status reporting
    assert "components" in status
    assert "startup" in status
    assert status["components"]["mt5"] == "ENABLED"
    assert status["components"]["telegram"] == "configured"  # provider not configured, so fallback
    assert status["components"]["signal_processing"] == "OFF"
    # Cleanup
    shutil.rmtree(data_dir)
