"""Store employee submissions and project lead reviews."""

import sqlalchemy as sa
from alembic import op


revision = "0009_add_opportunity_interests"
down_revision = "0008_add_opportunities"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "opportunity_interests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "opportunity_id", sa.Integer(), sa.ForeignKey("opportunities.id"), nullable=False,
        ),
        sa.Column("status", sa.Text(), nullable=False, server_default="submitted"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now(),
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("reviewed_by_user_id", sa.Integer(), sa.ForeignKey("users.id")),
        sa.UniqueConstraint("user_id", "opportunity_id", name="uq_opportunity_interests_user_opportunity"),
        sa.CheckConstraint(
            """
            (status = 'submitted' AND reviewed_at IS NULL AND reviewed_by_user_id IS NULL)
            OR (status = 'reviewed' AND reviewed_at IS NOT NULL
                AND reviewed_at >= created_at AND reviewed_by_user_id IS NOT NULL)
            """,
            name=op.f("ck_opportunity_interests_review_state"),
        ),
    )
    op.create_index(
        "ix_opportunity_interests_opportunity_status", "opportunity_interests", ["opportunity_id", "status"],
    )


def downgrade() -> None:
    op.drop_table("opportunity_interests")
