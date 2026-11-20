"""Configuration layer: defaults, user config (DB), runtime state.

Every setting is declared once as JSON Schema with default, validation,
description and a requires_restart flag. Changes flow through
validate -> version -> apply -> acknowledge.
"""

from __future__ import annotations

import json
import threading
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from jsonschema import Draft7Validator, ValidationError as SchemaValidationError

from engine.core.errors import ConfigError
from engine.core.clock import now_unix


class SettingSchema:
    """A single setting declaration."""

    def __init__(
        self,
        key: str,
        schema: dict[str, Any],
        default: Any,
        description: str = "",
        requires_restart: bool = False,
        category: str = "general",
        sensitive: bool = False,
    ):
        self.key = key
        self.schema = schema
        self.default = default
        self.description = description
        self.requires_restart = requires_restart
        self.category = category
        self.sensitive = sensitive
        self._validator = Draft7Validator(schema)

    def validate(self, value: Any) -> Any:
        if value is None:
            return deepcopy(self.default)
        try:
            self._validator.validate(value)
        except SchemaValidationError as exc:
            raise ConfigError(f"Setting {self.key} failed validation: {exc.message}") from exc
        return deepcopy(value)

    def default_value(self) -> Any:
        return deepcopy(self.default)


class ConfigLayer:
    """Abstract configuration layer."""

    def get(self, key: str) -> Optional[Any]:
        raise NotImplementedError

    def set(self, key: str, value: Any) -> None:
        raise NotImplementedError

    def delete(self, key: str) -> None:
        raise NotImplementedError

    def all(self) -> dict[str, Any]:
        raise NotImplementedError


class DictConfigLayer(ConfigLayer):
    def __init__(self, data: Optional[dict[str, Any]] = None):
        self._data: dict[str, Any] = dict(data or {})

    def get(self, key: str) -> Optional[Any]:
        return self._data.get(key)

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value

    def delete(self, key: str) -> None:
        self._data.pop(key, None)

    def all(self) -> dict[str, Any]:
        return dict(self._data)


class JsonFileConfigLayer(ConfigLayer):
    """Persisted local JSON layer (e.g. data/engine.local.json).

    Values are loaded once at construction and written atomically on change.
    Secrets must never be written to this layer; use SecretStore instead.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self._data: dict[str, Any] = load_json_file(self.path)

    def get(self, key: str) -> Optional[Any]:
        return self._data.get(key)

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value
        save_json_file(self.path, self._data)

    def delete(self, key: str) -> None:
        self._data.pop(key, None)
        save_json_file(self.path, self._data)

    def all(self) -> dict[str, Any]:
        return dict(self._data)

    def reload(self) -> None:
        self._data = load_json_file(self.path)


class ConfigManager:
    """Layers: defaults -> user config (DB) -> runtime state.

    Resolution: runtime overrides user overrides defaults.
    """

    def __init__(self) -> None:
        self._schemas: dict[str, SettingSchema] = {}
        self._layers: list[ConfigLayer] = []
        self._lock = threading.RLock()

    def register(self, schema: SettingSchema) -> None:
        with self._lock:
            self._schemas[schema.key] = schema

    def register_many(self, schemas: list[SettingSchema]) -> None:
        for s in schemas:
            self.register(s)

    def add_layer(self, layer: ConfigLayer) -> None:
        with self._lock:
            self._layers.append(layer)

    def get(self, key: str) -> Any:
        with self._lock:
            schema = self._schemas.get(key)
            # Runtime -> user -> defaults
            for layer in reversed(self._layers):
                value = layer.get(key)
                if value is not None:
                    if schema:
                        return schema.validate(value)
                    return value
            if schema:
                return schema.default_value()
            return None

    def set(self, key: str, value: Any, layer_index: int = -1) -> None:
        with self._lock:
            schema = self._schemas.get(key)
            if schema:
                value = schema.validate(value)
            self._layers[layer_index].set(key, value)

    def all(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        with self._lock:
            # Start with defaults
            for key, schema in self._schemas.items():
                result[key] = schema.default_value()
            # Apply layers in order
            for layer in self._layers:
                for key, value in layer.all().items():
                    if key in self._schemas:
                        result[key] = self._schemas[key].validate(value)
                    else:
                        result[key] = value
        return result

    def list_schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "key": s.key,
                "schema": s.schema,
                "default": s.default,
                "description": s.description,
                "requires_restart": s.requires_restart,
                "category": s.category,
                "sensitive": s.sensitive,
            }
            for s in self._schemas.values()
        ]


def load_json_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_json_file(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
