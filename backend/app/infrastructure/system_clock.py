from datetime import UTC, datetime


class SystemClock:
    """Предоставляет текущее системное время для прикладных сервисов."""

    def now(self) -> datetime:
        """Возвращает текущий момент в UTC."""

        return datetime.now(UTC)
