from fastapi import APIRouter

from backend.app.api.dependencies import ReadinessDep
from backend.app.api.schemas.error_response import ErrorResponse
from backend.app.api.schemas.health import HealthResponse

router = APIRouter(tags=["Health"])


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    """Подтверждает доступность приложения независимо от состояния БД."""

    return HealthResponse(status="ok")


@router.get("/ready", responses={503: {"model": ErrorResponse}})
async def ready(readiness: ReadinessDep) -> HealthResponse:
    """Подтверждает готовность PostgreSQL и наличие расширения vector."""

    await readiness.check()
    return HealthResponse(status="ok")
