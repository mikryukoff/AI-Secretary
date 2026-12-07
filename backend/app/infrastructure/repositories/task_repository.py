from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import Select, and_, literal, or_, select
from sqlalchemy.sql.elements import ColumnElement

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

    async def due_sections(
        self,
        user_id: UUID,
        *,
        local_day: date,
        start: datetime,
        end: datetime,
        now: datetime,
        limit: int,
    ) -> tuple[list[Task], list[Task]]:
        """Выбирает две непересекающиеся секции в одном снимке PostgreSQL."""

        ordering = (
            TaskORM.due_at.asc().nulls_last(),
            TaskORM.due_date.asc().nulls_last(),
            TaskORM.id.asc(),
        )

        def section(name: str, predicate: ColumnElement[bool]) -> Select[UUID, str]:
            """Ограничивает число подходящих ID до объединения секций."""

            return (
                select(TaskORM.id, literal(name).label("section"))
                .where(
                    TaskORM.user_id == user_id,
                    TaskORM.status.in_((TaskStatus.PENDING, TaskStatus.IN_PROGRESS)),
                    predicate,
                )
                .order_by(*ordering)
                .limit(limit)
            )

        today = section(
            "today",
            or_(
                TaskORM.due_date == local_day,
                and_(
                    TaskORM.due_at >= start, TaskORM.due_at < end, TaskORM.due_at > now
                ),
            ),
        )
        overdue = section(
            "overdue", or_(TaskORM.due_date < local_day, TaskORM.due_at <= now)
        )
        candidates = today.union_all(overdue).subquery()
        rows = await self._session.execute(
            select(TaskORM, candidates.c.section)
            .join(candidates, TaskORM.id == candidates.c.id)
            .order_by(*ordering)
        )
        sections: dict[str, list[Task]] = {"today": [], "overdue": []}
        for row, name in rows:
            sections[name].append(self._to_domain(row))
        return sections["today"], sections["overdue"]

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
