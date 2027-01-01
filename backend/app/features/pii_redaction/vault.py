"""AES-256-GCM PII Vault CRUD: store, list, reveal/decrypt, and permanently delete keys."""

from __future__ import annotations

import base64
import os
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import FeedbackItem, PiiVaultEncrypted, RedactionAudit


class VaultKeyMissing(RuntimeError):
    pass


def vault_enabled() -> bool:
    return bool(get_settings().pii_vault_key)


def _aes_key() -> bytes:
    raw = get_settings().pii_vault_key
    if not raw:
        raise VaultKeyMissing("PII_VAULT_KEY")
    try:
        decoded = base64.urlsafe_b64decode(raw + "==")
        if len(decoded) == 32:
            return decoded
    except Exception:
        pass
    key = raw.encode("utf-8")
    if len(key) == 32:
        return key
    if len(raw) == 64:
        try:
            decoded = bytes.fromhex(raw)
            if len(decoded) == 32:
                return decoded
        except ValueError:
            pass
    raise RuntimeError("PII_VAULT_KEY must be 32 raw bytes, 64 hex chars, or urlsafe base64 of 32 bytes")


def encrypt_value(plaintext: str) -> bytes:
    nonce = os.urandom(12)
    ciphertext = AESGCM(_aes_key()).encrypt(nonce, plaintext.encode("utf-8"), None)
    return nonce + ciphertext


def decrypt_value(blob: bytes) -> str:
    nonce, ciphertext = blob[:12], blob[12:]
    return AESGCM(_aes_key()).decrypt(nonce, ciphertext, None).decode("utf-8")


def store_token(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    feedback_id: UUID,
    placeholder: str,
    entity_type: str,
    plaintext: str,
    actor_id: UUID | None,
) -> UUID:
    token_id = uuid4()
    ttl = get_settings().pii_vault_ttl_days
    row = PiiVaultEncrypted(
        workspace_id=workspace_id,
        token_id=token_id,
        project_id=project_id,
        feedback_id=feedback_id,
        placeholder=placeholder,
        entity_type=entity_type,
        aes256_ciphertext=encrypt_value(plaintext),
        expires_at=datetime.now(timezone.utc) + timedelta(days=ttl),
    )
    db.add(row)
    db.add(
        RedactionAudit(
            workspace_id=workspace_id,
            project_id=project_id,
            actor_id=actor_id,
            action="vault_store",
            feedback_id=feedback_id,
            token_id=token_id,
            entity_types=[entity_type],
        )
    )
    return token_id


def list_vault_entries(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    feedback_id: UUID | None = None,
) -> list[dict]:
    stmt = (
        select(PiiVaultEncrypted)
        .where(
            PiiVaultEncrypted.workspace_id == workspace_id,
            PiiVaultEncrypted.project_id == project_id,
        )
        .order_by(PiiVaultEncrypted.created_at.desc())
    )
    if feedback_id is not None:
        stmt = stmt.where(PiiVaultEncrypted.feedback_id == feedback_id)
    rows = list(db.scalars(stmt))
    item_ids = list({row.feedback_id for row in rows})
    items_by_id = {}
    if item_ids:
        for item in db.scalars(select(FeedbackItem).where(FeedbackItem.id.in_(item_ids))):
            items_by_id[item.id] = item
    now = datetime.now(timezone.utc)
    return [
        {
            "token_id": str(row.token_id),
            "feedback_id": str(row.feedback_id),
            "placeholder": row.placeholder,
            "entity_type": row.entity_type,
            "redacted_snippet": (
                items_by_id[row.feedback_id].redacted_original[:140]
                if row.feedback_id in items_by_id
                else None
            ),
            "expired": bool(row.expires_at and row.expires_at <= now),
            "expires_at": row.expires_at.isoformat() if row.expires_at else None,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


def reveal_token(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    token_id: UUID,
    actor_id: UUID,
) -> dict:
    row = db.get(PiiVaultEncrypted, {"workspace_id": workspace_id, "token_id": token_id})
    if row is None or (row.project_id and row.project_id != project_id):
        raise KeyError("token not found")
    if row.expires_at <= datetime.now(timezone.utc):
        raise TimeoutError("token expired")
    db.add(
        RedactionAudit(
            workspace_id=workspace_id,
            project_id=project_id,
            actor_id=actor_id,
            action="vault_reveal",
            feedback_id=row.feedback_id,
            token_id=token_id,
            entity_types=[row.entity_type],
        )
    )
    return {
        "token_id": str(token_id),
        "feedback_id": str(row.feedback_id),
        "placeholder": row.placeholder,
        "entity_type": row.entity_type,
        "original_value": decrypt_value(row.aes256_ciphertext),
        "value": decrypt_value(row.aes256_ciphertext),
        "expires_at": row.expires_at.isoformat(),
    }


def delete_vault_token(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    token_id: UUID,
    actor_id: UUID,
) -> dict:
    row = db.get(PiiVaultEncrypted, {"workspace_id": workspace_id, "token_id": token_id})
    if row is None or (row.project_id and row.project_id != project_id):
        raise KeyError("token not found")
    feedback_id = row.feedback_id
    placeholder = row.placeholder
    entity_type = row.entity_type
    db.delete(row)
    db.add(
        RedactionAudit(
            workspace_id=workspace_id,
            project_id=project_id,
            actor_id=actor_id,
            action="vault_delete",
            feedback_id=feedback_id,
            token_id=token_id,
            entity_types=[entity_type],
        )
    )
    db.flush()
    return {
        "deleted": True,
        "token_id": str(token_id),
        "feedback_id": str(feedback_id),
        "placeholder": placeholder,
        "entity_type": entity_type,
        "redacted_feedback_preserved": True,
    }


def delete_vault_for_feedback(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    feedback_id: UUID,
    actor_id: UUID,
) -> dict:
    rows = list(
        db.scalars(
            select(PiiVaultEncrypted).where(
                PiiVaultEncrypted.workspace_id == workspace_id,
                PiiVaultEncrypted.project_id == project_id,
                PiiVaultEncrypted.feedback_id == feedback_id,
            )
        )
    )
    entity_types = [row.entity_type for row in rows]
    deleted_count = len(rows)
    if deleted_count:
        db.execute(
            delete(PiiVaultEncrypted).where(
                PiiVaultEncrypted.workspace_id == workspace_id,
                PiiVaultEncrypted.project_id == project_id,
                PiiVaultEncrypted.feedback_id == feedback_id,
            )
        )
        db.add(
            RedactionAudit(
                workspace_id=workspace_id,
                project_id=project_id,
                actor_id=actor_id,
                action="vault_delete",
                feedback_id=feedback_id,
                token_id=None,
                entity_types=entity_types,
            )
        )
        db.flush()
    return {
        "deleted": True,
        "feedback_id": str(feedback_id),
        "deleted_count": deleted_count,
        "redacted_feedback_preserved": True,
    }
