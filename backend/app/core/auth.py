"""Supabase Bearer JWT authentication without RBAC restrictions.

Every authenticated user has full access to all features within their workspace/project.
"""

from uuid import UUID

import httpx
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.models import Project, User, Workspace

bearer = HTTPBearer(auto_error=False)


class SessionContext(BaseModel):
    user_id: UUID
    workspace_id: UUID
    project_id: UUID
    email: str | None = None


def _ensure_user(db: Session, user_id: UUID, email: str | None) -> User:
    user = db.get(User, user_id)
    if user:
        return user
    if not email:
        email = f"{user_id}@session.invalid"
    user = User(id=user_id, email=email)
    db.add(user)
    db.flush()
    return user


def _resolve_tenant(db: Session, user_id: UUID, app_metadata: dict) -> tuple[UUID, UUID]:
    claimed_ws = app_metadata.get("workspace_id")
    claimed_pr = app_metadata.get("project_id")

    if claimed_ws and claimed_pr:
        workspace = db.get(Workspace, UUID(str(claimed_ws)))
        project = db.get(Project, UUID(str(claimed_pr)))
        if workspace and project:
            return workspace.id, project.id

    project = db.scalar(select(Project).where(Project.owner_id == user_id).limit(1))
    if project and project.workspace_id:
        return project.workspace_id, project.id

    workspace = db.scalar(select(Workspace).where(Workspace.owner_id == user_id).limit(1))
    if workspace:
        project = db.scalar(
            select(Project).where(Project.workspace_id == workspace.id).limit(1)
        )
        if project:
            return workspace.id, project.id

    return _provision_tenant(db, user_id)


def _provision_tenant(db: Session, user_id: UUID) -> tuple[UUID, UUID]:
    workspace = Workspace(name="Default workspace", owner_id=user_id)
    db.add(workspace)
    db.flush()
    project = Project(owner_id=user_id, name="Default project", workspace_id=workspace.id)
    db.add(project)
    db.commit()
    return workspace.id, project.id


async def fetch_supabase_user(token: str) -> dict:
    settings = get_settings()
    url = settings.supabase_url.rstrip("/") + "/auth/v1/user"
    headers = {
        "Authorization": f"Bearer {token}",
        "apikey": settings.supabase_publishable_key,
    }
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.get(url, headers=headers)
    if response.status_code != 200:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
        )
    return response.json()


async def get_session(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> SessionContext:
    if creds is None or creds.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer session",
        )
    payload = await fetch_supabase_user(creds.credentials)
    user_id = UUID(str(payload["id"]))
    app_metadata = payload.get("app_metadata") or {}
    _ensure_user(db, user_id, payload.get("email"))
    db.commit()
    workspace_id, project_id = _resolve_tenant(db, user_id, app_metadata)
    return SessionContext(
        user_id=user_id,
        workspace_id=workspace_id,
        project_id=project_id,
        email=payload.get("email"),
    )
