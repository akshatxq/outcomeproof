"""Utilities to sanitize and redact sensitive headers and secret tokens."""

from typing import Any, Dict

SENSITIVE_HEADERS = {
    "authorization",
    "x-api-key",
    "cookie",
    "set-cookie",
    "proxy-authorization",
    "api-key",
}


def sanitize_headers(headers: Dict[str, Any]) -> Dict[str, str]:
    """Return a copy of headers with sensitive values redacted."""
    sanitized = {}
    for key, value in headers.items():
        if key.lower() in SENSITIVE_HEADERS:
            sanitized[key] = "[REDACTED]"
        else:
            sanitized[key] = str(value)
    return sanitized
