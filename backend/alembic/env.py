import asyncio

from alembic import context
from sqlalchemy import URL, Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.config.config import load_database_settings
from backend.app.infrastructure.db.database import build_database_url
from backend.app.infrastructure.db.models import Base


def run_migrations_offline(url: URL) -> None:
    """Генерирует SQL миграций из URL без подключения к PostgreSQL."""

    context.configure(url=url, literal_binds=True, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


def apply_migrations(connection: Connection) -> None:
    """Выполняет ревизии в транзакции на переданном синхронном соединении."""

    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online(url: URL) -> None:
    """Открывает соединение для миграций и освобождает движок при выходе."""

    engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(apply_migrations)
    finally:
        await engine.dispose()


# Keep the URL object out of ConfigParser so encoded '%' does not interpolate.
url = build_database_url(load_database_settings())
if context.is_offline_mode():
    run_migrations_offline(url)
else:
    asyncio.run(run_migrations_online(url))
