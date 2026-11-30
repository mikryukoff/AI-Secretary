from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from backend.app.domain._validation import as_utc, require_uuid


@dataclass(frozen=True, slots=True, kw_only=True)
class OwnedRecord:
    """Общие идентификаторы, версия и временные метки записи владельца."""

    id: UUID
    user_id: UUID
    creation_operation_id: UUID
    created_at: datetime
    updated_at: datetime
    version: int = 1

    def __post_init__(self) -> None:
        """Проверяет идентификаторы, версию и порядок временных меток."""

        require_uuid(self.id, "id")
        require_uuid(self.user_id, "user_id")
        require_uuid(self.creation_operation_id, "creation_operation_id")
        if type(self.version) is not int or self.version < 1:
            raise ValueError("version must be a positive integer")
        created = as_utc(self.created_at, "created_at")
        updated = as_utc(self.updated_at, "updated_at")
        if updated < created:
            raise ValueError("updated_at cannot precede created_at")
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "updated_at", updated)
