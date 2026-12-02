from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.application._records import _validate_input
from backend.app.application.exceptions import RecordConflictError
from backend.app.domain.user import MAX_TELEGRAM_USER_ID, User
from backend.app.infrastructure.repositories.user_repository import UserRepository


class OwnerService:
    """Получает или создаёт профиль по доверенному UUID владельца."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        """Принимает фабрику сессий для атомарного создания профиля."""

        self._sessions = sessions

    async def get_or_create(self, user_id: UUID, *, timezone: ZoneInfo) -> User:
        """Создаёт профиль при первом вызове или возвращает существующие настройки."""

        with _validate_input():
            user = User(id=user_id, timezone=timezone)
        try:
            async with self._sessions.begin() as session:
                stored = await UserRepository(session).get_or_add(user)
                if stored is None:
                    raise RecordConflictError("Owner profile changed during creation")
                return stored
        except IntegrityError:
            raise RecordConflictError(
                "Owner profile conflicts with stored data"
            ) from None

    async def bind_telegram(
        self, user_id: UUID, *, timezone: ZoneInfo, telegram_user_id: int
    ) -> User:
        """Атомарно привязывает проверенный Telegram ID или отклоняет конфликт."""

        with _validate_input():
            if (
                type(telegram_user_id) is not int
                or not 1 <= telegram_user_id <= MAX_TELEGRAM_USER_ID
            ):
                raise ValueError("telegram_user_id is outside the Telegram ID range")
            user = User(
                id=user_id, timezone=timezone, telegram_user_id=telegram_user_id
            )

        try:
            async with self._sessions.begin() as session:
                stored = await UserRepository(session).bind_telegram(user)
                if stored is None or stored.telegram_user_id != telegram_user_id:
                    raise RecordConflictError("Telegram owner binding conflicts")
                return stored
        except IntegrityError:
            raise RecordConflictError("Telegram owner binding conflicts") from None
