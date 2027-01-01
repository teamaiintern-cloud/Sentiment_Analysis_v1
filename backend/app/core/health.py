"""Health, LLM healthcheck, public Supabase config, and authenticated session info (no RBAC)."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.auth import SessionContext, get_session
from app.core.config import get_settings
from app.core.db import get_db
from app.models import Project, Workspace
from app.providers.gemini.client import ping_gemini

router = APIRouter(tags=["health"])


@router.get("/health")
def health():
    return {"status": "ok", "modules": [13, 14]}


@router.get("/v1/health/llm")
def health_llm():
    """Live Gemini API connectivity and key diagnostics (safe masked output)."""
    return ping_gemini()


@router.get("/v1/public-config")
def public_config():
    settings = get_settings()
    return {
        "supabase_url": settings.supabase_url,
        "supabase_publishable_key": settings.supabase_publishable_key,
    }


@router.get("/v1/session")
def session_info(session: SessionContext = Depends(get_session), db: Session = Depends(get_db)):
    workspace = db.get(Workspace, session.workspace_id)
    project = db.get(Project, session.project_id)
    return {
        "user_id": str(session.user_id),
        "email": session.email,
        "workspace_id": str(session.workspace_id),
        "project_id": str(session.project_id),
        "workspace_name": workspace.name if workspace else "Default workspace",
        "project_name": project.name if project else "Default project",
        "full_access": True,
    }
