from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.application.memory import IdeaService, NoteService, PlanService
from backend.app.application.owners import OwnerService
from backend.app.application.readiness import ReadinessService
from backend.app.application.tasks import TaskService
from backend.app.config.config import OwnerSettings
from backend.app.infrastructure.system_clock import SystemClock
from backend.app.security.owner import require_owner_access

_clock = SystemClock()


def _sessions(request: Request) -> async_sessionmaker[AsyncSession]:
    """Возвращает фабрику сессий запущенного приложения."""

    return cast(async_sessionmaker[AsyncSession], request.app.state.sessions)


async def get_readiness(request: Request) -> ReadinessService:
    """Возвращает сервис готовности из состояния запущенного приложения."""

    return cast(ReadinessService, request.app.state.readiness)


ReadinessDep = Annotated[ReadinessService, Depends(get_readiness)]


async def get_owner_id(
    request: Request, settings: Annotated[OwnerSettings, Depends(require_owner_access)]
) -> UUID:
    """Инициализирует профиль аутентифицированного владельца и возвращает его UUID."""

    owner = await OwnerService(_sessions(request)).get_or_create(
        settings.id, timezone=settings.timezone
    )
    return owner.id


async def get_tasks(request: Request) -> TaskService:
    """Собирает прикладной сервис задач с общей фабрикой сессий и часами."""

    return TaskService(_sessions(request), _clock)


async def get_ideas(request: Request) -> IdeaService:
    """Собирает прикладной сервис идей для HTTP-запроса."""

    return IdeaService(_sessions(request), _clock)


async def get_notes(request: Request) -> NoteService:
    """Собирает прикладной сервис заметок для HTTP-запроса."""

    return NoteService(_sessions(request), _clock)


async def get_plans(request: Request) -> PlanService:
    """Собирает прикладной сервис планов для HTTP-запроса."""

    return PlanService(_sessions(request), _clock)


OwnerIdDep = Annotated[UUID, Depends(get_owner_id)]
TasksDep = Annotated[TaskService, Depends(get_tasks)]
IdeasDep = Annotated[IdeaService, Depends(get_ideas)]
NotesDep = Annotated[NoteService, Depends(get_notes)]
PlansDep = Annotated[PlanService, Depends(get_plans)]
