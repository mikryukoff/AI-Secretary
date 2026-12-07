from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Any, cast
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from backend.app.domain.memory import Idea, IdeaStatus, Note, Plan, PlanStatus
from backend.app.domain.task import Task, TaskPriority, TaskStatus
from backend.app.domain.user import User

CREATED = datetime(2026, 3, 1, tzinfo=UTC)
UPDATED = CREATED + timedelta(hours=1)


@dataclass(frozen=True)
class FixedClock:
    """Возвращает заданный момент для воспроизводимых доменных тестов."""

    instant: datetime

    def now(self) -> datetime:
        """Возвращает момент, заданный тестом."""

        return self.instant


@pytest.fixture
def owner() -> User:
    """Создаёт тестового владельца в часовом поясе Екатеринбурга."""

    return User(id=uuid4(), timezone=ZoneInfo("Asia/Yekaterinburg"))


@pytest.fixture
def record(owner: User) -> dict[str, Any]:
    """Предоставляет общие поля тестовой предметной записи."""

    return {
        "id": uuid4(),
        "user_id": owner.id,
        "creation_operation_id": uuid4(),
        "created_at": CREATED,
        "updated_at": UPDATED,
    }


@pytest.fixture
def task(record: dict[str, Any]) -> Task:
    """Создаёт активную тестовую задачу без дедлайна."""

    return Task(**record, title="Read the plan")


def test_owner_defaults_and_local_briefing_time(owner: User) -> None:
    """Проверяет настройки владельца, локальное время брифинга и Telegram ID."""

    assert owner.telegram_user_id is None
    assert owner.briefing_time == time(9)
    assert owner.briefing_enabled
    assert owner.timezone.key == "Asia/Yekaterinburg"
    with pytest.raises(ValueError, match="briefing_time"):
        replace(owner, briefing_time=time(9, tzinfo=UTC))
    with pytest.raises(ValueError, match="telegram_user_id"):
        replace(owner, telegram_user_id=0)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", "not-a-uuid"),
        ("user_id", None),
        ("creation_operation_id", "not-a-uuid"),
        ("version", 0),
        ("version", True),
        ("created_at", CREATED.replace(tzinfo=None)),
        ("updated_at", CREATED - timedelta(seconds=1)),
    ],
)
def test_record_rejects_invalid_metadata(task: Task, field: str, value: object) -> None:
    """Проверяет отказ при неверных UUID, версиях и временных метках."""

    with pytest.raises(ValueError, match=field):
        replace(task, **{field: value})


def test_memory_records_have_typed_initial_states(record: dict[str, Any]) -> None:
    """Проверяет начальные значения и идентификатор создания записей."""

    idea = Idea(**record, title="A title", content="An idea", tags=("work",))
    note = Note(**record, content="An untitled note")
    plan = Plan(**record, title="A plan", target_date=date(2026, 3, 15))

    assert idea.status is IdeaStatus.NEW
    assert idea.tags == ("work",)
    assert note.title is None
    assert plan.status is PlanStatus.DRAFT
    assert plan.target_date == date(2026, 3, 15)
    assert all(item.version == 1 for item in (idea, note, plan))
    assert all(
        item.creation_operation_id == record["creation_operation_id"]
        for item in (idea, note, plan)
    )


def test_memory_rejects_empty_text_and_datetime_target_date(
    record: dict[str, Any],
) -> None:
    """Проверяет требования к тексту и календарной дате записей."""

    with pytest.raises(ValueError, match="title"):
        Idea(**record, title=" ", content="An idea")
    with pytest.raises(ValueError, match="content"):
        Note(**record, content="\n")
    with pytest.raises(ValueError, match="target_date"):
        Plan(**record, title="A plan", target_date=CREATED)


def test_memory_record_rejects_mutable_or_blank_tags(record: dict[str, Any]) -> None:
    """Проверяет отказ для списка тегов и пустого элемента кортежа."""

    with pytest.raises(ValueError, match="tags"):
        Note(**record, content="Some text", tags=cast(tuple[str, ...], ["tag"]))
    with pytest.raises(ValueError, match="tag"):
        Note(**record, content="Some text", tags=(" ",))


def test_task_validates_plan_identity_and_owner(
    record: dict[str, Any], task: Task
) -> None:
    """Проверяет, что задача связана с нужным планом того же владельца."""

    plan_fields = record.copy()
    plan_fields["id"] = uuid4()
    plan = Plan(**plan_fields, title="A plan")
    linked = replace(task, plan_id=plan.id)

    linked.validate_plan(plan)
    with pytest.raises(ValueError, match="owner"):
        linked.validate_plan(replace(plan, user_id=uuid4()))
    with pytest.raises(ValueError, match="plan_id"):
        linked.validate_plan(replace(plan, id=uuid4()))


def test_task_defaults(task: Task) -> None:
    """Проверяет исходный статус, приоритет и отсутствие дедлайна."""

    assert task.status is TaskStatus.PENDING
    assert task.priority is TaskPriority.NORMAL
    assert task.due_at is None
    assert task.due_date is None


def test_task_deadlines_are_exclusive_and_date_only_is_strict(task: Task) -> None:
    """Проверяет строгие типы поля дедлайна и запрет одновременных сроков."""

    with pytest.raises(ValueError, match="due_date.*due_at"):
        replace(task, due_date=CREATED.date(), due_at=UPDATED)
    with pytest.raises(ValueError, match="due_date"):
        replace(task, due_date=CREATED)
    with pytest.raises(ValueError, match="due_at"):
        replace(task, due_at=UPDATED.replace(tzinfo=None))


def test_absolute_timestamps_are_normalized_to_utc(task: Task) -> None:
    """Проверяет нормализацию времени записи и дедлайна в UTC."""

    offset = timezone(timedelta(hours=5))
    task = replace(
        task,
        created_at=CREATED.astimezone(offset),
        updated_at=UPDATED.astimezone(offset),
        due_at=UPDATED.astimezone(offset),
    )

    assert task.created_at.tzinfo is UTC
    assert task.created_at == CREATED
    assert task.updated_at.tzinfo is UTC
    assert task.updated_at == UPDATED
    assert task.due_at is not None and task.due_at.tzinfo is UTC
    assert task.due_at == UPDATED


@pytest.mark.parametrize(
    ("at", "expected"),
    [
        (datetime(2026, 3, 3, 18, 59, 59, tzinfo=UTC), False),
        (datetime(2026, 3, 3, 19, tzinfo=UTC), True),
    ],
)
def test_date_only_deadline_uses_owners_midnight(
    task: Task, owner: User, at: datetime, expected: bool
) -> None:
    """Проверяет границу календарного срока по полуночи владельца."""

    task = replace(task, due_date=date(2026, 3, 3))
    assert task.is_overdue(owner=owner, clock=FixedClock(at)) is expected


def test_date_only_deadline_handles_short_day_at_dst_start(
    task: Task, owner: User
) -> None:
    """Проверяет локальную полночь в день перехода на летнее время."""

    owner = replace(owner, timezone=ZoneInfo("America/New_York"))
    task = replace(task, due_date=date(2026, 3, 8))
    next_midnight = datetime(2026, 3, 9, 4, tzinfo=UTC)

    assert not task.is_overdue(
        owner=owner, clock=FixedClock(next_midnight - timedelta(seconds=1))
    )
    assert task.is_overdue(owner=owner, clock=FixedClock(next_midnight))


def test_absolute_deadline_is_due_at_the_exact_instant(task: Task, owner: User) -> None:
    """Проверяет границу просрочки для дедлайна с точным временем."""

    deadline = UPDATED + timedelta(hours=2)
    task = replace(task, due_at=deadline)

    assert not task.is_overdue(
        owner=owner, clock=FixedClock(deadline - timedelta(microseconds=1))
    )
    assert task.is_overdue(owner=owner, clock=FixedClock(deadline))


def test_terminal_and_unscheduled_tasks_never_become_overdue(
    task: Task, owner: User
) -> None:
    """Проверяет отсутствие просрочки у закрытых задач и задач без срока."""

    later = FixedClock(UPDATED + timedelta(days=2))

    assert not task.is_overdue(owner=owner, clock=later)
    scheduled = replace(task, due_at=UPDATED)
    for status in (TaskStatus.DONE, TaskStatus.CANCELLED):
        terminal = scheduled.transition_to(status, clock=later)
        assert not terminal.is_overdue(owner=owner, clock=later)


def test_deadline_check_requires_the_task_owner(task: Task, owner: User) -> None:
    """Проверяет отказ при попытке использовать часовой пояс другого владельца."""

    with pytest.raises(ValueError, match="owner"):
        task.is_overdue(owner=replace(owner, id=uuid4()), clock=FixedClock(UPDATED))


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (TaskStatus.PENDING, TaskStatus.IN_PROGRESS),
        (TaskStatus.PENDING, TaskStatus.DONE),
        (TaskStatus.PENDING, TaskStatus.CANCELLED),
        (TaskStatus.IN_PROGRESS, TaskStatus.DONE),
        (TaskStatus.IN_PROGRESS, TaskStatus.CANCELLED),
    ],
)
def test_valid_task_transitions_advance_version_and_capture_completion(
    task: Task, before: TaskStatus, after: TaskStatus
) -> None:
    """Проверяет версионирование и время завершения при допустимых переходах."""

    original = replace(task, status=before)
    changed_at = UPDATED + timedelta(hours=1)

    changed = original.transition_to(after, clock=FixedClock(changed_at))

    assert original.status is before
    assert original.version == 1
    assert changed.status is after
    assert changed.version == 2
    assert changed.created_at == original.created_at
    assert changed.updated_at == changed_at
    assert changed.completed_at == (changed_at if after is TaskStatus.DONE else None)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (TaskStatus.PENDING, TaskStatus.PENDING),
        (TaskStatus.IN_PROGRESS, TaskStatus.PENDING),
        (TaskStatus.DONE, TaskStatus.IN_PROGRESS),
        (TaskStatus.CANCELLED, TaskStatus.DONE),
    ],
)
def test_invalid_task_transitions_are_rejected(
    task: Task, before: TaskStatus, after: TaskStatus
) -> None:
    """Проверяет запрет недопустимых переходов задачи."""

    completed_at = UPDATED if before is TaskStatus.DONE else None
    task = replace(task, status=before, completed_at=completed_at)

    with pytest.raises(ValueError, match="status transition"):
        task.transition_to(after, clock=FixedClock(UPDATED))


def test_task_completion_must_match_status_and_timestamps(task: Task) -> None:
    """Проверяет согласованность статуса DONE и времени завершения."""

    with pytest.raises(ValueError, match="completed_at"):
        replace(task, status=TaskStatus.DONE)
    with pytest.raises(ValueError, match="completed_at"):
        replace(task, completed_at=UPDATED)
    with pytest.raises(ValueError, match="completed_at"):
        replace(
            task,
            status=TaskStatus.DONE,
            completed_at=UPDATED + timedelta(microseconds=1),
        )


def test_transition_cannot_move_updated_at_backwards(task: Task) -> None:
    """Проверяет запрет перехода, который уменьшает updated_at."""

    with pytest.raises(ValueError, match="updated_at"):
        task.transition_to(TaskStatus.IN_PROGRESS, clock=FixedClock(CREATED))
