from secrets import compare_digest
from typing import Annotated, cast

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.app.config.config import OwnerSettings

_bearer = HTTPBearer(scheme_name="OwnerBearer", auto_error=False)


async def require_owner_access(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> OwnerSettings:
    """Возвращает серверные настройки владельца после проверки Bearer-токена."""

    settings = cast(OwnerSettings | None, request.app.state.owner_settings)
    if settings is None:
        raise HTTPException(status_code=503)
    if credentials is None or not compare_digest(
        credentials.credentials.encode(), settings.token.encode()
    ):
        raise HTTPException(status_code=401, headers={"WWW-Authenticate": "Bearer"})
    return settings
