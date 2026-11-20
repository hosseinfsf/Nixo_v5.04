"""Redaction utilities for diagnostics: remove/mask secrets before display or export."""
from __future__ import annotations

import re
from typing import Any

from engine.security import redact as _redact_text

_SENSITIVE_KEY_RE = re.compile(
    r"(?i)(token|secret|password|passwd|api[_-]?key|api[_-]?hash|hash|credential|"
    r"authorization|bearer|session|private[_-]?key|access[_-]?key|refresh[_-]?token|"
    r"bot[_-]?token|client[_-]?secret|cookie|telegram[_-]?api[_-]?id)"
)

_MASK = "***REDACTED***"
_TOKENISH_RE = re.compile(r"^[A-Za-z0-9_\-\.=+/]{20,}$")
_JSON_LIKE_KEY_RE = re.compile(r"(?i)(details_json|config_json|signal_json|payload_json|output_json|meta_json|_json)$")

# key/value-like secret patterns inside text/json blobs (catches short values too)
_INLINE_SECRET_RES = [
    re.compile(r'(?i)("?(?:token|secret|password|passwd|api[_-]?key|api[_-]?hash|hash|credential|authorization|bearer|bot[_-]?token|client[_-]?secret|refresh[_-]?token)"?\s*[:=]\s*")([^"]*)(")', re.I),
    re.compile(r"(?i)(\b(?:token|secret|password|passwd|api[_-]?key|api[_-]?hash|hash|credential|authorization|bearer|bot[_-]?token|client[_-]?secret|refresh[_-]?token)\b\s*[:=]\s*)([^\s,;&\"']+)", re.I),
]


def is_sensitive_key(key: str) -> bool:
    return bool(_SENSITIVE_KEY_RE.search(key or ""))


def _collapse_mask_artifacts(text: str) -> str:
    # normalize engine.security long-base64 style masking artifacts to a clean mask
    if _MASK in text:
        # if the whole string is essentially a masked blob, return mask
        stripped = re.sub(r"[A-Za-z0-9+/=_\-\.]", "", text)
        if stripped.strip() in ("", "*", "***", ":"):
            return _MASK
        # common form: "<longblob>=***REDACTED***"
        if re.search(r"[A-Za-z0-9+/]{20,}=\*\*\*REDACTED\*\*\*", text):
            text = re.sub(r"[A-Za-z0-9+/]{20,}=\*\*\*REDACTED\*\*\*", _MASK, text)
    return text


def redact_string(value: str) -> str:
    if value is None:
        return value  # type: ignore[return-value]
    text = str(value)
    try:
        text = _redact_text(text)
    except Exception:
        pass
    text = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9_\-\.=+/]+", r"\1" + _MASK, text)
    # mask URL/basic-auth credentials if present
    text = re.sub(r"(https?://)([^@\s/:]+):([^@\s/]+)@", r"\1" + _MASK + ":" + _MASK + "@", text)
    # inline secret key/value pairs (including JSON-like), allow short values
    for pat in _INLINE_SECRET_RES:
        text = pat.sub(lambda m: (m.group(1) + _MASK + m.group(3)) if m.lastindex and m.lastindex >= 3 else (m.group(1) + _MASK), text)
    text = _collapse_mask_artifacts(text)
    # whole-string token blobs
    if _TOKENISH_RE.match(text) and len(text) >= 32:
        return _MASK
    return text


def _maybe_parse_json_string(value: str, key_hint: str | None) -> Any | None:
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s or s[0] not in "[{":
        return None
    # parse JSON-like blobs, and fields named *_json/details_json even if small
    if key_hint and _JSON_LIKE_KEY_RE.search(str(key_hint)):
        pass
    elif len(s) < 2:
        return None
    try:
        return __import__("json").loads(s)
    except Exception:
        return None


def redact_value(value: Any, key_hint: str | None = None) -> Any:
    if key_hint and is_sensitive_key(str(key_hint)):
        if value is None:
            return None
        if isinstance(value, str):
            parsed = _maybe_parse_json_string(value, key_hint)
            if parsed is not None:
                return redact_value(parsed, None)
            return _MASK if value != "" else value
        if isinstance(value, (dict, list, tuple, bytes)):
            # still redact deeply inside sensitive containers to be safe, then mask container context
            try:
                _ = redact_value(value, None)
            except Exception:
                pass
            return _MASK
        return _MASK if value not in (0, False) else value
    if isinstance(value, dict):
        return {str(k): redact_value(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_value(v, key_hint) for v in value]
    if isinstance(value, tuple):
        return [redact_value(v, key_hint) for v in value]
    if isinstance(value, str):
        parsed = _maybe_parse_json_string(value, key_hint)
        if parsed is not None:
            red = redact_value(parsed, None)
            # keep as structured data for diagnostics clarity
            return red
        return redact_string(value)
    if isinstance(value, bytes):
        return _MASK
    return value


def redact_diagnostics(payload: Any) -> Any:
    """Return a deep-redacted copy of diagnostics payload."""
    return redact_value(payload)
