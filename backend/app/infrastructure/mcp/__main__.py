import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from typing import Never
from uuid import UUID

from backend.app.config.config import load_database_settings, load_mcp_settings
from backend.app.infrastructure.mcp.client import ClientError, open_local_client
from backend.app.shared.logging_config import get_logger, setup_logger

_log = get_logger(__name__)


class _Parser(argparse.ArgumentParser):
    """Отклоняет неверные аргументы без вывода их значений."""

    def error(self, message: str) -> Never:
        """Возвращает фиксированную ошибку вместо диагностики argparse."""

        raise ClientError("input", "invalid_arguments")


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    """Принимает только discovery или явный вызов инструмента."""

    parser = _Parser(description="AI-Secretary local MCP client")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("list", help="List available tools and their schemas")
    call = commands.add_parser("call", help="Call one discovered tool")
    call.add_argument("tool")
    call.add_argument("arguments", help="JSON object")
    call.add_argument("--operation-id", type=UUID)
    options = parser.parse_args(argv)
    if options.action == "call":
        try:
            options.arguments = json.loads(options.arguments)
        except (ValueError, RecursionError):
            raise ClientError("input", "invalid_arguments") from None
        if not isinstance(options.arguments, dict):
            raise ClientError("input", "invalid_arguments")
    return options


async def _run(options: argparse.Namespace) -> dict[str, object]:
    """Получает схемы или результат вызова через локальный MCP."""

    try:
        settings = load_mcp_settings()
        database = load_database_settings()
    except ValueError:
        raise ClientError("configuration", "invalid_configuration") from None
    async with open_local_client(settings, database) as client:
        if options.action == "list":
            return {
                "tools": [
                    tool.model_dump(mode="json", by_alias=True, exclude_none=True)
                    for tool in await client.list_tools()
                ]
            }
        return await client.call_tool(
            options.tool, options.arguments, operation_id=options.operation_id
        )


def main(argv: Sequence[str] | None = None) -> int:
    """Отдаёт JSON-результат в stdout и безопасные события ошибок в stderr."""

    setup_logger()
    try:
        output = asyncio.run(_run(_parse(argv)))
    except KeyboardInterrupt:
        return 130
    except ClientError as error:
        _log.bind(category=error.category, error_code=error.code).error(
            "MCP client request failed"
        )
        return 1
    sys.stdout.write(
        json.dumps(output, ensure_ascii=True, separators=(",", ":")) + "\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
