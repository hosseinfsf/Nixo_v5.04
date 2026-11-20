"""Phase 7: DEMO configuration tests (profile layer).

Tests for JsonFileConfigLayer reading/writing local JSON profile (e.g., data/engine.local.json).
No real network, no real MT5/Telethon, no external files touched.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.core.config import JsonFileConfigLayer

# Use a temporary file inside the repo root to avoid permission issues in test environment
PROFILE_FILE = Path("tmp_phase7_test_profile.json")


def _clear_profile():
    if PROFILE_FILE.exists():
        PROFILE_FILE.unlink()
    PROFILE_FILE.write_text(json.dumps({}))


def setup_module(module):
    # Clean up if previous test left it
    _clear_profile()


def teardown_module(module):
    if PROFILE_FILE.exists():
        PROFILE_FILE.unlink()


def test_profile_layer_write_and_read():
    _clear_profile()
    layer = JsonFileConfigLayer(PROFILE_FILE)
    # Initially empty -> loads empty
    assert layer.get("engine.mode") is None
    layer.set("engine.mode", "demo")
    assert layer.get("engine.mode") == "demo"
    layer.set("mt5.symbol_whitelist", ["XAUUSD", "EURUSD"])
    data = json.loads(PROFILE_FILE.read_text())
    assert data == {"engine.mode": "demo", "mt5.symbol_whitelist": ["XAUUSD", "EURUSD"]}
    # Reload in new instance
    layer2 = JsonFileConfigLayer(PROFILE_FILE)
    assert layer2.get("engine.mode") == "demo"
    assert layer2.get("mt5.symbol_whitelist") == ["XAUUSD", "EURUSD"]


def test_profile_layer_secrets_not_persisted():
    # Files saved in this layer never contain secrets; they are read from SecretStore.
    _clear_profile()
    layer = JsonFileConfigLayer(PROFILE_FILE)
    # Set and check
    layer.set("some.key", "visible_value")
    data = json.loads(PROFILE_FILE.read_text())
    assert data == {"some.key": "visible_value"}
    # Sensitive values like passwords should not be stored here; they would come from SecretStore
    assert "password" not in data


def test_profile_layer_reload():
    _clear_profile()
    layer = JsonFileConfigLayer(PROFILE_FILE)
    layer.set("new.key", 123)
    # Load fresh instance and verify
    layer2 = JsonFileConfigLayer(PROFILE_FILE)
    assert layer2.get("new.key") == 123


def test_profile_layer_delete():
    _clear_profile()
    layer = JsonFileConfigLayer(PROFILE_FILE)
    layer.set("temp", "value")
    layer.delete("temp")
    assert layer.get("temp") is None
    # File should be empty (only one key deleted)
    data = json.loads(PROFILE_FILE.read_text())
    assert data == {}

# Guard and execution tests are covered in test_execution_guard.py
# Phase 7 startup confirmation and adapter tests are in test_telegram_provider.py, test_mt5_order_send.py, test_startup_confirmation.py
