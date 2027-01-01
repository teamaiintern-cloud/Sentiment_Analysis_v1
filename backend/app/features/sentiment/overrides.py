"""Immutable human overrides. Later reads and theme rollups always apply the latest override."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AspectLabel, LabelOverride, SignalLabel


def latest_override(db: Session, workspace_id: UUID, target_table: str, target_id: UUID) -> LabelOverride | None:
    return db.scalar(
        select(LabelOverride)
        .where(
            LabelOverride.workspace_id == workspace_id,
            LabelOverride.target_table == target_table,
            LabelOverride.target_id == target_id,
        )
        .order_by(LabelOverride.created_at.desc())
        .limit(1)
    )


def write_override(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    target_table: str,
    target_id: UUID,
    old_val: dict,
    new_val: dict,
    reviewer_id: UUID,
    reason: str,
) -> LabelOverride:
    row = LabelOverride(
        workspace_id=workspace_id,
        project_id=project_id,
        target_table=target_table,
        target_id=target_id,
        old_val_json=old_val,
        new_val_json=new_val,
        reviewer_id=reviewer_id,
        reason=reason,
    )
    db.add(row)
    db.flush()
    return row


def apply_aspect_override(label: AspectLabel, override: LabelOverride | None) -> dict:
    payload = {
        "id": str(label.id),
        "feedback_id": str(label.feedback_id),
        "taxonomy_ver": label.taxonomy_ver,
        "theme_id": label.theme_id,
        "polarity": label.polarity,
        "quote_text": label.quote_text,
        "quote_start": label.quote_start,
        "quote_end": label.quote_end,
        "tier": label.tier,
        "confidence": float(label.confidence) if label.confidence is not None else None,
        "model_ver": label.model_ver,
        "needs_review": label.needs_review,
        "sku_id": str(label.sku_id) if label.sku_id else None,
        "product_ref": label.product_ref,
        "overridden": False,
        "ai_theme_id": label.theme_id,
        "ai_polarity": label.polarity,
        "ai_quote_text": label.quote_text,
    }
    if override:
        payload.update(
            {
                k: v
                for k, v in (override.new_val_json or {}).items()
                if k in {"theme_id", "polarity", "quote_text"}
            }
        )
        payload["overridden"] = True
        payload["override_reason"] = override.reason
        payload["override_reviewer_id"] = str(override.reviewer_id)
        payload["override_at"] = override.created_at.isoformat() if override.created_at else None
    return payload


def apply_signal_override(label: SignalLabel, override: LabelOverride | None) -> dict:
    payload = {
        "id": str(label.id),
        "feedback_id": str(label.feedback_id),
        "stated_intent": label.stated_intent,
        "intent_conf": float(label.intent_conf) if label.intent_conf is not None else None,
        "inferred_tone": label.inferred_tone,
        "entities_json": label.entities_json,
        "suggested_queue": label.suggested_queue,
        "model_ver": label.model_ver,
        "overridden": False,
        "ai_stated_intent": label.stated_intent,
        "ai_inferred_tone": label.inferred_tone,
        "ai_entities_json": label.entities_json,
        "ai_suggested_queue": label.suggested_queue,
    }
    if override:
        new_val = override.new_val_json or {}
        for key in ("stated_intent", "inferred_tone", "entities_json", "suggested_queue"):
            if key in new_val:
                payload[key] = new_val[key]
        payload["overridden"] = True
        payload["override_reason"] = override.reason
        payload["override_reviewer_id"] = str(override.reviewer_id)
        payload["override_at"] = override.created_at.isoformat() if override.created_at else None
        payload["override_fields"] = list(
            new_val.get("changed_fields")
            or [key for key in ("stated_intent", "inferred_tone", "entities_json") if key in new_val]
        )
    return payload
