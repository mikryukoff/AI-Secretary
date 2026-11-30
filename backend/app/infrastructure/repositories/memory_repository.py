from backend.app.domain.memory import Idea, Note, Plan
from backend.app.infrastructure.db.models import IdeaORM, NoteORM, PlanORM
from backend.app.infrastructure.repositories._owned_repository import (
    _owned_values,
    _OwnedRepository,
)


class IdeaRepository(_OwnedRepository[Idea, IdeaORM]):
    """Сохраняет и читает идеи владельца вместе со статусом и тегами."""

    _row_type = IdeaORM

    @staticmethod
    def _to_row(record: Idea) -> IdeaORM:
        """Подготавливает поля идеи и массив тегов для PostgreSQL."""

        return IdeaORM(
            **_owned_values(record),
            title=record.title,
            content=record.content,
            tags=list(record.tags),
            status=record.status,
        )

    @staticmethod
    def _to_domain(row: IdeaORM) -> Idea:
        """Восстанавливает идею с неизменяемым кортежем тегов."""

        return Idea(
            **_owned_values(row),
            title=row.title,
            content=row.content,
            tags=tuple(row.tags),
            status=row.status,
        )


class NoteRepository(_OwnedRepository[Note, NoteORM]):
    """Сохраняет и читает заметки владельца с необязательным заголовком."""

    _row_type = NoteORM

    @staticmethod
    def _to_row(record: Note) -> NoteORM:
        """Подготавливает содержимое заметки и массив тегов для PostgreSQL."""

        return NoteORM(
            **_owned_values(record),
            content=record.content,
            title=record.title,
            tags=list(record.tags),
        )

    @staticmethod
    def _to_domain(row: NoteORM) -> Note:
        """Восстанавливает заметку с неизменяемым кортежем тегов."""

        return Note(
            **_owned_values(row),
            content=row.content,
            title=row.title,
            tags=tuple(row.tags),
        )


class PlanRepository(_OwnedRepository[Plan, PlanORM]):
    """Сохраняет и читает планы владельца с целевой календарной датой."""

    _row_type = PlanORM

    @staticmethod
    def _to_row(record: Plan) -> PlanORM:
        """Переносит поля плана в ORM для вставки в PostgreSQL."""

        return PlanORM(
            **_owned_values(record),
            title=record.title,
            description=record.description,
            status=record.status,
            target_date=record.target_date,
        )

    @staticmethod
    def _to_domain(row: PlanORM) -> Plan:
        """Восстанавливает план, сохраняя целевой срок как календарную дату."""

        return Plan(
            **_owned_values(row),
            title=row.title,
            description=row.description,
            status=row.status,
            target_date=row.target_date,
        )
