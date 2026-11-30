from sqlalchemy import URL, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.app.config.config import DatabaseSettings


def build_database_url(settings: DatabaseSettings) -> URL:
    return URL.create(
        drivername="postgresql+asyncpg",
        username=settings.user,
        password=settings.password,
        host=settings.host,
        port=settings.port,
        database=settings.name,
    )


class Database:
    def __init__(self, url: URL) -> None:
        self.engine = create_async_engine(url, pool_pre_ping=True, hide_parameters=True)
        self.session_factory = async_sessionmaker(
            self.engine, expire_on_commit=False, autoflush=False
        )

    async def has_vector_extension(self) -> bool:
        async with self.session_factory() as session:
            installed = await session.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_extension "
                    "WHERE extname = 'vector')"
                )
            )
            return installed is True
