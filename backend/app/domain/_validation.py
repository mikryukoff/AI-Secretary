from datetime import UTC, date, datetime
from uuid import UUID


def require_uuid(value: UUID, field: str) -> None:
    """Проверяет, что идентификатор передан как объект UUID."""

    if not isinstance(value, UUID):
        raise ValueError(f"{field} must be a UUID")


def require_text(value: str, field: str, *, allow_blank: bool = False) -> None:
    """Проверяет текст без NUL и допускает пустую строку при allow_blank."""

    if not isinstance(value, str) or (not allow_blank and not value.strip()):
        requirement = "be text" if allow_blank else "contain text"
        raise ValueError(f"{field} must {requirement}")
    if "\x00" in value:
        raise ValueError(f"{field} must not contain NUL characters")


def require_tags(tags: tuple[str, ...]) -> None:
    """Проверяет, что теги заданы неизменяемым кортежем непустых строк."""

    if not isinstance(tags, tuple):
        raise ValueError("tags must be a tuple")
    for tag in tags:
        require_text(tag, "tag")


def require_date(value: date, field: str) -> None:
    """Принимает календарную дату без компонента времени."""

    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError(f"{field} must be a calendar date")


def as_utc(value: datetime, field: str) -> datetime:
    """Возвращает представимый момент в UTC или сообщает об ошибке времени."""

    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError(f"{field} must be a timezone-aware datetime")
    try:
        return value.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError(f"{field} is outside the supported UTC range") from exc
