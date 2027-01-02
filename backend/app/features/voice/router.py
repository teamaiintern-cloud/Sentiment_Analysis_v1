"""Voice recording upload and transcript listing. No RBAC."""

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.core.auth import SessionContext, get_session
from app.core.db import get_db
from app.features.voice.service import list_recordings, process_voice_upload
from app.providers.groq.transcriber import MissingGroqKey
from app.providers.openai.transcriber import MissingOpenAIKey
from app.providers.registry import transcription_diagnostics

router = APIRouter(prefix="/v1/voice", tags=["voice"])


@router.get("/health")
def voice_health():
    return transcription_diagnostics()


@router.post("/recordings")
async def upload_recording(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
    file: UploadFile = File(...),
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
            language_hint=language_hint,
            actor_id=session.user_id,
        )
        db.commit()
        return result
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (MissingGroqKey, MissingOpenAIKey) as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except RuntimeError as exc:
        db.rollback()
        message = str(exc)
        if "GROQ_API_KEY" in message or "OPENAI_API_KEY" in message or "GEMINI_API_KEY" in message:
            raise HTTPException(status_code=503, detail=message) from exc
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
