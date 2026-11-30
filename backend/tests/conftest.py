from os import environ

import pytest
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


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
