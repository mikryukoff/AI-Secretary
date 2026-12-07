from sqlalchemy import URL, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.app.config.config import DatabaseSettings


def build_database_url(settings: DatabaseSettings) -> URL:
    """Собирает общий URL asyncpg для приложения и миграций."""

    return URL.create(
        drivername="postgresql+asyncpg",
        username=settings.user,
        password=settings.password,
        host=settings.host,
        port=settings.port,
        database=settings.name,
    )


class Database:
    """Хранит асинхронный движок PostgreSQL и фабрику сессий приложения."""

    def __init__(self, url: URL, *, timeout: float | None = None) -> None:
        """Настраивает движок и фабрику сессий без немедленного подключения."""

        options = (
            {
                "pool_timeout": timeout,
                "connect_args": {"timeout": timeout, "command_timeout": timeout},
            }
            if timeout is not None
            else {}
        )
        self.engine = create_async_engine(
            url, pool_pre_ping=True, hide_parameters=True, **options
        )
        self.session_factory = async_sessionmaker(
            self.engine, expire_on_commit=False, autoflush=False
        )

    async def has_vector_extension(self) -> bool:
        """Проверяет наличие vector в каталоге расширений текущей базы."""

        async with self.session_factory() as session:
            installed = await session.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_extension "
                    "WHERE extname = 'vector')"
                )
            )
            return installed is True
