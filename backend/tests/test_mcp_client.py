import asyncio
import logging
import subprocess
import sys
from json import loads
from os import environ
from pathlib import Path
from typing import TextIO
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from mcp import Client, types
from mcp.client import stdio as sdk_stdio
from mcp.os.win32.utilities import ServerProcess
from mcp.server.lowlevel import Server
from mcp.shared.exceptions import MCPError
from sqlalchemy import delete, select

from backend.app.config.config import DatabaseSettings, MCPSettings, OwnerIdentity
from backend.app.infrastructure.db.database import Database
from backend.app.infrastructure.db.models import (
    MCPCreationOperationORM,
    NoteORM,
    UserORM,
)
from backend.app.infrastructure.mcp import client as outbound
from backend.app.shared.mcp_protocol import OPERATION_META_KEY

_SECRET = "synthetic-secret\r\nforged-line"


def _sdk(*names: str) -> Mock:
    """Создаёт двойник SDK с закрытым набором объявленных инструментов."""

    sdk = Mock(spec=Client)
    sdk.__aenter__ = AsyncMock(return_value=sdk)
    sdk.__aexit__ = AsyncMock(return_value=None)
    sdk.list_tools.return_value = types.ListToolsResult(
        tools=[
            types.Tool(
                name=name,
                input_schema={"type": "object"},
                output_schema={"type": "object"},
            )
            for name in names
        ]
    )
    return sdk


async def test_fixed_launch_and_create_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T07 проверяет фиксированный запуск и передачу текста как данных."""

    owner = OwnerIdentity(uuid4(), ZoneInfo("UTC"))
    settings = MCPSettings(owner, frozenset({"create_plan"}))
    database = DatabaseSettings(
        "127.0.0.1", 15432, "secretary_test", "test", "synthetic"
    )
    monkeypatch.setenv("OWNER_API_TOKEN", "unused-token")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "unused-telegram-token")
    monkeypatch.setenv("PYTHONPATH", "external-path")
    sdk = _sdk("create_note")
    launcher = Mock(return_value=object())
    monkeypatch.setattr(outbound, "stdio_client", launcher)
    monkeypatch.setattr(outbound, "Client", Mock(return_value=sdk))
    operation_id = uuid4()
    record_id = uuid4()
    sdk.call_tool.return_value = types.CallToolResult(
        content=[], structured_content={"id": str(record_id)}
    )
    arguments = {"content": 'Обычный текст с | и & и "кавычками".'}

    async with outbound.open_local_client(settings, database) as client:
        with pytest.raises(outbound.ClientError, match="tool_unavailable"):
            await client.call_tool("create_plan", arguments, operation_id=operation_id)
        with pytest.raises(outbound.ClientError, match="operation_id_required"):
            await client.call_tool("create_note", arguments)
        sdk.call_tool.assert_not_awaited()
        result = await client.call_tool(
            "create_note", arguments, operation_id=operation_id
        )
        assert result == {"id": str(record_id)}

    sdk.__aexit__.assert_awaited_once()
    sdk.call_tool.assert_awaited_once_with(
        "create_note", arguments, meta={OPERATION_META_KEY: str(operation_id)}
    )
    params = launcher.call_args.args[0]
    assert params.command == sys.executable
    assert params.args == ["-E", "-s", "-m", "backend.app.adapters.mcp"]
    assert params.cwd == outbound._PROJECT_ROOT
    assert params.env == {
        "OWNER_ID": str(owner.id),
        "OWNER_TIMEZONE": "UTC",
        "MCP_DISABLED_TOOLS": "create_plan",
        "DB_HOST": database.host,
        "DB_PORT": "15432",
        "DB_NAME": database.name,
        "DB_USER": database.user,
        "DB_PASSWORD": database.password,
    }
    assert launcher.call_args.kwargs["errlog"].closed


@pytest.mark.parametrize(
    ("failure", "category", "code"),
    [
        (
            MCPError(types.INVALID_PARAMS, _SECRET, {"message": _SECRET}),
            "protocol",
            "protocol_error",
        ),
        (MCPError(types.CONNECTION_CLOSED, _SECRET), "transport", "connection_closed"),
        (MCPError(types.REQUEST_TIMEOUT, _SECRET), "transport", "timeout"),
        (RuntimeError(_SECRET), "protocol", "protocol_error"),
        (
            types.CallToolResult(
                content=[], structured_content={"code": _SECRET}, is_error=True
            ),
            "tool",
            "tool_error",
        ),
        (
            types.CallToolResult(
                content=[],
                structured_content={"code": "record_not_found", "message": _SECRET},
                is_error=True,
            ),
            "tool",
            "record_not_found",
        ),
    ],
)
async def test_errors_are_classified_without_peer_text(
    failure: Exception | types.CallToolResult, category: str, code: str
) -> None:
    """T08 переводит протокольный, транспортный и предметный сбои безопасно."""

    sdk = _sdk("list_notes")
    if isinstance(failure, Exception):
        sdk.call_tool.side_effect = failure
    else:
        sdk.call_tool.return_value = failure
    with pytest.raises(outbound.ClientError) as caught:
        await outbound.LocalClient(sdk).call_tool("list_notes", {})
    assert caught.value.category == category
    assert str(caught.value) == code
    assert "synthetic-secret" not in repr(caught.value)


async def test_request_deadline_closes_session_and_filters_sdk_logs(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """T08 скрывает аварийный лог SDK и проверяет закрытие по дедлайну."""

    async def blocked(*args: object, **kwargs: object) -> types.CallToolResult:
        """Подставляет секрет и CR/LF в журнал SDK перед зависанием."""

        logging.getLogger("mcp.client.stdio").error(_SECRET)
        logging.getLogger("mcp.shared.jsonrpc_dispatcher").error(_SECRET)
        await asyncio.Event().wait()
        raise AssertionError("Unexpected SDK reply")

    settings = MCPSettings(OwnerIdentity(uuid4(), ZoneInfo("UTC")))
    database = DatabaseSettings("127.0.0.1", 15432, "secretary_test", "test", "test")
    sdk = _sdk("list_notes")
    sdk.call_tool.side_effect = blocked
    monkeypatch.setattr(outbound, "REQUEST_TIMEOUT", 0.05)
    monkeypatch.setattr(outbound, "stdio_client", Mock())
    monkeypatch.setattr(outbound, "Client", Mock(return_value=sdk))
    with pytest.raises(outbound.ClientError, match="timeout"):
        async with outbound.open_local_client(settings, database) as client:
            await client.call_tool("list_notes", {})
    sdk.__aexit__.assert_awaited_once()
    assert "synthetic-secret" not in caplog.text
    assert "forged-line" not in caplog.text


async def test_sdk_rejects_a_success_result_that_violates_discovered_schema() -> None:
    """Отклоняет поддельный успех с данными вне объявленной схемы SDK."""

    async def tools(*args: object) -> types.ListToolsResult:
        """Объявляет инструмент чтения с обязательным полем id."""

        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name="get_task",
                    input_schema={"type": "object"},
                    output_schema={"type": "object", "required": ["id"]},
                )
            ]
        )

    async def bad_result(*args: object) -> types.CallToolResult:
        """Возвращает формально успешный результат без обязательного поля."""

        return types.CallToolResult(content=[], structured_content={"bad": _SECRET})

    async with Client(
        Server("schema fixture", on_list_tools=tools, on_call_tool=bad_result)
    ) as sdk:
        with pytest.raises(outbound.ClientError, match="protocol_error") as error:
            await outbound.LocalClient(sdk).call_tool("get_task", {})
    assert error.value.category == "protocol"
    assert "synthetic-secret" not in repr(error.value)


def test_cli_error_is_one_json_event_and_stdout_stays_empty() -> None:
    """T08 исключает CR/LF и исходные аргументы из диагностики CLI."""

    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "backend.app.infrastructure.mcp",
            "call",
            "list_notes",
            _SECRET,
        ],
        cwd=outbound._PROJECT_ROOT,
        capture_output=True,
        check=False,
        timeout=15,
    )
    assert completed.returncode == 1
    assert not completed.stdout
    assert b"synthetic-secret" not in completed.stderr
    assert b"forged-line" not in completed.stderr
    lines = completed.stderr.splitlines()
    assert len(lines) == 1
    assert loads(lines[0])["record"]["extra"]["error_code"] == "invalid_arguments"


@pytest.mark.integration
async def test_project_cli_and_real_stdio(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Проверяет Windows stdio, CLI, literal Create и повтор на новом соединении."""

    owner = OwnerIdentity(uuid4(), ZoneInfo("UTC"))
    settings = MCPSettings(owner, frozenset({"create_plan"}))
    url = database.engine.url
    db_settings = DatabaseSettings(
        url.host or "127.0.0.1",
        url.port or 5432,
        url.database or "",
        url.username or "",
        url.password or "",
    )
    operation_id = uuid4()
    content = 'Текст | & "/create_plan" 📝'
    started: list[ServerProcess] = []
    launch = sdk_stdio._create_platform_compatible_process

    async def track_process(
        command: str,
        args: list[str],
        env: dict[str, str] | None,
        errlog: TextIO,
        cwd: Path | str | None,
    ) -> ServerProcess:
        """Сохраняет реальные процессы SDK для проверки выхода."""

        process = await launch(command, args, env=env, errlog=errlog, cwd=cwd)
        started.append(process)
        return process

    monkeypatch.setattr(sdk_stdio, "_create_platform_compatible_process", track_process)
    try:
        async with outbound.open_local_client(settings, db_settings) as client:
            tools = {tool.name: tool for tool in await client.list_tools()}
            assert len(tools) == 10
            assert "create_plan" not in tools
            assert tools["create_note"].input_schema["required"] == ["content"]
            output_schema = tools["create_note"].output_schema
            assert output_schema is not None and "id" in output_schema["properties"]
            with pytest.raises(outbound.ClientError, match="invalid_input") as error:
                await client.call_tool(
                    "create_note", {"content": 1}, operation_id=operation_id
                )
            assert error.value.category == "tool"
            created = await client.call_tool(
                "create_note", {"content": content}, operation_id=operation_id
            )

        server_env = outbound._server_parameters(settings, db_settings).env
        assert server_env is not None
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "backend.app.infrastructure.mcp",
            "list",
            cwd=outbound._PROJECT_ROOT,
            env=environ | server_env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), 20)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        assert proc.returncode == 0
        assert not stderr
        assert {tool["name"] for tool in loads(stdout)["tools"]} == tools.keys()

        async with outbound.open_local_client(settings, db_settings) as client:
            assert (
                await client.call_tool(
                    "create_note", {"content": content}, operation_id=operation_id
                )
                == created
            )
            found = await client.call_tool(
                "get_memory", {"record_type": "note", "record_id": created["id"]}
            )
            assert found["content"] == content
        assert [process.returncode for process in started] == [0, 0]
        async with database.session_factory() as session:
            notes = (
                await session.scalars(
                    select(NoteORM).where(NoteORM.user_id == owner.id)
                )
            ).all()
            created_id = created["id"]
            assert isinstance(created_id, str)
            assert [(note.id, note.content) for note in notes] == [
                (UUID(created_id), content)
            ]
    finally:
        async with database.session_factory.begin() as session:
            await session.execute(
                delete(MCPCreationOperationORM).where(
                    MCPCreationOperationORM.owner_id == owner.id
                )
            )
            await session.execute(delete(NoteORM).where(NoteORM.user_id == owner.id))
            await session.execute(delete(UserORM).where(UserORM.id == owner.id))
