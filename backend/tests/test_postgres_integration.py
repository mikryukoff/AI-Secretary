from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import URL

from backend.app.main import create_app


@pytest.mark.integration
@pytest.mark.parametrize("invalid_password", [False, True])
def test_ready_on_separate_postgresql_database(
    postgresql_test_url: URL, invalid_password: bool
) -> None:
    """Проверяет readiness на выделенной БД с верными и неверными данными."""

    url = postgresql_test_url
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
