import asyncio
from collections.abc import Awaitable, Callable

from sqlalchemy.exc import SQLAlchemyError

from backend.app.application.exceptions import ServiceNotReadyError

READINESS_TIMEOUT = 2.0


class ReadinessService:
    """Проверяет готовность БД с общим таймаутом на подключение и запрос."""

    def __init__(self, has_vector_extension: Callable[[], Awaitable[bool]]) -> None:
        """Принимает асинхронную проверку наличия расширения vector."""

        self._has_vector_extension = has_vector_extension

    async def check(self) -> None:
        """Завершается при готовой БД или поднимает ServiceNotReadyError."""

        try:
            # The deadline includes pool checkout and the query.
            async with asyncio.timeout(READINESS_TIMEOUT):
                installed = await self._has_vector_extension()
        except (OSError, SQLAlchemyError, TimeoutError):
            raise ServiceNotReadyError from None
        if not installed:
            raise ServiceNotReadyError
