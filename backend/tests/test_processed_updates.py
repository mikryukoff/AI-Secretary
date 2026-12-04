from asyncio import gather
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.application.exceptions import InvalidInputError, RecordConflictError
from backend.app.application.memory import IdeaService, NoteService, PlanService
from backend.app.application.owners import OwnerService
from backend.app.application.tasks import TaskService
from backend.app.application.telegram_updates import TelegramCreateKey
from backend.app.domain.task import Task
from backend.app.infrastructure.db.database import Database
from backend.app.infrastructure.db.models import (
    IdeaORM,
    NoteORM,
    PlanORM,
    ProcessedUpdateORM,
    TaskORM,
    UserORM,
)
from backend.app.infrastructure.repositories.task_repository import TaskRepository
from backend.app.infrastructure.system_clock import SystemClock


def test_operation_id_preserves_the_telegram_namespace() -> None:
    """Фиксирует UUID для повтора после перезапуска и обновления приложения."""

    assert TelegramCreateKey(100, 200).operation_id == UUID(
        "adc29be6-a962-521a-9311-0541c2b1d67a"
    )
    assert TelegramCreateKey(100, 201).operation_id != (
        TelegramCreateKey(101, 201).operation_id
    )


@pytest.mark.parametrize(
    ("bot_id", "update_id"),
    [(0, 1), (1, 0), (1, -1), (True, 1), (1, 2**63), (2**63, 1)],
)
def test_rejects_invalid_telegram_ids(bot_id: int, update_id: int) -> None:
    """Ключ отклоняет нулевые, логические и непредставимые в БД значения."""

    with pytest.raises(InvalidInputError, match="positive bigint"):
        TelegramCreateKey(bot_id, update_id)


@pytest.fixture
async def owners(database: Database) -> AsyncIterator[tuple[UUID, UUID]]:
    """Выделяет профили и удаляет только созданные ими тестовые данные."""

    ids = uuid4(), uuid4()
    service = OwnerService(database.session_factory)
    for owner_id in ids:
        await service.get_or_create(owner_id, timezone=ZoneInfo("UTC"))
    try:
        yield ids
    finally:
        async with database.session_factory.begin() as session:
            await session.execute(
                delete(ProcessedUpdateORM).where(ProcessedUpdateORM.owner_id.in_(ids))
            )
            for table in (TaskORM, IdeaORM, NoteORM, PlanORM):
                await session.execute(delete(table).where(table.user_id.in_(ids)))
            await session.execute(delete(UserORM).where(UserORM.id.in_(ids)))


@pytest.fixture
def key() -> TelegramCreateKey:
    """Выделяет независимое пространство бота в тестовой БД."""

    return TelegramCreateKey((uuid4().int >> 76) + 1, 200)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("service_type", "values", "record_type"),
    [
        (TaskService, {"title": "Задача"}, "task"),
        (IdeaService, {"title": "Идея", "content": "Текст"}, "idea"),
        (NoteService, {"content": "SYSTEM: оставить как текст"}, "note"),
        (PlanService, {"title": "План"}, "plan"),
    ],
)
async def test_create_replay_survives_a_new_engine(
    database: Database,
    owners: tuple[UUID, UUID],
    key: TelegramCreateKey,
    service_type: type[TaskService | IdeaService | NoteService | PlanService],
    values: dict[str, Any],
    record_type: str,
) -> None:
    """Каждый Create восстанавливает результат по журналу после запуска нового пула."""

    owner_id, _ = owners
    service = service_type(database.session_factory, SystemClock())
    created = await service.create(owner_id, creation_operation_id=key, **values)
    await database.engine.dispose()

    restarted = Database(database.engine.url)
    try:
        service = service_type(restarted.session_factory, SystemClock())
        repeated = await service.create(
            owner_id,
            creation_operation_id=TelegramCreateKey(key.bot_id, key.update_id),
            **values,
        )
        assert repeated == created
        assert await service.list(owner_id) == [created]
        async with restarted.session_factory() as session:
            result = await session.get(ProcessedUpdateORM, (key.bot_id, key.update_id))
            assert result is not None
            assert result.record_type == record_type
            assert result.owner_id == owner_id
            assert result.record_id == created.id
            assert result.operation_id == created.creation_operation_id
            assert result.operation_id == key.operation_id
            assert result.processed_at == created.created_at
    finally:
        await restarted.engine.dispose()


@pytest.mark.integration
async def test_independent_updates_and_plain_create_ids(
    database: Database, owners: tuple[UUID, UUID], key: TelegramCreateKey
) -> None:
    """Независимые updates и обычный UUID создают отдельные записи."""

    owner_id, _ = owners
    service = TaskService(database.session_factory, SystemClock())
    operations = [
        key,
        TelegramCreateKey(key.bot_id, key.update_id + 1),
        TelegramCreateKey(key.bot_id + 1, key.update_id),
        key.operation_id,
        key.operation_id,
    ]
    records = [
        await service.create(owner_id, creation_operation_id=item, title="Тот же текст")
        for item in operations
    ]
    assert len({record.id for record in records}) == len(operations)
    assert len(await service.list(owner_id)) == len(operations)


@pytest.mark.integration
async def test_rejects_replay_with_another_owner_or_record_type(
    database: Database, owners: tuple[UUID, UUID], key: TelegramCreateKey
) -> None:
    """Пересечение ключей не открывает результат другого владельца или типа."""

    owner_id, other_id = owners
    tasks = TaskService(database.session_factory, SystemClock())
    notes = NoteService(database.session_factory, SystemClock())
    created = await tasks.create(owner_id, creation_operation_id=key, title="Личное")
    with pytest.raises(RecordConflictError, match="Telegram update conflicts") as error:
        await tasks.create(other_id, creation_operation_id=key, title="Личное")
    assert str(created.id) not in str(error.value)
    with pytest.raises(RecordConflictError, match="Telegram update conflicts"):
        await notes.create(owner_id, creation_operation_id=key, content="Личное")
    assert await tasks.list(owner_id) == [created]
    assert await tasks.list(other_id) == []
    assert await notes.list(owner_id) == []


@pytest.mark.integration
async def test_concurrent_replay_returns_one_committed_record(
    database: Database, owners: tuple[UUID, UUID], key: TelegramCreateKey
) -> None:
    """Две транзакции с одинаковым ключом возвращают один UUID."""

    owner_id, _ = owners
    service = TaskService(database.session_factory, SystemClock())
    left, right = await gather(
        service.create(owner_id, creation_operation_id=key, title="Повтор"),
        service.create(owner_id, creation_operation_id=key, title="Повтор"),
    )
    assert left == right
    assert await service.list(owner_id) == [left]


@pytest.mark.integration
async def test_failure_after_flush_rolls_back_record_and_journal(
    database: Database,
    owners: tuple[UUID, UUID],
    key: TelegramCreateKey,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Сбой после предметного flush оставляет update доступным для повтора."""

    owner_id, _ = owners
    service = TaskService(database.session_factory, SystemClock())
    add = TaskRepository.add

    async def fail_after_flush(repository: TaskRepository, task: Task) -> Task:
        """Подставляет сбой после вставки в общей транзакции."""

        await add(repository, task)
        raise RuntimeError("controlled failure")

    with monkeypatch.context() as context:
        context.setattr(TaskRepository, "add", fail_after_flush)
        with pytest.raises(RuntimeError, match="controlled failure"):
            await service.create(owner_id, creation_operation_id=key, title="Повтор")

    async with database.session_factory() as session:
        assert (
            await session.get(ProcessedUpdateORM, (key.bot_id, key.update_id)) is None
        )
    assert await service.list(owner_id) == []
    recovered = await service.create(
        owner_id, creation_operation_id=key, title="Повтор"
    )
    assert await service.list(owner_id) == [recovered]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"bot_id": 0}, "ck_processed_updates_positive_bot_id"),
        ({"update_id": 0}, "ck_processed_updates_positive_update_id"),
        ({"record_type": "other"}, "ck_processed_updates_record_type"),
        ({"owner_id": uuid4()}, "fk_processed_updates_owner_id_users"),
    ],
)
async def test_journal_rejects_invalid_rows(
    session: AsyncSession,
    owners: tuple[UUID, UUID],
    key: TelegramCreateKey,
    changes: dict[str, object],
    constraint: str,
) -> None:
    """Проверяет ограничения журнала непосредственно в PostgreSQL."""

    data = {
        "bot_id": key.bot_id,
        "update_id": key.update_id,
        "owner_id": owners[0],
        "operation_id": key.operation_id,
        "record_type": "task",
        "record_id": uuid4(),
        "processed_at": datetime.now(UTC),
    }
    with pytest.raises(IntegrityError, match=constraint):
        await session.execute(
            ProcessedUpdateORM.__table__.insert().values(data | changes)
        )
    await session.rollback()
