from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from backend.app.domain._record import OwnedRecord
from backend.app.domain._validation import require_date, require_tags, require_text


class IdeaStatus(StrEnum):
    """Состояние идеи в Foundation. Новая идея сохраняется со статусом NEW."""

    NEW = "NEW"


class PlanStatus(StrEnum):
    """Состояние плана в Foundation. Новый план сохраняется как DRAFT."""

    DRAFT = "DRAFT"


@dataclass(frozen=True, slots=True, kw_only=True)
class Idea(OwnedRecord):
    """Идея владельца с заголовком, текстом и необязательными тегами."""

    title: str
    content: str
    tags: tuple[str, ...] = ()
    status: IdeaStatus = IdeaStatus.NEW

    def __post_init__(self) -> None:
        """Проверяет метаданные записи, текст, теги и тип статуса идеи."""

        OwnedRecord.__post_init__(self)
        require_text(self.title, "title")
        require_text(self.content, "content")
        require_tags(self.tags)
        if not isinstance(self.status, IdeaStatus):
            raise ValueError("status must be an IdeaStatus")


@dataclass(frozen=True, slots=True, kw_only=True)
class Note(OwnedRecord):
    """Заметка владельца с обязательным текстом и необязательным заголовком."""

    content: str
    title: str | None = None
    tags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Проверяет метаданные, содержимое, заданный заголовок и теги."""

        OwnedRecord.__post_init__(self)
        require_text(self.content, "content")
        if self.title is not None:
            require_text(self.title, "title")
        require_tags(self.tags)


@dataclass(frozen=True, slots=True, kw_only=True)
class Plan(OwnedRecord):
    """План владельца с необязательными описанием и целевой датой."""

    title: str
    description: str | None = None
    status: PlanStatus = PlanStatus.DRAFT
    target_date: date | None = None

    def __post_init__(self) -> None:
        """Проверяет метаданные, заголовок, статус и целевую дату плана."""

        OwnedRecord.__post_init__(self)
        require_text(self.title, "title")
        if self.description is not None and not isinstance(self.description, str):
            raise ValueError("description must be text")
        if not isinstance(self.status, PlanStatus):
            raise ValueError("status must be a PlanStatus")
        if self.target_date is not None:
            require_date(self.target_date, "target_date")
