from datetime import UTC, date, datetime
from re import compile as compile_pattern
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    RootModel,
    StringConstraints,
    field_validator,
    model_validator,
)

from backend.app.domain.memory import IdeaStatus, PlanStatus
from backend.app.domain.task import TaskPriority, TaskStatus

Title = Annotated[str, StringConstraints(min_length=1, max_length=200)]
Description = Annotated[str, StringConstraints(max_length=4000)]
Content = Annotated[str, StringConstraints(min_length=1, max_length=16000)]
Tag = Annotated[str, StringConstraints(min_length=1, max_length=64)]
Tags = Annotated[tuple[Tag, ...], Field(max_length=20)]
Query = Annotated[str, StringConstraints(min_length=1, max_length=256)]
RecordType = Literal["idea", "note", "plan"]
_RFC3339_DATETIME = compile_pattern(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]+)?(?:[Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


class Arguments(BaseModel):
    """Проверяет JSON-аргументы без преобразования произвольных типов."""

    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class TaskCreate(Arguments):
    """Параметры новой задачи."""

    model_config = ConfigDict(
        json_schema_extra={
            "not": {
                "required": ["due_date", "due_at"],
                "properties": {
                    "due_date": {"type": "string"},
                    "due_at": {"type": "string"},
                },
            }
        }
    )

    title: Title
    description: Description | None = None
    due_date: date | None = None
    due_at: AwareDatetime | None = None
    priority: TaskPriority = TaskPriority.NORMAL
    plan_id: UUID | None = None

    @field_validator("due_at", mode="before")
    @classmethod
    def parse_due_at(cls, value: object) -> datetime | None:
        """Разбирает строку с датой, временем и смещением по RFC 3339."""

        if value is None:
            return None
        if not isinstance(value, str) or not _RFC3339_DATETIME.fullmatch(value):
            raise ValueError("Use an RFC 3339 datetime with a timezone")
        return datetime.fromisoformat(value.upper())

    @field_validator("due_at")
    @classmethod
    def normalize_due_at(cls, value: datetime | None) -> datetime | None:
        """Канонизирует момент для сравнения ключей операции."""

        if value is None:
            return None
        try:
            return value.astimezone(UTC)
        except OverflowError:
            raise ValueError("Datetime is outside the supported UTC range") from None

    @model_validator(mode="after")
    def validate_deadline(self) -> Self:
        """Принимает максимум один вид дедлайна."""

        if self.due_date is not None and self.due_at is not None:
            raise ValueError("Use either due_date or due_at")
        return self


class IdeaCreate(Arguments):
    """Параметры новой идеи."""

    title: Title
    content: Content
    tags: Tags = ()


class NoteCreate(Arguments):
    """Параметры новой заметки."""

    content: Content
    title: Title | None = None
    tags: Tags = ()


class PlanCreate(Arguments):
    """Параметры нового плана."""

    title: Title
    description: Description | None = None
    target_date: date | None = None


class TaskGet(Arguments):
    """Идентификатор запрашиваемой задачи."""

    task_id: UUID


class MemoryGet(Arguments):
    """Тип и идентификатор запрашиваемой записи памяти."""

    record_type: RecordType
    record_id: UUID


class ListArguments(Arguments):
    """Желаемое число записей в выдаче."""

    limit: Annotated[int, Field(ge=1, le=100)] = 20


class TaskList(ListArguments):
    """Лимит и фильтр по статусу задачи."""

    status: TaskStatus | None = None


class TaskSearch(TaskList):
    """Параметры буквального поиска по задачам."""

    query: Query


class Created(BaseModel):
    """Идентификатор зафиксированной записи."""

    id: UUID


class Record(Created):
    """Общие публичные метаданные записи."""

    model_config = ConfigDict(from_attributes=True)

    version: int
    created_at: datetime
    updated_at: datetime


class TaskRecord(Record):
    """Публичные поля задачи."""

    title: str
    description: str | None
    status: TaskStatus
    priority: TaskPriority
    due_date: date | None
    due_at: datetime | None
    completed_at: datetime | None
    plan_id: UUID | None


class IdeaRecord(Record):
    """Публичные поля идеи."""

    record_type: Literal["idea"] = "idea"
    title: str
    content: str
    tags: tuple[str, ...]
    status: IdeaStatus


class NoteRecord(Record):
    """Публичные поля заметки."""

    record_type: Literal["note"] = "note"
    title: str | None
    content: str
    tags: tuple[str, ...]


class PlanRecord(Record):
    """Публичные поля плана."""

    record_type: Literal["plan"] = "plan"
    title: str
    description: str | None
    target_date: date | None
    status: PlanStatus


class MemoryRecord(
    RootModel[
        Annotated[
            IdeaRecord | NoteRecord | PlanRecord, Field(discriminator="record_type")
        ]
    ]
):
    """Одна из трёх доступных записей памяти с явным типом."""


class Page[Item: Record](BaseModel):
    """Префикс результатов поиска или списка с признаком усечения."""

    items: list[Item]
    has_more: bool
