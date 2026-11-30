from dataclasses import dataclass, field
from os import environ
from pathlib import Path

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


def load_database_settings(env_file: Path = ENV_FILE) -> DatabaseSettings:
    """Читает настройки БД с приоритетом окружения и проверяет порт и пароль."""

    settings = {**dotenv_values(env_file, interpolate=False), **environ}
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
