import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest.mock import Mock
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.application import _records
from backend.app.application.exceptions import (
    InvalidInputError,
    RecordConflictError,
    RecordNotFoundError,
)
from backend.app.application.memory import IdeaService, NoteService, PlanService
from backend.app.application.owners import OwnerService
from backend.app.application.tasks import TaskService
from backend.app.domain.task import Task, TaskStatus
from backend.app.infrastructure.db.database import Database
from backend.app.infrastructure.db.models import (
    IdeaORM,
    NoteORM,
    PlanORM,
    TaskORM,
    UserORM,
)
from backend.app.infrastructure.repositories.task_repository import TaskRepository

NOW = datetime(2026, 3, 3, 19, tzinfo=UTC)


@dataclass(frozen=True)
class FixedClock:
    """Передаёт предсказуемое время в прикладные сценарии."""

    def now(self) -> datetime:
        """Возвращает фиксированный момент создания."""

        return NOW


@pytest.fixture
async def owner_ids(database: Database) -> AsyncIterator[tuple[UUID, UUID]]:
    """Выделяет UUID владельцев и очищает их записи после теста."""

    ids = uuid4(), uuid4()
    try:
        yield ids
    finally:
        async with database.session_factory.begin() as session:
            for model in (TaskORM, IdeaORM, NoteORM, PlanORM):
                await session.execute(delete(model).where(model.user_id.in_(ids)))
            await session.execute(delete(UserORM).where(UserORM.id.in_(ids)))


async def test_creation_validates_deadlines_before_opening_transaction() -> None:
    """Проверяет отказ при двух видах дедлайна до обращения к БД."""

    sessions = Mock(spec=async_sessionmaker)
    with pytest.raises(InvalidInputError, match="mutually exclusive"):
        await TaskService(sessions, FixedClock()).create(
            uuid4(),
            creation_operation_id=uuid4(),
            title="Задача",
            due_at=NOW,
            due_date=NOW.date(),
        )
    sessions.begin.assert_not_called()


@pytest.mark.integration
async def test_today_scopes_sorts_and_limits_both_sections(
    database: Database, owner_ids: tuple[UUID, UUID]
) -> None:
    """Проверяет активные статусы, изоляцию и независимый лимит секций."""

    owner_id, other_id = owner_ids
    async with database.session_factory.begin() as session:
        for user_id in owner_ids:
            session.add(UserORM(id=user_id, timezone="Asia/Yekaterinburg"))
        await session.flush()

        def task(
            title: str,
            due_at: datetime,
            *,
            user_id: UUID = owner_id,
            status: TaskStatus = TaskStatus.PENDING,
        ) -> TaskORM:
            """Готовит тестовую строку с допустимым состоянием и сроком."""

            return TaskORM(
                id=uuid4(),
                user_id=user_id,
                creation_operation_id=uuid4(),
                title=title,
                status=status,
                due_at=due_at,
                created_at=NOW,
                updated_at=NOW,
                completed_at=NOW if status is TaskStatus.DONE else None,
            )

        for index in reversed(range(12)):
            session.add(task(f"today-{index}", NOW + timedelta(minutes=index + 1)))
            session.add(
                task(
                    f"overdue-{index}",
                    NOW - timedelta(minutes=20 - index),
                    status=TaskStatus.IN_PROGRESS,
                )
            )
        session.add_all(
            [
                task("чужая", NOW + timedelta(seconds=1), user_id=other_id),
                task("завершена", NOW + timedelta(seconds=2), status=TaskStatus.DONE),
                task("отменена", NOW - timedelta(hours=1), status=TaskStatus.CANCELLED),
            ]
        )

    service = TaskService(database.session_factory, FixedClock())
    today, overdue = await service.today(owner_id, limit=11)
    assert [item.title for item in today] == [f"today-{index}" for index in range(11)]
    assert [item.title for item in overdue] == [
        f"overdue-{index}" for index in range(11)
    ]
    assert await service.today(owner_id, limit=0) == ([], [])
    with pytest.raises(RecordNotFoundError):
        await service.today(uuid4(), limit=11)


@pytest.mark.parametrize("query", ["", "   "])
async def test_search_rejects_an_empty_query(query: str) -> None:
    """Проверяет отказ при поиске без текста."""

    sessions = Mock(spec=async_sessionmaker)
    with pytest.raises(InvalidInputError, match="query"):
        await TaskService(sessions, FixedClock()).search(uuid4(), query)
    sessions.begin.assert_not_called()


async def test_list_rejects_negative_limit() -> None:
    """Проверяет отказ при неверном лимите до запроса к БД."""

    sessions = Mock(spec=async_sessionmaker)
    with pytest.raises(InvalidInputError, match="limit"):
        await NoteService(sessions, FixedClock()).list(uuid4(), limit=-1)
    sessions.begin.assert_not_called()


@pytest.mark.parametrize(
    ("service_type", "values", "field"),
    [
        (TaskService, {"title": "Черновик\x00"}, "title"),
        (TaskService, {"title": "Задача", "description": "Текст\x00"}, "description"),
        (IdeaService, {"title": "Идея", "content": "Текст\x00"}, "content"),
        (
            IdeaService,
            {"title": "Идея", "content": "Текст", "tags": ("тег\x00",)},
            "tag",
        ),
        (NoteService, {"content": "Текст", "title": "Заголовок\x00"}, "title"),
        (PlanService, {"title": "План", "description": "Текст\x00"}, "description"),
    ],
)
async def test_create_rejects_nul_before_database(
    service_type: type[TaskService | IdeaService | NoteService | PlanService],
    values: dict[str, Any],
    field: str,
) -> None:
    """Проверяет, что текст с NUL вызывает ошибку 422 до открытия сессии."""

    sessions = Mock(spec=async_sessionmaker)
    service = service_type(sessions, FixedClock())
    with pytest.raises(InvalidInputError, match=f"{field}.*NUL") as error:
        await service.create(uuid4(), creation_operation_id=uuid4(), **values)
    assert error.value.status_code == 422
    assert error.value.error_code == "invalid_input"
    sessions.begin.assert_not_called()


async def test_search_rejects_nul_before_database() -> None:
    """Проверяет отказ до SQL при NUL в поисковой строке."""

    sessions = Mock(spec=async_sessionmaker)
    with pytest.raises(InvalidInputError, match="query.*NUL"):
        await TaskService(sessions, FixedClock()).search(uuid4(), "Поиск\x00")
    sessions.begin.assert_not_called()


@pytest.mark.parametrize("limit", [2**63, 10**20])
async def test_list_rejects_limit_above_postgresql_range(limit: int) -> None:
    """Проверяет отказ до SQL для лимита вне диапазона PostgreSQL bigint."""

    sessions = Mock(spec=async_sessionmaker)
    with pytest.raises(InvalidInputError, match="limit") as error:
        await NoteService(sessions, FixedClock()).list(uuid4(), limit=limit)
    assert error.value.status_code == 422
    assert error.value.error_code == "invalid_input"
    sessions.begin.assert_not_called()


@pytest.mark.integration
async def test_maximum_limit_and_empty_description_work_on_postgresql(
    database: Database, owner_ids: tuple[UUID, UUID]
) -> None:
    """Проверяет верхнюю границу лимита и допустимость пустого описания."""

    owner, _ = owner_ids
    await OwnerService(database.session_factory).get_or_create(
        owner, timezone=ZoneInfo("UTC")
    )
    tasks = TaskService(database.session_factory, FixedClock())
    task = await tasks.create(
        owner, creation_operation_id=uuid4(), title="Проверка", description=""
    )
    assert task.description == ""
    assert await tasks.list(owner, limit=2**63 - 1) == [task]


@pytest.mark.integration
async def test_get_or_create_owner_is_safe_for_concurrent_calls(
    database: Database, owner_ids: tuple[UUID, UUID]
) -> None:
    """Проверяет, что параллельные вызовы получают один профиль владельца."""

    service = OwnerService(database.session_factory)
    owner_id, _ = owner_ids
    first, second = await asyncio.gather(
        service.get_or_create(owner_id, timezone=ZoneInfo("UTC")),
        service.get_or_create(owner_id, timezone=ZoneInfo("Asia/Yekaterinburg")),
    )
    assert first == second
    assert first.id == owner_id
    assert (
        await service.get_or_create(owner_id, timezone=ZoneInfo("Europe/Moscow"))
        == first
    )


@pytest.mark.integration
@pytest.mark.parametrize(
    ("service_type", "values"),
    [
        (TaskService, {"title": "Задача", "due_date": date(2026, 3, 10)}),
        (IdeaService, {"title": "Идея", "content": "Текст", "tags": ("дом",)}),
        (NoteService, {"content": "Заметка", "tags": ("важное",)}),
        (PlanService, {"title": "План", "target_date": date(2026, 3, 20)}),
    ],
)
async def test_create_get_list_commit_and_enforce_owner_scope(
    database: Database,
    owner_ids: tuple[UUID, UUID],
    service_type: type[TaskService | IdeaService | NoteService | PlanService],
    values: dict[str, Any],
) -> None:
    """Проверяет фиксацию создания и чтение отдельными сценариями."""

    owner, other = owner_ids
    owners = OwnerService(database.session_factory)
    for user_id in owner_ids:
        await owners.get_or_create(user_id, timezone=ZoneInfo("UTC"))

    service = service_type(database.session_factory, FixedClock())
    operation_id = uuid4()
    record = await service.create(owner, creation_operation_id=operation_id, **values)
    assert record.user_id == owner and record.creation_operation_id == operation_id
    assert record.created_at == record.updated_at == NOW
    assert await service.get(owner, record.id) == record
    assert await service.list(owner, limit=1) == [record]
    assert await service.list(other) == []
    with pytest.raises(RecordNotFoundError):
        await service.get(other, record.id)


@pytest.mark.integration
async def test_create_task_requires_a_plan_from_the_same_owner(
    database: Database, owner_ids: tuple[UUID, UUID]
) -> None:
    """Проверяет изоляцию плана и отсутствие записи после отклонения операции."""

    owner, other = owner_ids
    for user_id in owner_ids:
        await OwnerService(database.session_factory).get_or_create(
            user_id,
            timezone=ZoneInfo("UTC"),
        )
    tasks = TaskService(database.session_factory, FixedClock())
    plan = await PlanService(database.session_factory, FixedClock()).create(
        other,
        creation_operation_id=uuid4(),
        title="План",
    )
    with pytest.raises(RecordNotFoundError, match="Plan"):
        await tasks.create(
            owner, creation_operation_id=uuid4(), title="Задача", plan_id=plan.id
        )
    assert await tasks.list(owner) == []
    task = await tasks.create(
        other, creation_operation_id=uuid4(), title="Задача", plan_id=plan.id
    )
    assert task.plan_id == plan.id


@pytest.mark.integration
async def test_search_is_literal_case_insensitive_and_owner_scoped(
    database: Database, owner_ids: tuple[UUID, UUID]
) -> None:
    """Проверяет поиск в обоих полях, экранирование, статус и лимит."""

    owner, other = owner_ids
    for user_id in owner_ids:
        await OwnerService(database.session_factory).get_or_create(
            user_id,
            timezone=ZoneInfo("UTC"),
        )
    tasks = TaskService(database.session_factory, FixedClock())
    by_title = await tasks.create(
        owner, creation_operation_id=uuid4(), title="100%_ГОТОВ"
    )
    by_description = await tasks.create(
        owner,
        creation_operation_id=uuid4(),
        title="Отчёт",
        description="100%_готов",
    )
    await tasks.create(owner, creation_operation_id=uuid4(), title="100XXГОТОВ")
    await tasks.create(other, creation_operation_id=uuid4(), title="100%_ГОТОВ")
    expected = sorted(
        [by_title, by_description], key=lambda task: task.id, reverse=True
    )
    assert await tasks.search(owner, "100%_готов") == expected
    assert (
        await tasks.search(owner, "100%_готов", status=TaskStatus.PENDING, limit=1)
        == expected[:1]
    )
    assert await tasks.search(owner, "100%_готов", status=TaskStatus.DONE) == []
    assert await tasks.list(owner, status=TaskStatus.DONE) == []


@pytest.mark.integration
async def test_creation_rolls_back_after_flush(
    database: Database, owner_ids: tuple[UUID, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Проверяет откат реальной вставки при сбое после flush."""

    owner, _ = owner_ids
    await OwnerService(database.session_factory).get_or_create(
        owner, timezone=ZoneInfo("UTC")
    )
    tasks = TaskService(database.session_factory, FixedClock())
    add = TaskRepository.add

    async def fail_after_insert(repository: TaskRepository, task: Task) -> Task:
        """Вставляет задачу и имитирует последующий сбой сценария."""

        await add(repository, task)
        raise RuntimeError("after flush")

    monkeypatch.setattr(TaskRepository, "add", fail_after_insert)
    with pytest.raises(RuntimeError, match="after flush"):
        await tasks.create(owner, creation_operation_id=uuid4(), title="Откат")
    assert await tasks.list(owner) == []


@pytest.mark.integration
async def test_create_requires_an_existing_owner(
    database: Database, owner_ids: tuple[UUID, UUID]
) -> None:
    """Проверяет отказ при записи без существующего профиля."""

    owner, _ = owner_ids
    notes = NoteService(database.session_factory, FixedClock())
    with pytest.raises(RecordNotFoundError, match="Owner"):
        await notes.create(owner, creation_operation_id=uuid4(), content="Текст")


@pytest.mark.integration
async def test_conflict_preserves_previous_transaction(
    database: Database, owner_ids: tuple[UUID, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Проверяет безопасную ошибку при нарушении ключа и сохранность первой записи."""

    owner, _ = owner_ids
    await OwnerService(database.session_factory).get_or_create(
        owner, timezone=ZoneInfo("UTC")
    )
    tasks = TaskService(database.session_factory, FixedClock())
    first = await tasks.create(owner, creation_operation_id=uuid4(), title="Первая")
    monkeypatch.setattr(_records, "uuid4", lambda: first.id)
    with pytest.raises(RecordConflictError) as error:
        await tasks.create(owner, creation_operation_id=uuid4(), title="Дубликат")
    assert error.value.error_code == "record_conflict"
    assert error.value.details == {}
    assert await tasks.list(owner) == [first]
