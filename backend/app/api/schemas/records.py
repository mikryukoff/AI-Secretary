from datetime import date, datetime
from re import fullmatch
from typing import Annotated
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict

from backend.app.domain.memory import IdeaStatus, PlanStatus
from backend.app.domain.task import TaskPriority, TaskStatus


def _validate_date_only(value: object) -> str:
    """Принимает для календарной даты строку YYYY-MM-DD из JSON."""

    if not isinstance(value, str) or not fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value
    ):
        raise ValueError("Use a date in YYYY-MM-DD format")
    return value


DateOnly = Annotated[date, BeforeValidator(_validate_date_only)]


class RecordCreate(BaseModel):
    """Общий вход Create с UUID операции и запретом дополнительных полей."""

    model_config = ConfigDict(extra="forbid")

    creation_operation_id: UUID


class TaskCreate(RecordCreate):
    """Вход для задачи с необязательным дедлайном и связью с планом."""

    title: str
    description: str | None = None
    priority: TaskPriority = TaskPriority.NORMAL
    due_date: DateOnly | None = None
    due_at: AwareDatetime | None = None
    plan_id: UUID | None = None


class IdeaCreate(RecordCreate):
    """Вход для идеи с заголовком, текстом и тегами."""

    title: str
    content: str
    tags: tuple[str, ...] = ()


class NoteCreate(RecordCreate):
    """Вход для заметки с обязательным содержимым."""

    content: str
    title: str | None = None
    tags: tuple[str, ...] = ()


class PlanCreate(RecordCreate):
    """Вход для плана с необязательными описанием и календарной датой."""

    title: str
    description: str | None = None
    target_date: DateOnly | None = None


class RecordResponse(BaseModel):
    """Общие публичные метаданные, получаемые из доменной записи."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    creation_operation_id: UUID
    version: int
    created_at: datetime
    updated_at: datetime


class TaskResponse(RecordResponse):
    """Публичное состояние задачи, включая статус, приоритет и дедлайн."""

    title: str
    description: str | None
    status: TaskStatus
    priority: TaskPriority
    due_date: date | None
    due_at: datetime | None
    completed_at: datetime | None
    plan_id: UUID | None


class IdeaResponse(RecordResponse):
    """Публичное состояние идеи с тегами и статусом."""

    title: str
    content: str
    tags: tuple[str, ...]
    status: IdeaStatus


class NoteResponse(RecordResponse):
    """Публичное состояние заметки с текстом и тегами."""

    title: str | None
    content: str
    tags: tuple[str, ...]


class PlanResponse(RecordResponse):
    """Публичное состояние плана со статусом и целевой датой."""

    title: str
    description: str | None
    status: PlanStatus
    target_date: date | None
