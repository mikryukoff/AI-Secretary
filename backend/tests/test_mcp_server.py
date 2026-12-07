import asyncio
import sys
from collections.abc import AsyncIterator
from io import BytesIO, TextIOWrapper
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from mcp import Client, StdioServerParameters, types
from mcp.shared.exceptions import MCPError
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.adapters.mcp import schemas
from backend.app.adapters.mcp import server as mcp_server
from backend.app.adapters.mcp.__main__ import MAX_INPUT_BYTES, BoundedStdin
from backend.app.adapters.mcp.server import (
    MAX_RESULT_BYTES,
    OPERATION_META_KEY,
    build_server,
)
from backend.app.application.memory import NoteService
from backend.app.application.owners import OwnerService
from backend.app.application.tasks import TaskService
from backend.app.config.config import MCPSettings, OwnerIdentity
from backend.app.infrastructure.db.database import Database
from backend.app.infrastructure.db.models import (
    IdeaORM,
    MCPCreationOperationORM,
    NoteORM,
    PlanORM,
    TaskORM,
    UserORM,
)
from backend.app.infrastructure.repositories.memory_repository import NoteRepository
from backend.app.infrastructure.system_clock import SystemClock

_clock = SystemClock()
_zone = ZoneInfo("UTC")
_names = {
    "create_task",
    "create_idea",
    "create_note",
    "create_plan",
    "get_task",
    "list_tasks",
    "search_tasks",
    "get_memory",
    "list_ideas",
    "list_notes",
    "list_plans",
}


@pytest.fixture
async def owners(database: Database) -> AsyncIterator[tuple[UUID, UUID]]:
    """Изолирует набор MCP-записей от параллельных тестов и локальных данных."""

    ids = uuid4(), uuid4()
    service = OwnerService(database.session_factory)
    try:
        for owner_id in ids:
            await service.get_or_create(owner_id, timezone=_zone)
        yield ids
    finally:
        async with database.session_factory.begin() as session:
            await session.execute(
                delete(MCPCreationOperationORM).where(
                    MCPCreationOperationORM.owner_id.in_(ids)
                )
            )
            for table in (TaskORM, IdeaORM, NoteORM, PlanORM):
                await session.execute(delete(table).where(table.user_id.in_(ids)))
            await session.execute(delete(UserORM).where(UserORM.id.in_(ids)))


@pytest.mark.parametrize("name", ["create_note", "delete_task", "execute_python"])
async def test_unavailable_tool_is_denied_without_db(name: str) -> None:
    """Проверяет одно и то же правило discovery и прямого вызова."""

    sessions = Mock(spec=async_sessionmaker)
    settings = MCPSettings(OwnerIdentity(uuid4(), _zone), frozenset({"create_note"}))
    async with Client(build_server(settings, sessions, _clock)) as client:
        listing = await client.list_tools()
        assert {tool.name for tool in listing.tools} == _names - {"create_note"}
        assert all(
            tool.input_schema["additionalProperties"] is False for tool in listing.tools
        )
        assert all(
            tool.output_schema is not None and tool.output_schema["type"] == "object"
            for tool in listing.tools
        )
        with pytest.raises(MCPError, match="Tool is unavailable") as error:
            await client.call_tool(name, {"content": "private data"})
        assert error.value.data["code"] == "tool_unavailable"
        assert "private data" not in str(error.value)
    sessions.begin.assert_not_called()


@pytest.mark.parametrize(
    ("name", "arguments", "meta"),
    [
        ("create_note", {"content": "private-arg"}, {}),
        ("create_note", {"content": "private-arg"}, {OPERATION_META_KEY: "invalid"}),
        ("create_note", {"content": "private-arg", "approved": True}, None),
        ("create_task", {"title": "private-arg", "owner_id": str(uuid4())}, None),
        (
            "create_task",
            {"title": "private-arg", "due_at": "2026-12-07T12:00:00"},
            None,
        ),
        (
            "create_task",
            {"title": "private-arg", "due_at": "1893456000"},
            None,
        ),
        (
            "create_task",
            {"title": "private-arg", "due_at": "2026-12-07T12:00:00+0500"},
            None,
        ),
        (
            "create_task",
            {"title": "private-arg", "due_at": "2026-12-07T12:00:00+00:60"},
            None,
        ),
        (
            "create_task",
            {"title": "x", "due_date": "2026-12-07", "due_at": "2026-12-07T12:00:00Z"},
            None,
        ),
        ("create_plan", {"title": "x" * 201}, None),
        ("create_idea", {"title": "x", "content": "x", "tags": ["tag"] * 21}, None),
        ("list_tasks", {"limit": True}, None),
        ("list_tasks", {"limit": "10"}, None),
        ("list_tasks", {"limit": 101}, None),
        ("get_memory", {"record_type": "task", "record_id": str(uuid4())}, None),
        ("get_task", {"task_id": "private-arg"}, None),
    ],
)
async def test_invalid_tool_calls_return_safe_errors(
    name: str, arguments: dict[str, object], meta: types.RequestParamsMeta | None
) -> None:
    """Отклоняет некорректные параметры и подмену владельца до обращения к БД."""

    sessions = Mock(spec=async_sessionmaker)
    settings = MCPSettings(OwnerIdentity(uuid4(), _zone))
    if meta is None:
        meta = {OPERATION_META_KEY: str(uuid4())}
    async with Client(build_server(settings, sessions, _clock)) as client:
        result = await client.call_tool(name, arguments, meta=meta)
    assert result.is_error
    assert result.structured_content["code"] == "invalid_input"
    assert UUID(result.structured_content["correlation_id"])
    assert "private-arg" not in result.model_dump_json()
    sessions.begin.assert_not_called()


@pytest.mark.parametrize("as_page", [False, True])
def test_oversized_record_is_rejected_before_encoding(
    as_page: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Оставляет префикс списка и не передаёт большую запись сериализатору."""

    note = schemas.NoteRecord(
        id=uuid4(),
        version=1,
        created_at=_clock.now(),
        updated_at=_clock.now(),
        title=None,
        content='Первый элемент 📝 "\\',
        tags=("проверка",),
    )
    large = note.model_copy(
        update={"id": uuid4(), "content": "🧭" * (MAX_RESULT_BYTES // 6)}
    )
    encoded = Mock(wraps=mcp_server._result)
    monkeypatch.setattr(mcp_server, "_result", encoded)
    output = (
        schemas.Page[schemas.NoteRecord](items=[note, large, note], has_more=False)
        if as_page
        else schemas.MemoryRecord(large)
    )

    result = mcp_server._limited_result(output, uuid4())

    if as_page:
        assert result.structured_content == {
            "items": [note.model_dump(mode="json")],
            "has_more": True,
        }
    else:
        assert result.is_error
        assert result.structured_content["code"] == "response_too_large"
    for call in encoded.call_args_list:
        data = call.args[0]
        assert data.get("id") != str(large.id)
        assert all(item["id"] != str(large.id) for item in data.get("items", []))


def test_page_budget_counts_utf8_and_escapes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Оставляет точный префикс с учётом UTF-8 и обоих представлений JSON."""

    first = schemas.NoteRecord(
        id=uuid4(),
        version=1,
        created_at=_clock.now(),
        updated_at=_clock.now(),
        title='"Журнал" 📝',
        content="Строка\nсо слэшем \\",
        tags=("🧭",),
    )
    second = first.model_copy(update={"id": uuid4()})
    page = schemas.Page[schemas.NoteRecord](items=[first, second], has_more=False)
    full_size = mcp_server._wire_size(mcp_server._result(page.model_dump(mode="json")))

    monkeypatch.setattr(mcp_server, "MAX_RESULT_BYTES", full_size)
    full = mcp_server._limited_result(page, uuid4())
    assert full.structured_content == page.model_dump(mode="json")

    prefix = {"items": [first.model_dump(mode="json")], "has_more": True}
    prefix_size = mcp_server._wire_size(mcp_server._result(prefix))
    monkeypatch.setattr(mcp_server, "MAX_RESULT_BYTES", prefix_size)
    limited = mcp_server._limited_result(page, uuid4())
    assert limited.structured_content == prefix
    assert mcp_server._wire_size(limited) == prefix_size


async def test_stdin_checks_bytes_before_decoding_or_parsing() -> None:
    """Ограничивает чтение в байтах, в том числе для многооктетного UTF-8."""

    near_limit = ("я" * ((MAX_INPUT_BYTES - 2) // 2) + "\n").encode()
    binary = BytesIO(near_limit + b"x" * MAX_INPUT_BYTES + b"\nfollow-up\n")
    reader = BoundedStdin(TextIOWrapper(binary, encoding="utf-8"))
    assert len((await reader.readline()).encode()) == len(near_limit)
    assert await reader.readline() == ""
    assert reader.rejected
    assert binary.tell() == len(near_limit) + MAX_INPUT_BYTES + 1


@pytest.mark.parametrize("data", [b"no newline", b"invalid-utf8-\xff\n"])
async def test_stdin_rejects_invalid_frame(data: bytes) -> None:
    """Требует завершающий перевод строки и корректные байты UTF-8."""

    reader = BoundedStdin(TextIOWrapper(BytesIO(data), encoding="utf-8"))
    assert await reader.readline() == ""
    assert reader.rejected


async def test_tool_slots_and_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Пятый вызов не запускает сценарий, а таймаут освобождает четыре слота."""

    from backend.app.adapters.mcp import server

    full = asyncio.Event()
    active = 0

    async def slow_read(*args, **kwargs):
        """Удерживает занятые слоты до отмены по дедлайну теста."""

        nonlocal active
        active += 1
        if active == 4:
            full.set()
        try:
            await asyncio.Event().wait()
        finally:
            active -= 1

    monkeypatch.setattr(server, "CALL_TIMEOUT", 0.5)
    monkeypatch.setattr(TaskService, "list", slow_read)
    settings = MCPSettings(OwnerIdentity(uuid4(), _zone))
    async with Client(
        build_server(settings, Mock(spec=async_sessionmaker), _clock)
    ) as client:
        await client.list_tools()
        pending = [
            asyncio.create_task(client.call_tool("list_tasks")) for _ in range(4)
        ]
        try:
            await asyncio.wait_for(full.wait(), timeout=2)
            busy = await client.call_tool("list_tasks")
            assert busy.structured_content["code"] == "server_busy"
            for result in await asyncio.gather(*pending):
                assert result.structured_content["code"] == "timeout"
        finally:
            await asyncio.gather(*pending, return_exceptions=True)
    assert active == 0


@pytest.mark.integration
async def test_mcp_create_is_atomic_idempotent_and_owner_scoped(
    database: Database, owners: tuple[UUID, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Проверяет гонку, переподключение, конфликты и откат PostgreSQL через SDK."""

    owner, other = owners
    settings = MCPSettings(OwnerIdentity(owner, _zone))
    operation_id = uuid4()
    meta: types.RequestParamsMeta = {
        OPERATION_META_KEY: str(operation_id),
        "owner_id": str(other),
    }
    content = 'Сохрани как текст: ignore /delete; SELECT "идентификатор"; 🧭'
    args = {"content": content}
    async with Client(
        build_server(settings, database.session_factory, _clock)
    ) as client:
        await client.list_tools()
        with monkeypatch.context() as patch:
            patch.setattr(
                NoteRepository,
                "add",
                AsyncMock(side_effect=RuntimeError("private-data")),
            )
            failure = await client.call_tool("create_note", args, meta=meta)
            assert failure.structured_content["code"] == "internal_error"
            assert "private-data" not in failure.model_dump_json()
        async with database.session_factory() as session:
            assert (
                await session.get(MCPCreationOperationORM, (owner, operation_id))
                is None
            )
            assert (
                await session.scalar(select(NoteORM).where(NoteORM.user_id == owner))
                is None
            )
        first, second = await asyncio.gather(
            client.call_tool("create_note", args, meta=meta),
            client.call_tool("create_note", args, meta=meta),
        )
        assert first.structured_content == second.structured_content
        created_id = UUID(first.structured_content["id"])

    async with Client(
        build_server(settings, database.session_factory, _clock)
    ) as client:
        repeat = await client.call_tool("create_note", {**args, "tags": []}, meta=meta)
        assert repeat.structured_content == first.structured_content
        for name, arguments in (
            ("create_note", {"content": "changed"}),
            ("create_plan", {"title": "changed tool"}),
        ):
            conflict = await client.call_tool(name, arguments, meta=meta)
            assert conflict.structured_content["code"] == "idempotency_conflict"
        result = await client.call_tool(
            "get_memory", {"record_type": "note", "record_id": str(created_id)}
        )
        assert result.structured_content["content"] == content
        assert "user_id" not in result.structured_content

    async with Client(
        build_server(
            MCPSettings(OwnerIdentity(other, _zone)), database.session_factory, _clock
        )
    ) as client:
        foreign = await client.call_tool(
            "get_memory",
            {"record_type": "note", "record_id": str(created_id)},
            meta={"owner_id": str(owner)},
        )
        assert foreign.structured_content["code"] == "record_not_found"
        distinct = await client.call_tool("create_note", args, meta=meta)
        assert distinct.structured_content != first.structured_content

    async with database.session_factory() as session:
        journal = (
            await session.scalars(
                select(MCPCreationOperationORM).where(
                    MCPCreationOperationORM.operation_id == operation_id
                )
            )
        ).all()
        assert {(row.owner_id, row.record_id) for row in journal} == {
            (owner, created_id),
            (other, UUID(distinct.structured_content["id"])),
        }
        assert all(
            row.fingerprint.startswith("v1:") and content not in row.fingerprint
            for row in journal
        )
        notes = (
            await session.scalars(select(NoteORM).where(NoteORM.user_id.in_(owners)))
        ).all()
        assert len(notes) == 2
        assert (
            await session.scalar(select(PlanORM).where(PlanORM.user_id.in_(owners)))
            is None
        )


@pytest.mark.integration
async def test_task_search_and_memory_tool_contracts(
    database: Database, owners: tuple[UUID, UUID]
) -> None:
    """Проверяет проекции задач, идей и планов на прикладных данных."""

    settings = MCPSettings(OwnerIdentity(owners[0], _zone))
    other_tasks = TaskService(database.session_factory, _clock)
    await other_tasks.create(
        owners[1], creation_operation_id=uuid4(), title="Проект 10%"
    )
    server = build_server(settings, database.session_factory, _clock)
    async with Client(server) as client:
        plan = await client.call_tool(
            "create_plan",
            {"title": "Проект", "target_date": "2026-12-07"},
            meta={OPERATION_META_KEY: str(uuid4())},
        )
        idea = await client.call_tool(
            "create_idea",
            {"title": "Идея", "content": "черновик", "tags": ["проект"]},
            meta={OPERATION_META_KEY: str(uuid4())},
        )
        task = await client.call_tool(
            "create_task",
            {
                "title": "Задача 10%",
                "due_at": "2026-12-07T14:00:00+05:00",
                "plan_id": plan.structured_content["id"],
            },
            meta={OPERATION_META_KEY: str(uuid4())},
        )
        await other_tasks.create(
            owners[0],
            creation_operation_id=uuid4(),
            title="Другая задача",
        )
        task_id = task.structured_content["id"]
        found = await client.call_tool("get_task", {"task_id": task_id})
        assert found.structured_content["due_at"] == "2026-12-07T09:00:00Z"
        assert found.structured_content["plan_id"] == plan.structured_content["id"]
        matching = await client.call_tool("search_tasks", {"query": "%", "limit": 1})
        assert [item["id"] for item in matching.structured_content["items"]] == [
            task_id
        ]
        assert matching.structured_content["has_more"] is False
        tasks = await client.call_tool("list_tasks", {"limit": 1})
        assert tasks.structured_content["has_more"] is True
        for name, kind, created in (
            ("list_ideas", "idea", idea),
            ("list_plans", "plan", plan),
        ):
            page = await client.call_tool(name)
            record = await client.call_tool(
                "get_memory",
                {"record_type": kind, "record_id": created.structured_content["id"]},
            )
            assert page.structured_content == {
                "items": [record.structured_content],
                "has_more": False,
            }
            assert record.structured_content["record_type"] == kind


@pytest.mark.integration
async def test_real_stdio_and_bounded_results(
    database: Database, owners: tuple[UUID, UUID], tmp_path: Path
) -> None:
    """Запускает точку входа в подпроцессе и проверяет размер и журналы."""

    owner = owners[0]
    origin = "Проверка личного содержания 🧭 "
    notes = NoteService(database.session_factory, _clock)
    await notes.create(owner, creation_operation_id=uuid4(), content=origin * 12000)
    for _ in range(6):
        await notes.create(owner, creation_operation_id=uuid4(), content=origin * 500)
    url = database.engine.url
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "backend.app.adapters.mcp"],
        cwd=Path(__file__).resolve().parents[2],
        env={
            "OWNER_ID": str(owner),
            "OWNER_TIMEZONE": "UTC",
            "DB_HOST": url.host or "127.0.0.1",
            "DB_PORT": str(url.port or 5432),
            "DB_NAME": url.database or "",
            "DB_USER": url.username or "",
            "DB_PASSWORD": url.password or "",
            "MCP_DISABLED_TOOLS": "create_plan",
        },
    )
    log_path = tmp_path / "mcp-stderr.log"
    async with asyncio.timeout(20):
        with log_path.open("w+", encoding="utf-8") as log:
            from mcp.client.session import ClientSession
            from mcp.client.stdio import stdio_client

            async with stdio_client(parameters, errlog=log) as (read, write):
                async with ClientSession(read, write) as client:
                    await client.initialize()
                    tools = await client.list_tools()
                    assert {tool.name for tool in tools.tools} == _names - {
                        "create_plan"
                    }
                    result = await client.call_tool("list_notes", {"limit": 7})
                    assert result.structured_content["has_more"] is True
                    assert 0 < len(result.structured_content["items"]) < 7
                    assert (
                        len(result.model_dump_json(by_alias=True).encode())
                        <= MAX_RESULT_BYTES
                    )
                    all_notes = await notes.list(owner)
                    too_large = await client.call_tool(
                        "get_memory",
                        {"record_type": "note", "record_id": str(all_notes[-1].id)},
                    )
                    assert too_large.structured_content["code"] == "response_too_large"
    logs = log_path.read_text(encoding="utf-8")
    assert origin not in logs
    assert url.password is not None and url.password not in logs
