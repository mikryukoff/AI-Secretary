from dataclasses import dataclass
from hashlib import sha256
from json import dumps
from typing import Self
from uuid import UUID

from backend.app.application.exceptions import RecordConflictError
from backend.app.domain._validation import require_uuid


class IdempotencyConflictError(RecordConflictError):
    """Указывает, что ключ MCP уже использован с другими аргументами."""

    error_code = "idempotency_conflict"


@dataclass(frozen=True, slots=True)
class MCPCreateKey:
    """Связывает UUID доверенного вызова с отпечатком валидированных аргументов."""

    operation_id: UUID
    tool_name: str
    fingerprint: str

    @classmethod
    def from_arguments(
        cls, operation_id: UUID, tool_name: str, arguments: dict[str, object]
    ) -> Self:
        """Вычисляет версионированный отпечаток без сохранения самих аргументов."""

        require_uuid(operation_id, "operation_id")
        contents = dumps(
            arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        )
        return cls(
            operation_id, tool_name, "v1:" + sha256(contents.encode()).hexdigest()
        )
