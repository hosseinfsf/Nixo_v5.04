"""UI-related checks for AI Center panel in Control Center (static, no GUI runtime).
Ensures suggest-only, no-network/no-trading messaging and use of existing local API endpoints only.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CC = ROOT / "control_center" / "nixo_control_center.py"


def _src() -> str:
    return CC.read_text(encoding="utf-8", errors="ignore")


def _ai_block() -> str:
    s = _src()
    a = s.split("AI Center (suggest-only, local API)", 1)[1]
    return a.split("Autostart (user-level, reversible)", 1)[0]


def test_ai_center_panel_present_in_control_center():
    s = _src()
    assert "AI CENTER (SUGGEST-ONLY, LOCAL/READ-ONLY)" in s
    assert "REFRESH AI STATUS/HISTORY" in s
    assert "GENERATE LOCAL SUGGESTION" in s
    assert "Suggestion (local, not executed)" in s
    assert "AI Calls History (ai_calls, read-only)" in s
    assert "def refresh_ai_center" in s
    assert "def generate_ai_suggestion" in s


def test_ai_center_ui_uses_only_existing_allowed_api_endpoints():
    s = _src()
    assert "/api/v1/ai/status" in s
    assert "/api/v1/ai/suggest" in s
    assert "/api/v1/ai/calls" in s
    # AI block must not call trading/execution endpoints or attempt to send orders
    block = _ai_block()
    assert "/api/v1/orders" not in block
    assert "/api/v1/trade" not in block
    assert "mt5.order_send" not in block.lower()
    assert "order_send(" not in block.lower()
    # payload sent to AI endpoints must not include trading/order instructions
    assert '"action"' not in block.lower().split('/api/v1/ai/suggest', 1)[-1].split('def generate_ai_suggestion', 1)[0]
    # UI may display safety flags (e.g. order_send=False) from status; no order execution path
    assert "send_order" not in block.lower() and "place_order" not in block.lower()


def test_ai_center_ui_shows_safety_and_default_disabled_messaging():
    s = _src().lower()
    assert "suggest-only" in s
    assert "disabled by default" in s
    assert "no real llm or network calls" in s or "no network/llm calls" in s
    assert "no mt5/telethon" in s
    assert "no trading/orders executed" in s or "no trading/orders" in s
    assert "api token (in-memory only)" in s or "in-memory only" in s
