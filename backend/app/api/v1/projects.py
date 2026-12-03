"""Project CRUD endpoints."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.core.deps import CurrentOrg, DbDep, audit
from app.core.errors import AppError, NotFound
from app.models import Project

router = APIRouter(prefix="/projects", tags=["Projects"])


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)


class ProjectOut(BaseModel):
    id: str
    name: str
    description: str | None
    status: str
    created_at: datetime

    model_config = {"from_attributes": True}


@router.get("", response_model=list[ProjectOut])
def list_projects(
    db: DbDep,
    pair: CurrentOrg,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[ProjectOut]:
    _, org = pair
    rows = db.execute(
        select(Project)
        .where(Project.organization_id == org.id, Project.status == "active")
        .order_by(Project.created_at.desc())
        .limit(limit)
    ).scalars().all()
    return [ProjectOut.model_validate(r) for r in rows]


@router.post("", response_model=ProjectOut, status_code=201)
def create_project(payload: ProjectIn, db: DbDep, pair: CurrentOrg) -> ProjectOut:
    membership, org = pair
    exists = db.execute(
        select(func.count(Project.id)).where(
            Project.organization_id == org.id,
            Project.status == "active",
            Project.name == payload.name,
        )
    ).scalar_one()
    if exists:
        raise AppError("A project with this name already exists.", code="conflict", status_code=409)
    project = Project(
        organization_id=org.id,
        name=payload.name.strip(),
        description=payload.description,
        created_by=membership.user_id,
    )
    db.add(project)
    audit(
        db,
        action="project.created",
        organization_id=org.id,
        actor_user_id=membership.user_id,
        target_type="project",
        target_id=project.id,
        metadata={"name": project.name},
    )
    db.commit()
    db.refresh(project)
    return ProjectOut.model_validate(project)


@router.patch("/{project_id}", response_model=ProjectOut)
def update_project(
    project_id: str, payload: ProjectIn, db: DbDep, pair: CurrentOrg
) -> ProjectOut:
    membership, org = pair
    project = db.get(Project, project_id)
    if not project or project.organization_id != org.id:
        raise NotFound("Project not found.")
    project.name = payload.name.strip()
    project.description = payload.description
    audit(
        db,
        action="project.updated",
        organization_id=org.id,
        actor_user_id=membership.user_id,
        target_type="project",
        target_id=project.id,
    )
    db.commit()
    db.refresh(project)
    return ProjectOut.model_validate(project)


@router.delete("/{project_id}")
def archive_project(project_id: str, db: DbDep, pair: CurrentOrg) -> dict:
    membership, org = pair
    project = db.get(Project, project_id)
    if not project or project.organization_id != org.id:
        raise NotFound("Project not found.")
    project.status = "archived"
    audit(
        db,
        action="project.archived",
        organization_id=org.id,
        actor_user_id=membership.user_id,
        target_type="project",
        target_id=project.id,
    )
    db.commit()
    return {"message": "Project archived."}
