"""Config/schema unit tests."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.core.config import ConfigManager, DictConfigLayer, SettingSchema  # noqa: E402
from engine.core.errors import ConfigError  # noqa: E402


def test_config_default():
    cm = ConfigManager()
    cm.register(SettingSchema("test.risk_pct", {"type": "number", "minimum": 0}, 0.5, "risk pct"))
    cm.add_layer(DictConfigLayer())
    assert cm.get("test.risk_pct") == 0.5


def test_config_override():
    cm = ConfigManager()
    cm.register(SettingSchema("test.risk_pct", {"type": "number", "minimum": 0}, 0.5, "risk pct"))
    layer = DictConfigLayer({"test.risk_pct": 1.0})
    cm.add_layer(layer)
    assert cm.get("test.risk_pct") == 1.0


def test_config_validation_rejects_bad_type():
    cm = ConfigManager()
    cm.register(SettingSchema("test.risk_pct", {"type": "number", "minimum": 0}, 0.5, "risk pct"))
    layer = DictConfigLayer()
    cm.add_layer(layer)
    try:
        cm.set("test.risk_pct", "not_a_number")
        assert False, "should have raised ConfigError"
    except ConfigError:
        pass


def test_config_list_schemas():
    cm = ConfigManager()
    cm.register(SettingSchema("test.key", {"type": "string"}, "default", "desc", requires_restart=True, category="engine"))
    cm.add_layer(DictConfigLayer())
    schemas = cm.list_schemas()
    assert len(schemas) == 1
    assert schemas[0]["key"] == "test.key"
    assert schemas[0]["requires_restart"] is True
