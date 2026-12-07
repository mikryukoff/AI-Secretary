from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from sqlalchemy import URL

from backend.app.api.exception_handlers import (
    register_exception_handlers,
    unhandled_exception_handler,
)
from backend.app.api.routers.health import router as health_router
from backend.app.api.routers.records import router as records_router
from backend.app.application.readiness import ReadinessService
from backend.app.config.config import load_database_settings, load_owner_settings
from backend.app.infrastructure.db.database import Database, build_database_url
from backend.app.shared.logging_config import get_logger, setup_logger
from backend.app.shared.request_log_context import request_id_var

log = get_logger(__name__)


def create_app(database_url: URL | None = None) -> FastAPI:
    """Собирает FastAPI-приложение с предметным API и проверками состояния.

    Переданный URL позволяет подключить приложение к отдельной тестовой БД.
    По умолчанию параметры подключения читаются при запуске приложения.
    """

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncGenerator[None]:
        """Загружает настройки доступа, создаёт пул БД и закрывает его при остановке."""

        setup_logger()
        application.state.owner_settings = load_owner_settings()
        url = database_url or build_database_url(load_database_settings())
        database = Database(url)
        application.state.sessions = database.session_factory
        application.state.readiness = ReadinessService(database.has_vector_extension)
        try:
            log.info("app.started")
            yield
        finally:
            await database.engine.dispose()
            log.info("app.stopped")

    application = FastAPI(title="AI-Secretary", lifespan=lifespan)
    register_exception_handlers(application)
    application.include_router(health_router)
    application.include_router(records_router)

    @application.middleware("http")
    async def log_request(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Связывает ответ и логи через ID запроса и измеряет время обработки."""

        request_id = uuid4().hex
        request.state.request_id = request_id
        token = request_id_var.set(request_id)
        started = perf_counter()
        try:
            try:
                response = await call_next(request)
            except Exception as exc:
                response = await unhandled_exception_handler(request, exc)
            response.headers["X-Request-ID"] = request_id
            log.bind(
                method=request.method,
                route=getattr(request.scope.get("route"), "path", None),
                status_code=response.status_code,
                duration_ms=round((perf_counter() - started) * 1000, 2),
            ).info("http.request")
            return response
        finally:
            request_id_var.reset(token)

    return application


app = create_app()
