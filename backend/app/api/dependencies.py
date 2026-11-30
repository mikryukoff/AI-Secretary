from typing import Annotated, cast

from fastapi import Depends, Request

from backend.app.application.readiness import ReadinessService


async def get_readiness(request: Request) -> ReadinessService:
    """Возвращает сервис готовности из состояния запущенного приложения."""

    return cast(ReadinessService, request.app.state.readiness)


ReadinessDep = Annotated[ReadinessService, Depends(get_readiness)]
