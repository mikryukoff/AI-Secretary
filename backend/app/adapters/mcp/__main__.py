import asyncio
import logging
import sys
from typing import TextIO

from anyio import AsyncFile, to_thread
from mcp.server.stdio import stdio_server

from backend.app.adapters.mcp.server import CALL_TIMEOUT, build_server
from backend.app.application.owners import OwnerService
from backend.app.config.config import load_database_settings, load_mcp_settings
from backend.app.infrastructure.db.database import Database, build_database_url
from backend.app.infrastructure.system_clock import SystemClock
from backend.app.shared.logging_config import get_logger, setup_logger

MAX_INPUT_BYTES = 128 * 1024
_log = get_logger(__name__)


class BoundedStdin(AsyncFile[str]):
    """Передаёт SDK целые UTF-8 сообщения с проверкой размера до разбора JSON."""

    def __init__(self, stream: TextIO) -> None:
        """Читает сырые байты, включая многооктетные символы и границу строки."""

        super().__init__(stream)
        self._input = stream.buffer
        self.rejected = False

    async def readline(self) -> str:
        """Закрывает соединение при слишком большом или повреждённом кадре."""

        frame = await to_thread.run_sync(
            self._input.readline, MAX_INPUT_BYTES + 1, abandon_on_cancel=True
        )
        if not frame:
            return ""
        if len(frame) <= MAX_INPUT_BYTES and frame.endswith(b"\n"):
            try:
                return frame.decode("utf-8")
            except UnicodeDecodeError:
                pass
        self.rejected = True
        return ""


async def _run() -> int:
    """Проверяет конфигурацию, обслуживает stdio и закрывает пул PostgreSQL."""

    settings = load_mcp_settings()
    database = Database(build_database_url(load_database_settings()), timeout=5)
    stdin = BoundedStdin(sys.stdin)
    try:
        server = build_server(settings, database.session_factory, SystemClock())
        async with asyncio.timeout(CALL_TIMEOUT):
            await OwnerService(database.session_factory).get_or_create(
                settings.owner.id, timezone=settings.owner.timezone
            )
        async with stdio_server(stdin=stdin) as (read_stream, write_stream):
            await server.run(
                read_stream, write_stream, server.create_initialization_options()
            )
    finally:
        await database.engine.dispose()
    if stdin.rejected:
        _log.bind(error_code="mcp_input_frame_rejected").warning(
            "MCP input frame rejected"
        )
        return 1
    return 0


def main() -> int:
    """Пишет в stderr только технические события без данных запроса и секретов."""

    setup_logger()
    logging.disable(logging.CRITICAL)
    try:
        return asyncio.run(_run())
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        _log.bind(
            error_code="mcp_runtime_failed", error_type=type(error).__name__
        ).error("MCP stdio stopped")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
