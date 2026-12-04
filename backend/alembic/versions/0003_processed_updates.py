"""Добавляет журнал зафиксированных Telegram Create."""

import sqlalchemy as sa
from alembic import op

revision: str = "0003_processed_updates"
down_revision = "0002_domain"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Создаёт таблицу с уникальным update в пределах бота."""

    op.create_table(
        "processed_updates",
        sa.Column("bot_id", sa.BigInteger(), nullable=False),
        sa.Column("update_id", sa.BigInteger(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("operation_id", sa.Uuid(), nullable=False),
        sa.Column("record_type", sa.Text(), nullable=False),
        sa.Column("record_id", sa.Uuid(), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("bot_id", "update_id", name="pk_processed_updates"),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name="fk_processed_updates_owner_id_users"
        ),
        sa.CheckConstraint("bot_id > 0", name="ck_processed_updates_positive_bot_id"),
        sa.CheckConstraint(
            "update_id > 0", name="ck_processed_updates_positive_update_id"
        ),
        sa.CheckConstraint(
            "record_type IN ('task', 'idea', 'note', 'plan')",
            name="ck_processed_updates_record_type",
        ),
    )


def downgrade() -> None:
    """Удаляет журнал Telegram без изменения предметных таблиц."""

    op.drop_table("processed_updates")
