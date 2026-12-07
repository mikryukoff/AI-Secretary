from collections.abc import Mapping
from dataclasses import dataclass, field
from os import environ
from pathlib import Path
from re import fullmatch
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import dotenv_values

from backend.app.domain.user import MAX_TELEGRAM_USER_ID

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
class OwnerIdentity:
    """Хранит доверенный UUID владельца и зону для создания профиля."""

    id: UUID
    timezone: ZoneInfo


@dataclass(frozen=True, slots=True)
class OwnerSettings(OwnerIdentity):
    """Добавляет к настройкам владельца скрытый из repr HTTP Bearer-токен."""

    token: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class TelegramSettings:
    """Хранит профиль, разрешённый ID Telegram и скрытый из repr токен бота."""

    owner: OwnerIdentity
    owner_user_id: int
    bot_token: str = field(repr=False)
    disabled_commands: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class MCPSettings:
    """Фиксирует владельца процесса stdio и отключённые инструменты."""

    owner: OwnerIdentity
    disabled_tools: frozenset[str] = frozenset()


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


def _load_owner_identity(settings: Mapping[str, str | None]) -> OwnerIdentity:
    """Проверяет доверенный UUID и исходную IANA-зону общего профиля."""

    raw_id = settings.get("OWNER_ID")
    if not raw_id:
        raise ValueError("OWNER_ID must be a non-nil UUID.")
    try:
        owner_id = UUID(raw_id)
    except ValueError:
        raise ValueError("OWNER_ID must be a non-nil UUID.") from None
    if not owner_id.int:
        raise ValueError("OWNER_ID must be a non-nil UUID.")
    try:
        timezone = ZoneInfo(settings.get("OWNER_TIMEZONE") or "Asia/Yekaterinburg")
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("OWNER_TIMEZONE must be an IANA time zone.") from None
    return OwnerIdentity(id=owner_id, timezone=timezone)


def load_owner_settings(env_file: Path = ENV_FILE) -> OwnerSettings | None:
    """Загружает полный набор настроек доступа или оставляет предметный API закрытым."""

    settings = _load_settings(env_file)
    raw_id = settings.get("OWNER_ID")
    token = settings.get("OWNER_API_TOKEN")
    if not raw_id and not token:
        return None
    if not raw_id or not token:
        raise ValueError("Set both OWNER_ID and OWNER_API_TOKEN.")
    owner = _load_owner_identity(settings)
    if not fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise ValueError("Generate OWNER_API_TOKEN with secrets.token_urlsafe(32).")
    return OwnerSettings(id=owner.id, timezone=owner.timezone, token=token)


def load_telegram_settings(env_file: Path = ENV_FILE) -> TelegramSettings:
    """Загружает настройки Telegram и отклоняет неполный или невалидный профиль."""

    settings = _load_settings(env_file)
    owner = _load_owner_identity(settings)
    token = settings.get("TELEGRAM_BOT_TOKEN")
    if not token or not fullmatch(r"[1-9][0-9]*:[A-Za-z0-9_-]+", token):
        raise ValueError("Set a valid TELEGRAM_BOT_TOKEN.")

    raw_user_id = settings.get("TELEGRAM_OWNER_USER_ID")
    if not raw_user_id or not fullmatch(r"[1-9][0-9]{0,15}", raw_user_id):
        raise ValueError("TELEGRAM_OWNER_USER_ID must be a positive decimal integer.")
    user_id = int(raw_user_id)
    if user_id > MAX_TELEGRAM_USER_ID:
        raise ValueError("TELEGRAM_OWNER_USER_ID exceeds the Telegram ID range.")
    disabled = settings.get("TELEGRAM_DISABLED_COMMANDS") or ""
    return TelegramSettings(
        owner=owner,
        owner_user_id=user_id,
        bot_token=token,
        disabled_commands=frozenset(
            part.strip() for part in disabled.split(",") if part.strip()
        ),
    )


def load_mcp_settings(env_file: Path = ENV_FILE) -> MCPSettings:
    """Загружает профиль MCP и список отключений из доверенной конфигурации."""

    settings = _load_settings(env_file)
    disabled = settings.get("MCP_DISABLED_TOOLS") or ""
    return MCPSettings(
        owner=_load_owner_identity(settings),
        disabled_tools=frozenset(
            part.strip() for part in disabled.split(",") if part.strip()
        ),
    )
