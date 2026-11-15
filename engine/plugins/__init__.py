"""Plugin SDK: manifest, registry, and plugin interfaces."""

from __future__ import annotations

import importlib.util
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from engine.core.errors import NixoError

log = logging.getLogger("nixo.engine.plugins")


class PluginError(NixoError):
    pass


@dataclass
class AppManifest:
    id: str
    name: str
    version: str
    api_version: str
    permissions: list[str] = field(default_factory=list)
    ui_entry: Optional[str] = None
    routes: list[str] = field(default_factory=list)
    settings_schema: dict[str, Any] = field(default_factory=dict)
    events: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> "AppManifest":
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(**data)

    def validate(self) -> None:
        if not self.id:
            raise PluginError("Manifest missing id")
        if not self.name:
            raise PluginError("Manifest missing name")
        if not self.api_version:
            raise PluginError("Manifest missing api_version")


class Plugin:
    """Base plugin class."""

    def __init__(self, manifest: AppManifest):
        self.manifest = manifest
        self.enabled = False

    async def start(self) -> None:
        self.enabled = True

    async def stop(self) -> None:
        self.enabled = False


class PluginRegistry:
    """Loads, validates, and manages plugins."""

    def __init__(self, plugins_dir: Path):
        self.plugins_dir = Path(plugins_dir)
        self._plugins: dict[str, Plugin] = {}

    def discover(self) -> list[AppManifest]:
        manifests: list[AppManifest] = []
        if not self.plugins_dir.exists():
            return manifests
        for p in self.plugins_dir.iterdir():
            mf_path = p / "manifest.json"
            if mf_path.exists():
                try:
                    mf = AppManifest.load(mf_path)
                    mf.validate()
                    manifests.append(mf)
                except Exception as exc:
                    log.warning("Invalid plugin manifest %s: %s", mf_path, exc)
        return manifests

    def load(self, manifest: AppManifest) -> Plugin:
        if manifest.id in self._plugins:
            return self._plugins[manifest.id]
        plugin_path = self.plugins_dir / manifest.id / "plugin.py"
        if plugin_path.exists():
            spec = importlib.util.spec_from_file_location(f"plugin_{manifest.id}", plugin_path)
            mod = importlib.util.module_from_spec(spec)  # type: ignore[attr-defined]
            spec.loader.exec_module(mod)  # type: ignore[attr-defined]
            plugin_cls = getattr(mod, "Plugin", Plugin)
            plugin = plugin_cls(manifest)
        else:
            plugin = Plugin(manifest)
        self._plugins[manifest.id] = plugin
        return plugin

    async def start_plugin(self, manifest: AppManifest) -> None:
        plugin = self.load(manifest)
        await plugin.start()

    async def stop_plugin(self, manifest: AppManifest) -> None:
        plugin = self._plugins.get(manifest.id)
        if plugin:
            await plugin.stop()

    def list_loaded(self) -> list[str]:
        return list(self._plugins.keys())
