from io import StringIO
from pathlib import Path

from alembic import command
from alembic.config import Config
from pytest import MonkeyPatch
from sqlalchemy.engine import make_url

from backend.app.config.config import DatabaseSettings, load_database_settings
from backend.app.infrastructure.db.database import build_database_url


def test_build_database_url() -> None:
    """Проверяет драйвер и компоненты URL подключения к PostgreSQL."""

    settings = DatabaseSettings("127.0.0.1", 15432, "secretary", "secretary", "local")

    url = build_database_url(settings)

    assert url.drivername == "postgresql+asyncpg"
    assert url.host == settings.host
    assert url.port == settings.port
    assert url.database == settings.name
    assert url.username == settings.user


def test_dotenv_and_url_preserve_reserved_characters(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    """Проверяет приоритет окружения и сохранение спецсимволов в пароле."""

    monkeypatch.delenv("DB_PASSWORD", raising=False)
    monkeypatch.setenv("DB_PORT", "15433")
    password = "local%cat@:/?#${VALUE}+"
    env_file = tmp_path / ".env"
    env_file.write_text(f"DB_PORT=15432\nDB_PASSWORD='{password}'\n", encoding="utf-8")

    settings = load_database_settings(env_file)
    url = build_database_url(settings)

    assert settings.port == 15433
    assert make_url(url.render_as_string(hide_password=False)).password == password
    assert password not in repr(settings)
    assert password not in str(url)


def test_alembic_offline_with_percent_password(monkeypatch: MonkeyPatch) -> None:
    """Проверяет генерацию SQL с символом процента в пароле без утечки."""

    monkeypatch.setenv("DB_PASSWORD", "local%cat@:/?#")
    output = StringIO()
    config = Config("backend/alembic.ini", output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()
    assert "CREATE EXTENSION vector;" in sql
    assert "CREATE TABLE alembic_version" in sql
    assert "local%cat" not in sql
