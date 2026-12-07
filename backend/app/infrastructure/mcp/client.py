import logging
import sys
from asyncio import timeout
from collections.abc import AsyncGenerator, Generator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from contextvars import ContextVar
from os import devnull
from pathlib import Path
from uuid import UUID

from anyio import BrokenResourceError, ClosedResourceError, EndOfStream
from mcp import Client, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import MCPError

from backend.app.config.config import DatabaseSettings, MCPSettings
from backend.app.shared.mcp_protocol import OPERATION_META_KEY

REQUEST_TIMEOUT = 12.0
_PROJECT_ROOT = Path(__file__).resolve().parents[4]
_QUIET_SDK = ContextVar("secretary_mcp_quiet_sdk", default=False)
_SDK_LOGGERS = (
    "client",
    "mcp.client.stdio",
    "mcp.client.client",
    "mcp.shared.dispatcher",
    "mcp.shared.direct_dispatcher",
    "mcp.shared.jsonrpc_dispatcher",
)
_TOOL_ERROR_CODES = frozenset(
    {
        "invalid_input",
        "record_not_found",
        "record_conflict",
        "idempotency_conflict",
        "server_busy",
        "timeout",
        "internal_error",
        "response_too_large",
    }
)


class ClientError(RuntimeError):
    """Сообщает безопасные категорию и код ошибки клиента."""

    def __init__(self, category: str, code: str) -> None:
        """Хранит только фиксированные клиентские или разрешённые серверные коды."""

        super().__init__(code)
        self.category = category
        self.code = code


def _sdk_log_allowed(record: logging.LogRecord) -> bool:
    """Исключает сырые сообщения и исключения SDK в задачах соединения."""

    return not _QUIET_SDK.get()


@contextmanager
def _safe_errors(fallback: str = "protocol_error") -> Generator[None]:
    """Переводит ошибки SDK в фиксированные коды без исходного исключения."""

    try:
        yield
    except ClientError:
        raise
    except TimeoutError:
        raise ClientError("transport", "timeout") from None
    except MCPError as error:
        if error.code == types.REQUEST_TIMEOUT:
            raise ClientError("transport", "timeout") from None
        if error.code == types.CONNECTION_CLOSED:
            raise ClientError("transport", "connection_closed") from None
        raise ClientError("protocol", "protocol_error") from None
    except (BrokenResourceError, ClosedResourceError, EndOfStream):
        raise ClientError("transport", "connection_closed") from None
    except OSError:
        raise ClientError("transport", "connection_failed") from None
    except Exception:
        category = "protocol" if fallback == "protocol_error" else "transport"
        raise ClientError(category, fallback) from None


def _server_parameters(
    settings: MCPSettings, database: DatabaseSettings
) -> StdioServerParameters:
    """Задаёт модуль, каталог и разрешённые переменные дочернего процесса."""

    return StdioServerParameters(
        command=str(Path(sys.executable).absolute()),
        args=["-E", "-s", "-m", "backend.app.adapters.mcp"],
        cwd=_PROJECT_ROOT,
        env={
            "OWNER_ID": str(settings.owner.id),
            "OWNER_TIMEZONE": str(settings.owner.timezone),
            "MCP_DISABLED_TOOLS": ",".join(sorted(settings.disabled_tools)),
            "DB_HOST": database.host,
            "DB_PORT": str(database.port),
            "DB_NAME": database.name,
            "DB_USER": database.user,
            "DB_PASSWORD": database.password,
        },
    )


class LocalClient:
    """Даёт доверенному коду доступ к объявленным инструментам Secretary."""

    def __init__(self, client: Client) -> None:
        """Сохраняет открытое соединение SDK для discovery и вызовов."""

        self._client = client
        self._tools: dict[str, types.Tool] | None = None

    async def list_tools(self) -> list[types.Tool]:
        """Загружает схемы из закрытого реестра локального сервера."""

        with _safe_errors():
            async with timeout(REQUEST_TIMEOUT):
                listing = await self._client.list_tools()
        tools = {tool.name: tool for tool in listing.tools}
        if (
            listing.next_cursor is not None
            or len(tools) != len(listing.tools)
            or any(tool.output_schema is None for tool in tools.values())
        ):
            raise ClientError("protocol", "invalid_tool_listing")
        self._tools = tools
        return listing.tools

    async def call_tool(
        self,
        name: str,
        arguments: Mapping[str, object],
        *,
        operation_id: UUID | None = None,
    ) -> dict[str, object]:
        """Вызывает обнаруженный инструмент с явным стабильным ключом для Create."""

        if self._tools is None:
            await self.list_tools()
        if self._tools is None or name not in self._tools:
            raise ClientError("input", "tool_unavailable")
        is_create = name.startswith("create_")
        if is_create and (not isinstance(operation_id, UUID) or not operation_id.int):
            raise ClientError("input", "operation_id_required")
        if not is_create and operation_id is not None:
            raise ClientError("input", "unexpected_operation_id")
        meta: types.RequestParamsMeta | None = None
        if is_create:
            meta = {OPERATION_META_KEY: str(operation_id)}
        with _safe_errors():
            async with timeout(REQUEST_TIMEOUT):
                result = await self._client.call_tool(name, dict(arguments), meta=meta)
        data = result.structured_content
        if result.is_error:
            code = data.get("code") if isinstance(data, dict) else None
            safe_code = (
                code
                if isinstance(code, str) and code in _TOOL_ERROR_CODES
                else "tool_error"
            )
            raise ClientError("tool", safe_code)
        if not isinstance(data, dict):
            raise ClientError("protocol", "invalid_tool_result")
        return data


@asynccontextmanager
async def open_local_client(
    settings: MCPSettings, database: DatabaseSettings
) -> AsyncGenerator[LocalClient]:
    """Запускает фиксированный stdio-процесс и закрывает сессию при выходе."""

    for name in _SDK_LOGGERS:
        logging.getLogger(name).addFilter(_sdk_log_allowed)
    token = _QUIET_SDK.set(True)
    resources = AsyncExitStack()
    try:
        with _safe_errors("connection_failed"):
            stderr = resources.enter_context(open(devnull, "w", encoding="utf-8"))
            transport = stdio_client(
                _server_parameters(settings, database), errlog=stderr
            )
            client = Client(transport, read_timeout_seconds=REQUEST_TIMEOUT)
            async with timeout(REQUEST_TIMEOUT):
                await resources.enter_async_context(client)
        yield LocalClient(client)
    finally:
        try:
            with _safe_errors("connection_failed"):
                await resources.aclose()
        finally:
            _QUIET_SDK.reset(token)
