from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.application._records import _validate_input
from backend.app.application.exceptions import RecordConflictError
from backend.app.domain.user import User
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
