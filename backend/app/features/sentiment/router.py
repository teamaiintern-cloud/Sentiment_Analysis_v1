"""Module 14.1-14.3 Sentiment, Taxonomy, Signals, Overrides & Hybrid Pipeline API (no RBAC)."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import SessionContext, get_session
from app.core.db import get_db
from app.features.sentiment.local_nlp import (
    classification_text,
    get_signals_for_item,
    intent_summary,
    list_labels_for_item,
    list_routing_rules,
    queue_for_intent,
    upsert_routing_rule,
)
from app.features.sentiment.overrides import (
    apply_aspect_override,
    apply_signal_override,
    latest_override,
    write_override,
)
from app.features.sentiment.pipeline import (
    analyze_item,
    apply_effective_overall,
    completeness,
    eligible_items,
    get_threshold,
    job_detail,
    refresh_insights,
    retry_failed,
    run_pipeline,
    set_threshold,
)
from app.features.sentiment.taxonomy import (
    activate_taxonomy,
    create_taxonomy_version,
    get_active_taxonomy,
    list_taxonomies,
    serialize_taxonomy,
)
from app.models import AspectLabel, FeedbackItem, SignalLabel
from app.models.schemas import (
    ClassifyBatchRequest,
    LabelOverrideRequest,
    RoutingRuleIn,
    SignalPatchRequest,
    TaxonomyCreateRequest,
    ThresholdUpdate,
)

router = APIRouter(prefix="/v1/sentiment", tags=["sentiment"])


def _item_for_session(db: Session, session: SessionContext, feedback_id: UUID) -> FeedbackItem:
    item = db.get(FeedbackItem, feedback_id)
    if item is None or item.workspace_id != session.workspace_id or item.project_id != session.project_id:
        raise HTTPException(status_code=404, detail="Feedback item not found")
    return item


# ── Taxonomies ──────────────────────────────────────────────────────────────

@router.post("/taxonomies")
def create_taxonomy(
    body: TaxonomyCreateRequest,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    themes = [theme.model_dump() for theme in body.themes] if body.themes else None
    row = create_taxonomy_version(
        db,
        workspace_id=session.workspace_id,
        project_id=session.project_id,
        themes=themes,
        synonyms_json=body.synonyms_json,
        regex_split_rules=body.regex_split_rules,
        exclusions_json=body.exclusions_json,
        activate=body.activate,
    )
    db.commit()
    return serialize_taxonomy(row)


@router.get("/taxonomies")
def get_taxonomies(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    rows = list_taxonomies(db, session.workspace_id, session.project_id)
    db.commit()
    return {"taxonomies": rows}


@router.get("/taxonomies/active")
def get_active(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    row = get_active_taxonomy(db, session.workspace_id, session.project_id)
    db.commit()
    return serialize_taxonomy(row)


@router.post("/taxonomies/{version}/activate")
def activate(
    version: int,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    try:
        row = activate_taxonomy(db, session.workspace_id, session.project_id, version)
        db.commit()
    except KeyError:
        db.rollback()
        raise HTTPException(status_code=404, detail="Taxonomy version not found")
    return serialize_taxonomy(row)


# ── Classification, Labels, Signals & Overrides ─────────────────────────────

@router.post("/classify-batch")
def classify_batch(
    body: ClassifyBatchRequest,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    taxonomy = get_active_taxonomy(db, session.workspace_id, session.project_id)
    items = eligible_items(
        db,
        workspace_id=session.workspace_id,
        project_id=session.project_id,
        feedback_ids=body.feedback_ids,
        include_competitor=body.include_competitor,
    )
    classified = []
    for item in items:
        job = analyze_item(db, item)
        signals = get_signals_for_item(db, item) or {}
        classified.append(
            {
                "feedback_id": str(item.id),
                "label_count": len(list_labels_for_item(db, item)),
                "intent": signals.get("stated_intent"),
                "overall_sentiment": item.overall_sentiment,
                "analysis_tier": item.analysis_tier,
                "analysis_status": item.analysis_status,
                "pipeline_trace": (job.pipeline_trace or job.path_json) if job else None,
            }
        )
    refresh_insights(db, session.workspace_id, session.project_id)
    db.commit()
    return {"classified": len(classified), "items": classified, "taxonomy_ver": taxonomy.version}


@router.get("/items/{feedback_id}/labels")
def get_labels(
    feedback_id: UUID,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    item = _item_for_session(db, session, feedback_id)
    detail = job_detail(db, session.workspace_id, session.project_id, feedback_id)
    return {
        "feedback_id": str(item.id),
        "text": item.redacted_original,
        "classified_text": classification_text(db, item),
        "analysis_status": item.analysis_status,
        "overall_sentiment": item.overall_sentiment,
        "overall_confidence": float(item.overall_confidence) if item.overall_confidence is not None else None,
        "analysis_tier": item.analysis_tier,
        "pipeline_trace": detail["pipeline_trace"] if detail else None,
        "labels": list_labels_for_item(db, item),
    }


@router.put("/labels/{label_id}/override")
def override_label(
    label_id: UUID,
    body: LabelOverrideRequest,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    label = db.get(AspectLabel, label_id)
    if label is None or label.workspace_id != session.workspace_id or label.project_id != session.project_id:
        raise HTTPException(status_code=404, detail="Label not found")
    current = apply_aspect_override(label, latest_override(db, session.workspace_id, "aspect_labels", label.id))
    new_val = {
        "theme_id": body.theme_id or current["theme_id"],
        "polarity": body.polarity or current["polarity"],
        "quote_text": body.quote_text if body.quote_text is not None else current["quote_text"],
    }
    item = db.get(FeedbackItem, label.feedback_id)
    if new_val["quote_text"] and item is not None:
        source = item.redacted_original or ""
        classified = classification_text(db, item)
        if new_val["quote_text"].lower() not in classified.lower() and new_val["quote_text"].lower() not in source.lower():
            raise HTTPException(status_code=400, detail="Override quote must appear in the feedback text")
    write_override(
        db,
        workspace_id=session.workspace_id,
        project_id=session.project_id,
        target_table="aspect_labels",
        target_id=label.id,
        old_val=current,
        new_val=new_val,
        reviewer_id=session.user_id,
        reason=body.reason,
    )
    if item is not None:
        apply_effective_overall(db, item)
    db.commit()
    return apply_aspect_override(label, latest_override(db, session.workspace_id, "aspect_labels", label.id))


@router.get("/intents/summary")
def get_intent_summary(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    return intent_summary(db, session.workspace_id, session.project_id)


@router.get("/items/{feedback_id}/signals")
def get_signals(
    feedback_id: UUID,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    item = _item_for_session(db, session, feedback_id)
    payload = get_signals_for_item(db, item)
    if payload is None:
        raise HTTPException(status_code=404, detail="Signals not found")
    return payload


@router.patch("/items/{feedback_id}/signals")
def patch_signals(
    feedback_id: UUID,
    body: SignalPatchRequest,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    item = _item_for_session(db, session, feedback_id)
    row = db.scalar(
        select(SignalLabel).where(
            SignalLabel.workspace_id == session.workspace_id,
            SignalLabel.feedback_id == item.id,
        )
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Signals not found")
    current = apply_signal_override(row, latest_override(db, session.workspace_id, "signal_labels", row.id))
    new_val = dict(current)
    changed = {}
    if body.stated_intent is not None:
        new_val["stated_intent"] = body.stated_intent
        new_val["suggested_queue"] = queue_for_intent(db, session.workspace_id, session.project_id, body.stated_intent)
        changed["stated_intent"] = body.stated_intent
        changed["suggested_queue"] = new_val["suggested_queue"]
    if body.inferred_tone is not None:
        new_val["inferred_tone"] = body.inferred_tone
        changed["inferred_tone"] = body.inferred_tone
    if body.entities_json is not None:
        new_val["entities_json"] = body.entities_json
        changed["entities_json"] = body.entities_json
    write_override(
        db,
        workspace_id=session.workspace_id,
        project_id=session.project_id,
        target_table="signal_labels",
        target_id=row.id,
        old_val=current,
        new_val={
            "stated_intent": new_val["stated_intent"],
            "inferred_tone": new_val["inferred_tone"],
            "entities_json": new_val["entities_json"],
            "suggested_queue": new_val["suggested_queue"],
            "changed_fields": sorted(changed),
        },
        reviewer_id=session.user_id,
        reason=body.reason,
    )
    db.commit()
    return apply_signal_override(row, latest_override(db, session.workspace_id, "signal_labels", row.id))


@router.post("/routing-rules")
def create_routing_rule(
    body: RoutingRuleIn,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    payload = upsert_routing_rule(
        db,
        session.workspace_id,
        session.project_id,
        body.intent,
        body.queue,
        body.active,
    )
    db.commit()
    return payload


@router.get("/routing-rules")
def get_routing_rules(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    rows = list_routing_rules(db, session.workspace_id, session.project_id)
    db.commit()
    return {"rules": rows}


# ── Hybrid Pipeline Control & Trace ─────────────────────────────────────────

@router.post("/pipeline/run")
def pipeline_run(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    payload = run_pipeline(db, session.workspace_id, session.project_id)
    db.commit()
    return payload


@router.get("/pipeline/completeness")
def pipeline_completeness(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    payload = completeness(db, session.workspace_id, session.project_id)
    db.commit()
    return payload


@router.get("/pipeline/threshold")
def pipeline_get_threshold(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    row = get_threshold(db, session.workspace_id, session.project_id)
    db.commit()
    return {"tau": float(row.tau)}


@router.put("/pipeline/threshold")
def pipeline_threshold(
    body: ThresholdUpdate,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    row = set_threshold(db, session.workspace_id, session.project_id, body.tau)
    db.commit()
    return {"tau": float(row.tau)}


@router.post("/pipeline/retry-failed")
def pipeline_retry(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    payload = retry_failed(db, session.workspace_id, session.project_id)
    db.commit()
    return payload


@router.get("/pipeline/jobs/{feedback_id}")
def pipeline_job(
    feedback_id: UUID,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    payload = job_detail(db, session.workspace_id, session.project_id, feedback_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Feedback item not found")
    db.commit()
    return payload
