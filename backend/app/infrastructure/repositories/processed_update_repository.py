from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.domain._record import OwnedRecord
from backend.app.infrastructure.db.models import ProcessedUpdateORM


class ProcessedUpdateRepository:
    """Работает с журналом Telegram в транзакции вызывающего сценария."""

    def __init__(self, session: AsyncSession) -> None:
        """Получает ту же сессию, которая используется для предметного Create."""

        self._session = session

    async def reserve(
        self, bot_id: int, update_id: int, *, record_type: str, record: OwnedRecord
    ) -> bool:
        """Резервирует update для Create и возвращает False при повторе."""

        row_id = await self._session.scalar(
            insert(ProcessedUpdateORM)
            .values(
                bot_id=bot_id,
                update_id=update_id,
                owner_id=record.user_id,
                operation_id=record.creation_operation_id,
                record_type=record_type,
                record_id=record.id,
                processed_at=record.created_at,
            )
            .on_conflict_do_nothing(
                index_elements=[ProcessedUpdateORM.bot_id, ProcessedUpdateORM.update_id]
            )
            .returning(ProcessedUpdateORM.record_id)
        )
        return row_id is not None

    async def get_record_id(
        self,
        bot_id: int,
        update_id: int,
        *,
        owner_id: UUID,
        record_type: str,
        operation_id: UUID,
    ) -> UUID | None:
        """Читает UUID повторной операции в её области владельца и типа."""

        # В READ COMMITTED отдельный запрос увидит commit победившей вставки.
        return await self._session.scalar(
            select(ProcessedUpdateORM.record_id).where(
                ProcessedUpdateORM.bot_id == bot_id,
                ProcessedUpdateORM.update_id == update_id,
                ProcessedUpdateORM.owner_id == owner_id,
                ProcessedUpdateORM.record_type == record_type,
                ProcessedUpdateORM.operation_id == operation_id,
            )
        )
