"""Предметные таблицы и ограничения целостности (0002_domain)."""

import sqlalchemy as sa
from alembic import op

revision: str = "0002_domain"
down_revision = "0001_enable_vector"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Создаёт таблицы владельцев, задач, идей, заметок и планов."""

    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=True),
        sa.Column("timezone", sa.Text(), nullable=False),
        sa.Column(
            "briefing_time",
            sa.Time(),
            server_default=sa.text("'09:00:00'"),
            nullable=False,
        ),
        sa.Column(
            "briefing_enabled",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "telegram_user_id IS NULL OR telegram_user_id > 0",
            name="ck_users_positive_telegram_id",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("telegram_user_id", name="uq_users_telegram_user_id"),
    )
    op.create_table(
        "ideas",
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "tags",
            sa.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "NEW", name="ck_ideas_status", native_enum=False, create_constraint=True
            ),
            server_default="NEW",
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("creation_operation_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.CheckConstraint("updated_at >= created_at", name="ck_ideas_timestamp_order"),
        sa.CheckConstraint("version >= 1", name="ck_ideas_positive_version"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_ideas_user_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ideas")),
    )
    op.create_index(
        "ix_ideas_owner_created_at", "ideas", ["user_id", "created_at"], unique=False
    )
    op.create_table(
        "notes",
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column(
            "tags",
            sa.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("creation_operation_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.CheckConstraint("updated_at >= created_at", name="ck_notes_timestamp_order"),
        sa.CheckConstraint("version >= 1", name="ck_notes_positive_version"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_notes_user_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notes")),
    )
    op.create_index(
        "ix_notes_owner_created_at", "notes", ["user_id", "created_at"], unique=False
    )
    op.create_table(
        "plans",
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "DRAFT",
                name="ck_plans_status",
                native_enum=False,
                create_constraint=True,
            ),
            server_default="DRAFT",
            nullable=False,
        ),
        sa.Column("target_date", sa.Date(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("creation_operation_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.CheckConstraint("updated_at >= created_at", name="ck_plans_timestamp_order"),
        sa.CheckConstraint("version >= 1", name="ck_plans_positive_version"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_plans_user_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_plans")),
        sa.UniqueConstraint("id", "user_id", name="uq_plans_id_user_id"),
    )
    op.create_index(
        "ix_plans_owner_created_at", "plans", ["user_id", "created_at"], unique=False
    )
    op.create_table(
        "tasks",
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "IN_PROGRESS",
                "DONE",
                "CANCELLED",
                name="ck_tasks_status",
                native_enum=False,
                create_constraint=True,
            ),
            server_default="PENDING",
            nullable=False,
        ),
        sa.Column(
            "priority",
            sa.Enum(
                "LOW",
                "NORMAL",
                "HIGH",
                name="ck_tasks_priority",
                native_enum=False,
                create_constraint=True,
            ),
            server_default="NORMAL",
            nullable=False,
        ),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("plan_id", sa.Uuid(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("creation_operation_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.CheckConstraint(
            "(status = 'DONE') = (completed_at IS NOT NULL)",
            name="ck_tasks_completed_status",
        ),
        sa.CheckConstraint(
            "completed_at IS NULL OR completed_at BETWEEN created_at AND updated_at",
            name="ck_tasks_completed_time",
        ),
        sa.CheckConstraint(
            "due_date IS NULL OR due_at IS NULL", name="ck_tasks_one_deadline"
        ),
        sa.CheckConstraint("updated_at >= created_at", name="ck_tasks_timestamp_order"),
        sa.CheckConstraint("version >= 1", name="ck_tasks_positive_version"),
        sa.ForeignKeyConstraint(
            ["plan_id", "user_id"],
            ["plans.id", "plans.user_id"],
            name="fk_tasks_plan_owner",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_tasks_user_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tasks")),
    )
    op.create_index(
        "ix_tasks_owner_created_at", "tasks", ["user_id", "created_at"], unique=False
    )
    op.create_index(
        "ix_tasks_owner_due_at",
        "tasks",
        ["user_id", "due_at"],
        unique=False,
        postgresql_where=sa.text("due_at IS NOT NULL"),
    )
    op.create_index(
        "ix_tasks_owner_due_date",
        "tasks",
        ["user_id", "due_date"],
        unique=False,
        postgresql_where=sa.text("due_date IS NOT NULL"),
    )
    op.create_index(
        "ix_tasks_owner_status", "tasks", ["user_id", "status"], unique=False
    )
    op.create_index(
        "ix_tasks_plan_owner", "tasks", ["plan_id", "user_id"], unique=False
    )


def downgrade() -> None:
    """Удаляет предметные таблицы по порядку зависимостей и сохраняет vector."""

    op.drop_table("tasks")
    op.drop_table("plans")
    op.drop_table("notes")
    op.drop_table("ideas")
    op.drop_table("users")
