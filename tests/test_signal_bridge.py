"""Tests for Nixo Signal Bridge parsers (signal_bridge.py)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridge.signal_bridge import (  # noqa: E402
    ParsedSignal,
    norm_num,
    parse_signal,
    parse_update,
    symbol_from_text,
)


def _source(symbols=None, assume_single=False):
    return {
        "id": "test",
        "allowed_symbols": symbols or ["XAUUSD"],
        "assume_single_symbol": assume_single,
    }


def _source_gold():
    return {
        "id": "gold_alias",
        "allowed_symbols": ["GOLD"],
        "assume_single_symbol": False,
        "symbol_aliases": {
            "XAUUSD": ["XAUUSD", "XAU/USD", "GOLD", "GOLDUSD", "GOLD/USD"],
        },
    }


def test_buy_market_now():
    p = parse_signal("BUY XAUUSD NOW\nSL: 4040\nTP1: 4060\nTP2: 4070\nTP3: 4080", _source())
    assert isinstance(p, ParsedSignal)
    assert p.side == "BUY"
    assert p.order_kind == "MARKET"
    assert p.sl == 4040.0
    assert (p.tp1, p.tp2, p.tp3) == (4060.0, 4070.0, 4080.0)


def test_sell_market_now():
    p = parse_signal("SELL XAUUSD NOW\nSL 4070\nTP1 4050\nTP2 4040", _source())
    assert p.side == "SELL"
    assert p.order_kind == "MARKET"
    assert p.sl == 4070.0
    assert (p.tp1, p.tp2) == (4050.0, 4040.0)


def test_buy_limit_entry_range():
    p = parse_signal("BUY XAUUSD LIMIT 4060-4062\nSL 4050\nTP1 4070", _source())
    assert p.order_kind == "LIMIT"
    assert p.entry == 4061.0
    assert p.tp1 == 4070.0


def test_sell_stop():
    p = parse_signal("SELL GOLD STOP 4050\nSL 4060\nTP1 4040", _source())
    assert p.order_kind == "STOP"
    assert p.entry == 4050.0


def test_gold_alias_maps_to_xauusd():
    p = parse_signal("BUY GOLD NOW\nSL 2400\nTP1 2410", _source_gold())
    assert p is not None
    assert p.symbol == "XAUUSD"


def test_mixed_direction_rejected():
    assert parse_signal("BUY XAUUSD NOW SL 4040 TP1 4060 then SELL at 4070", _source()) is None


def test_missing_sl_rejected():
    assert parse_signal("BUY XAUUSD NOW\nTP1 4060", _source()) is None


def test_missing_tp_rejected():
    assert parse_signal("BUY XAUUSD NOW\nSL 4040", _source()) is None


def test_norm_num_comma_decimal():
    assert norm_num("4,040.50") == 4040.50
    # Mixed separators collapse commas (code behavior): "4.040,50" -> 4.0405
    assert norm_num("4.040,50") == 4.0405


def test_parse_update_be():
    current = {"symbol": "XAUUSD", "side": "BUY", "order_kind": "MARKET", "entry": 0.0, "sl": 4040.0, "tp1": 4060.0, "tp2": 0.0, "tp3": 0.0}
    action, data = parse_update("SL TO BE", current)
    assert action == "BE"


def test_parse_update_edit():
    current = {"symbol": "XAUUSD", "side": "BUY", "order_kind": "MARKET", "entry": 0.0, "sl": 4040.0, "tp1": 4060.0, "tp2": 0.0, "tp3": 0.0}
    action, data = parse_update("SL: 4052 TP1: 4070 TP2: 4080", current)
    assert action == "EDIT"
    assert data["sl"] == 4052.0
    assert data["tp2"] == 4080.0


def test_parse_update_close():
    current = {"symbol": "XAUUSD", "side": "BUY", "order_kind": "MARKET", "entry": 0.0, "sl": 4040.0, "tp1": 4060.0, "tp2": 0.0, "tp3": 0.0}
    action, _ = parse_update("CLOSE TRADE", current)
    assert action == "CLOSE"


def test_parse_update_cancel():
    current = {"symbol": "XAUUSD", "side": "BUY", "order_kind": "MARKET", "entry": 0.0, "sl": 4040.0, "tp1": 4060.0, "tp2": 0.0, "tp3": 0.0}
    action, _ = parse_update("CANCEL SIGNAL", current)
    assert action == "CANCEL"
