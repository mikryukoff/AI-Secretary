import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramConflictError

from backend.app.adapters.telegram.commands import TelegramCommands
from backend.app.adapters.telegram.polling import ActiveWebhookError, poll
from backend.app.config.config import load_database_settings, load_telegram_settings
from backend.app.infrastructure.db.database import Database, build_database_url
from backend.app.infrastructure.system_clock import SystemClock
from backend.app.shared.logging_config import get_logger, setup_logger

_log = get_logger(__name__)


async def _run() -> None:
    """Загружает конфигурацию и закрывает клиент Telegram и пул при выходе."""

    settings = load_telegram_settings()
    database = Database(build_database_url(load_database_settings()), timeout=5)
    try:
        commands = TelegramCommands(settings, database.session_factory, SystemClock())
        async with Bot(settings.bot_token).context() as bot:
            await poll(bot, commands)
    finally:
        await database.engine.dispose()


def main() -> int:
    """Запускает polling и сообщает об ошибках без токена, DSN и содержимого."""

    setup_logger()
    for name in ("aiogram", "aiohttp"):
        logging.getLogger(name).setLevel(logging.CRITICAL + 1)
    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        return 130
    except (ActiveWebhookError, TelegramConflictError):
        _log.bind(error_code="telegram_polling_conflict").error(
            "Telegram polling requires an inactive webhook and a single poller"
        )
        return 1
    except Exception as error:
        _log.bind(
            error_code="telegram_runtime_failed", error_type=type(error).__name__
        ).error("Telegram polling stopped")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
