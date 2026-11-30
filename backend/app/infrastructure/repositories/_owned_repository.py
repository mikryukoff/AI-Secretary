from abc import ABC, abstractmethod
from datetime import datetime
from typing import TypedDict
from uuid import UUID

from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.domain._record import OwnedRecord
from backend.app.infrastructure.db.models import _OwnedColumns


class _OwnedValues(TypedDict):
    """Общие значения записи при преобразовании между доменом и ORM."""

    id: UUID
    user_id: UUID
    creation_operation_id: UUID
    created_at: datetime
    updated_at: datetime
    version: int


def _owned_values(source: OwnedRecord | _OwnedColumns) -> _OwnedValues:
    """Копирует идентификаторы, версию и временные метки записи."""

    return {
        "id": source.id,
        "user_id": source.user_id,
        "creation_operation_id": source.creation_operation_id,
        "created_at": source.created_at,
        "updated_at": source.updated_at,
        "version": source.version,
    }


class _OwnedRepository[Record: OwnedRecord, Row: _OwnedColumns](ABC):
    """Проводит создание и чтение записей владельца в переданной сессии."""

    _row_type: type[Row]

    def __init__(self, session: AsyncSession) -> None:
        """Использует сессию и транзакцию вызывающего сценария."""

        self._session = session

    @staticmethod
    @abstractmethod
    def _to_row(record: Record) -> Row:
        """Создаёт ORM-объект из новой доменной записи."""

        raise NotImplementedError

    @staticmethod
    @abstractmethod
    def _to_domain(row: Row) -> Record:
        """Создаёт неизменяемый доменный снимок прочитанной строки."""

        raise NotImplementedError

    async def add(self, record: Record) -> Record:
        """Вставляет новую запись с версией 1 и возвращает снимок после flush."""

        if record.version != 1:
            raise ValueError("new records must start at version 1")
        row = self._to_row(record)
        self._session.add(row)
        await self._session.flush()
        return self._to_domain(row)

    async def get(self, record_id: UUID, *, user_id: UUID) -> Record | None:
        """Находит запись по UUID внутри области указанного владельца."""

        row = await self._session.scalar(
            select(self._row_type).where(
                self._row_type.id == record_id, self._row_type.user_id == user_id
            )
        )
        return self._to_domain(row) if row is not None else None

    async def list_for_owner(
        self, user_id: UUID, *, limit: int | None = None
    ) -> list[Record]:
        """Возвращает записи владельца от новых к старым с указанным лимитом."""

        return await self._list(user_id, limit)

    async def _list(
        self, user_id: UUID, limit: int | None, *filters: ColumnElement[bool]
    ) -> list[Record]:
        """Применяет обязательный фильтр владельца и дополнительные условия."""

        if limit is not None and limit < 0:
            raise ValueError("limit cannot be negative")
        result = await self._session.scalars(
            select(self._row_type)
            .where(self._row_type.user_id == user_id, *filters)
            .order_by(self._row_type.created_at.desc(), self._row_type.id.desc())
            .limit(limit)
        )
        return [self._to_domain(row) for row in result]
