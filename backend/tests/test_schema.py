from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import update
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from backend.app.domain.memory import IdeaStatus, PlanStatus
from backend.app.domain.task import TaskPriority, TaskStatus
from backend.app.infrastructure.db.database import Database
from backend.app.infrastructure.db.models import (
    Base,
    IdeaORM,
    NoteORM,
    PlanORM,
    TaskORM,
    UserORM,
)

NOW = datetime(2026, 3, 3, 19, tzinfo=UTC)


def test_domain_tables_registered_in_metadata() -> None:
    """Проверяет состав предметных таблиц, доступных для Alembic."""

    assert set(Base.metadata.tables) == {"users", "tasks", "ideas", "notes", "plans"}


@pytest.fixture
async def session(postgresql_test_url: URL) -> AsyncIterator[AsyncSession]:
    """Открывает сессию с откатом незавершённых записей после теста."""

    db = Database(postgresql_test_url)
    try:
        async with db.session_factory() as session:
            yield session
    finally:
        await db.engine.dispose()


def _owned_fields(user_id: UUID) -> dict[str, Any]:
    """Готовит обязательные поля новой записи для проверок схемы."""

    return {
        "id": uuid4(),
        "user_id": user_id,
        "creation_operation_id": uuid4(),
        "created_at": NOW,
        "updated_at": NOW,
    }


@pytest.fixture
async def owner(session: AsyncSession) -> UserORM:
    """Записывает владельца в текущую тестовую транзакцию."""

    user = UserORM(id=uuid4(), timezone="Asia/Yekaterinburg")
    session.add(user)
    await session.flush()
    return user


@pytest.mark.integration
async def test_domain_records_round_trip(session: AsyncSession, owner: UserORM) -> None:
    """Проверяет запись и чтение всех пяти сущностей с типами PostgreSQL."""

    target_date = date(2026, 3, 5)
    plan = PlanORM(**_owned_fields(owner.id), title="План", target_date=target_date)
    session.add(plan)
    await session.flush()

    deadline = NOW.astimezone(timezone(timedelta(hours=5)))
    task = TaskORM(
        **_owned_fields(owner.id), title="Задача", due_at=deadline, plan_id=plan.id
    )
    idea = IdeaORM(
        **_owned_fields(owner.id), title="Идея", content="Текст", tags=["личное"]
    )
    note = NoteORM(**_owned_fields(owner.id), content="Заметка")
    session.add_all([task, idea, note])
    await session.flush()
    session.expunge_all()

    stored_user = await session.get(UserORM, owner.id)
    stored_plan = await session.get(PlanORM, plan.id)
    stored_task = await session.get(TaskORM, task.id)
    stored_idea = await session.get(IdeaORM, idea.id)
    stored_note = await session.get(NoteORM, note.id)
    assert stored_user is not None and stored_user.briefing_time == time(9)
    assert stored_plan is not None and stored_plan.target_date == target_date
    assert stored_plan.status is PlanStatus.DRAFT
    assert stored_task is not None and stored_task.plan_id == plan.id
    assert stored_task.created_at.utcoffset() == timedelta(0)
    assert stored_task.due_at == NOW
    assert stored_task.due_at.utcoffset() == timedelta(0)
    assert stored_task.status is TaskStatus.PENDING
    assert stored_task.priority is TaskPriority.NORMAL
    assert stored_task.version == 1
    assert stored_task.creation_operation_id == task.creation_operation_id
    assert stored_idea is not None and stored_idea.tags == ["личное"]
    assert stored_idea.status is IdeaStatus.NEW
    assert (
        stored_note is not None and stored_note.tags == [] and stored_note.title is None
    )


@pytest.mark.integration
async def test_task_cannot_link_to_other_owners_plan(
    session: AsyncSession, owner: UserORM
) -> None:
    """Проверяет составной внешний ключ на план того же владельца."""

    other = UserORM(id=uuid4(), timezone="UTC")
    session.add(other)
    await session.flush()
    plan = PlanORM(**_owned_fields(other.id), title="Чужой план")
    session.add(plan)
    await session.flush()

    session.add(TaskORM(**_owned_fields(owner.id), title="Задача", plan_id=plan.id))
    with pytest.raises(IntegrityError, match="fk_tasks_plan_owner"):
        await session.flush()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"user_id": uuid4()}, "fk_tasks_user_id_users"),
        ({"due_date": NOW.date(), "due_at": NOW}, "ck_tasks_one_deadline"),
        ({"status": TaskStatus.DONE}, "ck_tasks_completed_status"),
        ({"completed_at": NOW}, "ck_tasks_completed_status"),
        (
            {"status": TaskStatus.DONE, "completed_at": NOW - timedelta(seconds=1)},
            "ck_tasks_completed_time",
        ),
        ({"updated_at": NOW - timedelta(seconds=1)}, "ck_tasks_timestamp_order"),
        ({"version": 0}, "ck_tasks_positive_version"),
    ],
)
async def test_database_rejects_invalid_task_row(
    session: AsyncSession, owner: UserORM, changes: dict[str, object], constraint: str
) -> None:
    """Проверяет, что ограничения защищают запись при прямом SQL INSERT."""

    values = _owned_fields(owner.id) | {"title": "Задача"} | changes
    with pytest.raises(IntegrityError, match=constraint):
        await session.execute(TaskORM.__table__.insert().values(**values))


@pytest.mark.integration
async def test_orm_version_detects_stale_update(
    session: AsyncSession, owner: UserORM
) -> None:
    """Проверяет рост версии при flush и отказ устаревшего изменения."""

    task = TaskORM(**_owned_fields(owner.id), title="Первый заголовок")
    session.add(task)
    await session.flush()
    task.title = "Второй заголовок"
    await session.flush()
    assert task.version == 2

    # Изменяем версию строки без обновления уже загруженного объекта.
    await session.execute(
        update(TaskORM)
        .where(TaskORM.id == task.id)
        .values(version=3)
        .execution_options(synchronize_session=False)
    )
    task.title = "Устаревшее изменение"
    with pytest.raises(StaleDataError):
        await session.flush()
