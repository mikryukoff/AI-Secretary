from dataclasses import dataclass
from uuid import UUID, uuid5

from backend.app.application.exceptions import InvalidInputError

_OPERATION_NAMESPACE = UUID("592085d9-149d-4c56-9c84-74c1109d2e9a")
_MAX_BIGINT = 2**63 - 1


@dataclass(frozen=True, slots=True)
class TelegramCreateKey:
    """Идентифицирует Create по bot ID из getMe и ID проверенного update."""

    bot_id: int
    update_id: int

    def __post_init__(self) -> None:
        """Отклоняет нецелые значения и значения вне диапазона PostgreSQL."""

        for value in (self.bot_id, self.update_id):
            if type(value) is not int or not 1 <= value <= _MAX_BIGINT:
                raise InvalidInputError("Telegram IDs must be positive bigint values")

    @property
    def operation_id(self) -> UUID:
        """Возвращает устойчивый UUID для этой операции, в том числе после рестарта."""

        return uuid5(_OPERATION_NAMESPACE, f"telegram:{self.bot_id}:{self.update_id}")
