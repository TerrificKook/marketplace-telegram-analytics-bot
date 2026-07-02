from __future__ import annotations

import logging
import re
from typing import Any


SENSITIVE_KEYS = {
    "authorization",
    "api-key",
    "api_key",
    "client-id",
    "client_id",
    "token",
    "wb_token",
    "ozon_api_key",
    "credentials_encryption_key",
}

SECRET_PATTERNS = [
    re.compile(r"(Authorization\s*[:=]\s*Bearer\s+)[^\s,;]+", re.IGNORECASE),
    re.compile(r"(Api-Key\s*[:=]\s*)[^\s,;]+", re.IGNORECASE),
    re.compile(r"(Client-Id\s*[:=]\s*)[^\s,;]+", re.IGNORECASE),
    re.compile(r"([?&](?:token|api_key|apikey)=)[^&\s]+", re.IGNORECASE),
]


def scrub(value: Any) -> Any:
    if isinstance(value, dict):
        safe: dict[Any, Any] = {}
        for key, item in value.items():
            if str(key).lower() in SENSITIVE_KEYS:
                safe[key] = "***"
            else:
                safe[key] = scrub(item)
        return safe
    if isinstance(value, list):
        return [scrub(item) for item in value]
    if isinstance(value, tuple):
        return tuple(scrub(item) for item in value)
    if isinstance(value, str):
        result = value
        for pattern in SECRET_PATTERNS:
            result = pattern.sub(r"\1***", result)
        return result
    return value


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = scrub(record.msg)
        if record.args:
            record.args = scrub(record.args)
        return True


def setup_logging() -> None:
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )
    for handler in root.handlers:
        if not any(isinstance(item, RedactingFilter) for item in handler.filters):
            handler.addFilter(RedactingFilter())

