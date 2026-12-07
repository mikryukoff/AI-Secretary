"""Добавляет журнал идемпотентных MCP Create."""

import sqlalchemy as sa
from alembic import op

revision: str = "0004_mcp_creation_operations"
down_revision = "0003_processed_updates"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Добавляет уникальный ключ операции внутри владельца."""

    op.create_table(
        "mcp_creation_operations",
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("operation_id", sa.Uuid(), nullable=False),
        sa.Column("tool_name", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.Text(), nullable=False),
        sa.Column("record_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint(
            "owner_id", "operation_id", name="pk_mcp_creation_operations"
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name="fk_mcp_creation_operations_owner_id_users"
        ),
        sa.CheckConstraint(
            "tool_name IN ('create_task', 'create_idea', 'create_note', 'create_plan')",
            name="ck_mcp_creation_operations_tool",
        ),
    )


def downgrade() -> None:
    """Удаляет служебный журнал MCP."""

    op.drop_table("mcp_creation_operations")
