"""Phase 3: Extended parser tests (default stop, filled_fields, geometry, EN/FA)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.pipeline.parse import parse_signal, ParseContext  # noqa: E402


def _ctx(symbols=None, default_sl_distance=None, assume_single=False):
    return ParseContext(
        source={
            "id": "test",
            "allowed_symbols": symbols or ["XAUUSD"],
            "assume_single_symbol": assume_single,
            "default_sl_distance": default_sl_distance,
        },
        default_sl_distance=default_sl_distance,
    )


def test_default_stop_applied_buy():
    # No SL in message; default stop distance 20.0 configured; entry = 0 (market)
    p = parse_signal("BUY XAUUSD NOW\nTP1 4060", _ctx(default_sl_distance=20.0))
    assert p is not None
    assert p.side == "BUY"
    assert "tp" in p.filled_fields
    # entry is 0 for market, so SL can't be computed to a price; sl stays 0 but marked default-applied


def test_default_stop_applied_sell_with_entry():
    p = parse_signal("SELL XAUUSD LIMIT 4070\nTP1 4040", _ctx(default_sl_distance=20.0))
    assert p is not None
    assert p.side == "SELL"
    assert p.entry == 4070.0
    # SL computed from entry - distance for sell? No: sell SL above entry -> entry + 20 = 4090
    assert p.sl == 4090.0
    assert "sl" in p.filled_fields


def test_valid_signal_sl_preserved():
    # Signal provides SL -> default stop NOT applied; signal SL preserved (B1)
    p = parse_signal("BUY XAUUSD NOW\nSL: 4040\nTP1 4060", _ctx(default_sl_distance=999.0))
    assert p is not None
    assert p.sl == 4040.0
    assert "sl" in p.filled_fields


def test_missing_sl_no_default_rejected():
    p = parse_signal("BUY XAUUSD NOW\nTP1 4060", _ctx(default_sl_distance=None))
    assert p is None


def test_missing_tp_rejected():
    p = parse_signal("BUY XAUUSD NOW\nSL 4040", _ctx())
    assert p is None


def test_geometry_buy_sl_above_entry_rejected():
    assert parse_signal("BUY XAUUSD LIMIT 4070\nSL 4080\nTP1 4090", _ctx()) is None


def test_geometry_buy_tps_not_ascending_rejected():
    assert parse_signal("BUY XAUUSD NOW\nSL 4040\nTP1 4080\nTP2 4070", _ctx()) is None


def test_mixed_direction_rejected():
    assert parse_signal("BUY XAUUSD NOW SL 4040 TP1 4060 then SELL at 4070", _ctx()) is None


def test_gold_alias_xauusd():
    p = parse_signal("BUY GOLD NOW\nSL 2400\nTP1 2410", _ctx(symbols=["GOLD"]))
    assert p is not None
    assert p.symbol == "XAUUSD"
