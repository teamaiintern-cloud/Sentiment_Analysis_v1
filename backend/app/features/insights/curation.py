"""Observation curation: rename, link, merge, exclude, lookback, rollback (Module 14.5)."""

from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.features.insights.clustering import centroid_similarity, recompute_centroid, unique_member_count
from app.features.insights.highlights import refresh_highlights
from app.models import (
    AspectLabel,
    FeedbackItem,
    FeedbackSource,
    Observation,
    ObservationAlias,
    ObservationMember,
    ObservationRevision,
)


def resolve_observation(db: Session, workspace_id: UUID, project_id: UUID, obs_id: UUID) -> Observation:
    current = obs_id
    seen = set()
    while current not in seen:
        seen.add(current)
        alias = db.get(ObservationAlias, current)
        if alias and alias.workspace_id == workspace_id and alias.project_id == project_id:
            current = alias.new_obs_id
            continue
        break
    row = db.get(Observation, current)
    if row is None or row.workspace_id != workspace_id or row.project_id != project_id:
        raise HTTPException(status_code=404, detail="Observation not found")
    return row


def snapshot_observation(db: Session, obs: Observation) -> dict:
    members = list(db.scalars(select(ObservationMember).where(ObservationMember.obs_id == obs.obs_id)))
    return {
        "observation": {
            "obs_id": str(obs.obs_id),
            "theme_id": obs.theme_id,
            "title": obs.title,
            "status": obs.status,
            "lookback_days": obs.lookback_days,
            "tfidf_centroid": obs.tfidf_centroid,
            "taxonomy_ver": obs.taxonomy_ver,
        },
        "members": [
            {
                "feedback_id": str(row.feedback_id),
                "quote_text": row.quote_text,
                "aspect_label_id": str(row.aspect_label_id) if row.aspect_label_id else None,
                "excluded": row.excluded,
            }
            for row in members
        ],
    }


def write_revision(
    db: Session,
    *,
    obs: Observation,
    action: str,
    before: dict,
    after: dict,
    actor_id: UUID,
    reason: str,
) -> ObservationRevision:
    row = ObservationRevision(
        workspace_id=obs.workspace_id,
        project_id=obs.project_id,
        obs_id=obs.obs_id,
        action=action,
        before_json=before,
        after_json=after,
        actor_id=actor_id,
        reason=reason,
    )
    db.add(row)
    db.flush()
    return row


def serialize_observation(db: Session, obs: Observation, requested_id: UUID | None = None) -> dict:
    members = list(db.scalars(select(ObservationMember).where(ObservationMember.obs_id == obs.obs_id)))
    visible = [row for row in members if not row.excluded]
    unique_ids = {row.feedback_id for row in visible}
    return {
        "id": str(obs.obs_id),
        "requested_id": str(requested_id) if requested_id else str(obs.obs_id),
        "aliased": bool(requested_id and requested_id != obs.obs_id),
        "theme_id": obs.theme_id,
        "title": obs.title,
        "status": obs.status,
        "lookback_days": obs.lookback_days,
        "unique_count": len(unique_ids),
        "member_count": len(visible),
        "window_start": obs.window_start.isoformat() if obs.window_start else None,
        "window_end": obs.window_end.isoformat() if obs.window_end else None,
        "taxonomy_ver": obs.taxonomy_ver,
        "dataset_type": obs.dataset_type,
        "members": [
            {
                "feedback_id": str(row.feedback_id),
                "quote_text": row.quote_text,
                "excluded": row.excluded,
            }
            for row in members
        ],
    }


def list_observations(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    *,
    theme_id: str | None = None,
    include_inactive: bool = False,
    dataset_type: str | None = "owned",
) -> list[dict]:
    stmt = select(Observation).where(
        Observation.workspace_id == workspace_id,
        Observation.project_id == project_id,
    )
    if not include_inactive:
        stmt = stmt.where(Observation.status == "active")
    if theme_id:
        stmt = stmt.where(Observation.theme_id == theme_id)
    if dataset_type:
        stmt = stmt.where(Observation.dataset_type == dataset_type)
    rows = list(db.scalars(stmt.order_by(Observation.created_at.desc())))
    return [serialize_observation(db, row) for row in rows]


def locate_quote_span(redacted: str, quote: str | None, start: int | None, end: int | None) -> tuple[int | None, int | None, bool]:
    text = redacted or ""
    needle = quote or ""
    if start is not None and end is not None and 0 <= start <= end <= len(text):
        span = text[start:end]
        if needle and (span == needle or span.lower() == needle.lower()):
            return start, end, True
        if not needle:
            return start, end, True
    if needle:
        idx = text.find(needle)
        if idx < 0:
            idx = text.lower().find(needle.lower())
        if idx >= 0:
            return idx, idx + len(needle), True
    return None, None, False


def _visible_member_item(db: Session, obs: Observation, member: ObservationMember) -> FeedbackItem | None:
    item = db.get(FeedbackItem, member.feedback_id)
    if item is None or item.workspace_id != obs.workspace_id or item.project_id != obs.project_id:
        return None
    if item.status != "accepted":
        return None
    if item.dataset_type != (obs.dataset_type or "owned"):
        return None
    source = db.get(FeedbackSource, item.source_id)
    if source is None or source.status == "revoked" or source.revoked_at is not None:
        return None
    return item


def observation_evidence(db: Session, obs: Observation) -> dict:
    members = list(
        db.scalars(
            select(ObservationMember).where(
                ObservationMember.obs_id == obs.obs_id,
                ObservationMember.excluded.is_(False),
            )
        )
    )
    evidence = []
    seen = set()
    for member in members:
        if member.feedback_id in seen:
            continue
        item = _visible_member_item(db, obs, member)
        if item is None:
            continue
        label = db.get(AspectLabel, member.aspect_label_id) if member.aspect_label_id else None
        quote = member.quote_text or (label.quote_text if label else None)
        start, end, verified = locate_quote_span(
            item.redacted_original,
            quote,
            label.quote_start if label else None,
            label.quote_end if label else None,
        )
        seen.add(member.feedback_id)
        evidence.append(
            {
                "feedback_id": str(item.id),
                "quote_text": quote,
                "quote_start": start,
                "quote_end": end,
                "quote_verified": verified,
                "redacted_text": item.redacted_original,
                "dataset_type": item.dataset_type,
            }
        )
    return {
        "observation_id": str(obs.obs_id),
        "unique_count": len(seen),
        "evidence": evidence,
    }


def merge_hints(db: Session, obs: Observation) -> list[dict]:
    others = list(
        db.scalars(
            select(Observation).where(
                Observation.workspace_id == obs.workspace_id,
                Observation.project_id == obs.project_id,
                Observation.status == "active",
                Observation.theme_id == obs.theme_id,
                Observation.obs_id != obs.obs_id,
            )
        )
    )
    hints = []
    for other in others:
        score = centroid_similarity(obs.tfidf_centroid, other.tfidf_centroid)
        if score <= 0:
            left_quotes = [
                m.quote_text or ""
                for m in db.scalars(
                    select(ObservationMember).where(
                        ObservationMember.obs_id == obs.obs_id, ObservationMember.excluded.is_(False)
                    )
                )
            ]
            right_quotes = [
                m.quote_text or ""
                for m in db.scalars(
                    select(ObservationMember).where(
                        ObservationMember.obs_id == other.obs_id, ObservationMember.excluded.is_(False)
                    )
                )
            ]
            score = centroid_similarity(recompute_centroid(left_quotes), recompute_centroid(right_quotes))
        hints.append({"observation_id": str(other.obs_id), "title": other.title, "similarity": round(score, 4)})
    hints.sort(key=lambda row: row["similarity"], reverse=True)
    return hints


def _refresh_centroid(db: Session, obs: Observation) -> None:
    quotes = [
        row.quote_text or ""
        for row in db.scalars(
            select(ObservationMember).where(
                ObservationMember.obs_id == obs.obs_id,
                ObservationMember.excluded.is_(False),
            )
        )
    ]
    obs.tfidf_centroid = recompute_centroid(quotes)


def _after_change(db: Session, obs: Observation) -> None:
    _refresh_centroid(db, obs)
    refresh_highlights(db, obs.workspace_id, obs.project_id, lookback_days=obs.lookback_days)


def rename_observation(db: Session, obs: Observation, title: str, actor_id: UUID, reason: str) -> dict:
    before = snapshot_observation(db, obs)
    obs.title = title
    db.flush()
    after = snapshot_observation(db, obs)
    write_revision(db, obs=obs, action="rename", before=before, after=after, actor_id=actor_id, reason=reason)
    _after_change(db, obs)
    return serialize_observation(db, obs)


def link_feedback(
    db: Session,
    obs: Observation,
    feedback_id: UUID,
    actor_id: UUID,
    reason: str,
    quote_text: str | None = None,
) -> dict:
    item = db.get(FeedbackItem, feedback_id)
    if item is None or item.workspace_id != obs.workspace_id or item.project_id != obs.project_id:
        raise HTTPException(status_code=404, detail="Feedback item not found")
    if item.dataset_type != (obs.dataset_type or "owned"):
        raise HTTPException(status_code=400, detail="Feedback dataset must match the observation dataset")
    before = snapshot_observation(db, obs)
    existing = db.scalar(
        select(ObservationMember).where(
            ObservationMember.obs_id == obs.obs_id,
            ObservationMember.feedback_id == feedback_id,
        )
    )
    if existing is None:
        db.add(
            ObservationMember(
                workspace_id=obs.workspace_id,
                project_id=obs.project_id,
                obs_id=obs.obs_id,
                feedback_id=feedback_id,
                quote_text=quote_text or item.redacted_original,
                excluded=False,
            )
        )
    else:
        existing.excluded = False
        if quote_text:
            existing.quote_text = quote_text
    db.flush()
    after = snapshot_observation(db, obs)
    write_revision(db, obs=obs, action="link", before=before, after=after, actor_id=actor_id, reason=reason)
    _after_change(db, obs)
    return serialize_observation(db, obs)


def merge_observations(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    source_id: UUID,
    target_id: UUID,
    actor_id: UUID,
    reason: str,
) -> dict:
    source = resolve_observation(db, workspace_id, project_id, source_id)
    target = resolve_observation(db, workspace_id, project_id, target_id)
    if source.obs_id == target.obs_id:
        raise HTTPException(status_code=400, detail="Cannot merge an observation into itself")
    if source.theme_id != target.theme_id:
        raise HTTPException(status_code=400, detail="Observations must share a theme")
    if (source.dataset_type or "owned") != (target.dataset_type or "owned"):
        raise HTTPException(status_code=400, detail="Owned and competitor observations cannot be merged")
    before = {"source": snapshot_observation(db, source), "target": snapshot_observation(db, target)}
    target_members = {
        row.feedback_id: row
        for row in db.scalars(select(ObservationMember).where(ObservationMember.obs_id == target.obs_id))
    }
    source_members = list(db.scalars(select(ObservationMember).where(ObservationMember.obs_id == source.obs_id)))
    for member in source_members:
        existing = target_members.get(member.feedback_id)
        if existing is None:
            db.add(
                ObservationMember(
                    workspace_id=workspace_id,
                    project_id=project_id,
                    obs_id=target.obs_id,
                    feedback_id=member.feedback_id,
                    quote_text=member.quote_text,
                    aspect_label_id=member.aspect_label_id,
                    excluded=member.excluded,
                )
            )
        else:
            existing.excluded = bool(existing.excluded and member.excluded)
            if not existing.quote_text:
                existing.quote_text = member.quote_text
    source.status = "merged"
    alias = db.get(ObservationAlias, source.obs_id)
    if alias is None:
        db.add(
            ObservationAlias(
                workspace_id=workspace_id,
                project_id=project_id,
                old_obs_id=source.obs_id,
                new_obs_id=target.obs_id,
            )
        )
    else:
        alias.new_obs_id = target.obs_id
    db.flush()
    after = {"source": snapshot_observation(db, source), "target": snapshot_observation(db, target)}
    write_revision(db, obs=target, action="merge", before=before, after=after, actor_id=actor_id, reason=reason)
    _after_change(db, target)
    payload = serialize_observation(db, target)
    payload["merged_from"] = str(source.obs_id)
    payload["unique_count"] = unique_member_count(db, target.obs_id)
    return payload


def exclude_snippet(db: Session, obs: Observation, feedback_id: UUID, actor_id: UUID, reason: str) -> dict:
    member = db.scalar(
        select(ObservationMember).where(
            ObservationMember.obs_id == obs.obs_id,
            ObservationMember.feedback_id == feedback_id,
        )
    )
    if member is None:
        raise HTTPException(status_code=404, detail="Snippet membership not found")
    before = snapshot_observation(db, obs)
    member.excluded = True
    db.flush()
    after = snapshot_observation(db, obs)
    write_revision(db, obs=obs, action="exclude", before=before, after=after, actor_id=actor_id, reason=reason)
    _after_change(db, obs)
    item = db.get(FeedbackItem, feedback_id)
    payload = serialize_observation(db, obs)
    payload["raw_feedback_present"] = item is not None
    return payload


def set_lookback(db: Session, obs: Observation, lookback_days: int, actor_id: UUID, reason: str) -> dict:
    if lookback_days < 1 or lookback_days > 365:
        raise HTTPException(status_code=400, detail="lookback_days must be between 1 and 365")
    before = snapshot_observation(db, obs)
    obs.lookback_days = lookback_days
    db.flush()
    after = snapshot_observation(db, obs)
    write_revision(db, obs=obs, action="lookback", before=before, after=after, actor_id=actor_id, reason=reason)
    _after_change(db, obs)
    return serialize_observation(db, obs)


def _restore_snapshot(db: Session, workspace_id: UUID, project_id: UUID, snap: dict) -> Observation:
    data = snap["observation"]
    obs = db.get(Observation, UUID(data["obs_id"]))
    if obs is None:
        raise HTTPException(status_code=404, detail="Observation not found for rollback")
    obs.title = data["title"]
    obs.status = data["status"]
    obs.lookback_days = data["lookback_days"]
    obs.tfidf_centroid = data.get("tfidf_centroid")
    existing = {
        row.feedback_id: row
        for row in db.scalars(select(ObservationMember).where(ObservationMember.obs_id == obs.obs_id))
    }
    wanted = {UUID(row["feedback_id"]): row for row in snap.get("members") or []}
    for feedback_id, row in list(existing.items()):
        if feedback_id not in wanted:
            db.delete(row)
    for feedback_id, row in wanted.items():
        current = existing.get(feedback_id)
        aspect_id = UUID(row["aspect_label_id"]) if row.get("aspect_label_id") else None
        if current is None:
            db.add(
                ObservationMember(
                    workspace_id=workspace_id,
                    project_id=project_id,
                    obs_id=obs.obs_id,
                    feedback_id=feedback_id,
                    quote_text=row.get("quote_text"),
                    aspect_label_id=aspect_id,
                    excluded=bool(row.get("excluded")),
                )
            )
        else:
            current.quote_text = row.get("quote_text")
            current.excluded = bool(row.get("excluded"))
            current.aspect_label_id = aspect_id
    db.flush()
    return obs


def rollback_revision(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    obs_id: UUID,
    rev_id: UUID,
    actor_id: UUID,
    reason: str,
) -> dict:
    obs = resolve_observation(db, workspace_id, project_id, obs_id)
    revision = db.get(ObservationRevision, rev_id)
    if revision is None or revision.workspace_id != workspace_id or revision.project_id != project_id:
        raise HTTPException(status_code=404, detail="Revision not found")
    before_now = snapshot_observation(db, obs)
    before = revision.before_json or {}
    if revision.action == "merge" and "target" in before:
        target = _restore_snapshot(db, workspace_id, project_id, before["target"])
        source = _restore_snapshot(db, workspace_id, project_id, before["source"])
        alias = db.get(ObservationAlias, source.obs_id)
        if alias is not None:
            db.delete(alias)
        db.flush()
        after = snapshot_observation(db, target)
        write_revision(db, obs=target, action="rollback", before=before_now, after=after, actor_id=actor_id, reason=reason)
        _after_change(db, target)
        return serialize_observation(db, target)
    restored = _restore_snapshot(db, workspace_id, project_id, before if "observation" in before else before_now)
    after = snapshot_observation(db, restored)
    write_revision(db, obs=restored, action="rollback", before=before_now, after=after, actor_id=actor_id, reason=reason)
    _after_change(db, restored)
    return serialize_observation(db, restored)


def list_revisions(db: Session, obs: Observation) -> list[dict]:
    rows = list(
        db.scalars(
            select(ObservationRevision)
            .where(
                ObservationRevision.workspace_id == obs.workspace_id,
                ObservationRevision.obs_id == obs.obs_id,
            )
            .order_by(ObservationRevision.created_at.desc())
        )
    )
    return [
        {
            "id": str(row.id),
            "obs_id": str(row.obs_id),
            "action": row.action,
            "actor_id": str(row.actor_id),
            "reason": row.reason,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "before": row.before_json,
            "after": row.after_json,
        }
        for row in rows
    ]
