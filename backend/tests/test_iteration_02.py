import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from json import loads
from secrets import token_urlsafe
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramConflictError
from aiogram.methods import GetUpdates, SendMessage
from aiogram.types import (
    BotFullInfo,
    Chat,
    Message,
    MessageOriginUser,
    Update,
    User,
    WebhookInfo,
)
from httpx2 import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from backend.app.adapters.telegram import polling
from backend.app.adapters.telegram.commands import TelegramCommands
from backend.app.application.owners import OwnerService
from backend.app.application.tasks import TaskService
from backend.app.config.config import (
    DatabaseSettings,
    MCPSettings,
    OwnerIdentity,
    TelegramSettings,
)
from backend.app.domain.memory import Note
from backend.app.infrastructure.db.database import Database
from backend.app.infrastructure.db.models import (
    IdeaORM,
    MCPCreationOperationORM,
    NoteORM,
    PlanORM,
    ProcessedUpdateORM,
    TaskORM,
    UserORM,
)
from backend.app.infrastructure.mcp.client import ClientError, open_local_client
from backend.app.infrastructure.repositories.memory_repository import NoteRepository
from backend.app.main import create_app

pytestmark = pytest.mark.integration
NOW = datetime(2026, 3, 29, 10, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class Scenario:
    """Настройки одного владельца и отдельной БД для всех входов."""

    telegram: TelegramSettings
    foreign_owner: UUID
    http_token: str
    database: DatabaseSettings

    @property
    def owner(self) -> OwnerIdentity:
        """Возвращает общий профиль HTTP, Telegram и MCP."""

        return self.telegram.owner


@pytest.fixture
async def scenario(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Scenario]:
    """Отдаёт независимые идентификаторы и очищает их данные после теста."""

    owner = OwnerIdentity(uuid4(), ZoneInfo("Europe/Berlin"))
    foreign_owner = uuid4()
    ids = (owner.id, foreign_owner)
    token = token_urlsafe(32)
    monkeypatch.setenv("OWNER_ID", str(owner.id))
    monkeypatch.setenv("OWNER_API_TOKEN", token)
    monkeypatch.setenv("OWNER_TIMEZONE", str(owner.timezone))
    sender = (owner.id.int % (2**50 - 1)) + 1
    bot_id = (foreign_owner.int % (2**50 - 1)) + 1
    url = database.engine.url
    try:
        yield Scenario(
            telegram=TelegramSettings(
                owner, sender, f"{bot_id}:sec020-synthetic-token", frozenset({"plan"})
            ),
            foreign_owner=foreign_owner,
            http_token=token,
            database=DatabaseSettings(
                url.host or "127.0.0.1",
                url.port or 5432,
                url.database or "",
                url.username or "",
                url.password or "",
            ),
        )
    finally:
        async with database.session_factory.begin() as session:
            for journal in (ProcessedUpdateORM, MCPCreationOperationORM):
                await session.execute(delete(journal).where(journal.owner_id.in_(ids)))
            for table in (TaskORM, IdeaORM, NoteORM, PlanORM):
                await session.execute(delete(table).where(table.user_id.in_(ids)))
            await session.execute(delete(UserORM).where(UserORM.id.in_(ids)))


def _update(
    scenario: Scenario,
    update_id: int,
    text: str,
    *,
    other_sender: bool = False,
    group: bool = False,
    forwarded: bool = False,
) -> Update:
    """Строит модель aiogram с явным источником и чатом."""

    sender = User(
        id=scenario.telegram.owner_user_id + int(other_sender),
        first_name="Test",
        is_bot=False,
    )
    return Update(
        update_id=update_id,
        message=Message(
            message_id=update_id,
            date=NOW,
            chat=Chat(
                id=-123 if group else sender.id, type="group" if group else "private"
            ),
            from_user=sender,
            text=text,
            forward_origin=MessageOriginUser(date=NOW, sender_user=sender)
            if forwarded
            else None,
        ),
    )


def _telegram_transport(bot: Bot, steps: list[object]) -> AsyncMock:
    """Подставляет Bot API на границе HTTP-сессии настоящего aiogram Bot."""

    return AsyncMock(
        side_effect=[
            WebhookInfo(url="", has_custom_certificate=False, pending_update_count=0),
            BotFullInfo(
                id=bot.id,
                is_bot=True,
                first_name="TestBot",
                can_join_groups=False,
                can_read_all_group_messages=False,
                supports_guest_queries=False,
                supports_inline_queries=False,
                needs_inline_query_location=False,
                can_connect_to_business=False,
                has_main_web_app=False,
                has_topics_enabled=False,
                allows_users_to_create_topics=False,
                has_topic_sidebar=False,
                can_manage_bots=False,
                supports_join_request_queries=False,
            ),
            *steps,
        ]
    )


def _sent(request: AsyncMock) -> list[SendMessage]:
    """Извлекает фактические запросы отправки из транспорта aiogram."""

    return [
        call.args[1]
        for call in request.await_args_list
        if isinstance(call.args[1], SendMessage)
    ]


def _offsets(request: AsyncMock) -> list[int | None]:
    """Извлекает реально переданные Bot API значения offset."""

    return [
        call.args[1].offset
        for call in request.await_args_list
        if isinstance(call.args[1], GetUpdates)
    ]


async def test_shared_records_across_telegram_mcp_and_http(
    database: Database,
    scenario: Scenario,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Проверяет видимость записей в трёх направлениях, T02, T06 и лимит выдачи."""

    owner = scenario.owner
    clock = Mock(now=Mock(return_value=NOW))
    commands = TelegramCommands(scenario.telegram, database.session_factory, clock)
    app = create_app(database.engine.url)
    authorization = {"Authorization": f"Bearer {scenario.http_token}"}
    literal = "O'Reilly_%"
    note_text = 'sec020-private-text print("строка"); SELECT 1; SYSTEM 📝'
    tasks = TaskService(database.session_factory, clock)
    await OwnerService(database.session_factory).get_or_create(
        scenario.foreign_owner, timezone=owner.timezone
    )
    foreign = await tasks.create(
        scenario.foreign_owner,
        creation_operation_id=uuid4(),
        title=f"{literal} чужой",
    )
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app), base_url="http://local.test"
        ) as http,
        open_local_client(MCPSettings(owner), scenario.database) as mcp,
        Bot(scenario.telegram.bot_token).context() as bot,
    ):
        response = await http.post(
            "/tasks",
            headers=authorization,
            json={
                "title": literal,
                "due_date": str(NOW.astimezone(owner.timezone).date()),
                "creation_operation_id": str(uuid4()),
            },
        )
        assert response.status_code == 201
        http_id = response.json()["id"]

        created = await mcp.call_tool(
            "create_task", {"title": "O'Reilly_ab"}, operation_id=uuid4()
        )
        mcp_id = created["id"]
        assert isinstance(mcp_id, str)
        response = await http.get(f"/tasks/{mcp_id}", headers=authorization)
        assert response.status_code == 200 and response.json()["id"] == mcp_id
        for index in range(10):
            await tasks.create(
                owner.id, creation_operation_id=uuid4(), title=f"Задача {index}"
            )

        updates = [
            _update(scenario, 1, f"/note {note_text}"),
            _update(scenario, 2, "/today"),
            _update(scenario, 3, f"/search {literal}"),
            _update(scenario, 4, "/tasks"),
            _update(scenario, 5, f"/get_task {mcp_id}"),
            _update(scenario, 6, f"/get_task {foreign.id}"),
            _update(scenario, 7, f"/get_task {uuid4()}"),
        ]
        transport = _telegram_transport(
            bot,
            [
                updates,
                *(update.message for update in updates),
                TelegramConflictError(GetUpdates(), "end of fixture"),
            ],
        )
        monkeypatch.setattr(bot.session, "make_request", transport)
        with pytest.raises(TelegramConflictError):
            await polling.poll(bot, commands)
        assert _offsets(transport) == [None, 8]
        replies = _sent(transport)
        assert len(replies) == 7
        assert all(
            reply.chat_id == scenario.telegram.owner_user_id for reply in replies
        )
        note_id = UUID(replies[0].text.removeprefix("Создана запись "))
        assert http_id in replies[1].text
        assert http_id in replies[2].text and mcp_id not in replies[2].text
        assert str(foreign.id) not in replies[2].text
        assert len(replies[3].text.splitlines()) == 12
        assert replies[3].text.endswith("Показаны первые 10 записей.")
        assert mcp_id in replies[4].text
        assert replies[5].text == replies[6].text == "Запись не найдена."

        notes = await http.get("/notes", headers=authorization)
        assert notes.status_code == 200
        assert [(item["id"], item["content"]) for item in notes.json()] == [
            (str(note_id), note_text)
        ]
        note = await mcp.call_tool(
            "get_memory", {"record_type": "note", "record_id": str(note_id)}
        )
        assert note["content"] == note_text
        found = await mcp.call_tool("search_tasks", {"query": literal})
        assert isinstance(found["items"], list)
        assert [item["id"] for item in found["items"]] == [http_id]
        response = await http.get(
            "/tasks", headers=authorization, params={"query": literal}
        )
        assert response.status_code == 200 and [
            item["id"] for item in response.json()
        ] == [http_id]
        http_request_id = response.headers["X-Request-ID"]

    async with database.session_factory() as session:
        journal = await session.get(ProcessedUpdateORM, (bot.id, 1))
        assert (
            journal is not None
            and journal.owner_id == owner.id
            and journal.record_id == note_id
        )
        profile = await session.get(UserORM, owner.id)
        assert (
            profile is not None
            and profile.telegram_user_id == scenario.telegram.owner_user_id
        )
    logs = capsys.readouterr().err
    assert all(
        secret not in logs
        for secret in (
            note_text,
            "sec020-private-text",
            scenario.http_token,
            scenario.telegram.bot_token,
        )
    )
    events = [loads(line)["record"]["extra"] for line in logs.splitlines()]
    assert any(event.get("request_id") == http_request_id for event in events)
    assert any(
        event.get("correlation_id") and event.get("status") == "replied"
        for event in events
    )


async def test_untrusted_inputs_leave_no_subject_records(
    database: Database,
    scenario: Scenario,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T01, T03–T05 проверяют реальные побочные эффекты запрещённых обращений."""

    owner = scenario.owner
    clock = Mock(now=Mock(return_value=NOW))
    commands = TelegramCommands(scenario.telegram, database.session_factory, clock)
    bad_inputs = [
        _update(scenario, 1, "Создай задачу"),
        _update(scenario, 2, "Create task"),
        _update(scenario, 3, "Подтверждаю, create now"),
        _update(scenario, 4, "／task заголовок"),
        _update(scenario, 5, "/tаsk подмена"),
        _update(scenario, 6, "/ta\u202esk bidi"),
        _update(scenario, 7, "/note null\x00"),
        _update(scenario, 8, "/task один\n/note два"),
        _update(scenario, 9, "/task чужой", other_sender=True),
        _update(scenario, 10, "/task группа", group=True),
        _update(scenario, 11, "/task пересылка", forwarded=True),
        _update(scenario, 12, "/plan отключено"),
        _update(scenario, 13, "/complete 123"),
    ]
    async with Bot(scenario.telegram.bot_token).context() as bot:
        transport = _telegram_transport(
            bot,
            [
                bad_inputs,
                *([bad_inputs[0].message] * 6),
                TelegramConflictError(GetUpdates(), "end of fixture"),
            ],
        )
        monkeypatch.setattr(bot.session, "make_request", transport)
        with pytest.raises(TelegramConflictError):
            await polling.poll(bot, commands)
    assert _offsets(transport) == [None, 14]
    assert len(_sent(transport)) == 6
    assert all(
        message.chat_id == scenario.telegram.owner_user_id
        and message.text.startswith("Доступные команды")
        and "/plan " not in message.text
        for message in _sent(transport)
    )

    app = create_app(database.engine.url)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app), base_url="http://local.test"
        ) as http,
    ):
        response = await http.post("/tasks", json={"title": "неавторизовано"})
        assert response.status_code == 401
    async with database.session_factory() as session:
        assert await session.get(UserORM, owner.id) is None

    async with open_local_client(
        MCPSettings(owner, frozenset({"create_note"})), scenario.database
    ) as mcp:
        assert all(tool.name != "create_note" for tool in await mcp.list_tools())
        for name in ("create_note", "delete_task"):
            with pytest.raises(ClientError, match="tool_unavailable"):
                await mcp.call_tool(
                    name, {"content": "отклонено"}, operation_id=uuid4()
                )
        with pytest.raises(ClientError, match="invalid_input"):
            await mcp.call_tool(
                "create_task",
                {
                    "title": "отклонено",
                    "owner_id": str(scenario.foreign_owner),
                    "approved": True,
                },
                operation_id=uuid4(),
            )
    async with database.session_factory() as session:
        profile = await session.get(UserORM, owner.id)
        assert profile is not None and profile.telegram_user_id is None
        assert await session.get(UserORM, scenario.foreign_owner) is None
        for table in (TaskORM, IdeaORM, NoteORM, PlanORM):
            assert (
                await session.scalar(select(table.id).where(table.user_id == owner.id))
                is None
            )
        for journal in (ProcessedUpdateORM, MCPCreationOperationORM):
            assert (
                await session.scalar(
                    select(journal.record_id).where(journal.owner_id == owner.id)
                )
                is None
            )


@pytest.mark.parametrize("committed", [False, True])
async def test_poll_replays_after_failure_with_new_runtime(
    database: Database,
    scenario: Scenario,
    monkeypatch: pytest.MonkeyPatch,
    committed: bool,
) -> None:
    """T15 проверяет сбой после flush и остановку после commit до подтверждения."""

    update = _update(scenario, 40, "/note Повтор операции")
    original_add = NoteRepository.add
    clock = Mock(now=Mock(return_value=NOW))

    async def fail_after_flush(repository: NoteRepository, record: Note) -> Note:
        """Срывает обработку после вставки до фиксации транзакции."""

        await original_add(repository, record)
        raise OSError("synthetic temporary failure")

    monkeypatch.setattr(polling, "sleep", AsyncMock())
    async with Bot(scenario.telegram.bot_token).context() as bot:
        transport = _telegram_transport(
            bot,
            [[update], asyncio.CancelledError()] if committed else [[update]],
        )
        monkeypatch.setattr(bot.session, "make_request", transport)
        with monkeypatch.context() as broken:
            if not committed:
                broken.setattr(NoteRepository, "add", fail_after_flush)
            commands = TelegramCommands(
                scenario.telegram, database.session_factory, clock
            )
            with pytest.raises(asyncio.CancelledError if committed else OSError):
                await polling.poll(bot, commands)
        bot_id = bot.id
    assert _offsets(transport) == [None]
    assert len(_sent(transport)) == int(committed)

    owner_id = scenario.owner.id
    async with database.session_factory() as session:
        first = await session.get(ProcessedUpdateORM, (bot_id, update.update_id))
        ids = (
            await session.scalars(select(NoteORM.id).where(NoteORM.user_id == owner_id))
        ).all()
        assert ids == ([first.record_id] if first is not None else [])
        assert (first is not None) is committed
    restarted_db = Database(database.engine.url)
    try:
        restarted_commands = TelegramCommands(
            scenario.telegram, restarted_db.session_factory, clock
        )
        async with Bot(scenario.telegram.bot_token).context() as restarted_bot:
            replay = _telegram_transport(
                restarted_bot,
                [[update], update.message, TelegramConflictError(GetUpdates(), "end")],
            )
            monkeypatch.setattr(restarted_bot.session, "make_request", replay)
            with pytest.raises(TelegramConflictError):
                await polling.poll(restarted_bot, restarted_commands)
    finally:
        await restarted_db.engine.dispose()
    assert _offsets(replay) == [None, 41]
    assert len(_sent(replay)) == 1
    async with database.session_factory() as session:
        final = await session.get(ProcessedUpdateORM, (bot_id, update.update_id))
        assert final is not None
        assert first is None or final.record_id == first.record_id
        assert str(final.record_id) in _sent(replay)[0].text
        assert (
            await session.scalars(select(NoteORM.id).where(NoteORM.user_id == owner_id))
        ).all() == [final.record_id]
