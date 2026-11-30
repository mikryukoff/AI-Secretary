"""Маскирование чувствительных полей структурированных логов."""

from typing import Any

_MASK = "***MASKED***"
_SENSITIVE_EXACT = frozenset(
    {
        "password",
        "passwd",
        "token",
        "secret",
        "key",
        "api_key",
        "authorization",
        "cookie",
        "cookies",
        "set_cookie",
        "oauth",
        "dsn",
        "db_url",
        "database_url",
    }
)
_SENSITIVE_SUFFIXES = (
    "_password",
    "_passwd",
    "_token",
    "_secret",
    "_key",
    "_dsn",
    "_database_url",
)


def is_sensitive_field_name(name: str) -> bool:
    """Распознаёт имена секретных полей по точному имени или суффиксу."""

    normalized = name.lower().replace("-", "_").strip()
    return normalized in _SENSITIVE_EXACT or normalized.endswith(_SENSITIVE_SUFFIXES)


def mask_sensitive_data(data: Any) -> Any:
    """Рекурсивно скрывает секретные поля словарей и списков для логирования."""

    if isinstance(data, dict):
        return {
            key: _MASK
            if isinstance(key, str) and is_sensitive_field_name(key)
            else mask_sensitive_data(value)
            for key, value in data.items()
        }
    if isinstance(data, list):
        return [mask_sensitive_data(item) for item in data]
    return data
