"""Add opportunity listings and their matching criteria."""

import sqlalchemy as sa
from alembic import op


revision = "0008_add_opportunities"
down_revision = "0007_add_audit_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tags",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False, unique=True),
        sa.CheckConstraint(
            "name <> '' AND name = lower(btrim(name))",
            name=op.f("ck_tags_name_normalized"),
        ),
    )
    op.create_table(
        "user_interests",
        sa.Column(
            "user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "tag_id", sa.Integer(), sa.ForeignKey("tags.id", ondelete="CASCADE"),
            primary_key=True,
        ),
    )
    op.create_index("ix_user_interests_tag_id", "user_interests", ["tag_id"])
    op.create_table(
        "opportunities",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False, unique=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('open', 'closed')", name=op.f("ck_opportunities_status")),
    )
    op.create_index("ix_opportunities_project_id", "opportunities", ["project_id"])
    op.create_table(
        "opportunity_skills",
        sa.Column(
            "opportunity_id", sa.Integer(), sa.ForeignKey("opportunities.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "skill_id", sa.Integer(), sa.ForeignKey("skills.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("requirement", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "requirement IN ('required', 'preferred')",
            name=op.f("ck_opportunity_skills_requirement"),
        ),
    )
    op.create_index("ix_opportunity_skills_skill_id", "opportunity_skills", ["skill_id"])
    op.create_table(
        "opportunity_tags",
        sa.Column(
            "opportunity_id", sa.Integer(), sa.ForeignKey("opportunities.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "tag_id", sa.Integer(), sa.ForeignKey("tags.id", ondelete="CASCADE"),
            primary_key=True,
        ),
    )
    op.create_index("ix_opportunity_tags_tag_id", "opportunity_tags", ["tag_id"])


def downgrade() -> None:
    op.drop_table("opportunity_tags")
    op.drop_table("opportunity_skills")
    op.drop_table("opportunities")
    op.drop_table("user_interests")
    op.drop_table("tags")
