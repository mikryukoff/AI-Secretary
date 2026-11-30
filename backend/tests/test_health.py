import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncEngine

from backend.app.application import readiness
from backend.app.application.exceptions import ServiceNotReadyError
from backend.app.infrastructure.db.database import Database
from backend.app.main import create_app

TEST_URL = URL.create("postgresql+asyncpg", host="db.invalid")


def test_health_does_not_probe_database() -> None:
    """Проверяет ответ liveness без обращения к БД."""

    probe = AsyncMock(side_effect=OSError)
    with (
        patch.object(Database, "has_vector_extension", probe),
        TestClient(create_app(TEST_URL)) as client,
    ):
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    probe.assert_not_called()


def test_ready_returns_ok_when_vector_is_installed() -> None:
    """Проверяет успешный ответ readiness при наличии vector."""

    probe = AsyncMock(return_value=True)
    with (
        patch.object(Database, "has_vector_extension", probe),
        TestClient(create_app(TEST_URL)) as client,
    ):
        response = client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    probe.assert_awaited_once()


@pytest.mark.parametrize("error", [None, OSError("private connection details")])
def test_ready_error_contract(error: OSError | None) -> None:
    """Проверяет ответ 503 при недоступной БД или отсутствии vector."""

    probe = AsyncMock(return_value=False, side_effect=error)
    with (
        patch.object(Database, "has_vector_extension", probe),
        TestClient(create_app(TEST_URL)) as client,
    ):
        response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {
        "error": "service_not_ready",
        "status_code": 503,
        "message": "Service is not ready",
        "details": {},
        "request_id": response.headers["X-Request-ID"],
    }
    assert response.headers["X-Request-ID"]


async def test_ready_bounds_wait_for_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяет отмену проверки при превышении общего таймаута."""

    cancelled = False

    async def pending_probe() -> bool:
        """Имитирует медленную проверку БД и отмечает её отмену."""

        nonlocal cancelled
        try:
            await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            cancelled = True
            raise
        return True

    monkeypatch.setattr(readiness, "READINESS_TIMEOUT", 0.05)
    service = readiness.ReadinessService(pending_probe)
    with pytest.raises(ServiceNotReadyError):
        await service.check()

    assert cancelled


def test_lifespan_disposes_engine_on_shutdown() -> None:
    """Проверяет освобождение движка при остановке FastAPI."""

    with patch.object(AsyncEngine, "dispose", autospec=True) as dispose:
        with TestClient(create_app(TEST_URL)) as client:
            assert client.get("/health").status_code == 200
            dispose.assert_not_awaited()
        dispose.assert_awaited_once()
