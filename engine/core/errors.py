"""Engine error types."""

from __future__ import annotations

from typing import Optional


class NixoError(Exception):
    """Base engine error."""

    def __init__(self, message: str, code: str = "nixo_error", details: Optional[dict] = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details or {}

    def to_dict(self) -> dict:
        return {"error": self.code, "message": self.message, "details": self.details}


class ConfigError(NixoError):
    pass


class SecurityError(NixoError):
    pass


class AdapterError(NixoError):
    pass


class PipelineError(NixoError):
    pass


class ValidationError(NixoError):
    pass


class StoreError(NixoError):
    pass


class LimitError(NixoError):
    pass


class ReconciliationError(NixoError):
    pass
