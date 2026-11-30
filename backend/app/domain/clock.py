from datetime import datetime
from typing import Protocol


class Clock(Protocol):
    """Источник текущего времени для воспроизводимых доменных операций."""

    def now(self) -> datetime:
        """Возвращает текущий момент с часовым поясом."""
        ...
