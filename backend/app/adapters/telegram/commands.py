from collections.abc import Iterator, Sequence
from re import search
from uuid import UUID
from zoneinfo import ZoneInfo

from aiogram.types import Update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.adapters.telegram.access import (
    TelegramMessageIdentity,
    authorize_owner,
)
from backend.app.application.exceptions import RecordNotFoundError
from backend.app.application.memory import IdeaService, NoteService, PlanService
from backend.app.application.owners import OwnerService
from backend.app.application.tasks import TaskService
from backend.app.application.telegram_updates import TelegramCreateKey
from backend.app.config.config import TelegramSettings
from backend.app.domain.clock import Clock
from backend.app.domain.task import Task
from backend.app.shared.exceptions import ApplicationError

_COMMANDS = {
    "start": "/start",
    "help": "/help",
    "task": "/task <заголовок>",
    "idea": "/idea <заголовок> | <текст>",
    "note": "/note <текст>",
    "plan": "/plan <заголовок>",
    "tasks": "/tasks",
    "today": "/today",
    "ideas": "/ideas",
    "notes": "/notes",
    "plans": "/plans",
    "search": "/search <запрос>",
    "get_task": "/get_task <UUID>",
}
_HELP = frozenset({"start", "help"})
_CREATE = frozenset({"task", "idea", "note", "plan"})
_ARG_LIMITS = {"task": 200, "plan": 200, "note": 4000, "search": 256}
_PAGE_SIZE = 10
_LOOKAHEAD = _PAGE_SIZE + 1


def _arguments(name: str, separator: str, body: str) -> tuple[str, ...] | None:
    """Проверяет форму команды и возвращает аргументы без интерпретации текста."""

    if name == "idea":
        parts = tuple(part.strip() for part in body.split("|", 2))
        if (
            len(parts) == 2
            and all(parts)
            and len(parts[0]) <= 200
            and len(parts[1]) <= 4000
        ):
            return parts
        return None
    if name == "get_task":
        if len(body) != 36:
            return None
        try:
            task_id = UUID(body)
        except ValueError:
            return None
        return (body,) if task_id.int and str(task_id) == body.lower() else None
    if name in _ARG_LIMITS:
        return (body,) if body.strip() and len(body) <= _ARG_LIMITS[name] else None
    return () if not separator else None


def _page(title: str, rows: Sequence[str]) -> str:
    """Показывает до десяти строк и обозначает наличие следующей."""

    body = list(rows[:_PAGE_SIZE]) or ["Пусто."]
    if len(rows) > _PAGE_SIZE:
        body.append("Показаны первые 10 записей.")
    return "\n".join((title, *body))


def _preview(text: str, limit: int = 200) -> str:
    """Показывает явное сокращение длинного поля старой записи."""

    return text if len(text) <= limit else text[: limit - 1] + "…"


def _deadline(task: Task, timezone: ZoneInfo) -> str:
    """Показывает календарный срок или абсолютный срок в зоне владельца."""

    if task.due_at is not None:
        return task.due_at.astimezone(timezone).isoformat(sep=" ", timespec="minutes")
    return str(task.due_date) if task.due_date else "без срока"


def _task_rows(tasks: Sequence[Task], timezone: ZoneInfo) -> list[str]:
    """Показывает идентификатор, состояние и срок каждой задачи."""

    return [
        f"{_preview(task.title)} · {task.status} · "
        f"{_deadline(task, timezone)} · {task.id}"
        for task in tasks
    ]


def message_parts(text: str) -> Iterator[str]:
    """Делит обычный текст на части до 4096 единиц UTF-16 без потери символов."""

    start = units = 0
    for index, char in enumerate(text):
        width = 2 if ord(char) > 0xFFFF else 1
        if units + width > 4096:
            yield text[start:index]
            start, units = index, 0
        units += width
    if start < len(text):
        yield text[start:]


class TelegramCommands:
    """Авторизует, разбирает и выполняет одну детерминированную команду."""

    def __init__(
        self,
        settings: TelegramSettings,
        sessions: async_sessionmaker[AsyncSession],
        clock: Clock,
    ) -> None:
        """Собирает действующий список команд и переиспользуемые application-сервисы."""

        if settings.disabled_commands - (_COMMANDS.keys() - _HELP):
            raise ValueError("Unknown or non-disableable Telegram command")
        self._settings = settings
        self._active = {
            name: usage
            for name, usage in _COMMANDS.items()
            if name not in settings.disabled_commands
        }
        self._help = "Доступные команды\n" + "\n".join(self._active.values())
        self._owners = OwnerService(sessions)
        self._tasks = TaskService(sessions, clock)
        self._ideas = IdeaService(sessions, clock)
        self._notes = NoteService(sessions, clock)
        self._plans = PlanService(sessions, clock)

    async def reply(self, update: Update, *, bot_id: int) -> str | None:
        """Возвращает ответ для авторизованного чата или пропускает сообщение."""

        message = update.message
        if message is None or message.text is None:
            return None
        sender = message.from_user
        identity = TelegramMessageIdentity(
            update_type="message",
            chat_type=message.chat.type,
            sender_id=sender.id if sender else None,
            sender_is_bot=sender.is_bot if sender else None,
            has_sender_chat=message.sender_chat is not None,
            is_forwarded=message.forward_origin is not None
            or bool(message.is_automatic_forward),
            has_text=True,
        )
        owner = authorize_owner(self._settings, identity)
        if owner is None or not message.text.startswith("/"):
            return None
        raw_command, separator, body = message.text.partition(" ")
        name = raw_command[1:]
        if name not in self._active or search(
            r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", message.text
        ):
            return self._help
        args = _arguments(name, separator, body)
        if args is None or name in _HELP:
            return self._help

        try:
            profile = await self._owners.bind_telegram(
                owner.id,
                timezone=owner.timezone,
                telegram_user_id=self._settings.owner_user_id,
            )
            if name in _CREATE:
                key = TelegramCreateKey(bot_id=bot_id, update_id=update.update_id)
                return await self._create(name, args, profile.id, key)
            return await self._read(name, args, profile.id, profile.timezone)
        except RecordNotFoundError:
            return "Запись не найдена."
        except ApplicationError:
            return "Команда отклонена. Проверьте настройки владельца или /help."

    async def _create(
        self, name: str, args: tuple[str, ...], owner_id: UUID, key: TelegramCreateKey
    ) -> str:
        """Возвращает UUID после фиксации прикладной операции."""

        match name:
            case "task":
                record = await self._tasks.create(
                    owner_id, creation_operation_id=key, title=args[0]
                )
            case "idea":
                record = await self._ideas.create(
                    owner_id, creation_operation_id=key, title=args[0], content=args[1]
                )
            case "note":
                record = await self._notes.create(
                    owner_id, creation_operation_id=key, content=args[0]
                )
            case "plan":
                record = await self._plans.create(
                    owner_id, creation_operation_id=key, title=args[0]
                )
            case _:
                raise ValueError("Unsupported Telegram create command")
        return f"Создана запись {record.id}"

    async def _read(
        self, name: str, args: tuple[str, ...], owner_id: UUID, timezone: ZoneInfo
    ) -> str:
        """Форматирует только результат scoped application-сценария."""

        match name:
            case "tasks":
                tasks = await self._tasks.list(owner_id, limit=_LOOKAHEAD)
                return _page("Задачи", _task_rows(tasks, timezone))
            case "search":
                tasks = await self._tasks.search(owner_id, args[0], limit=_LOOKAHEAD)
                return _page("Результаты поиска", _task_rows(tasks, timezone))
            case "today":
                today, overdue = await self._tasks.today(owner_id, limit=_LOOKAHEAD)
                return (
                    _page("Сегодня", _task_rows(today, timezone))
                    + "\n\n"
                    + _page("Просрочено", _task_rows(overdue, timezone))
                )
            case "get_task":
                task = await self._tasks.get(owner_id, UUID(args[0]))
                return "\n".join(
                    (
                        _task_rows([task], timezone)[0],
                        f"Приоритет {task.priority}",
                        _preview(task.description or "Без описания.", 4000),
                    )
                )
            case "ideas":
                items = await self._ideas.list(owner_id, limit=_LOOKAHEAD)
                return _page(
                    "Идеи", [f"{_preview(item.title)} · {item.id}" for item in items]
                )
            case "notes":
                items = await self._notes.list(owner_id, limit=_LOOKAHEAD)
                return _page(
                    "Заметки",
                    [
                        f"{_preview(item.title or item.content)} · {item.id}"
                        for item in items
                    ],
                )
            case "plans":
                items = await self._plans.list(owner_id, limit=_LOOKAHEAD)
                return _page(
                    "Планы", [f"{_preview(item.title)} · {item.id}" for item in items]
                )
        raise ValueError("Unsupported Telegram read command")
