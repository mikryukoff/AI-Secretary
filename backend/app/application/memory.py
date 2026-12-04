from datetime import date
from uuid import UUID

from backend.app.application._records import _RecordsService, _validate_input
from backend.app.application.telegram_updates import TelegramCreateKey
from backend.app.domain.memory import Idea, Note, Plan
from backend.app.infrastructure.repositories.memory_repository import (
    IdeaRepository,
    NoteRepository,
    PlanRepository,
)


class IdeaService(_RecordsService[Idea]):
    """Создаёт и читает идеи в области владельца."""

    _repository = IdeaRepository
    _record_type = "idea"

    async def create(
        self,
        user_id: UUID,
        *,
        creation_operation_id: UUID | TelegramCreateKey,
        title: str,
        content: str,
        tags: tuple[str, ...] = (),
    ) -> Idea:
        """Создаёт идею в начальном статусе с заголовком, текстом и тегами."""

        with _validate_input():
            idea = Idea(
                **self._new_fields(user_id, creation_operation_id),
                title=title,
                content=content,
                tags=tags,
            )
        return await self._insert(idea, creation_operation_id)


class NoteService(_RecordsService[Note]):
    """Создаёт и читает заметки в области владельца."""

    _repository = NoteRepository
    _record_type = "note"

    async def create(
        self,
        user_id: UUID,
        *,
        creation_operation_id: UUID | TelegramCreateKey,
        content: str,
        title: str | None = None,
        tags: tuple[str, ...] = (),
    ) -> Note:
        """Создаёт заметку с текстом, необязательным заголовком и тегами."""

        with _validate_input():
            note = Note(
                **self._new_fields(user_id, creation_operation_id),
                content=content,
                title=title,
                tags=tags,
            )
        return await self._insert(note, creation_operation_id)


class PlanService(_RecordsService[Plan]):
    """Создаёт и читает планы в области владельца."""

    _repository = PlanRepository
    _record_type = "plan"

    async def create(
        self,
        user_id: UUID,
        *,
        creation_operation_id: UUID | TelegramCreateKey,
        title: str,
        description: str | None = None,
        target_date: date | None = None,
    ) -> Plan:
        """Создаёт черновик плана с опциональной целевой календарной датой."""

        with _validate_input():
            plan = Plan(
                **self._new_fields(user_id, creation_operation_id),
                title=title,
                description=description,
                target_date=target_date,
            )
        return await self._insert(plan, creation_operation_id)
