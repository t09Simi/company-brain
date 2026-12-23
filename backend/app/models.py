from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
    true,
)

from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "pk": "pk_%(table_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
        }
    )

class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("email <> '' AND email = lower(btrim(email))", name="email_normalized"),
        CheckConstraint("role IN ('employee', 'curator')", name="role"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    display_name: Mapped[str] = mapped_column(Text)
    password_hash: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=true())
    role: Mapped[str] = mapped_column(Text, server_default="employee")

class UserSession(Base):
    __tablename__ = "sessions"
    __table_args__ = (
        CheckConstraint("octet_length(token_digest) = 32", name="token_digest_length"),
        Index("ix_sessions_user_id", "user_id"),
    )

    token_digest: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP + INTERVAL '24 hours'")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

class Team(Base):
    __tablename__ = "teams"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text)


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (
        CheckConstraint(
            "status IN ('planned', 'active', 'completed', 'archived')", name="status"
        ),
        CheckConstraint("visibility IN ('company', 'restricted')", name="visibility"),
        # A new project and its lead membership must be written in the same transaction.
        ForeignKeyConstraint(
            ["id", "lead_user_id"],
            ["project_memberships.project_id", "project_memberships.user_id"],
            name="fk_projects_lead_membership",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        Index("ix_projects_team_id", "team_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement="ignore_fk")
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    lead_user_id: Mapped[int] = mapped_column()
    slug: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    vertical: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    visibility: Mapped[str] = mapped_column(Text)


class ProjectMembership(Base):
    __tablename__ = "project_memberships"
    __table_args__ = (Index("ix_project_memberships_user_id", "user_id"),)

    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )


class Skill(Base):
    __tablename__ = "skills"
    __table_args__ = (
        CheckConstraint("name <> '' AND name = lower(btrim(name))", name="name_normalized"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True)


class Technology(Base):
    __tablename__ = "technologies"
    __table_args__ = (
        CheckConstraint("name <> '' AND name = lower(btrim(name))", name="name_normalized"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True)


class UserSkill(Base):
    __tablename__ = "user_skills"
    __table_args__ = (Index("ix_user_skills_skill_id", "skill_id"),)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    skill_id: Mapped[int] = mapped_column(
        ForeignKey("skills.id", ondelete="CASCADE"), primary_key=True
    )


class ProjectSkill(Base):
    __tablename__ = "project_skills"
    __table_args__ = (
        CheckConstraint("requirement IN ('required', 'preferred')", name="requirement"),
        Index("ix_project_skills_skill_id", "skill_id"),
    )

    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    skill_id: Mapped[int] = mapped_column(
        ForeignKey("skills.id", ondelete="CASCADE"), primary_key=True
    )
    requirement: Mapped[str] = mapped_column(Text)


class ProjectTechnology(Base):
    __tablename__ = "project_technologies"
    __table_args__ = (Index("ix_project_technologies_technology_id", "technology_id"),)

    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    technology_id: Mapped[int] = mapped_column(
        ForeignKey("technologies.id", ondelete="CASCADE"), primary_key=True
    )

class OpportunitySkill(Base):
    __tablename__ = "opportunity_skills"
    __table_args__ = (
        CheckConstraint("requirement IN ('required', 'preferred')", name="requirement"),
        Index("ix_opportunity_skills_skill_id", "skill_id"),
    )

    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("opportunities.id", ondelete="CASCADE"), primary_key=True
    )
    skill_id: Mapped[int] = mapped_column(
        ForeignKey("skills.id", ondelete="CASCADE"), primary_key=True
    )
    requirement: Mapped[str] = mapped_column(Text)


class OpportunityTag(Base):
    __tablename__ = "opportunity_tags"
    __table_args__ = (Index("ix_opportunity_tags_tag_id", "tag_id"),)

    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("opportunities.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[int] = mapped_column(
        ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True
    )
