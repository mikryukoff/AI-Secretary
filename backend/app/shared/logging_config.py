from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from loguru import logger

from backend.app.shared.log_redaction import mask_sensitive_data
from backend.app.shared.request_log_context import request_id_var

if TYPE_CHECKING:
    from loguru import Logger, Record


def _sanitize_record(record: Record) -> None:
    """Добавляет ID текущего запроса и маскирует поля события Loguru."""

    request_id = request_id_var.get()
    if request_id is not None:
        record["extra"]["request_id"] = request_id
    record["extra"] = mask_sensitive_data(record["extra"])


def setup_logger() -> None:
    """Настраивает JSON-логи в stderr без диагностических значений переменных."""

    logger.configure(
        handlers=[
            {
                "sink": sys.stderr,
                "format": "{message}",
                "serialize": True,
                "backtrace": False,
                "diagnose": False,
            }
        ]
    )


def get_logger(module: str) -> Logger:
    """Возвращает логгер с именем модуля и обработкой чувствительных полей."""

    return logger.bind(module=module).patch(_sanitize_record)
