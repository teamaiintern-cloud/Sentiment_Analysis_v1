from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.core.auth import SessionContext, get_session
from app.core.rbac import require_editor
from app.core.db import get_db
from app.providers.gemini.client import MissingGeminiKey
from app.services.transcription import list_recordings, process_voice_upload

router = APIRouter(prefix="/v1/voice", tags=["voice"])


@router.post("/recordings")
async def upload_recording(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(require_editor),
    file: UploadFile = File(...),
    consent_granted: bool = Form(default=False),
    permission_granted: bool = Form(default=False),
    language_hint: str | None = Form(default=None),
):
    audio_bytes = await file.read()
    try:
        result = process_voice_upload(
            db,
            workspace_id=session.workspace_id,
            project_id=session.project_id,
            audio_bytes=audio_bytes,
            filename=file.filename,
            content_type=file.content_type,
            consent_granted=consent_granted,
            permission_granted=permission_granted,
            language_hint=language_hint,
            actor_id=session.user_id,
        )
        db.commit()
        return result
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except MissingGeminiKey as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except RuntimeError as exc:
        db.rollback()
        if "GEMINI_API_KEY" in str(exc) or "SUPABASE_SECRET_KEY" in str(exc):
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        raise HTTPException(status_code=502, detail="Voice processing failed") from exc
    except Exception:
        db.rollback()
        raise


@router.get("/recordings")
def get_recordings(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    return {"recordings": list_recordings(db, session.workspace_id, session.project_id)}
