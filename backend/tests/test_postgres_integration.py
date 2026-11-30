from os import environ
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from backend.app.main import create_app


@pytest.mark.integration
@pytest.mark.parametrize("invalid_password", [False, True])
def test_ready_on_separate_postgresql_database(invalid_password: bool) -> None:
    """Проверяет readiness на выделенной БД с верными и неверными данными."""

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

    if invalid_password:
        url = url.set(password=uuid4().hex)
    with TestClient(create_app(url)) as client:
        assert client.get("/health").status_code == 200
        response = client.get("/ready")

    if invalid_password:
        assert response.status_code == 503
        assert response.json()["error"] == "service_not_ready"
    else:
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
