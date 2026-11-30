from collections.abc import AsyncIterator
from os import environ

import pytest
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.infrastructure.db.database import Database


@pytest.fixture
def postgresql_test_url() -> URL:
    """Загружает явно заданный URL выделенной PostgreSQL для тестов."""

    dsn = environ.get("SECRETARY_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Set SECRETARY_TEST_DATABASE_URL for a separate PostgreSQL test DB")

    try:
        url = make_url(dsn)
    except (ArgumentError, ValueError):
        pytest.fail("Invalid SECRETARY_TEST_DATABASE_URL", pytrace=False)
    if url.drivername != "postgresql+asyncpg" or not (url.database or "").endswith(
        "_test"
    ):
        pytest.fail(
            "SECRETARY_TEST_DATABASE_URL must use postgresql+asyncpg and a *_test DB",
            pytrace=False,
        )
    return url


@pytest.fixture
async def database(postgresql_test_url: URL) -> AsyncIterator[Database]:
    """Предоставляет доступ к тестовой БД и освобождает пул после теста."""

    database = Database(postgresql_test_url)
    try:
        yield database
    finally:
        await database.engine.dispose()


@pytest.fixture
async def session(database: Database) -> AsyncIterator[AsyncSession]:
    """Открывает сессию с откатом незавершённых записей после теста."""

    async with database.session_factory() as session:
        yield session
