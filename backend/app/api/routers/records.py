from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query

from backend.app.api.dependencies import (
    IdeasDep,
    NotesDep,
    OwnerIdDep,
    PlansDep,
    TasksDep,
)
from backend.app.api.schemas.error_response import ErrorResponse
from backend.app.api.schemas.records import (
    IdeaCreate,
    IdeaResponse,
    NoteCreate,
    NoteResponse,
    PlanCreate,
    PlanResponse,
    TaskCreate,
    TaskResponse,
)
from backend.app.application._records import MAX_LIST_LIMIT
from backend.app.domain.memory import Idea, Note, Plan
from backend.app.domain.task import Task, TaskStatus

router = APIRouter(
    tags=["Records"],
    responses={code: {"model": ErrorResponse} for code in (401, 422, 500, 503)},
)
LimitQuery = Annotated[int | None, Query(ge=0, le=MAX_LIST_LIMIT)]
_create_errors: dict[int | str, dict[str, Any]] = {409: {"model": ErrorResponse}}


@router.post(
    "/tasks",
    response_model=TaskResponse,
    status_code=201,
    responses={**_create_errors, 404: {"model": ErrorResponse}},
)
async def create_task(payload: TaskCreate, owner: OwnerIdDep, tasks: TasksDep) -> Task:
    """Создаёт задачу владельца и возвращает сохранённую запись."""

    return await tasks.create(
        owner,
        creation_operation_id=payload.creation_operation_id,
        title=payload.title,
        description=payload.description,
        priority=payload.priority,
        due_date=payload.due_date,
        due_at=payload.due_at,
        plan_id=payload.plan_id,
    )


@router.get("/tasks", response_model=list[TaskResponse])
async def list_tasks(
    owner: OwnerIdDep,
    tasks: TasksDep,
    limit: LimitQuery = None,
    status: TaskStatus | None = None,
    query: str | None = None,
) -> list[Task]:
    """Перечисляет задачи владельца или ищет их по буквальной подстроке."""

    if query is not None:
        return await tasks.search(owner, query, status=status, limit=limit)
    return await tasks.list(owner, status=status, limit=limit)


@router.get(
    "/tasks/{task_id}",
    response_model=TaskResponse,
    responses={404: {"model": ErrorResponse}},
)
async def get_task(task_id: UUID, owner: OwnerIdDep, tasks: TasksDep) -> Task:
    """Читает задачу по UUID в области аутентифицированного владельца."""

    return await tasks.get(owner, task_id)


@router.post(
    "/ideas", response_model=IdeaResponse, status_code=201, responses=_create_errors
)
async def create_idea(payload: IdeaCreate, owner: OwnerIdDep, ideas: IdeasDep) -> Idea:
    """Создаёт идею владельца и возвращает сохранённые поля."""

    return await ideas.create(
        owner,
        creation_operation_id=payload.creation_operation_id,
        title=payload.title,
        content=payload.content,
        tags=payload.tags,
    )


@router.get("/ideas", response_model=list[IdeaResponse])
async def list_ideas(
    owner: OwnerIdDep, ideas: IdeasDep, limit: LimitQuery = None
) -> list[Idea]:
    """Возвращает недавние идеи владельца с заданным лимитом."""

    return await ideas.list(owner, limit=limit)


@router.post(
    "/notes", response_model=NoteResponse, status_code=201, responses=_create_errors
)
async def create_note(payload: NoteCreate, owner: OwnerIdDep, notes: NotesDep) -> Note:
    """Создаёт заметку владельца с необязательным заголовком."""

    return await notes.create(
        owner,
        creation_operation_id=payload.creation_operation_id,
        title=payload.title,
        content=payload.content,
        tags=payload.tags,
    )


@router.get("/notes", response_model=list[NoteResponse])
async def list_notes(
    owner: OwnerIdDep, notes: NotesDep, limit: LimitQuery = None
) -> list[Note]:
    """Возвращает недавние заметки владельца с заданным лимитом."""

    return await notes.list(owner, limit=limit)


@router.post(
    "/plans", response_model=PlanResponse, status_code=201, responses=_create_errors
)
async def create_plan(payload: PlanCreate, owner: OwnerIdDep, plans: PlansDep) -> Plan:
    """Создаёт черновик плана и возвращает сохранённую запись."""

    return await plans.create(
        owner,
        creation_operation_id=payload.creation_operation_id,
        title=payload.title,
        description=payload.description,
        target_date=payload.target_date,
    )


@router.get("/plans", response_model=list[PlanResponse])
async def list_plans(
    owner: OwnerIdDep, plans: PlansDep, limit: LimitQuery = None
) -> list[Plan]:
    """Возвращает недавние планы владельца с заданным лимитом."""

    return await plans.list(owner, limit=limit)
