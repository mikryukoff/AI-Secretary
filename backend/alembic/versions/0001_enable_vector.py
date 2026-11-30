"""Enable vector in the Secretary database."""

from alembic import op

revision = "0001_enable_vector"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Устанавливает расширение vector для текущей базы PostgreSQL."""

    op.execute("CREATE EXTENSION vector")


def downgrade() -> None:
    """Удаляет расширение vector при откате начальной ревизии."""

    op.execute("DROP EXTENSION vector")
