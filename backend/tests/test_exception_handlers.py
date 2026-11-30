import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import URL

from backend.app.main import create_app
from backend.app.shared.logging_config import get_logger

TEST_URL = URL.create("postgresql+asyncpg", host="db.invalid")


def test_http_error_preserves_contract_and_correlation() -> None:
    with TestClient(create_app(TEST_URL)) as client:
        response = client.get("/unknown")

    assert response.status_code == 404
    assert response.json() == {
        "error": "not_found",
        "status_code": 404,
        "message": "Not Found",
        "details": {},
        "request_id": response.headers["X-Request-ID"],
    }


def test_validation_error_does_not_echo_request_input() -> None:
    application = create_app(TEST_URL)

    @application.get("/typed")
    async def typed(count: int) -> int:
        return count

    with TestClient(application) as client:
        response = client.get("/typed", params={"count": "private-input"})

    assert response.status_code == 422
    assert response.json()["error"] == "request_validation_error"
    assert response.json()["details"] == {"errors": [{"type": "int_parsing"}]}
    assert "private-input" not in response.text


def test_unexpected_exception_hides_internal_message(
    capsys: pytest.CaptureFixture[str],
) -> None:
    application = create_app(TEST_URL)

    @application.get("/fail")
    async def fail() -> None:
        raise RuntimeError("private driver message")

    with TestClient(application) as client:
        response = client.get("/fail?token=private-query")

    log_output = capsys.readouterr().err
    assert response.status_code == 500
    assert response.json()["error"] == "internal_server_error"
    assert response.json()["request_id"] == response.headers["X-Request-ID"]
    assert "private driver message" not in response.text + log_output
    assert "private-query" not in log_output


def test_structured_log_masks_secrets_and_correlates_request(
    capsys: pytest.CaptureFixture[str],
) -> None:
    application = create_app(TEST_URL)

    @application.get("/probe")
    async def probe() -> None:
        get_logger(__name__).bind(
            db_url="private-dsn",
            keyboard="visible",
            payload=[{"X-Api-Key": "private-key", "DB_PASSWORD": "private-password"}],
        ).info("test.probe")

    with TestClient(application) as client:
        response = client.get("/probe")

    log_lines = capsys.readouterr().err.splitlines()
    records = [json.loads(line)["record"] for line in log_lines]
    event = next(record for record in records if record["message"] == "test.probe")
    assert event["extra"]["request_id"] == response.headers["X-Request-ID"]
    assert event["extra"]["db_url"] == "***MASKED***"
    assert event["extra"]["keyboard"] == "visible"
    assert event["extra"]["payload"] == [
        {"X-Api-Key": "***MASKED***", "DB_PASSWORD": "***MASKED***"}
    ]
