from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import datetime
from typing import ClassVar, Protocol, TypedDict
from uuid import UUID, uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.application.exceptions import (
    InvalidInputError,
    RecordConflictError,
    RecordNotFoundError,
)
from backend.app.application.mcp_operations import (
    IdempotencyConflictError,
    MCPCreateKey,
)
from backend.app.application.telegram_updates import TelegramCreateKey
from backend.app.domain._record import OwnedRecord
from backend.app.domain._validation import require_uuid
from backend.app.domain.clock import Clock
from backend.app.infrastructure.repositories.mcp_creation_repository import (
    MCPCreationRepository,
)
from backend.app.infrastructure.repositories.processed_update_repository import (
    ProcessedUpdateRepository,
)
from backend.app.infrastructure.repositories.user_repository import UserRepository

# PostgreSQL принимает LIMIT в диапазоне неотрицательного bigint.
MAX_LIST_LIMIT = 2**63 - 1
type CreateOperation = UUID | TelegramCreateKey | MCPCreateKey


class _NewRecordFields(TypedDict):
    """Метаданные, которые сценарий подставляет при создании записи."""

    id: UUID
    user_id: UUID
    creation_operation_id: UUID
    created_at: datetime
    updated_at: datetime


class _Repository[Record: OwnedRecord](Protocol):
    """Контракт репозитория для общих сценариев Create/Get/List."""

    async def add(self, record: Record) -> Record:
        """Вставляет запись в текущей транзакции."""

        ...

    async def get(self, record_id: UUID, *, user_id: UUID) -> Record | None:
        """Читает запись только в области заданного владельца."""

        ...

    async def list_for_owner(
        self, user_id: UUID, *, limit: int | None = None
    ) -> list[Record]:
        """Читает упорядоченный список владельца с необязательным лимитом."""

        ...


@contextmanager
def _validate_input() -> Generator[None]:
    """Преобразует ошибки проверки входных данных в прикладной контракт."""

    try:
        yield
    except ValueError as exc:
        raise InvalidInputError(str(exc)) from exc


def _validate_selection(user_id: UUID, limit: int | None) -> None:
    """Проверяет UUID владельца и диапазон SQL-лимита перед открытием сессии."""

    with _validate_input():
        require_uuid(user_id, "user_id")
        if limit is not None and (
            type(limit) is not int or not 0 <= limit <= MAX_LIST_LIMIT
        ):
            raise ValueError(f"limit must be an integer between 0 and {MAX_LIST_LIMIT}")


async def _require_owner(session: AsyncSession, user_id: UUID) -> None:
    """Проверяет существование профиля владельца в текущей транзакции."""

    user = await UserRepository(session).get(user_id)
    if user is None:
        raise RecordNotFoundError("Owner not found")


class _RecordsService[Record: OwnedRecord]:
    """Открывает транзакции для создания и чтения записей владельца."""

    _repository: Callable[[AsyncSession], _Repository[Record]]
    _record_type: ClassVar[str]

    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], clock: Clock
    ) -> None:
        """Принимает фабрику сессий и источник времени создания записи."""

        self._sessions = sessions
        self._clock = clock

    def _new_fields(
        self, user_id: UUID, operation: CreateOperation
    ) -> _NewRecordFields:
        """Назначает UUID и один момент создания для обеих временных меток."""

        now = self._clock.now()
        return {
            "id": uuid4(),
            "user_id": user_id,
            "creation_operation_id": (
                operation.operation_id
                if isinstance(operation, (TelegramCreateKey, MCPCreateKey))
                else operation
            ),
            "created_at": now,
            "updated_at": now,
        }

    async def _check_create(self, session: AsyncSession, record: Record) -> None:
        """Проверяет ссылку записи на владельца перед вставкой."""

        await _require_owner(session, record.user_id)

    async def _insert(self, record: Record, operation: CreateOperation) -> Record:
        """Проверяет связи и фиксирует Create вместе с журналом адаптера."""

        try:
            async with self._sessions.begin() as session:
                if isinstance(operation, MCPCreateKey):
                    return await self._insert_mcp(session, record, operation)
                await self._check_create(session, record)
                if isinstance(operation, TelegramCreateKey):
                    return await self._insert_telegram(session, record, operation)
                return await self._repository(session).add(record)
        except IntegrityError:
            raise RecordConflictError("Record conflicts with stored data") from None

    async def _insert_telegram(
        self, session: AsyncSession, record: Record, key: TelegramCreateKey
    ) -> Record:
        """Резервирует update или читает зафиксированный результат того же владельца."""

        updates = ProcessedUpdateRepository(session)
        repository = self._repository(session)
        if await updates.reserve(
            key.bot_id, key.update_id, record_type=self._record_type, record=record
        ):
            return await repository.add(record)

        record_id = await updates.get_record_id(
            key.bot_id,
            key.update_id,
            owner_id=record.user_id,
            record_type=self._record_type,
            operation_id=record.creation_operation_id,
        )
        if record_id is not None:
            stored = await repository.get(record_id, user_id=record.user_id)
            if stored is not None and (
                stored.creation_operation_id == record.creation_operation_id
            ):
                return stored
        raise RecordConflictError("Telegram update conflicts with stored data")

    async def _insert_mcp(
        self, session: AsyncSession, record: Record, key: MCPCreateKey
    ) -> Record:
        """Фиксирует новый вызов или возвращает результат точного повтора."""

        await _require_owner(session, record.user_id)
        if key.tool_name != f"create_{self._record_type}":
            raise InvalidInputError("MCP operation does not match the record type")
        journal = MCPCreationRepository(session)
        repository = self._repository(session)
        match = {"tool_name": key.tool_name, "fingerprint": key.fingerprint}
        if await journal.reserve(record, **match):
            await self._check_create(session, record)
            return await repository.add(record)
        record_id = await journal.get_record_id(record, **match)
        if record_id is None:
            raise IdempotencyConflictError(
                "MCP operation was used with another request"
            )
        stored = await repository.get(record_id, user_id=record.user_id)
        if stored is None or stored.creation_operation_id != key.operation_id:
            raise RecordConflictError("MCP operation result is unavailable")
        return stored

    async def get(self, user_id: UUID, record_id: UUID) -> Record:
        """Возвращает запись владельца или единообразную ошибку отсутствия."""

        with _validate_input():
            require_uuid(user_id, "user_id")
            require_uuid(record_id, "record_id")
        async with self._sessions.begin() as session:
            await _require_owner(session, user_id)
            record = await self._repository(session).get(record_id, user_id=user_id)
            if record is None:
                raise RecordNotFoundError("Record not found")
            return record

    async def list(self, user_id: UUID, *, limit: int | None = None) -> list[Record]:
        """Возвращает упорядоченные записи владельца в пределах лимита."""

        _validate_selection(user_id, limit)
        async with self._sessions.begin() as session:
            await _require_owner(session, user_id)
            return await self._repository(session).list_for_owner(user_id, limit=limit)
