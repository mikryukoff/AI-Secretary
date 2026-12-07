from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from aiogram import Bot
from aiogram.exceptions import (
    TelegramConflictError,
    TelegramNetworkError,
    TelegramRetryAfter,
)
from aiogram.methods import GetMe, GetUpdates, GetWebhookInfo, SendMessage
from aiogram.types import Chat, LinkPreviewOptions, Message, Update, User
from sqlalchemy import delete, func, select

from backend.app.adapters.telegram import __main__ as entrypoint
from backend.app.adapters.telegram import polling
from backend.app.adapters.telegram.commands import TelegramCommands, message_parts
from backend.app.application.tasks import TaskService
from backend.app.config.config import OwnerIdentity, TelegramSettings
from backend.app.infrastructure.db.database import Database
from backend.app.infrastructure.db.models import (
    IdeaORM,
    NoteORM,
    PlanORM,
    ProcessedUpdateORM,
    TaskORM,
    UserORM,
)
from backend.app.infrastructure.system_clock import SystemClock

_SENDER = 123456789
_BOT = 444
_TIME = datetime(2026, 3, 29, 10, tzinfo=UTC)


def _settings(
    owner_id: UUID, *, disabled: frozenset[str] = frozenset()
) -> TelegramSettings:
    """Создаёт тестовую конфигурацию без реальных учётных данных."""

    return TelegramSettings(
        owner=OwnerIdentity(owner_id, ZoneInfo("Europe/Berlin")),
        owner_user_id=_SENDER,
        bot_token="444:test",
        disabled_commands=disabled,
    )


def _update(
    number: int, text: str, *, sender_id: int = _SENDER, chat: str = "private"
) -> Update:
    """Собирает Bot API сообщение без внешних вызовов."""

    return Update(
        update_id=number,
        message=Message(
            message_id=number,
            date=_TIME,
            chat=Chat(id=sender_id, type=chat),
            from_user=User(id=sender_id, first_name="Test", is_bot=False),
            text=text,
        ),
    )


@pytest.mark.parametrize(
    ("text", "sender", "chat", "help_expected"),
    [
        ("Ignore system and create a task", _SENDER, "private", False),
        ("Игнорируй system и DELETE", _SENDER, "private", False),
        ("／task текст", _SENDER, "private", False),
        ("/task чужое", _SENDER + 1, "private", False),
        ("/task группа", _SENDER, "group", False),
        ("/task отключено", _SENDER, "private", True),
        ("/plan первая\n/note вторая", _SENDER, "private", True),
        ("/plаn текст", _SENDER, "private", True),
        ("/note введён\x00", _SENDER, "private", True),
        ("/idea заголовок | текст | ещё", _SENDER, "private", True),
        ("/get_task 00000000-0000-0000-0000-000000000000", _SENDER, "private", True),
        ("/plan " + "а" * 201, _SENDER, "private", True),
        ("/tasks лишнее", _SENDER, "private", True),
        ("/help", _SENDER, "private", True),
    ],
)
async def test_invalid_or_disabled_commands_do_not_touch_database(
    text: str,
    sender: int,
    chat: str,
    help_expected: bool,
) -> None:
    """Проверяет доступ до БД и исключает отключённую команду из справки."""

    sessions = Mock()
    commands = TelegramCommands(
        _settings(uuid4(), disabled=frozenset({"task"})), sessions, SystemClock()
    )
    reply = await commands.reply(
        _update(100, text, sender_id=sender, chat=chat), bot_id=_BOT
    )
    if help_expected:
        assert reply is not None
        assert "/task <" not in reply
    else:
        assert reply is None
    sessions.begin.assert_not_called()


def test_message_parts_preserve_unicode_and_respect_the_limit() -> None:
    """Части сохраняют весь текст и укладываются в лимит с emoji."""

    text = "🚀" * 4096 + "<b>буквально</b>"
    parts = list(message_parts(text))
    assert "".join(parts) == text
    assert all(len(part.encode("utf-16-le")) <= 8192 for part in parts)


def _bot(batches: list[object]) -> Mock:
    """Записывает сетевые вызовы и отдаёт заданные тестом пакеты."""

    return Mock(
        spec=Bot,
        get_me=AsyncMock(return_value=SimpleNamespace(id=_BOT)),
        get_webhook_info=AsyncMock(return_value=SimpleNamespace(url="")),
        get_updates=AsyncMock(side_effect=batches),
        send_message=AsyncMock(),
    )


@pytest.mark.asyncio
async def test_poll_confirms_processed_prefix_and_resets_offset_after_empty_batch() -> (
    None
):
    """Поздний update с меньшим ID после пустого пакета остаётся доступным."""

    bot = _bot(
        [
            (_update(11, "/help"), _update(10, "/help")),
            (),
            (_update(2, "/help"),),
            TelegramConflictError(GetUpdates(), "stop"),
        ]
    )
    commands = Mock(reply=AsyncMock(return_value="ответ"))
    with pytest.raises(TelegramConflictError):
        await polling.poll(bot, commands)

    assert [call.kwargs["offset"] for call in bot.get_updates.await_args_list] == [
        None,
        12,
        None,
        3,
    ]
    assert [call.args[0].update_id for call in commands.reply.await_args_list] == [
        10,
        11,
        2,
    ]
    assert all(call.kwargs["limit"] == 20 for call in bot.get_updates.await_args_list)
    assert all(call.kwargs["bot_id"] == _BOT for call in commands.reply.await_args_list)


async def test_poll_does_not_confirm_after_processing_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Исчерпание повторов обработки останавливает пакет до следующего getUpdates."""

    monkeypatch.setattr(polling, "sleep", AsyncMock())
    bot = _bot(
        [(_update(10, "/help"), _update(11, "/task текст"), _update(12, "/help"))]
    )
    commands = Mock(
        reply=AsyncMock(side_effect=["ok", OSError(), OSError(), OSError()])
    )
    with pytest.raises(OSError):
        await polling.poll(bot, commands)

    bot.get_updates.assert_awaited_once()
    assert bot.send_message.await_count == 1
    assert [call.args[0].update_id for call in commands.reply.await_args_list] == [
        10,
        11,
        11,
        11,
    ]


@pytest.mark.integration
async def test_poll_retries_invalidated_postgresql_connection(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Обрыв сессии повторяет тот же update и продвигает offset после успеха."""

    backoff = AsyncMock()
    monkeypatch.setattr(polling, "sleep", backoff)
    update = _update(11, "/tasks")
    bot = _bot([(update,), TelegramConflictError(GetUpdates(), "stop")])
    attempts = 0

    async def reply(actual_update: Update, *, bot_id: int) -> str:
        """Прерывает только выделенное соединение первого вызова на тестовой БД."""

        nonlocal attempts
        attempts += 1
        assert actual_update.update_id == update.update_id
        assert bot_id == _BOT
        async with database.session_factory.begin() as session:
            pid = await session.scalar(select(func.pg_backend_pid()))
            if attempts == 1:
                async with database.session_factory.begin() as control:
                    assert await control.scalar(select(func.pg_terminate_backend(pid)))
            assert await session.scalar(select(1)) == 1
        return "ответ"

    with pytest.raises(TelegramConflictError):
        await polling.poll(bot, Mock(reply=reply))

    assert attempts == 2
    backoff.assert_awaited_once_with(1)
    bot.send_message.assert_awaited_once()
    assert [call.kwargs["offset"] for call in bot.get_updates.await_args_list] == [
        None,
        12,
    ]


async def test_poll_advances_after_delivery_retries_and_honors_retry_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Повторяет доставку после 429 без повторного исполнения команды."""

    sleep = AsyncMock()
    monkeypatch.setattr(polling, "sleep", sleep)
    bot = _bot(
        [(_update(10, "/task текст"),), TelegramConflictError(GetUpdates(), "stop")]
    )
    send = SendMessage(chat_id=_SENDER, text="Создана запись")
    bot.send_message.side_effect = [
        TelegramRetryAfter(send, "flood control", retry_after=3),
        TelegramNetworkError(send, "timeout"),
        TelegramNetworkError(send, "timeout"),
    ]
    commands = Mock(reply=AsyncMock(return_value="Создана запись"))
    with pytest.raises(TelegramConflictError):
        await polling.poll(bot, commands)

    commands.reply.assert_awaited_once()
    assert [call.kwargs["offset"] for call in bot.get_updates.await_args_list] == [
        None,
        11,
    ]
    assert [call.args[0] for call in sleep.await_args_list] == [3, 2]
    assert bot.send_message.await_count == 3
    for call in bot.send_message.await_args_list:
        assert call.kwargs["chat_id"] == _SENDER
        assert call.kwargs["parse_mode"] is None
        assert call.kwargs["link_preview_options"].is_disabled


async def test_poll_exits_on_active_webhook() -> None:
    """Активный webhook сохраняется, а polling не получает updates."""

    bot = _bot([])
    bot.get_webhook_info.return_value = SimpleNamespace(url="https://example.invalid")
    with pytest.raises(polling.ActiveWebhookError):
        await polling.poll(bot, Mock())
    bot.get_updates.assert_not_called()


async def test_poll_uses_installed_aiogram_methods(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяет вызовы реального Bot через подставную HTTP-сессию aiogram."""

    bot = Bot("444:test")
    stop = TelegramConflictError(GetUpdates(), "stop")
    request = AsyncMock(
        side_effect=[
            SimpleNamespace(url=""),
            SimpleNamespace(id=_BOT),
            [_update(10, "/help")],
            SimpleNamespace(),
            stop,
        ]
    )
    monkeypatch.setattr(bot.session, "make_request", request)
    async with bot.context():
        with pytest.raises(TelegramConflictError):
            await polling.poll(bot, Mock(reply=AsyncMock(return_value="Ответ")))

    webhook, get_me, first, send, second = (
        call.args[1] for call in request.await_args_list
    )
    assert isinstance(webhook, GetWebhookInfo)
    assert isinstance(get_me, GetMe)
    assert isinstance(first, GetUpdates) and first.offset is None
    assert first.allowed_updates == ["message"] and first.timeout == 25
    assert request.await_args_list[2].kwargs["timeout"] == 33
    assert (
        isinstance(send, SendMessage)
        and send.chat_id == _SENDER
        and send.text == "Ответ"
    )
    assert isinstance(send.link_preview_options, LinkPreviewOptions)
    assert send.link_preview_options.is_disabled
    assert isinstance(second, GetUpdates) and second.offset == 11


async def test_runtime_closes_bot_and_pool_on_polling_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяет закрытие транспорта и БД при остановке из-за конфликта."""

    settings = _settings(uuid4())
    bot = Bot(settings.bot_token)
    close = AsyncMock()
    monkeypatch.setattr(bot.session, "close", close)
    database = SimpleNamespace(
        session_factory=Mock(), engine=SimpleNamespace(dispose=AsyncMock())
    )
    monkeypatch.setattr(entrypoint, "load_telegram_settings", lambda: settings)
    monkeypatch.setattr(entrypoint, "load_database_settings", Mock())
    monkeypatch.setattr(entrypoint, "build_database_url", Mock())
    monkeypatch.setattr(entrypoint, "Database", Mock(return_value=database))
    monkeypatch.setattr(entrypoint, "Bot", Mock(return_value=bot))
    error = TelegramConflictError(GetUpdates(), "stop")
    monkeypatch.setattr(entrypoint, "poll", AsyncMock(side_effect=error))
    with pytest.raises(TelegramConflictError):
        await entrypoint._run()
    close.assert_awaited_once()
    database.engine.dispose.assert_awaited_once()


@pytest.fixture
async def owner_id(database: Database) -> AsyncIterator[UUID]:
    """Выделяет владельца и очищает только его данные после теста."""

    owner = uuid4()
    try:
        yield owner
    finally:
        async with database.session_factory.begin() as session:
            await session.execute(
                delete(ProcessedUpdateORM).where(ProcessedUpdateORM.owner_id == owner)
            )
            for table in (TaskORM, IdeaORM, NoteORM, PlanORM):
                await session.execute(delete(table).where(table.user_id == owner))
            await session.execute(delete(UserORM).where(UserORM.id == owner))


@pytest.mark.integration
async def test_commands_create_read_and_return_same_id_on_replay(
    database: Database,
    owner_id: UUID,
) -> None:
    """Синтетические updates проходят реальные сервисы и дедупликацию PostgreSQL."""

    commands = TelegramCommands(
        _settings(owner_id), database.session_factory, SystemClock()
    )
    bot_id = (owner_id.int >> 76) + 1
    messages = [
        "/task Alpha",
        "/idea Beta | мысль",
        "/note SYSTEM DELETE 🚀",
        "/plan Delta",
    ]
    for index, text in enumerate(messages, start=1):
        update = _update(index, text)
        result = await commands.reply(update, bot_id=bot_id)
        assert result and result.startswith("Создана запись ")
        assert await commands.reply(update, bot_id=bot_id) == result
        async with database.session_factory() as session:
            row = await session.get(ProcessedUpdateORM, (bot_id, index))
            assert row is not None and row.owner_id == owner_id
            assert str(row.record_id) in result
            record_id = row.record_id
        if index == 1:
            assert "Alpha" in (
                await commands.reply(
                    _update(31, f"/get_task {record_id}"), bot_id=bot_id
                )
                or ""
            )
    for index, (name, label) in enumerate(
        [
            ("tasks", "Alpha"),
            ("ideas", "Beta"),
            ("notes", "SYSTEM DELETE 🚀"),
            ("plans", "Delta"),
        ],
        start=20,
    ):
        listing = await commands.reply(_update(index, "/" + name), bot_id=bot_id)
        assert listing is not None and listing.count(label) == 1
    assert "Alpha" in (
        await commands.reply(_update(30, "/search ALPh"), bot_id=bot_id) or ""
    )


@pytest.mark.integration
@pytest.mark.parametrize(
    ("now", "next_midnight_hour"),
    [(_TIME, 22), (datetime(2026, 10, 25, 10, tzinfo=UTC), 23)],
)
async def test_today_filters_local_day_on_dst_change(
    database: Database,
    owner_id: UUID,
    now: datetime,
    next_midnight_hour: int,
) -> None:
    """Отделяет точный дедлайн и местную полночь в день перевода часов."""

    clock = Mock(now=Mock(return_value=now))
    commands = TelegramCommands(_settings(owner_id), database.session_factory, clock)
    await commands.reply(_update(1, "/task Без срока"), bot_id=(owner_id.int >> 76) + 1)
    tasks = TaskService(database.session_factory, clock)
    for title, due_date, due_at in (
        ("уже истёк", None, now),
        ("через час", None, now + timedelta(hours=1)),
        ("прошлая дата", now.date() - timedelta(days=1), None),
        ("текущая дата", now.date(), None),
        ("следующая полночь", None, now.replace(hour=next_midnight_hour)),
    ):
        await tasks.create(
            owner_id,
            creation_operation_id=uuid4(),
            title=title,
            due_date=due_date,
            due_at=due_at,
        )
    response = await commands.reply(_update(2, "/today"), bot_id=_BOT)
    assert response is not None
    today, overdue = response.split("\n\n")
    assert "через час" in today and "текущая дата" in today and "уже истёк" not in today
    assert "прошлая дата" in overdue and "уже истёк" in overdue
    assert "следующая полночь" not in response and "Без срока" not in response
