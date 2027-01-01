"""Privacy, PII Redaction, Custom Patterns & PII Vault API (Full access for all logged-in users)."""

import re
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.core.auth import SessionContext, get_session
from app.core.db import get_db
from app.features.pii_redaction.engine import load_tenant_rules, redact_text
from app.features.pii_redaction.vault import (
    VaultKeyMissing,
    delete_vault_for_feedback,
    delete_vault_token,
    list_vault_entries,
    reveal_token,
    vault_enabled,
)
from app.models import FeedbackFtsDocument, FeedbackItem, PiiRule, PiiVaultEncrypted, RedactionAudit
from app.models.schemas import (
    ALLOWED_ENTITY_TYPES,
    DeleteSubjectRequest,
    PiiRulesPutRequest,
    RedactPreviewRequest,
    VaultRevealRequest,
)

router = APIRouter(prefix="/v1/privacy", tags=["privacy"])

MAX_PATTERN_LENGTH = 200
UNSAFE_REGEX = re.compile(r"(\+|\*|\{\d+,?\d*\})\s*(\+|\*|\{\d+,?\d*\})|\([^)]*(\+|\*)[^)]*\)\s*(\+|\*)")


def validate_pattern(name: str, pattern: str) -> None:
    if len(pattern) > MAX_PATTERN_LENGTH:
        raise HTTPException(status_code=400, detail=f"Pattern too long for {name}")
    if UNSAFE_REGEX.search(pattern):
        raise HTTPException(status_code=400, detail=f"Unsafe regex for {name}")
    try:
        compiled = re.compile(pattern)
    except re.error as exc:
        raise HTTPException(status_code=400, detail=f"Invalid regex for {name}") from exc
    if compiled.search("") is not None:
        raise HTTPException(status_code=400, detail=f"Pattern for {name} must not match empty text")


@router.post("/redact-preview")
def redact_preview(
    body: RedactPreviewRequest,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    rules = load_tenant_rules(db, session.workspace_id, session.project_id)
    result = redact_text(body.text, tenant_rules=rules, vault_originals=False)
    db.add(
        RedactionAudit(
            workspace_id=session.workspace_id,
            project_id=session.project_id,
            actor_id=session.user_id,
            action="verify" if result.verified else "quarantine",
            entity_types=[e["entity_type"] for e in result.entities],
        )
    )
    db.commit()
    return {
        "redacted_text": result.redacted_text,
        "entities": result.entities,
        "verified": result.verified,
        "quarantine": not result.verified,
    }


@router.get("/patterns")
def list_patterns(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    rows = list(
        db.scalars(
            select(PiiRule).where(
                PiiRule.workspace_id == session.workspace_id,
                or_(PiiRule.project_id.is_(None), PiiRule.project_id == session.project_id),
            )
        )
    )
    return {
        "rules": [
            {
                "id": str(row.id),
                "name": row.name,
                "entity_type": row.entity_type,
                "pattern": row.pattern,
                "enabled": row.enabled,
            }
            for row in rows
        ]
    }


@router.put("/patterns")
def put_patterns(
    body: PiiRulesPutRequest,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    saved = []
    for rule_in in body.rules:
        if rule_in.entity_type not in ALLOWED_ENTITY_TYPES:
            raise HTTPException(status_code=400, detail=f"Unsupported entity_type {rule_in.entity_type}")
        validate_pattern(rule_in.name, rule_in.pattern)
        row = db.get(PiiRule, rule_in.id) if rule_in.id else None
        if row and row.workspace_id != session.workspace_id:
            raise HTTPException(status_code=404, detail="Rule not found")
        if row is None:
            row = PiiRule(
                workspace_id=session.workspace_id,
                project_id=session.project_id if rule_in.project_scoped else None,
                name=rule_in.name,
                entity_type=rule_in.entity_type,
                pattern=rule_in.pattern,
                enabled=rule_in.enabled,
            )
            db.add(row)
        else:
            row.name = rule_in.name
            row.entity_type = rule_in.entity_type
            row.pattern = rule_in.pattern
            row.enabled = rule_in.enabled
            row.project_id = session.project_id if rule_in.project_scoped else None
        db.flush()
        saved.append(
            {
                "id": str(row.id),
                "name": row.name,
                "entity_type": row.entity_type,
                "pattern": row.pattern,
                "enabled": row.enabled,
            }
        )
    db.commit()
    return {"rules": saved}


@router.delete("/patterns/{rule_id}")
def delete_pattern(
    rule_id: UUID,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    row = db.get(PiiRule, rule_id)
    if row is None or row.workspace_id != session.workspace_id:
        raise HTTPException(status_code=404, detail="Rule not found")
    db.delete(row)
    db.commit()
    return {"deleted": True, "id": str(rule_id)}


@router.get("/vault")
def list_vault(
    feedback_id: UUID | None = None,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    entries = list_vault_entries(
        db,
        workspace_id=session.workspace_id,
        project_id=session.project_id,
        feedback_id=feedback_id,
    )
    return {
        "vault_enabled": vault_enabled(),
        "total": len(entries),
        "entries": entries,
    }


@router.post("/vault/reveal")
def vault_reveal(
    body: VaultRevealRequest,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    return _do_reveal(db, session, body.token_id)


@router.get("/vault/{token_id}/reveal")
def vault_reveal_get(
    token_id: UUID,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    return _do_reveal(db, session, token_id)


def _do_reveal(db: Session, session: SessionContext, token_id: UUID) -> dict:
    if not vault_enabled():
        raise HTTPException(status_code=503, detail="Missing env var PII_VAULT_KEY")
    try:
        payload = reveal_token(
            db,
            workspace_id=session.workspace_id,
            project_id=session.project_id,
            token_id=token_id,
            actor_id=session.user_id,
        )
        db.commit()
        return payload
    except VaultKeyMissing:
        db.rollback()
        raise HTTPException(status_code=503, detail="Missing env var PII_VAULT_KEY")
    except KeyError:
        db.rollback()
        raise HTTPException(status_code=404, detail="Vault token not found")
    except TimeoutError:
        db.rollback()
        raise HTTPException(status_code=410, detail="Vault token expired")


@router.delete("/vault/feedback/{feedback_id}")
def vault_delete_by_feedback(
    feedback_id: UUID,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    payload = delete_vault_for_feedback(
        db,
        workspace_id=session.workspace_id,
        project_id=session.project_id,
        feedback_id=feedback_id,
        actor_id=session.user_id,
    )
    db.commit()
    return payload


@router.delete("/vault/{token_id}")
def vault_delete_single(
    token_id: UUID,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    try:
        payload = delete_vault_token(
            db,
            workspace_id=session.workspace_id,
            project_id=session.project_id,
            token_id=token_id,
            actor_id=session.user_id,
        )
        db.commit()
        return payload
    except KeyError:
        db.rollback()
        raise HTTPException(status_code=404, detail="Vault token not found")


@router.post("/delete-subject")
def delete_subject(
    body: DeleteSubjectRequest,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    if not body.feedback_id and not body.token_id:
        raise HTTPException(status_code=400, detail="feedback_id or token_id is required")

    feedback_id = body.feedback_id
    if body.token_id and feedback_id is None:
        vault_row = db.get(
            PiiVaultEncrypted,
            {"workspace_id": session.workspace_id, "token_id": body.token_id},
        )
        if vault_row is None:
            raise HTTPException(status_code=404, detail="Subject token not found")
        feedback_id = vault_row.feedback_id

    item = db.get(FeedbackItem, feedback_id)
    if item is None or item.workspace_id != session.workspace_id or item.project_id != session.project_id:
        raise HTTPException(status_code=404, detail="Subject feedback not found")

    vault_rows = list(
        db.scalars(
            select(PiiVaultEncrypted).where(
                PiiVaultEncrypted.workspace_id == session.workspace_id,
                PiiVaultEncrypted.feedback_id == item.id,
            )
        )
    )
    fts_rows = list(
        db.scalars(
            select(FeedbackFtsDocument).where(
                FeedbackFtsDocument.workspace_id == session.workspace_id,
                FeedbackFtsDocument.feedback_id == item.id,
            )
        )
    )
    db.execute(
        delete(PiiVaultEncrypted).where(
            PiiVaultEncrypted.workspace_id == session.workspace_id,
            PiiVaultEncrypted.feedback_id == item.id,
        )
    )
    db.execute(
        delete(FeedbackFtsDocument).where(
            FeedbackFtsDocument.workspace_id == session.workspace_id,
            FeedbackFtsDocument.feedback_id == item.id,
        )
    )
    db.delete(item)
    db.add(
        RedactionAudit(
            workspace_id=session.workspace_id,
            project_id=session.project_id,
            actor_id=session.user_id,
            action="subject_delete",
            feedback_id=None,
            token_id=body.token_id,
            entity_types=[],
        )
    )
    db.commit()
    return {
        "deleted_feedback_id": str(feedback_id),
        "vault_rows_purged": len(vault_rows),
        "fts_rows_purged": len(fts_rows),
    }
