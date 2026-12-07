from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.application._records import (
    _RecordsService,
    _require_owner,
    _validate_input,
    _validate_selection,
)
from backend.app.application.exceptions import InvalidInputError, RecordNotFoundError
from backend.app.application.telegram_updates import TelegramCreateKey
from backend.app.domain._validation import require_text
from backend.app.domain.task import Task, TaskPriority, TaskStatus
from backend.app.infrastructure.repositories.memory_repository import PlanRepository
from backend.app.infrastructure.repositories.task_repository import TaskRepository
from backend.app.infrastructure.repositories.user_repository import UserRepository


def _validate_status(status: TaskStatus | None) -> None:
    """Допускает фильтр по известному статусу задачи."""

    if status is not None and not isinstance(status, TaskStatus):
        raise InvalidInputError("status must be a TaskStatus")


class TaskService(_RecordsService[Task]):
    """Выполняет создание, чтение, список и SQL-поиск задач владельца."""

    _repository = TaskRepository
    _record_type = "task"

    async def create(
        self,
        user_id: UUID,
        *,
        creation_operation_id: UUID | TelegramCreateKey,
        title: str,
        description: str | None = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        due_date: date | None = None,
        due_at: datetime | None = None,
        plan_id: UUID | None = None,
    ) -> Task:
        """Создаёт новую задачу с заданным видом дедлайна и необязательным планом."""

        with _validate_input():
            task = Task(
                **self._new_fields(user_id, creation_operation_id),
                title=title,
                description=description,
                priority=priority,
                due_date=due_date,
                due_at=due_at,
                plan_id=plan_id,
            )
        return await self._insert(task, creation_operation_id)

    async def _check_create(self, session: AsyncSession, record: Task) -> None:
        """Проверяет владельца и доступность привязанного плана перед вставкой."""

        await super()._check_create(session, record)
        if record.plan_id is not None:
            plan = await PlanRepository(session).get(
                record.plan_id, user_id=record.user_id
            )
            if plan is None:
                raise RecordNotFoundError("Plan not found")
            record.validate_plan(plan)

    async def list(
        self,
        user_id: UUID,
        *,
        limit: int | None = None,
        status: TaskStatus | None = None,
    ) -> list[Task]:
        """Перечисляет задачи владельца с фильтром по статусу."""

        _validate_selection(user_id, limit)
        _validate_status(status)
        async with self._sessions.begin() as session:
            await _require_owner(session, user_id)
            return await TaskRepository(session).list_for_owner(
                user_id, status=status, limit=limit
            )

    async def search(
        self,
        user_id: UUID,
        query: str,
        *,
        status: TaskStatus | None = None,
        limit: int | None = None,
    ) -> list[Task]:
        """Ищет непустую буквальную подстроку в заголовках и описаниях задач."""

        _validate_selection(user_id, limit)
        _validate_status(status)
        with _validate_input():
            require_text(query, "query")
        async with self._sessions.begin() as session:
            await _require_owner(session, user_id)
            return await TaskRepository(session).search(
                user_id, query.strip(), status=status, limit=limit
            )

    async def today(
        self, user_id: UUID, *, limit: int
    ) -> tuple[list[Task], list[Task]]:
        """Возвращает задачи текущего локального дня и просроченные отдельно."""

        _validate_selection(user_id, limit)
        async with self._sessions.begin() as session:
            owner = await UserRepository(session).get(user_id)
            if owner is None:
                raise RecordNotFoundError("Owner not found")
            now = self._clock.now().astimezone(UTC)
            local_day = now.astimezone(owner.timezone).date()
            start = datetime.combine(local_day, time.min, owner.timezone)
            end = datetime.combine(
                local_day + timedelta(days=1), time.min, owner.timezone
            )
            return await TaskRepository(session).due_sections(
                user_id,
                local_day=local_day,
                start=start.astimezone(UTC),
                end=end.astimezone(UTC),
                now=now,
                limit=limit,
            )
