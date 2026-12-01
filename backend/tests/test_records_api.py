from collections.abc import AsyncIterator
from secrets import token_urlsafe
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import URL, delete

from backend.app.application import _records
from backend.app.application.memory import IdeaService, NoteService, PlanService
from backend.app.application.owners import OwnerService
from backend.app.application.tasks import TaskService
from backend.app.domain.user import User
from backend.app.infrastructure.db.database import Database
from backend.app.infrastructure.db.models import (
    IdeaORM,
    NoteORM,
    PlanORM,
    TaskORM,
    UserORM,
)
from backend.app.infrastructure.system_clock import SystemClock
from backend.app.main import create_app

TEST_URL = URL.create("postgresql+asyncpg", host="db.invalid")
TASK_PATH = f"/tasks/{UUID(int=1)}"


@pytest.fixture
def credentials(monkeypatch: pytest.MonkeyPatch) -> tuple[UUID, str]:
    """Настраивает отдельный UUID и случайный Bearer-токен для теста."""

    owner_id, token = uuid4(), token_urlsafe(32)
    monkeypatch.setenv("OWNER_ID", str(owner_id))
    monkeypatch.setenv("OWNER_API_TOKEN", token)
    monkeypatch.setenv("OWNER_TIMEZONE", "Asia/Yekaterinburg")
    return owner_id, token


@pytest.fixture
async def foreign_owner(
    database: Database, credentials: tuple[UUID, str]
) -> AsyncIterator[UUID]:
    """Выделяет UUID второго профиля и очищает записи обоих профилей после теста."""

    other_id = uuid4()
    ids = (credentials[0], other_id)
    try:
        yield other_id
    finally:
        async with database.session_factory.begin() as session:
            for model in (TaskORM, IdeaORM, NoteORM, PlanORM):
                await session.execute(delete(model).where(model.user_id.in_(ids)))
            await session.execute(delete(UserORM).where(UserORM.id.in_(ids)))


@pytest.mark.parametrize(
    ("method", "path"),
    [
        (method, path)
        for path in ("/tasks", "/ideas", "/notes", "/plans")
        for method in ("GET", "POST")
    ]
    + [("GET", TASK_PATH)],
)
def test_record_routes_require_bearer_token(
    credentials: tuple[UUID, str],
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    path: str,
) -> None:
    """Проверяет, что каждый предметный маршрут отклоняет запрос до вызова use case."""

    owner_lookup = AsyncMock()
    monkeypatch.setattr(OwnerService, "get_or_create", owner_lookup)
    with TestClient(create_app(TEST_URL)) as client:
        response = client.request(method, path, json={})

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json() == {
        "error": "unauthorized",
        "status_code": 401,
        "message": "Unauthorized",
        "details": {},
        "request_id": response.headers["X-Request-ID"],
    }
    owner_lookup.assert_not_awaited()


def test_invalid_token_and_scheme_are_rejected_without_disclosure(
    credentials: tuple[UUID, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Проверяет отказ при неверных учётных данных и отсутствие токенов в логах."""

    _, valid_token = credentials
    invalid_token = token_urlsafe(32)
    with TestClient(create_app(TEST_URL)) as client:
        for header in (f"Bearer {invalid_token}", f"Basic {valid_token}"):
            response = client.get("/tasks", headers={"Authorization": header})
            assert response.status_code == 401
            assert response.json()["error"] == "unauthorized"
            assert (
                valid_token not in response.text and invalid_token not in response.text
            )

    logs = capsys.readouterr().err
    assert valid_token not in logs and invalid_token not in logs


def test_absent_owner_configuration_keeps_liveness_and_closes_records(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Оставляет liveness доступным при отключённом предметном API."""

    monkeypatch.setenv("OWNER_ID", "")
    monkeypatch.setenv("OWNER_API_TOKEN", "")
    with TestClient(create_app(TEST_URL)) as client:
        assert client.get("/health").status_code == 200
        response = client.get("/tasks")

    assert response.status_code == 503
    assert response.json()["status_code"] == 503
    assert response.json()["request_id"] == response.headers["X-Request-ID"]


@pytest.mark.parametrize(
    ("setting", "value", "message"),
    [
        ("OWNER_API_TOKEN", "", "Set both OWNER_ID and OWNER_API_TOKEN"),
        ("OWNER_API_TOKEN", "malformed-secret", "Generate OWNER_API_TOKEN"),
        ("OWNER_ID", "invalid-id", "OWNER_ID must be a non-nil UUID"),
        ("OWNER_ID", str(UUID(int=0)), "OWNER_ID must be a non-nil UUID"),
        ("OWNER_TIMEZONE", "Invalid/Zone", "OWNER_TIMEZONE must be an IANA time zone"),
    ],
)
def test_invalid_owner_configuration_stops_startup(
    credentials: tuple[UUID, str],
    monkeypatch: pytest.MonkeyPatch,
    setting: str,
    value: str,
    message: str,
) -> None:
    """Проверяет отказ при запуске и безопасное сообщение о настройках."""

    monkeypatch.setenv(setting, value)
    with (
        pytest.raises(ValueError, match=message) as error,
        TestClient(create_app(TEST_URL)),
    ):
        pytest.fail("Application started with invalid owner settings")
    assert credentials[1] not in str(error.value)
    if value:
        assert value not in str(error.value)


@pytest.mark.parametrize(
    "fields",
    [
        {"user_id": str(UUID(int=2))},
        {"status": "DONE"},
        {"due_date": "2026-12-01T00:00:00"},
        {"due_at": "2026-12-01T09:30:00"},
    ],
)
def test_task_create_rejects_untrusted_fields_and_invalid_temporal_types(
    credentials: tuple[UUID, str],
    monkeypatch: pytest.MonkeyPatch,
    fields: dict[str, str],
) -> None:
    """Проверяет валидацию Pydantic, общий формат ошибок и отсутствие вставки."""

    owner, token = credentials
    owner_lookup = AsyncMock(return_value=User(id=owner, timezone=ZoneInfo("UTC")))
    create = AsyncMock()
    monkeypatch.setattr(OwnerService, "get_or_create", owner_lookup)
    monkeypatch.setattr(TaskService, "create", create)
    with TestClient(create_app(TEST_URL)) as client:
        response = client.post(
            "/tasks",
            headers={"Authorization": f"Bearer {token}"},
            json={"title": "Задача", "creation_operation_id": str(uuid4()), **fields},
        )

    assert response.status_code == 422
    assert response.json()["error"] == "request_validation_error"
    assert response.json()["request_id"] == response.headers["X-Request-ID"]
    assert all(value not in response.text for value in fields.values())
    create.assert_not_awaited()


def test_record_contract_describes_only_create_and_read() -> None:
    """Проверяет методы, схему Bearer и публичные схемы ошибок в OpenAPI."""

    spec = create_app(TEST_URL).openapi()
    paths = spec["paths"]
    assert set(paths) == {
        "/health",
        "/ready",
        "/tasks",
        "/tasks/{task_id}",
        "/ideas",
        "/notes",
        "/plans",
    }
    for path in ("/tasks", "/ideas", "/notes", "/plans", "/tasks/{task_id}"):
        operations = paths[path]
        assert set(operations) == ({"get"} if path.endswith("}") else {"get", "post"})
        for operation in operations.values():
            assert operation["security"] == [{"OwnerBearer": []}]
            for code in ("401", "422"):
                schema = operation["responses"][code]["content"]["application/json"][
                    "schema"
                ]
                assert schema["$ref"] == "#/components/schemas/ErrorResponse"


@pytest.mark.integration
async def test_http_create_list_get_and_search_are_scoped_to_configured_owner(
    database: Database,
    postgresql_test_url: URL,
    credentials: tuple[UUID, str],
    foreign_owner: UUID,
) -> None:
    """Проверяет четыре коллекции через HTTP и отделяет чужие записи и связи."""

    owner, token = credentials
    headers = {"Authorization": f"Bearer {token}"}
    owners = OwnerService(database.session_factory)
    await owners.get_or_create(foreign_owner, timezone=ZoneInfo("UTC"))
    sessions, clock = database.session_factory, SystemClock()
    foreign_plan = await PlanService(sessions, clock).create(
        foreign_owner, creation_operation_id=uuid4(), title="Чужой план"
    )
    foreign_task = await TaskService(sessions, clock).create(
        foreign_owner, creation_operation_id=uuid4(), title="Проверка 100%"
    )
    await IdeaService(sessions, clock).create(
        foreign_owner,
        creation_operation_id=uuid4(),
        title="Чужая идея",
        content="Текст",
    )
    await NoteService(sessions, clock).create(
        foreign_owner, creation_operation_id=uuid4(), content="Чужая заметка"
    )

    with TestClient(create_app(postgresql_test_url), headers=headers) as client:
        assert client.get("/tasks").json() == []
        foreign_lookup = client.get(f"/tasks/{foreign_task.id}")
        missing_lookup = client.get(f"/tasks/{uuid4()}")
        for response in (foreign_lookup, missing_lookup):
            assert response.status_code == 404
            assert response.json()["error"] == "record_not_found"

        payloads = {
            "/plans": {"title": "План", "target_date": "2026-12-01"},
            "/ideas": {"title": "Идея", "content": "Текст", "tags": ["тег"]},
            "/notes": {"content": "Заметка", "tags": ["тег"]},
            "/tasks": {"title": "Проверка 100%", "due_date": "2026-12-01"},
        }
        records = {}
        for path, payload in payloads.items():
            operation_id = str(uuid4())
            response = client.post(
                path, json={**payload, "creation_operation_id": operation_id}
            )
            assert response.status_code == 201
            record = response.json()
            assert record["creation_operation_id"] == operation_id
            assert record["version"] == 1
            assert "user_id" not in record
            assert client.get(path, params={"user_id": str(foreign_owner)}).json() == [
                record
            ]
            assert client.get(path, params={"limit": 0}).json() == []
            records[path] = record

        task = records["/tasks"]
        assert task["due_date"] == "2026-12-01"
        assert records["/plans"]["target_date"] == "2026-12-01"
        assert records["/ideas"]["tags"] == ["тег"]
        assert records["/notes"]["title"] is None
        assert client.get(f"/tasks/{task['id']}").json() == task

        denied_link = client.post(
            "/tasks",
            json={
                "title": "Чужая связь",
                "creation_operation_id": str(uuid4()),
                "plan_id": str(foreign_plan.id),
            },
        )
        assert denied_link.status_code == 404
        assert denied_link.json()["error"] == "record_not_found"

        related = client.post(
            "/tasks",
            json={
                "creation_operation_id": str(uuid4()),
                "title": "Проверка 1000",
                "plan_id": records["/plans"]["id"],
                "due_at": "2026-12-02T00:01:02+05:00",
            },
        )
        assert related.status_code == 201
        assert related.json()["due_at"] == "2026-12-01T19:01:02Z"
        assert related.json()["plan_id"] == records["/plans"]["id"]
        assert client.get(
            "/tasks", params={"query": "100%", "status": "PENDING"}
        ).json() == [task]
        assert (
            client.get("/tasks", params={"query": "100%", "status": "DONE"}).json()
            == []
        )

    profile = await owners.get_or_create(owner, timezone=ZoneInfo("UTC"))
    assert str(profile.timezone) == "Asia/Yekaterinburg"


@pytest.mark.integration
async def test_http_errors_preserve_contract_and_leave_task_unchanged(
    postgresql_test_url: URL,
    credentials: tuple[UUID, str],
    foreign_owner: UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяет конфликт UUID записи, доменную валидацию и закрытые методы записи."""

    _, token = credentials
    payload = {"title": "Исходная задача", "creation_operation_id": str(uuid4())}
    with TestClient(
        create_app(postgresql_test_url), headers={"Authorization": f"Bearer {token}"}
    ) as client:
        created = client.post("/tasks", json=payload)
        assert created.status_code == 201
        task = created.json()
        with monkeypatch.context() as patch:
            patch.setattr(_records, "uuid4", Mock(return_value=UUID(task["id"])))
            duplicate = client.post(
                "/tasks",
                json={"title": "Дубликат", "creation_operation_id": str(uuid4())},
            )
        invalid = client.post(
            "/tasks",
            json={**payload, "creation_operation_id": str(uuid4()), "title": " "},
        )
        out_of_range = client.post(
            "/tasks",
            json={
                **payload,
                "creation_operation_id": str(uuid4()),
                "due_at": "0001-01-01T00:00:00+05:00",
            },
        )
        for response, code, error in (
            (duplicate, 409, "record_conflict"),
            (invalid, 422, "invalid_input"),
            (out_of_range, 422, "invalid_input"),
        ):
            assert response.status_code == code
            assert response.json()["error"] == error
            assert response.json()["request_id"] == response.headers["X-Request-ID"]
        for method in ("PATCH", "PUT", "DELETE"):
            response = client.request(method, f"/tasks/{task['id']}")
            assert response.status_code == 405
        assert client.get("/tasks").json() == [task]
