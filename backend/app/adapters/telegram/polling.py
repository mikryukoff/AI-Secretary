from asyncio import sleep, timeout
from collections.abc import Awaitable, Callable
from time import monotonic
from uuid import uuid4

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.types import LinkPreviewOptions, Update
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.exc import TimeoutError as DatabaseTimeout

from backend.app.adapters.telegram.commands import TelegramCommands, message_parts
from backend.app.shared.logging_config import get_logger

_log = get_logger(__name__)


class ActiveWebhookError(RuntimeError):
    """Показывает, что Bot API уже настроен на доставку через webhook."""


async def _request[T](call: Callable[[], Awaitable[T]]) -> T:
    """Повторяет временный сбой Telegram в пределах установленного бюджета."""

    for attempt in range(3):
        try:
            async with timeout(35):
                return await call()
        except (
            TelegramRetryAfter,
            TelegramNetworkError,
            TelegramServerError,
            TimeoutError,
        ) as error:
            if attempt == 2:
                raise
            delay = (
                error.retry_after
                if isinstance(error, TelegramRetryAfter)
                else 2**attempt
            )
            if delay > 35:
                raise
            await sleep(delay)
    raise AssertionError("Unreachable retry state")


async def _reply(commands: TelegramCommands, update: Update, bot_id: int) -> str | None:
    """Повторяет временный сбой БД с тем же update до отправки или подтверждения."""

    for attempt in range(3):
        try:
            async with timeout(10):
                return await commands.reply(update, bot_id=bot_id)
        except (DBAPIError, DatabaseTimeout, OSError) as error:
            if isinstance(error, DBAPIError) and not (
                error.connection_invalidated or isinstance(error, OperationalError)
            ):
                raise
            if attempt == 2:
                raise
            await sleep(2**attempt)
    raise AssertionError("Unreachable retry state")


async def _send(bot: Bot, chat_id: int, text: str) -> None:
    """Отправляет простой текст в исходный чат и ограничивает повторы каждой части."""

    for part in message_parts(text):
        await _request(
            lambda part=part: bot.send_message(
                chat_id=chat_id,
                text=part,
                parse_mode=None,
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
        )


async def _handle(
    bot: Bot, commands: TelegramCommands, update: Update, *, bot_id: int
) -> None:
    """Обрабатывает update и отдельно фиксирует технический итог доставки."""

    log = _log.bind(correlation_id=uuid4().hex, operation="telegram_update")
    started = monotonic()
    status = "ignored"
    try:
        reply = await _reply(commands, update, bot_id)
        if reply is not None and update.message is not None:
            status = "delivery_failed"
            try:
                await _send(bot, update.message.chat.id, reply)
            except (TelegramAPIError, TimeoutError):
                log.bind(
                    status=status, duration_ms=int((monotonic() - started) * 1000)
                ).warning("Telegram reply delivery failed")
                return
            status = "replied"
    except (DBAPIError, DatabaseTimeout, OSError):
        log.bind(
            status="processing_failed", duration_ms=int((monotonic() - started) * 1000)
        ).warning("Telegram update remains unconfirmed")
        raise
    log.bind(status=status, duration_ms=int((monotonic() - started) * 1000)).debug(
        "Telegram update handled"
    )


async def poll(bot: Bot, commands: TelegramCommands) -> None:
    """Подтверждает только завершённый префикс и сохраняет backlog при старте."""

    webhook = await _request(bot.get_webhook_info)
    if webhook.url:
        raise ActiveWebhookError("Telegram webhook is active")
    bot_id = (await _request(bot.get_me)).id

    offset: int | None = None
    while True:
        updates = await _request(
            lambda offset=offset: bot.get_updates(
                offset=offset,
                limit=20,
                timeout=25,
                request_timeout=33,
                allowed_updates=["message"],
            )
        )
        if not updates:
            offset = None
            continue
        for update in sorted(updates, key=_update_id):
            await _handle(bot, commands, update, bot_id=bot_id)
            offset = update.update_id + 1


def _update_id(update: Update) -> int:
    """Возвращает серверный порядковый номер обновления."""

    return update.update_id
