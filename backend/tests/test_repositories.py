from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.domain._record import OwnedRecord
from backend.app.domain.memory import Idea, Note, Plan
from backend.app.domain.task import Task, TaskPriority, TaskStatus
from backend.app.domain.user import User
from backend.app.infrastructure.db.database import Database
from backend.app.infrastructure.db.models import _OwnedColumns
from backend.app.infrastructure.repositories._owned_repository import _OwnedRepository
from backend.app.infrastructure.repositories.memory_repository import (
    IdeaRepository,
    NoteRepository,
    PlanRepository,
)
from backend.app.infrastructure.repositories.task_repository import TaskRepository
from backend.app.infrastructure.repositories.user_repository import UserRepository

pytestmark = pytest.mark.integration
NOW = datetime(2026, 3, 3, 19, tzinfo=UTC)


@pytest.fixture
async def owners(session: AsyncSession) -> tuple[User, User]:
    """Создаёт двух владельцев для проверки изоляции записей."""

    repository = UserRepository(session)
    first = User(
        id=uuid4(),
        timezone=ZoneInfo("Asia/Yekaterinburg"),
        telegram_user_id=uuid4().int % (2**63 - 1) + 1,
        briefing_time=time(8, 45),
        briefing_enabled=False,
    )
    second = User(id=uuid4(), timezone=ZoneInfo("UTC"))
    await repository.add(first)
    await repository.add(second)
    return first, second


def _record_fields(user_id: UUID, created_at: datetime = NOW) -> dict[str, Any]:
    """Создаёт уникальные идентификаторы и даты записи заданного владельца."""

    return {
        "id": uuid4(),
        "user_id": user_id,
        "creation_operation_id": uuid4(),
        "created_at": created_at,
        "updated_at": created_at,
    }


async def test_user_repository_loads_owner_settings(
    session: AsyncSession, owners: tuple[User, User]
) -> None:
    """Проверяет преобразование IANA-зоны и настроек брифинга при чтении."""

    first, second = owners
    repository = UserRepository(session)

    assert await repository.get(first.id) == first
    assert await repository.get(second.id) == second
    assert await repository.get(uuid4()) is None


@pytest.mark.parametrize(
    ("repository_type", "record_type", "values"),
    [
        (
            TaskRepository,
            Task,
            {
                "title": "Задача",
                "description": "Описание",
                "priority": TaskPriority.HIGH,
                "due_at": NOW + timedelta(days=1),
            },
        ),
        (
            IdeaRepository,
            Idea,
            {"title": "Идея", "content": "Текст", "tags": ("план",)},
        ),
        (NoteRepository, Note, {"content": "Заметка", "tags": ("важно", "личное")}),
        (
            PlanRepository,
            Plan,
            {
                "title": "План",
                "description": "Описание",
                "target_date": date(2026, 3, 5),
            },
        ),
    ],
)
async def test_repository_round_trip_and_owner_scope[
    Record: OwnedRecord,
    Row: _OwnedColumns,
](
    session: AsyncSession,
    owners: tuple[User, User],
    repository_type: type[_OwnedRepository[Record, Row]],
    record_type: type[Record],
    values: dict[str, Any],
) -> None:
    """Проверяет маппинг, изоляцию владельцев, строгий порядок и лимит."""

    first, second = owners
    repository = repository_type(session)
    older = record_type(**_record_fields(first.id, NOW - timedelta(days=1)), **values)
    newer = record_type(**_record_fields(first.id), **values)
    peer = record_type(**_record_fields(first.id), **values)
    other = record_type(**_record_fields(second.id, NOW + timedelta(days=1)), **values)
    for record in (older, newer, peer, other):
        assert await repository.add(record) == record
    session.expunge_all()

    assert await repository.get(newer.id, user_id=first.id) == newer
    assert await repository.get(newer.id, user_id=second.id) is None
    assert await repository.get(uuid4(), user_id=first.id) is None
    ordered = sorted([newer, peer], key=lambda record: record.id, reverse=True)
    assert await repository.list_for_owner(first.id) == [*ordered, older]
    assert await repository.list_for_owner(first.id, limit=1) == ordered[:1]
    assert await repository.list_for_owner(second.id) == [other]


async def test_task_repository_filters_by_status_and_owner(
    session: AsyncSession, owners: tuple[User, User]
) -> None:
    """Проверяет фильтр статуса вместе с областью владельца."""

    first, second = owners
    repository = TaskRepository(session)
    plan = Plan(**_record_fields(first.id), title="Связанный план")
    await PlanRepository(session).add(plan)
    pending = Task(**_record_fields(first.id), title="В очереди")
    active = Task(
        **_record_fields(first.id),
        title="В работе",
        status=TaskStatus.IN_PROGRESS,
        plan_id=plan.id,
        due_date=date(2026, 3, 5),
    )
    other = Task(
        **_record_fields(second.id), title="Чужая", status=TaskStatus.IN_PROGRESS
    )
    for task in (pending, active, other):
        await repository.add(task)

    assert await repository.list_for_owner(first.id, status=TaskStatus.IN_PROGRESS) == [
        active
    ]


async def test_add_rejects_existing_version(
    session: AsyncSession, owners: tuple[User, User]
) -> None:
    """Проверяет отказ до SQL при попытке добавить запись с версией выше первой."""

    owner, _ = owners
    tasks = TaskRepository(session)
    task = Task(**_record_fields(owner.id), title="Версионная задача", version=2)

    with pytest.raises(ValueError, match="version 1"):
        await tasks.add(task)
    assert await tasks.get(task.id, user_id=owner.id) is None


async def test_repository_inserts_are_owned_by_the_caller_transaction(
    database: Database, session: AsyncSession, owners: tuple[User, User]
) -> None:
    """Проверяет видимость до commit и исчезновение записей после rollback."""

    owner, _ = owners
    tasks = TaskRepository(session)
    task = Task(**_record_fields(owner.id), title="Незафиксированная задача")
    await tasks.add(task)
    assert await tasks.get(task.id, user_id=owner.id) == task

    async with database.session_factory() as observer:
        assert await UserRepository(observer).get(owner.id) is None
        assert await TaskRepository(observer).get(task.id, user_id=owner.id) is None

    await session.rollback()
    assert await UserRepository(session).get(owner.id) is None
    assert await tasks.get(task.id, user_id=owner.id) is None


async def test_repository_propagates_integrity_failure_for_caller_rollback(
    session: AsyncSession, owners: tuple[User, User]
) -> None:
    """Проверяет передачу ошибки ключа и сохранение границы общей транзакции."""

    owner, _ = owners
    tasks = TaskRepository(session)
    task = Task(**_record_fields(owner.id), title="Задача")
    await tasks.add(task)
    with pytest.raises(IntegrityError, match="pk_tasks"):
        await tasks.add(task)

    assert not session.is_active
    await session.rollback()
    assert await tasks.get(task.id, user_id=owner.id) is None
