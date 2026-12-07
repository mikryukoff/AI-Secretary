from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.domain.user import User
from backend.app.infrastructure.db.models import UserORM


class UserRepository:
    """Читает и сохраняет профиль владельца в транзакции вызывающего кода."""

    def __init__(self, session: AsyncSession) -> None:
        """Принимает сессию, общую для операций с владельцем и его записями."""

        self._session = session

    async def add(self, user: User) -> User:
        """Вставляет профиль владельца и выполняет flush перед возвратом."""

        row = UserORM(**self._values(user))
        self._session.add(row)
        await self._session.flush()
        return self._to_domain(row)

    async def get(self, user_id: UUID) -> User | None:
        """Возвращает профиль по UUID или None при отсутствии владельца."""

        row = await self._session.get(UserORM, user_id)
        return self._to_domain(row) if row is not None else None

    async def get_or_add(self, user: User) -> User | None:
        """Вставляет профиль по UUID или читает профиль победившей транзакции."""

        row = await self._session.scalar(
            insert(UserORM)
            .values(**self._values(user))
            .on_conflict_do_nothing(index_elements=[UserORM.id])
            .returning(UserORM)
        )
        if row is None:
            return await self.get(user.id)
        return self._to_domain(row)

    async def bind_telegram(self, user: User) -> User | None:
        """Создаёт профиль по UUID и атомарно заполняет его пустую привязку."""

        values = self._values(user)
        values["telegram_user_id"] = None
        # На первом шаге конкуренция разрешается только по ключу профиля.
        await self._session.execute(
            insert(UserORM)
            .values(**values)
            .on_conflict_do_nothing(index_elements=[UserORM.id])
        )
        row = await self._session.scalar(
            update(UserORM)
            .where(UserORM.id == user.id, UserORM.telegram_user_id.is_(None))
            .values(telegram_user_id=user.telegram_user_id)
            .returning(UserORM)
        )
        if row is None:
            return await self.get(user.id)
        return self._to_domain(row)

    @staticmethod
    def _values(user: User) -> dict[str, object]:
        """Преобразует настройки профиля в значения столбцов PostgreSQL."""

        return {
            "id": user.id,
            "timezone": str(user.timezone),
            "telegram_user_id": user.telegram_user_id,
            "briefing_time": user.briefing_time,
            "briefing_enabled": user.briefing_enabled,
        }

    @staticmethod
    def _to_domain(row: UserORM) -> User:
        """Восстанавливает настройки владельца, включая IANA-часовой пояс."""

        return User(
            id=row.id,
            timezone=ZoneInfo(row.timezone),
            telegram_user_id=row.telegram_user_id,
            briefing_time=row.briefing_time,
            briefing_enabled=row.briefing_enabled,
        )
