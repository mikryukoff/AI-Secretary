from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.domain._record import OwnedRecord
from backend.app.infrastructure.db.models import MCPCreationOperationORM


class MCPCreationRepository:
    """Фиксирует MCP Create в общей транзакции с предметной записью."""

    def __init__(self, session: AsyncSession) -> None:
        """Получает сессию вызывающего прикладного сценария."""

        self._session = session

    async def reserve(
        self, record: OwnedRecord, *, tool_name: str, fingerprint: str
    ) -> bool:
        """Занимает ключ внутри области владельца и сообщает о повторе."""

        row_id = await self._session.scalar(
            insert(MCPCreationOperationORM)
            .values(
                owner_id=record.user_id,
                operation_id=record.creation_operation_id,
                tool_name=tool_name,
                fingerprint=fingerprint,
                record_id=record.id,
                created_at=record.created_at,
            )
            .on_conflict_do_nothing(
                index_elements=[
                    MCPCreationOperationORM.owner_id,
                    MCPCreationOperationORM.operation_id,
                ]
            )
            .returning(MCPCreationOperationORM.record_id)
        )
        return row_id is not None

    async def get_record_id(
        self, record: OwnedRecord, *, tool_name: str, fingerprint: str
    ) -> UUID | None:
        """Возвращает зафиксированный результат идентичного вызова того же владельца."""

        return await self._session.scalar(
            select(MCPCreationOperationORM.record_id).where(
                MCPCreationOperationORM.owner_id == record.user_id,
                MCPCreationOperationORM.operation_id == record.creation_operation_id,
                MCPCreationOperationORM.tool_name == tool_name,
                MCPCreationOperationORM.fingerprint == fingerprint,
            )
        )
