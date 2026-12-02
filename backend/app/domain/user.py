from dataclasses import dataclass
from datetime import time
from uuid import UUID
from zoneinfo import ZoneInfo

from backend.app.domain._validation import require_uuid

MAX_TELEGRAM_USER_ID = 2**52 - 1


@dataclass(frozen=True, slots=True, kw_only=True)
class User:
    """Владелец предметных записей с часовым поясом и настройками брифинга."""

    id: UUID
    timezone: ZoneInfo
    telegram_user_id: int | None = None
    briefing_time: time = time(9)
    briefing_enabled: bool = True

    def __post_init__(self) -> None:
        """Проверяет UUID, IANA-зону и допустимые значения настроек владельца."""

        require_uuid(self.id, "id")
        if not isinstance(self.timezone, ZoneInfo) or self.timezone.key is None:
            raise ValueError("timezone must be a named IANA time zone")
        if self.telegram_user_id is not None and (
            type(self.telegram_user_id) is not int or self.telegram_user_id < 1
        ):
            raise ValueError("telegram_user_id must be a positive integer")
        if (
            not isinstance(self.briefing_time, time)
            or self.briefing_time.tzinfo is not None
        ):
            raise ValueError("briefing_time must be a local wall-clock time")
        if not isinstance(self.briefing_enabled, bool):
            raise ValueError("briefing_enabled must be a boolean")
