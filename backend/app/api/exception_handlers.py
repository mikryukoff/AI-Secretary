from collections.abc import Mapping
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from backend.app.api.schemas.error_response import ErrorResponse
from backend.app.shared.exceptions import ApplicationError
from backend.app.shared.logging_config import get_logger

log = get_logger(__name__)
_HTTP_ERROR_CODES = {401: "unauthorized", 404: "not_found"}


def _error_response(
    request: Request,
    *,
    error: str,
    status_code: int,
    message: str,
    details: dict[str, object] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """Собирает единый JSON-ответ об ошибке с идентификатором запроса."""

    payload = ErrorResponse(
        error=error,
        status_code=status_code,
        message=message,
        details=details or {},
        request_id=getattr(request.state, "request_id", "N/A"),
    )
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json"),
        headers=headers,
    )


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Логирует тип неожиданной ошибки и возвращает безопасный ответ 500."""

    log.bind(error_code="internal_server_error", error_type=type(exc).__name__).error(
        "http.unexpected_error"
    )
    return _error_response(
        request,
        error="internal_server_error",
        status_code=500,
        message="Internal server error",
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Подключает обработчики прикладных, HTTP- и валидационных ошибок."""

    @app.exception_handler(ApplicationError)
    async def application_error_handler(
        request: Request, exc: ApplicationError
    ) -> JSONResponse:
        """Переносит код, статус и публичные детали прикладной ошибки в ответ."""

        log.bind(error_code=exc.error_code, status_code=exc.status_code).info(
            "http.application_error"
        )
        return _error_response(
            request,
            error=exc.error_code,
            status_code=exc.status_code,
            message=exc.message,
            details=exc.details,
        )

    @app.exception_handler(HTTPException)
    async def http_error_handler(request: Request, exc: HTTPException) -> JSONResponse:
        """Преобразует HTTP-ошибку в общий формат и сохраняет её заголовки."""

        error = _HTTP_ERROR_CODES.get(exc.status_code, "http_error")
        message = (
            HTTPStatus(exc.status_code).phrase
            if exc.status_code in HTTPStatus
            else "HTTP request failed"
        )
        return _error_response(
            request,
            error=error,
            status_code=exc.status_code,
            message=message,
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        """Возвращает коды ошибок валидации без исходных значений запроса."""

        return _error_response(
            request,
            error="request_validation_error",
            status_code=422,
            message="Request validation failed",
            details={"errors": [{"type": error["type"]} for error in exc.errors()]},
        )
