from dataclasses import dataclass, field
from os import environ
from pathlib import Path
from re import fullmatch
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


@dataclass(frozen=True, slots=True)
class DatabaseSettings:
    """Настройки подключения к PostgreSQL с паролем, скрытым из repr."""

    host: str
    port: int
    name: str
    user: str
    password: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class OwnerSettings:
    """Хранит доверенный UUID, исходный часовой пояс и скрытый из repr секрет."""

    id: UUID
    timezone: ZoneInfo
    token: str = field(repr=False)


def _load_settings(env_file: Path) -> dict[str, str | None]:
    """Объединяет локальный файл и окружение с приоритетом окружения."""

    return {**dotenv_values(env_file, interpolate=False), **environ}


def load_database_settings(env_file: Path = ENV_FILE) -> DatabaseSettings:
    """Читает настройки БД с приоритетом окружения и проверяет порт и пароль."""

    settings = _load_settings(env_file)
    password = settings.get("DB_PASSWORD")
    if not password:
        raise ValueError("Set DB_PASSWORD in .env or the environment.")

    try:
        port = int(settings.get("DB_PORT") or "15432")
    except ValueError:
        raise ValueError("DB_PORT must be an integer from 1 to 65535.") from None
    if not 1 <= port <= 65535:
        raise ValueError("DB_PORT must be an integer from 1 to 65535.")

    return DatabaseSettings(
        host=settings.get("DB_HOST") or "127.0.0.1",
        port=port,
        name=settings.get("DB_NAME") or "secretary",
        user=settings.get("DB_USER") or "secretary",
        password=password,
    )


def load_owner_settings(env_file: Path = ENV_FILE) -> OwnerSettings | None:
    """Загружает полный набор настроек доступа или оставляет предметный API закрытым."""

    settings = _load_settings(env_file)
    raw_id = settings.get("OWNER_ID")
    token = settings.get("OWNER_API_TOKEN")
    if not raw_id and not token:
        return None
    if not raw_id or not token:
        raise ValueError("Set both OWNER_ID and OWNER_API_TOKEN.")

    try:
        owner_id = UUID(raw_id)
    except ValueError:
        raise ValueError("OWNER_ID must be a non-nil UUID.") from None
    if not owner_id.int:
        raise ValueError("OWNER_ID must be a non-nil UUID.")
    if not fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise ValueError("Generate OWNER_API_TOKEN with secrets.token_urlsafe(32).")
    try:
        timezone = ZoneInfo(settings.get("OWNER_TIMEZONE") or "Asia/Yekaterinburg")
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("OWNER_TIMEZONE must be an IANA time zone.") from None
    return OwnerSettings(id=owner_id, timezone=timezone, token=token)
