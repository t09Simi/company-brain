"""Store document indexing retry state."""

import sqlalchemy as sa
from alembic import op


revision = "c46e58839042"
down_revision = "b35d47728f31"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column("index_failures", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "documents",
        sa.Column("index_retry_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.execute("""
        UPDATE documents
        SET failure_reason = NULL
        WHERE status = 'extracted' AND failure_reason = 'indexing_retry'
    """)
    op.drop_column("documents", "index_retry_at")
    op.drop_column("documents", "index_failures")