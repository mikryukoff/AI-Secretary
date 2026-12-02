from asyncio import gather
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete

from backend.app.adapters.telegram.access import (
    TelegramMessageIdentity,
    authorize_owner,
)
from backend.app.application.exceptions import InvalidInputError, RecordConflictError
from backend.app.application.owners import OwnerService
from backend.app.config.config import TelegramSettings, load_telegram_settings
from backend.app.infrastructure.db.database import Database
from backend.app.infrastructure.db.models import UserORM
from backend.app.infrastructure.repositories.user_repository import UserRepository

OWNER_ID = UUID("ac2ab006-7019-4654-80f4-68fd263ec593")
TELEGRAM_ID = 2**40 + 1
TEST_TOKEN = "123456:test-token_for-telegram"


@pytest.fixture
def telegram_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Изолирует тестовую конфигурацию от локальных настроек HTTP и Telegram."""

    monkeypatch.delenv("OWNER_API_TOKEN", raising=False)
    monkeypatch.delenv("OWNER_TIMEZONE", raising=False)
    monkeypatch.setenv("OWNER_ID", str(OWNER_ID))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TEST_TOKEN)
    monkeypatch.setenv("TELEGRAM_OWNER_USER_ID", str(TELEGRAM_ID))
    return tmp_path / ".env"


@pytest.fixture
def telegram_settings(telegram_env: Path) -> TelegramSettings:
    """Загружает рабочий профиль Telegram без секрета HTTP."""

    return load_telegram_settings(telegram_env)


def test_telegram_settings_share_owner_and_hide_token(
    telegram_settings: TelegramSettings,
) -> None:
    """UUID и зона берутся из общих настроек, токен скрыт из repr."""

    assert telegram_settings.owner.id == OWNER_ID
    assert telegram_settings.owner.timezone == ZoneInfo("Asia/Yekaterinburg")
    assert telegram_settings.owner_user_id == TELEGRAM_ID
    assert telegram_settings.bot_token == TEST_TOKEN
    assert TEST_TOKEN not in repr(telegram_settings)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("OWNER_ID", ""),
        ("OWNER_ID", str(UUID(int=0))),
        ("OWNER_TIMEZONE", "invalid/zone"),
        ("TELEGRAM_BOT_TOKEN", ""),
        ("TELEGRAM_BOT_TOKEN", "invalid-token-canary"),
        ("TELEGRAM_OWNER_USER_ID", ""),
        ("TELEGRAM_OWNER_USER_ID", "0"),
        ("TELEGRAM_OWNER_USER_ID", "-1"),
        ("TELEGRAM_OWNER_USER_ID", "１２３"),
        ("TELEGRAM_OWNER_USER_ID", "1_23"),
        ("TELEGRAM_OWNER_USER_ID", str(2**52)),
    ],
)
def test_telegram_settings_fail_closed(
    telegram_env: Path, monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    """Неполная или ошибочная конфигурация отклоняется без значения в ошибке."""

    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name) as error:
        load_telegram_settings(telegram_env)
    assert TEST_TOKEN not in str(error.value)
    if value:
        assert value not in str(error.value)


def test_telegram_settings_take_token_from_environment(
    telegram_env: Path, telegram_settings: TelegramSettings
) -> None:
    """Переменная окружения имеет приоритет над резервным значением файла."""

    telegram_env.write_text("TELEGRAM_BOT_TOKEN=321:old-token\n", encoding="utf-8")
    assert load_telegram_settings(telegram_env) == telegram_settings


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"sender_id": TELEGRAM_ID + 1},
        {"sender_id": str(TELEGRAM_ID)},
        {"sender_id": None},
        {"chat_type": "group"},
        {"chat_type": "channel"},
        {"update_type": "edited_message"},
        {"sender_is_bot": True},
        {"sender_is_bot": None},
        {"is_forwarded": True},
        {"has_sender_chat": True},
        {"has_text": False},
    ],
)
def test_only_owner_direct_private_text_is_authorized(
    telegram_settings: TelegramSettings, changes: dict[str, object]
) -> None:
    """Права даёт оригинальный числовой sender в личном новом сообщении."""

    message = TelegramMessageIdentity(
        update_type="message",
        chat_type="private",
        sender_id=TELEGRAM_ID,
        sender_is_bot=False,
        has_sender_chat=False,
        is_forwarded=False,
        has_text=True,
    )
    expected = None if changes else telegram_settings.owner
    assert authorize_owner(telegram_settings, replace(message, **changes)) == expected


@pytest.fixture
async def profile_ids(database: Database) -> AsyncIterator[tuple[UUID, UUID]]:
    """Выделяет собственные UUID и удаляет только профили текущего теста."""

    ids = uuid4(), uuid4()
    try:
        yield ids
    finally:
        async with database.session_factory.begin() as session:
            await session.execute(delete(UserORM).where(UserORM.id.in_(ids)))


async def test_invalid_binding_is_rejected_before_database() -> None:
    """Для невалидного ID сценарий не открывает транзакцию."""

    sessions = Mock()
    owners = OwnerService(sessions)
    with pytest.raises(InvalidInputError):
        await owners.bind_telegram(
            OWNER_ID, timezone=ZoneInfo("UTC"), telegram_user_id=2**52
        )
    sessions.begin.assert_not_called()


@pytest.mark.integration
async def test_binding_preserves_http_profile_and_rejects_conflicts(
    database: Database, profile_ids: tuple[UUID, UUID]
) -> None:
    """Telegram использует существующий профиль и не переносит привязку."""

    owner_id, other_id = profile_ids
    telegram_id = (owner_id.int % (2**52 - 2)) + 1
    owners = OwnerService(database.session_factory)
    await owners.get_or_create(owner_id, timezone=ZoneInfo("UTC"))

    bound = await owners.bind_telegram(
        owner_id, timezone=ZoneInfo("Asia/Yekaterinburg"), telegram_user_id=telegram_id
    )
    assert bound.id == owner_id
    assert bound.telegram_user_id == telegram_id
    assert bound.timezone == ZoneInfo("UTC")
    assert (
        await owners.bind_telegram(
            owner_id, timezone=ZoneInfo("UTC"), telegram_user_id=telegram_id
        )
        == bound
    )

    with pytest.raises(RecordConflictError):
        await owners.bind_telegram(
            owner_id, timezone=ZoneInfo("UTC"), telegram_user_id=telegram_id + 1
        )
    with pytest.raises(RecordConflictError):
        await owners.bind_telegram(
            other_id, timezone=ZoneInfo("UTC"), telegram_user_id=telegram_id
        )

    async with database.session_factory() as session:
        repository = UserRepository(session)
        assert await repository.get(owner_id) == bound
        assert await repository.get(other_id) is None


@pytest.mark.integration
@pytest.mark.parametrize("same_sender", [False, True])
@pytest.mark.parametrize("initial_profile", [False, True])
async def test_concurrent_telegram_binding(
    database: Database,
    profile_ids: tuple[UUID, UUID],
    same_sender: bool,
    initial_profile: bool,
) -> None:
    """Параллельная привязка сохраняет один профиль и отклоняет подмену ID."""

    owner_id, _ = profile_ids
    telegram_id = (owner_id.int % (2**52 - 2)) + 1
    other_telegram_id = telegram_id if same_sender else telegram_id + 1
    owners = OwnerService(database.session_factory)
    if initial_profile:
        await owners.get_or_create(owner_id, timezone=ZoneInfo("UTC"))
    results = await gather(
        owners.bind_telegram(
            owner_id, timezone=ZoneInfo("UTC"), telegram_user_id=telegram_id
        ),
        owners.bind_telegram(
            owner_id, timezone=ZoneInfo("UTC"), telegram_user_id=other_telegram_id
        ),
        return_exceptions=True,
    )
    async with database.session_factory() as session:
        stored = await UserRepository(session).get(owner_id)

    assert stored is not None
    assert stored.telegram_user_id in (telegram_id, other_telegram_id)
    assert results.count(stored) == (2 if same_sender else 1)
    assert sum(isinstance(result, RecordConflictError) for result in results) == (
        0 if same_sender else 1
    )
