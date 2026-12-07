import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from json import dumps
from uuid import UUID, uuid4

from mcp import types
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel import Server
from mcp.shared.exceptions import MCPError
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.adapters.mcp import schemas
from backend.app.application.mcp_operations import MCPCreateKey
from backend.app.application.memory import IdeaService, NoteService, PlanService
from backend.app.application.tasks import TaskService
from backend.app.config.config import MCPSettings
from backend.app.domain._record import OwnedRecord
from backend.app.domain.clock import Clock
from backend.app.shared.exceptions import ApplicationError
from backend.app.shared.logging_config import get_logger
from backend.app.shared.mcp_protocol import OPERATION_META_KEY

MAX_RESULT_BYTES = 256 * 1024
MAX_ACTIVE_CALLS = 4
CALL_TIMEOUT = 10

_log = get_logger(__name__)
_messages = {
    "invalid_input": "Invalid tool arguments",
    "record_not_found": "Record not found",
    "record_conflict": "Record conflicts with stored data",
    "idempotency_conflict": "Operation ID already used for another request",
    "server_busy": "Too many active tool calls",
    "timeout": "Tool deadline exceeded",
    "internal_error": "Tool could not complete",
    "response_too_large": "Tool result exceeds the size limit",
}


@dataclass(frozen=True, slots=True)
class _Tool:
    """Закрытая запись реестра с входом, выходом и прикладным сценарием."""

    description: str
    arguments: type[schemas.Arguments]
    output: type[BaseModel]
    invoke: Callable[..., Awaitable[BaseModel]]
    create: bool = False

    def definition(self, name: str) -> types.Tool:
        """Объявляет схемы, используемые для фактической проверки."""

        return types.Tool(
            name=name,
            description=self.description,
            input_schema=self.arguments.model_json_schema(),
            output_schema={
                "type": "object",
                **self.output.model_json_schema(mode="serialization"),
            },
            annotations=types.ToolAnnotations(
                read_only_hint=not self.create, open_world_hint=False
            ),
        )


def _create_tool(
    description: str,
    arguments: type[schemas.Arguments],
    create: Callable[..., Awaitable[OwnedRecord]],
) -> _Tool:
    """Привязывает Create к прикладному сценарию и возвращает только UUID."""

    async def invoke(owner: UUID, **kwargs: object) -> schemas.Created:
        """Выполняет прикладной Create, который возвращается после commit."""

        record = await create(owner, **kwargs)
        return schemas.Created(id=record.id)

    return _Tool(description, arguments, schemas.Created, invoke, create=True)


def _list_tool[Item: schemas.Record](
    description: str,
    arguments: type[schemas.ListArguments],
    item: type[Item],
    fetch: Callable[..., Awaitable[Sequence[OwnedRecord]]],
) -> _Tool:
    """Объявляет список или поиск с выборкой одной дополнительной записи."""

    page = schemas.Page[item]

    async def invoke(owner: UUID, *, limit: int, **kwargs: object) -> schemas.Page:
        """Проецирует разрешённые поля и вычисляет признак усечения."""

        records = await fetch(owner, limit=limit + 1, **kwargs)
        return page(
            items=[item.model_validate(record) for record in records[:limit]],
            has_more=len(records) > limit,
        )

    return _Tool(description, arguments, page, invoke)


def _tool_registry(
    sessions: async_sessionmaker[AsyncSession], clock: Clock
) -> dict[str, _Tool]:
    """Явно привязывает разрешённые MCP-инструменты к прикладным сервисам."""

    tasks = TaskService(sessions, clock)
    ideas = IdeaService(sessions, clock)
    notes = NoteService(sessions, clock)
    plans = PlanService(sessions, clock)
    memory = {
        "idea": (ideas.get, schemas.IdeaRecord),
        "note": (notes.get, schemas.NoteRecord),
        "plan": (plans.get, schemas.PlanRecord),
    }

    async def get_task(owner: UUID, *, task_id: UUID) -> schemas.TaskRecord:
        """Читает задачу в области владельца."""

        return schemas.TaskRecord.model_validate(await tasks.get(owner, task_id))

    async def get_memory(
        owner: UUID, *, record_type: schemas.RecordType, record_id: UUID
    ) -> schemas.MemoryRecord:
        """Читает запись одного из трёх разрешённых типов."""

        get_record, projection = memory[record_type]
        record = await get_record(owner, record_id)
        return schemas.MemoryRecord(projection.model_validate(record))

    return {
        "create_task": _create_tool("Create a task", schemas.TaskCreate, tasks.create),
        "create_idea": _create_tool("Create an idea", schemas.IdeaCreate, ideas.create),
        "create_note": _create_tool("Create a note", schemas.NoteCreate, notes.create),
        "create_plan": _create_tool("Create a plan", schemas.PlanCreate, plans.create),
        "get_task": _Tool("Get a task", schemas.TaskGet, schemas.TaskRecord, get_task),
        "get_memory": _Tool(
            "Get a memory record", schemas.MemoryGet, schemas.MemoryRecord, get_memory
        ),
        "list_tasks": _list_tool(
            "List tasks", schemas.TaskList, schemas.TaskRecord, tasks.list
        ),
        "search_tasks": _list_tool(
            "Search tasks", schemas.TaskSearch, schemas.TaskRecord, tasks.search
        ),
        "list_ideas": _list_tool(
            "List ideas", schemas.ListArguments, schemas.IdeaRecord, ideas.list
        ),
        "list_notes": _list_tool(
            "List notes", schemas.ListArguments, schemas.NoteRecord, notes.list
        ),
        "list_plans": _list_tool(
            "List plans", schemas.ListArguments, schemas.PlanRecord, plans.list
        ),
    }


def _operation_key(
    params: types.CallToolRequestParams, arguments: schemas.Arguments
) -> MCPCreateKey:
    """Читает UUID идемпотентности из выделенного поля метаданных."""

    raw_id = (params.meta or {}).get(OPERATION_META_KEY)
    if not isinstance(raw_id, str):
        raise ValueError("Create needs an operation ID")
    operation_id = UUID(raw_id)
    if not operation_id.int:
        raise ValueError("Operation ID must be non-nil")
    return MCPCreateKey.from_arguments(
        operation_id, params.name, arguments.model_dump(mode="json")
    )


def _result(data: dict[str, object], *, is_error: bool = False) -> types.CallToolResult:
    """Возвращает структурированные данные и JSON для клиентов с текстовой выдачей."""

    return types.CallToolResult(
        structured_content=data,
        content=[
            types.TextContent(
                type="text", text=dumps(data, ensure_ascii=False, separators=(",", ":"))
            )
        ],
        is_error=is_error,
    )


def _error(code: str, correlation_id: UUID) -> types.CallToolResult:
    """Возвращает только фиксированное сообщение и серверный идентификатор сбоя."""

    code = code if code in _messages else "internal_error"
    return _result(
        {
            "code": code,
            "message": _messages[code],
            "correlation_id": str(correlation_id),
        },
        is_error=True,
    )


def _wire_size(result: types.CallToolResult) -> int:
    """Возвращает размер результата MCP в UTF-8."""

    return len(result.model_dump_json(by_alias=True).encode("utf-8"))


def _text_fits_budget(record: BaseModel, budget: int) -> bool:
    """Отбрасывает заведомо большие поля до копирования и кодирования."""

    # Текст передаётся дважды: в structuredContent и в совместимом content.
    remaining = budget // 2
    for _, value in record:
        if not isinstance(value, (str, tuple)):
            continue
        for text in (value,) if isinstance(value, str) else value:
            # Проверка длины ограничивает также объём временной UTF-8 строки.
            if len(text) + 2 > remaining:
                return False
            size = len(text) if text.isascii() else len(text.encode("utf-8"))
            remaining -= size + 2  # Кавычки вокруг JSON-строки.
            if remaining < 0:
                return False
    return True


def _bounded_page(page: schemas.Page) -> types.CallToolResult | None:
    """Измеряет по одному элементу и кодирует только помещающийся префикс."""

    items: list[dict[str, object]] = []
    base_size = _wire_size(_result({"items": [], "has_more": True}))
    completion_size = (
        0
        if page.has_more
        else _wire_size(_result({"items": [], "has_more": False})) - base_size
    )
    remaining = MAX_RESULT_BYTES - base_size
    for index, record in enumerate(page.items, start=1):
        # Запятая между элементами появляется в каждом из двух представлений.
        separator_size = 2 if items else 0
        if not _text_fits_budget(record, remaining - separator_size):
            break
        item = record.model_dump(mode="json")
        candidate = _result({"items": [item], "has_more": True})
        item_size = _wire_size(candidate) - base_size + separator_size
        # Полный список может потребовать больше байтов для has_more=false.
        marker_size = completion_size if index == len(page.items) else 0
        if item_size + marker_size > remaining:
            break
        remaining -= item_size
        items.append(item)
    if page.items and not items:
        return None
    return _result(
        {"items": items, "has_more": page.has_more or len(items) < len(page.items)}
    )


def _limited_result(output: BaseModel, correlation_id: UUID) -> types.CallToolResult:
    """Ограничивает сериализацию и проверяет итоговый размер перед отправкой."""

    if isinstance(output, schemas.Page):
        result = _bounded_page(output)
    else:
        record = output.root if isinstance(output, schemas.MemoryRecord) else output
        result = (
            _result(record.model_dump(mode="json"))
            if _text_fits_budget(record, MAX_RESULT_BYTES)
            else None
        )
    if result is not None and _wire_size(result) <= MAX_RESULT_BYTES:
        return result
    return _error("response_too_large", correlation_id)


def build_server(
    settings: MCPSettings, sessions: async_sessionmaker[AsyncSession], clock: Clock
) -> Server:
    """Собирает процесс со статической областью владельца и закрытым реестром."""

    registry = _tool_registry(sessions, clock)
    if settings.disabled_tools - registry.keys():
        raise ValueError("MCP_DISABLED_TOOLS contains an unknown tool")
    available = {
        name: tool
        for name, tool in registry.items()
        if name not in settings.disabled_tools
    }
    definitions = [tool.definition(name) for name, tool in available.items()]
    slots = asyncio.Semaphore(MAX_ACTIVE_CALLS)
    owner = settings.owner.id

    async def list_tools(
        context: ServerRequestContext, params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        """Сообщает клиенту схемы включённых инструментов."""

        return types.ListToolsResult(tools=definitions)

    async def call_tool(
        context: ServerRequestContext, params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        """Проверяет вызов перед доступом к application и ограничивает выполнение."""

        correlation_id = uuid4()
        tool = available.get(params.name)
        if tool is None:
            raise MCPError(
                types.INVALID_PARAMS,
                "Tool is unavailable",
                {"code": "tool_unavailable", "correlation_id": str(correlation_id)},
            )
        if slots.locked():
            return _error("server_busy", correlation_id)
        async with slots:
            try:
                arguments = tool.arguments.model_validate_json(
                    dumps(params.arguments or {})
                )
                values = arguments.model_dump()
                if tool.create:
                    values["creation_operation_id"] = _operation_key(params, arguments)
            except ValueError:
                return _error("invalid_input", correlation_id)
            try:
                async with asyncio.timeout(CALL_TIMEOUT):
                    output = await tool.invoke(owner, **values)
                    return _limited_result(output, correlation_id)
            except ApplicationError as error:
                return _error(error.error_code, correlation_id)
            except TimeoutError:
                return _error("timeout", correlation_id)
            except Exception as error:
                _log.bind(
                    correlation_id=str(correlation_id), error_type=type(error).__name__
                ).error("MCP tool failed")
                return _error("internal_error", correlation_id)

    return Server("AI-Secretary", on_list_tools=list_tools, on_call_tool=call_tool)
