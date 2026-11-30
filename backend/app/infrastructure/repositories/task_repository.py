from uuid import UUID

from sqlalchemy import or_

from backend.app.domain.task import Task, TaskStatus
from backend.app.infrastructure.db.models import TaskORM
from backend.app.infrastructure.repositories._owned_repository import (
    _owned_values,
    _OwnedRepository,
)


class TaskRepository(_OwnedRepository[Task, TaskORM]):
    """Сохраняет и читает задачи владельца вместе с дедлайнами и планом."""

    _row_type = TaskORM

    async def list_for_owner(
        self,
        user_id: UUID,
        *,
        limit: int | None = None,
        status: TaskStatus | None = None,
    ) -> list[Task]:
        """Возвращает задачи владельца с необязательным фильтром по статусу."""

        filters = () if status is None else (TaskORM.status == status,)
        return await self._list(user_id, limit, *filters)

    async def search(
        self,
        user_id: UUID,
        query: str,
        *,
        status: TaskStatus | None = None,
        limit: int | None = None,
    ) -> list[Task]:
        """Ищет буквальную подстроку в заголовке и описании задач владельца."""

        matches = or_(
            TaskORM.title.icontains(query, autoescape=True),
            TaskORM.description.icontains(query, autoescape=True),
        )
        filters = (matches,) if status is None else (matches, TaskORM.status == status)
        return await self._list(user_id, limit, *filters)

    @staticmethod
    def _to_row(record: Task) -> TaskORM:
        """Переносит состояние новой задачи в форму строки PostgreSQL."""

        return TaskORM(
            **_owned_values(record),
            title=record.title,
            description=record.description,
            status=record.status,
            priority=record.priority,
            due_date=record.due_date,
            due_at=record.due_at,
            plan_id=record.plan_id,
            completed_at=record.completed_at,
        )

    @staticmethod
    def _to_domain(row: TaskORM) -> Task:
        """Восстанавливает задачу, сохраняя типы обоих видов дедлайна."""

        return Task(
            **_owned_values(row),
            title=row.title,
            description=row.description,
            status=row.status,
            priority=row.priority,
            due_date=row.due_date,
            due_at=row.due_at,
            plan_id=row.plan_id,
            completed_at=row.completed_at,
        )
