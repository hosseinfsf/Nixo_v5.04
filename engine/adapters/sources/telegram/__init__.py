"""Telegram source adapters (mock + Telethon). Telethon is imported lazily."""

from engine.adapters.sources.telegram.provider import TelethonSourceProvider

__all__ = ["TelethonSourceProvider"]
