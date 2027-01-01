"""Language detection & conditional translation endpoint (no RBAC)."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.auth import SessionContext, get_session
from app.core.db import get_db
from app.features.pii_redaction.engine import load_tenant_rules, redact_text
from app.features.translation.service import translate_redacted_text
from app.models.schemas import TranslateRequest
from app.providers.gemini.client import MissingGeminiKey

router = APIRouter(prefix="/v1/translation", tags=["translation"])


@router.post("/translate")
def translate_text(
    body: TranslateRequest,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    rules = load_tenant_rules(db, session.workspace_id, session.project_id)
    redaction = redact_text(body.text, tenant_rules=rules, vault_originals=False)
    if not redaction.verified or redaction.uncertain:
        raise HTTPException(status_code=422, detail="PII verification failed; translation blocked")
    try:
        outcome = translate_redacted_text(
            db,
            workspace_id=session.workspace_id,
            project_id=session.project_id,
            redacted_text=redaction.redacted_text,
            tenant_rules=rules,
        )
        db.commit()
    except MissingGeminiKey as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except RuntimeError as exc:
        db.rollback()
        if "GEMINI_API_KEY" in str(exc):
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        raise
    return {
        "original_text": redaction.redacted_text,
        "redacted_original": redaction.redacted_text,
        "detected_language": outcome.detected_language,
        "source_lang": outcome.source_lang,
        "lang_confidence": outcome.lang_conf,
        "is_translated": outcome.is_translated,
        "was_translated": outcome.was_translated,
        "translated_text": outcome.translated_text,
        "english_text": outcome.english_text,
        "translation_status": outcome.status,
        "provider": outcome.provider,
        "model": outcome.model,
    }
