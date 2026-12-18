from contextlib import contextmanager
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from psycopg import IsolationLevel, sql
from psycopg.rows import dict_row
from pydantic import BaseModel

from app.auth import CurrentUser, require_current_user
from app.db import connect_database
from app.access import DOCUMENT_VISIBLE, PROJECT_IS_MEMBER, PROJECT_VISIBLE

router = APIRouter()
Viewer = Annotated[CurrentUser, Depends(require_current_user)]
Selections = Annotated[list[str] | None, Query()]
SUMMARY = sql.SQL("p.id, p.name, p.description, p.vertical, p.status")


class ProjectSummary(BaseModel):
    id: int
    name: str
    description: str
    vertical: str
    status: str


class ProjectPage(BaseModel):
    items: list[ProjectSummary]
    total: int
    page: int
    page_size: int


class ProjectDocument(BaseModel):
    id: int
    title: str


class ProjectDetail(ProjectSummary):
    team: str
    lead: str | None
    required_skills: list[str]
    preferred_skills: list[str]
    technologies: list[str]
    documents: list[ProjectDocument]


class ProjectFilters(BaseModel):
    skills: list[str]
    technologies: list[str]
    verticals: list[str]
    statuses: list[str]


@contextmanager
def project_reader():
    try:
        with connect_database() as connection:
            # The count and page share a snapshot, including any membership changes.
            connection.isolation_level = IsolationLevel.REPEATABLE_READ
            connection.read_only = True
            with connection.cursor(row_factory=dict_row) as cursor:
                yield cursor
    except (psycopg.OperationalError, psycopg.errors.QueryCanceled, KeyError) as exc:
        raise HTTPException(503, "Project information temporarily unavailable") from exc


@router.get("/projects")
def list_projects(
    response: Response,
    viewer: Viewer,
    q: Annotated[str, Query(max_length=200)] = "",
    skill: Selections = None,
    technology: Selections = None,
    vertical: Selections = None,
    status: Selections = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 10,
) -> ProjectPage:
    parameters = {"viewer_id": viewer.id}
    conditions = [PROJECT_VISIBLE]
    if q.strip():
        conditions.append(sql.SQL("""
            (strpos(lower(p.name), lower(%(q)s)) > 0
             OR strpos(lower(p.description), lower(%(q)s)) > 0)
        """))
        parameters["q"] = q.strip()
    if skill:
        conditions.append(sql.SQL("""
            EXISTS (
                SELECT 1 FROM project_skills AS ps JOIN skills AS s ON s.id = ps.skill_id
                WHERE ps.project_id = p.id AND s.name = ANY(%(skills)s)
            )
        """))
        parameters["skills"] = [value.strip().lower() for value in skill]
    if technology:
        conditions.append(sql.SQL("""
            EXISTS (
                SELECT 1 FROM project_technologies AS pt
                JOIN technologies AS t ON t.id = pt.technology_id
                WHERE pt.project_id = p.id AND t.name = ANY(%(technologies)s)
            )
        """))
        parameters["technologies"] = [value.strip().lower() for value in technology]
    if vertical:
        conditions.append(sql.SQL("p.vertical = ANY(%(verticals)s)"))
        parameters["verticals"] = vertical
    if status:
        conditions.append(sql.SQL("p.status = ANY(%(statuses)s)"))
        parameters["statuses"] = status

    where = sql.SQL(" AND ").join(conditions)
    offset = (page - 1) * page_size
    with project_reader() as cursor:
        cursor.execute(
            sql.SQL("SELECT count(*) AS total FROM projects AS p WHERE {}").format(where),
            parameters,
        )
        total = cursor.fetchone()["total"]
        items = []
        if offset < total:
            cursor.execute(
                sql.SQL("""
                    SELECT {columns} FROM projects AS p WHERE {where}
                    ORDER BY lower(p.name), p.id LIMIT %(limit)s OFFSET %(offset)s
                """).format(columns=SUMMARY, where=where),
                {**parameters, "limit": page_size, "offset": offset},
            )
            items = [ProjectSummary.model_validate(row) for row in cursor.fetchall()]
    response.headers["Cache-Control"] = "no-store"
    return ProjectPage(items=items, total=total, page=page, page_size=page_size)


@router.get("/projects/{project_id}")
def project_details(project_id: int, response: Response, viewer: Viewer) -> ProjectDetail:
    with project_reader() as cursor:
        cursor.execute(
            sql.SQL("""
                SELECT {columns}, team.name AS team,
                    CASE WHEN {member} THEN lead.display_name END AS lead,
                    ARRAY(
                        SELECT s.name FROM project_skills AS ps JOIN skills AS s ON s.id = ps.skill_id
                        WHERE ps.project_id = p.id AND ps.requirement = 'required' ORDER BY s.name
                    ) AS required_skills,
                    ARRAY(
                        SELECT s.name FROM project_skills AS ps JOIN skills AS s ON s.id = ps.skill_id
                        WHERE ps.project_id = p.id AND ps.requirement = 'preferred' ORDER BY s.name
                    ) AS preferred_skills,
                    ARRAY(
                        SELECT t.name FROM project_technologies AS pt
                        JOIN technologies AS t ON t.id = pt.technology_id
                        WHERE pt.project_id = p.id ORDER BY t.name
                    ) AS technologies,
                    (
                        SELECT COALESCE(
                            jsonb_agg(
                                jsonb_build_object('id', d.id, 'title', d.title)
                                ORDER BY lower(d.title), d.id
                            ),
                            '[]'::jsonb
                        )
                        FROM documents AS d
                        WHERE d.project_id = p.id
                          AND {document_visible}
                    ) AS documents
                FROM projects AS p
                JOIN teams AS team ON team.id = p.team_id
                JOIN users AS lead ON lead.id = p.lead_user_id
                WHERE p.id = %(project_id)s AND {visible}
            """).format(
                columns=SUMMARY,
                member=PROJECT_IS_MEMBER,
                visible=PROJECT_VISIBLE,
                document_visible=DOCUMENT_VISIBLE,
            ),
            {"viewer_id": viewer.id, "project_id": project_id},
        )
        project = cursor.fetchone()
    if project is None:
        raise HTTPException(404, "Project unavailable", headers={"Cache-Control": "no-store"})
    response.headers["Cache-Control"] = "no-store"
    return ProjectDetail.model_validate(project)


@router.get("/project-filters")
def project_filters(response: Response, viewer: Viewer) -> ProjectFilters:
    with project_reader() as cursor:
        cursor.execute(
            sql.SQL("""
                WITH visible AS (SELECT p.id, p.vertical, p.status FROM projects AS p WHERE {})
                SELECT ARRAY(
                    SELECT DISTINCT s.name FROM skills AS s
                    JOIN project_skills AS ps ON ps.skill_id = s.id
                    JOIN visible ON visible.id = ps.project_id ORDER BY s.name
                ) AS skills, ARRAY(
                    SELECT DISTINCT t.name FROM technologies AS t
                    JOIN project_technologies AS pt ON pt.technology_id = t.id
                    JOIN visible ON visible.id = pt.project_id ORDER BY t.name
                ) AS technologies, ARRAY(
                    SELECT DISTINCT vertical FROM visible ORDER BY vertical
                ) AS verticals, ARRAY(
                    SELECT DISTINCT status FROM visible ORDER BY status
                ) AS statuses
            """).format(PROJECT_VISIBLE),
            {"viewer_id": viewer.id},
        )
        filters = ProjectFilters.model_validate(cursor.fetchone())
    response.headers["Cache-Control"] = "no-store"
    return filters
