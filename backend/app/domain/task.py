from dataclasses import dataclass, replace
from datetime import date, datetime
from enum import StrEnum
from typing import Self
from uuid import UUID

from backend.app.domain._record import OwnedRecord
from backend.app.domain._validation import (
    as_utc,
    require_date,
    require_text,
    require_uuid,
)
from backend.app.domain.clock import Clock
from backend.app.domain.memory import Plan
from backend.app.domain.user import User


class TaskStatus(StrEnum):
    """Состояния задачи от создания до завершения или отмены."""

    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    DONE = "DONE"
    CANCELLED = "CANCELLED"


class TaskPriority(StrEnum):
    """Уровни приоритета задачи. По умолчанию используется NORMAL."""

    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"


_TRANSITIONS = {
    TaskStatus.PENDING: (TaskStatus.IN_PROGRESS, TaskStatus.DONE, TaskStatus.CANCELLED),
    TaskStatus.IN_PROGRESS: (TaskStatus.DONE, TaskStatus.CANCELLED),
}


@dataclass(frozen=True, slots=True, kw_only=True)
class Task(OwnedRecord):
    """Задача владельца с приоритетом, дедлайном и необязательной связью с планом."""

    title: str
    description: str | None = None
    status: TaskStatus = TaskStatus.PENDING
    priority: TaskPriority = TaskPriority.NORMAL
    due_date: date | None = None
    due_at: datetime | None = None
    plan_id: UUID | None = None
    completed_at: datetime | None = None

    def __post_init__(self) -> None:
        """Проверяет поля задачи, взаимоисключение дедлайнов и время завершения."""

        OwnedRecord.__post_init__(self)
        require_text(self.title, "title")
        if self.description is not None and not isinstance(self.description, str):
            raise ValueError("description must be text")
        if not isinstance(self.status, TaskStatus):
            raise ValueError("status must be a TaskStatus")
        if not isinstance(self.priority, TaskPriority):
            raise ValueError("priority must be a TaskPriority")
        if self.plan_id is not None:
            require_uuid(self.plan_id, "plan_id")
        if self.due_date is not None and self.due_at is not None:
            raise ValueError("due_date and due_at are mutually exclusive")
        if self.due_date is not None:
            require_date(self.due_date, "due_date")
        if self.due_at is not None:
            object.__setattr__(self, "due_at", as_utc(self.due_at, "due_at"))
        if (self.status is TaskStatus.DONE) != (self.completed_at is not None):
            raise ValueError("completed_at is required exactly when status is DONE")
        if self.completed_at is not None:
            completed = as_utc(self.completed_at, "completed_at")
            if not self.created_at <= completed <= self.updated_at:
                raise ValueError(
                    "completed_at must be between created_at and updated_at"
                )
            object.__setattr__(self, "completed_at", completed)

    def validate_plan(self, plan: Plan) -> None:
        """Проверяет совпадение ID связанного плана и общего владельца."""

        if self.plan_id != plan.id:
            raise ValueError("plan_id does not match the linked plan")
        if self.user_id != plan.user_id:
            raise ValueError("task and plan must have the same owner")

    def transition_to(self, status: TaskStatus, *, clock: Clock) -> Self:
        """Выполняет допустимый переход и возвращает новую версию задачи.

        Момент перехода берётся из Clock и фиксируется в UTC. Для DONE он
        также становится временем завершения.
        """

        if not isinstance(status, TaskStatus) or status not in _TRANSITIONS.get(
            self.status, ()
        ):
            raise ValueError("invalid task status transition")
        now = as_utc(clock.now(), "clock time")
        if now < self.updated_at:
            raise ValueError("clock time cannot precede updated_at")
        return replace(
            self,
            status=status,
            updated_at=now,
            completed_at=now if status is TaskStatus.DONE else None,
            version=self.version + 1,
        )

    def is_overdue(self, *, owner: User, clock: Clock) -> bool:
        """Определяет, истёк ли дедлайн активной задачи данного владельца.

        Для due_at сравнивает моменты в UTC, для due_date — календарные
        даты в часовом поясе владельца.
        """

        if self.user_id != owner.id:
            raise ValueError("task owner does not match")
        if self.status in (TaskStatus.DONE, TaskStatus.CANCELLED):
            return False
        if self.due_at is not None:
            return as_utc(clock.now(), "clock time") >= self.due_at
        if self.due_date is not None:
            # Compare local dates so a DST change does not shift midnight.
            now = as_utc(clock.now(), "clock time")
            return now.astimezone(owner.timezone).date() > self.due_date
        return False
