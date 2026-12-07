"""Предметная схема PostgreSQL для асинхронного доступа через SQLAlchemy."""

from datetime import date, datetime, time
from uuid import UUID

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    MetaData,
    Text,
    Time,
    UniqueConstraint,
    Uuid,
    text,
    true,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column

from backend.app.domain.memory import IdeaStatus, PlanStatus
from backend.app.domain.task import TaskPriority, TaskStatus


class Base(DeclarativeBase):
    """Регистрирует предметные таблицы и задаёт имена ключей для Alembic."""

    metadata = MetaData(
        naming_convention={
            "pk": "pk_%(table_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        }
    )


class _OwnedColumns:
    """Общие столбцы записей владельца с UUID, версией и метками времени."""

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    creation_operation_id: Mapped[UUID] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(server_default=text("1"))

    @declared_attr.directive
    def __mapper_args__(cls) -> dict[str, object]:
        """Включает проверку версии строки при обновлении объекта через ORM."""

        return {"version_id_col": cls.version}


def _owned_table_args(table: str) -> tuple[CheckConstraint, CheckConstraint, Index]:
    """Создаёт ограничения метаданных и индекс для выборки записей владельца."""

    return (
        CheckConstraint("version >= 1", name=f"ck_{table}_positive_version"),
        CheckConstraint("updated_at >= created_at", name=f"ck_{table}_timestamp_order"),
        Index(f"ix_{table}_owner_created_at", "user_id", "created_at"),
    )


class UserORM(Base):
    """Хранит настройки владельца, IANA-зону и необязательный Telegram ID."""

    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("telegram_user_id", name="uq_users_telegram_user_id"),
        CheckConstraint(
            "telegram_user_id IS NULL OR telegram_user_id > 0",
            name="ck_users_positive_telegram_id",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    telegram_user_id: Mapped[int | None] = mapped_column(BigInteger)
    timezone: Mapped[str] = mapped_column(Text)
    briefing_time: Mapped[time] = mapped_column(Time, server_default=text("'09:00:00'"))
    briefing_enabled: Mapped[bool] = mapped_column(Boolean, server_default=true())


class ProcessedUpdateORM(Base):
    """Хранит минимальный результат зафиксированного Telegram Create."""

    __tablename__ = "processed_updates"
    __table_args__ = (
        CheckConstraint("bot_id > 0", name="ck_processed_updates_positive_bot_id"),
        CheckConstraint(
            "update_id > 0", name="ck_processed_updates_positive_update_id"
        ),
        CheckConstraint(
            "record_type IN ('task', 'idea', 'note', 'plan')",
            name="ck_processed_updates_record_type",
        ),
    )

    bot_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    update_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    operation_id: Mapped[UUID] = mapped_column(Uuid)
    record_type: Mapped[str] = mapped_column(Text)
    record_id: Mapped[UUID] = mapped_column(Uuid)
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MCPCreationOperationORM(Base):
    """Хранит отпечаток аргументов и UUID результата локального MCP Create."""

    __tablename__ = "mcp_creation_operations"
    __table_args__ = (
        CheckConstraint(
            "tool_name IN ('create_task', 'create_idea', 'create_note', 'create_plan')",
            name="ck_mcp_creation_operations_tool",
        ),
    )

    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    operation_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    tool_name: Mapped[str] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(Text)
    record_id: Mapped[UUID] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PlanORM(_OwnedColumns, Base):
    """Хранит план и календарную целевую дату в таблице plans."""

    __tablename__ = "plans"
    __table_args__ = (
        *_owned_table_args("plans"),
        # PostgreSQL requires a unique target matching the composite foreign key.
        UniqueConstraint("id", "user_id", name="uq_plans_id_user_id"),
    )

    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[PlanStatus] = mapped_column(
        Enum(
            PlanStatus,
            native_enum=False,
            create_constraint=True,
            name="ck_plans_status",
        ),
        server_default=PlanStatus.DRAFT.value,
    )
    target_date: Mapped[date | None] = mapped_column(Date)


class TaskORM(_OwnedColumns, Base):
    """Хранит задачи, проверяет дедлайны и принадлежность связанного плана."""

    __tablename__ = "tasks"
    __table_args__ = (
        *_owned_table_args("tasks"),
        ForeignKeyConstraint(
            ["plan_id", "user_id"],
            ["plans.id", "plans.user_id"],
            name="fk_tasks_plan_owner",
        ),
        CheckConstraint(
            "due_date IS NULL OR due_at IS NULL", name="ck_tasks_one_deadline"
        ),
        CheckConstraint(
            "(status = 'DONE') = (completed_at IS NOT NULL)",
            name="ck_tasks_completed_status",
        ),
        CheckConstraint(
            "completed_at IS NULL OR completed_at BETWEEN created_at AND updated_at",
            name="ck_tasks_completed_time",
        ),
        Index("ix_tasks_owner_status", "user_id", "status"),
        Index(
            "ix_tasks_owner_due_date",
            "user_id",
            "due_date",
            postgresql_where=text("due_date IS NOT NULL"),
        ),
        Index(
            "ix_tasks_owner_due_at",
            "user_id",
            "due_at",
            postgresql_where=text("due_at IS NOT NULL"),
        ),
        Index("ix_tasks_plan_owner", "plan_id", "user_id"),
    )

    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[TaskStatus] = mapped_column(
        Enum(
            TaskStatus,
            native_enum=False,
            create_constraint=True,
            name="ck_tasks_status",
        ),
        server_default=TaskStatus.PENDING.value,
    )
    priority: Mapped[TaskPriority] = mapped_column(
        Enum(
            TaskPriority,
            native_enum=False,
            create_constraint=True,
            name="ck_tasks_priority",
        ),
        server_default=TaskPriority.NORMAL.value,
    )
    due_date: Mapped[date | None] = mapped_column(Date)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    plan_id: Mapped[UUID | None] = mapped_column(Uuid)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IdeaORM(_OwnedColumns, Base):
    """Хранит текст идеи, её статус и массив строковых тегов."""

    __tablename__ = "ideas"
    __table_args__ = _owned_table_args("ideas")

    title: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text), server_default=text("'{}'::text[]")
    )
    status: Mapped[IdeaStatus] = mapped_column(
        Enum(
            IdeaStatus,
            native_enum=False,
            create_constraint=True,
            name="ck_ideas_status",
        ),
        server_default=IdeaStatus.NEW.value,
    )


class NoteORM(_OwnedColumns, Base):
    """Хранит содержимое заметки, необязательный заголовок и теги."""

    __tablename__ = "notes"
    __table_args__ = _owned_table_args("notes")

    content: Mapped[str] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text), server_default=text("'{}'::text[]")
    )
