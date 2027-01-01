"""Deterministic highlight cards from SQL counts (Module 14.4)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.features.insights.theme_metrics import in_window, labeled_aspects, parse_window
from app.features.insights.track_b import draft_highlight_narrative, track_b_enabled
from app.models import FeedbackItem, FeedbackSource, Highlight, Observation, ObservationMember


def _observation_stats(db: Session, obs: Observation, aspects_by_feedback: dict) -> dict:
    members = list(
        db.scalars(
            select(ObservationMember).where(
                ObservationMember.obs_id == obs.obs_id,
                ObservationMember.excluded.is_(False),
            )
        )
    )
    feedback_ids = []
    seen = set()
    evidence = []
    split = {"positive": 0, "negative": 0, "neutral": 0, "mixed": 0}
    dataset_type = obs.dataset_type or "owned"
    for member in members:
        if member.feedback_id in seen:
            continue
        item = db.get(FeedbackItem, member.feedback_id)
        if item is None or item.status != "accepted" or item.dataset_type != dataset_type:
            continue
        source = db.get(FeedbackSource, item.source_id)
        if source is None or source.status == "revoked" or source.revoked_at is not None:
            continue
        seen.add(member.feedback_id)
        feedback_ids.append(member.feedback_id)
        polarities = aspects_by_feedback.get((obs.theme_id, member.feedback_id), set())
        if "positive" in polarities and "negative" in polarities:
            polarity = "mixed"
        elif "negative" in polarities:
            polarity = "negative"
        elif "positive" in polarities:
            polarity = "positive"
        elif "mixed" in polarities:
            polarity = "mixed"
        else:
            polarity = "neutral"
        split[polarity] += 1
        evidence.append(
            {
                "feedback_id": str(member.feedback_id),
                "quote_text": member.quote_text,
                "redacted_text": item.redacted_original,
            }
        )
    unique_count = len(feedback_ids)
    negative_share = None if unique_count == 0 else round(100.0 * split["negative"] / unique_count, 1)
    return {
        "unique_count": unique_count,
        "sentiment_split": split,
        "negative_share": negative_share,
        "evidence": evidence,
        "feedback_ids": feedback_ids,
    }


def _prior_observation_ids(obs: Observation, prior_aspects: list[dict]) -> set[UUID]:
    terms = [part.strip().lower() for part in (obs.title or "").split("/") if part.strip()]
    ids: set[UUID] = set()
    for row in prior_aspects:
        if row["theme_id"] != obs.theme_id:
            continue
        quote = (row["quote_text"] or "").lower()
        if terms and any(term in quote for term in terms):
            ids.add(row["feedback_id"])
        elif not terms:
            ids.add(row["feedback_id"])
    return ids


def refresh_highlights(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    *,
    lookback_days: int | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> list[dict]:
    start, end, prior_start, prior_end = parse_window(
        window_start=window_start, window_end=window_end, lookback_days=lookback_days
    )
    aspects = labeled_aspects(db, workspace_id, project_id, dataset_type="owned")
    aspects_by_feedback: dict[tuple[str, UUID], set[str]] = {}
    prior_theme_ids: dict[str, set[UUID]] = {}
    current_theme_ids: dict[str, set[UUID]] = {}
    prior_aspects = []
    for row in aspects:
        key = (row["theme_id"], row["feedback_id"])
        aspects_by_feedback.setdefault(key, set()).add(row["polarity"] or "neutral")
        if in_window(row["item"], start, end):
            current_theme_ids.setdefault(row["theme_id"], set()).add(row["feedback_id"])
        if in_window(row["item"], prior_start, prior_end):
            prior_theme_ids.setdefault(row["theme_id"], set()).add(row["feedback_id"])
            prior_aspects.append(row)

    db.execute(
        delete(Highlight).where(
            Highlight.workspace_id == workspace_id,
            Highlight.project_id == project_id,
        )
    )
    observations = list(
        db.scalars(
            select(Observation).where(
                Observation.workspace_id == workspace_id,
                Observation.project_id == project_id,
                Observation.status == "active",
                Observation.dataset_type == "owned",
            )
        )
    )
    cards = []
    ranked = []
    prior_has_data = bool(prior_theme_ids)
    for obs in observations:
        stats = _observation_stats(db, obs, aspects_by_feedback)
        prior_ids = _prior_observation_ids(obs, prior_aspects)
        prior_count = len(prior_ids) if prior_has_data else None
        current_theme_count = len(current_theme_ids.get(obs.theme_id, set()))
        unique_delta = None if not aspects or prior_count is None else stats["unique_count"] - prior_count
        current_share = stats["negative_share"]
        prior_neg = 0
        prior_total = 0
        for feedback_id in prior_ids:
            polarities = aspects_by_feedback.get((obs.theme_id, feedback_id), set())
            prior_total += 1
            if "negative" in polarities:
                prior_neg += 1
        prior_obs_share = round(100.0 * prior_neg / prior_total, 1) if prior_total else None
        pp_delta = None
        if current_share is not None and prior_obs_share is not None:
            pp_delta = round(current_share - prior_obs_share, 1)
        rising = 1 if (pp_delta or 0) > 0 or (unique_delta or 0) > 0 else 0
        ranked.append(
            (
                rising,
                stats["sentiment_split"]["negative"],
                pp_delta or 0,
                stats["unique_count"],
                obs,
                stats,
                prior_count,
                current_theme_count,
                pp_delta,
                unique_delta,
            )
        )

    ranked.sort(key=lambda row: (row[0], row[1], row[2], row[3]), reverse=True)
    for (
        _rising,
        _neg,
        _pp,
        unique_count,
        obs,
        stats,
        prior_count,
        current_theme_count,
        pp_delta,
        unique_delta,
    ) in ranked[:8]:
        if unique_count <= 0:
            continue
        title = (
            f"Associated with {obs.title}: {unique_count} unique comments "
            f"from {start.date().isoformat()} to {end.date().isoformat()}"
        )
        period_delta = {
            "unique_count_delta": unique_delta,
            "negative_share_pp_delta": pp_delta,
            "prior_theme_unique_count": prior_count if aspects and prior_has_data else None,
            "current_theme_unique_count": current_theme_count if aspects else None,
            "prior_observation_unique_count": prior_count if aspects and prior_has_data else None,
        }
        narrative = draft_highlight_narrative(
            {"title": title, "unique_count": unique_count, "period_delta": period_delta}
        )
        row = Highlight(
            workspace_id=workspace_id,
            project_id=project_id,
            theme_id=obs.theme_id,
            observation_id=obs.obs_id,
            title=narrative or title,
            unique_count=unique_count,
            sentiment_split=stats["sentiment_split"],
            period_delta=period_delta,
            evidence_refs=stats["evidence"][:5],
            window_start=start,
            window_end=end,
        )
        db.add(row)
        cards.append(row)
    db.flush()
    return [serialize_highlight(row) for row in cards]


def serialize_highlight(row: Highlight) -> dict:
    return {
        "id": str(row.id),
        "theme_id": row.theme_id,
        "observation_id": str(row.observation_id) if row.observation_id else None,
        "title": row.title,
        "unique_count": row.unique_count,
        "sentiment_split": row.sentiment_split,
        "period_delta": row.period_delta,
        "evidence_refs": row.evidence_refs,
        "window_start": row.window_start.isoformat() if row.window_start else None,
        "window_end": row.window_end.isoformat() if row.window_end else None,
        "association_only": True,
        "track": "B" if track_b_enabled() else "A",
    }


def list_highlights(db: Session, workspace_id: UUID, project_id: UUID) -> list[dict]:
    rows = list(
        db.scalars(
            select(Highlight)
            .where(Highlight.workspace_id == workspace_id, Highlight.project_id == project_id)
            .order_by(Highlight.created_at.asc(), Highlight.unique_count.desc().nulls_last())
        )
    )
    if not rows:
        return refresh_highlights(db, workspace_id, project_id)
    return [serialize_highlight(row) for row in rows]
