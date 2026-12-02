from dataclasses import dataclass

from backend.app.config.config import OwnerIdentity, TelegramSettings


@dataclass(frozen=True, slots=True)
class TelegramMessageIdentity:
    """Метаданные входящего Bot API update, установленные транспортным адаптером."""

    update_type: str
    chat_type: str | None
    sender_id: int | None
    sender_is_bot: bool | None
    has_sender_chat: bool
    is_forwarded: bool
    has_text: bool


def authorize_owner(
    settings: TelegramSettings, message: TelegramMessageIdentity
) -> OwnerIdentity | None:
    """Допускает новый текст владельца в личном чате без обращения к БД."""

    if (
        message.update_type == "message"
        and message.chat_type == "private"
        and type(message.sender_id) is int
        and message.sender_id == settings.owner_user_id
        and message.sender_is_bot is False
        and message.has_sender_chat is False
        and message.is_forwarded is False
        and message.has_text is True
    ):
        return settings.owner
    return None
