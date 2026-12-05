"""Create the project foundation.

Revision ID: 0001_project_foundation
"""

import sqlalchemy as sa
from alembic import op

revision = "0001_project_foundation"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("role", sa.Text(), server_default="employee", nullable=False),
        sa.CheckConstraint(
            "email <> '' AND email = lower(btrim(email))",
            name=op.f("ck_users_email_normalized"),
        ),
        sa.CheckConstraint("role IN ('employee', 'curator')", name=op.f("ck_users_role")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
    )
    op.create_table(
        "teams",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_teams")),
    )
    op.create_table(
        "projects",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("team_id", sa.Integer(), nullable=False),
        sa.Column("lead_user_id", sa.Integer(), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("vertical", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("visibility", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "status IN ('planned', 'active', 'completed', 'archived')",
            name=op.f("ck_projects_status"),
        ),
        sa.CheckConstraint(
            "visibility IN ('company', 'restricted')", name=op.f("ck_projects_visibility")
        ),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], name=op.f("fk_projects_team_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_projects")),
        sa.UniqueConstraint("slug", name=op.f("uq_projects_slug")),
    )
    op.create_index("ix_projects_team_id", "projects", ["team_id"])
    op.create_table(
        "project_memberships",
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"],
            name=op.f("fk_project_memberships_project_id"), ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"],
            name=op.f("fk_project_memberships_user_id"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("project_id", "user_id", name=op.f("pk_project_memberships")),
    )
    op.create_index("ix_project_memberships_user_id", "project_memberships", ["user_id"])
    op.create_foreign_key(
        "fk_projects_lead_membership",
        "projects",
        "project_memberships",
        ["id", "lead_user_id"],
        ["project_id", "user_id"],
        deferrable=True,
        initially="DEFERRED",
    )
    op.create_table(
        "skills",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "name <> '' AND name = lower(btrim(name))", name=op.f("ck_skills_name_normalized")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skills")),
        sa.UniqueConstraint("name", name=op.f("uq_skills_name")),
    )
    op.create_table(
        "technologies",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "name <> '' AND name = lower(btrim(name))",
            name=op.f("ck_technologies_name_normalized"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_technologies")),
        sa.UniqueConstraint("name", name=op.f("uq_technologies_name")),
    )
    op.create_table(
        "user_skills",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("skill_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_user_skills_user_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["skill_id"], ["skills.id"], name=op.f("fk_user_skills_skill_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", "skill_id", name=op.f("pk_user_skills")),
    )
    op.create_index("ix_user_skills_skill_id", "user_skills", ["skill_id"])
    op.create_table(
        "project_skills",
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("skill_id", sa.Integer(), nullable=False),
        sa.Column("requirement", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "requirement IN ('required', 'preferred')", name=op.f("ck_project_skills_requirement")
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"],
            name=op.f("fk_project_skills_project_id"), ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["skill_id"], ["skills.id"],
            name=op.f("fk_project_skills_skill_id"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("project_id", "skill_id", name=op.f("pk_project_skills")),
    )
    op.create_index("ix_project_skills_skill_id", "project_skills", ["skill_id"])
    op.create_table(
        "project_technologies",
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("technology_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"],
            name=op.f("fk_project_technologies_project_id"), ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["technology_id"], ["technologies.id"],
            name=op.f("fk_project_technologies_technology_id"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "project_id", "technology_id", name=op.f("pk_project_technologies")
        ),
    )
    op.create_index(
        "ix_project_technologies_technology_id", "project_technologies", ["technology_id"]
    )


def downgrade() -> None:
    op.drop_constraint("fk_projects_lead_membership", "projects", type_="foreignkey")
    op.drop_table("project_technologies")
    op.drop_table("project_skills")
    op.drop_table("user_skills")
    op.drop_table("technologies")
    op.drop_table("skills")
    op.drop_table("project_memberships")
    op.drop_table("projects")
    op.drop_table("teams")
    op.drop_table("users")
