"""Themes, Observations, Highlights & Curation API routers (Modules 14.4-14.5, no RBAC)."""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.auth import SessionContext, get_session
from app.core.db import get_db
from app.features.insights.clustering import rebuild_observations
from app.features.insights.curation import (
    exclude_snippet,
    link_feedback,
    list_observations,
    list_revisions,
    merge_hints,
    merge_observations,
    observation_evidence,
    rename_observation,
    resolve_observation,
    rollback_revision,
    serialize_observation,
    set_lookback,
)
from app.features.insights.highlights import list_highlights, refresh_highlights
from app.features.insights.theme_metrics import list_theme_metrics, theme_detail
from app.models.schemas import (
    ExcludeSnippetRequest,
    LinkObservationRequest,
    LookbackRequest,
    MergeObservationsRequest,
    RebuildRequest,
    RenameObservationRequest,
    RollbackRequest,
)

themes_router = APIRouter(prefix="/v1/sentiment/themes", tags=["themes"])
highlights_router = APIRouter(prefix="/v1/sentiment/highlights", tags=["highlights"])
sentiment_obs_router = APIRouter(prefix="/v1/sentiment/observations", tags=["observations"])
curation_router = APIRouter(prefix="/v1/observations", tags=["observation-curation"])


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@themes_router.get("")
def get_themes(
    window_start: str | None = None,
    window_end: str | None = None,
    lookback_days: int | None = None,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    payload = list_theme_metrics(
        db,
        session.workspace_id,
        session.project_id,
        window_start=_parse_dt(window_start),
        window_end=_parse_dt(window_end),
        lookback_days=lookback_days,
    )
    db.commit()
    return payload


@themes_router.get("/{theme_id}")
def get_theme(
    theme_id: str,
    window_start: str | None = None,
    window_end: str | None = None,
    lookback_days: int | None = None,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    payload = theme_detail(
        db,
        session.workspace_id,
        session.project_id,
        theme_id,
        window_start=_parse_dt(window_start),
        window_end=_parse_dt(window_end),
        lookback_days=lookback_days,
    )
    if payload is None:
        raise HTTPException(status_code=404, detail="Theme not found")
    payload["observations"] = list_observations(db, session.workspace_id, session.project_id, theme_id=theme_id)
    db.commit()
    return payload


@highlights_router.get("")
def get_highlights(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    rows = list_highlights(db, session.workspace_id, session.project_id)
    db.commit()
    return {"highlights": rows}


@sentiment_obs_router.get("")
def sentiment_list_observations(
    theme_id: str | None = None,
    dataset_type: str | None = "owned",
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    return {
        "observations": list_observations(
            db, session.workspace_id, session.project_id, theme_id=theme_id, dataset_type=dataset_type
        )
    }


@sentiment_obs_router.post("/rebuild")
def sentiment_rebuild(
    body: RebuildRequest | None = None,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    payload = body or RebuildRequest()
    result = rebuild_observations(
        db,
        session.workspace_id,
        session.project_id,
        theme_id=payload.theme_id,
        lookback_days=payload.lookback_days,
        dataset_type="owned",
        algorithm=payload.algorithm,
    )
    competitor = rebuild_observations(
        db,
        session.workspace_id,
        session.project_id,
        theme_id=payload.theme_id,
        lookback_days=payload.lookback_days,
        dataset_type="competitor",
        algorithm=payload.algorithm,
    )
    result["competitor_created"] = competitor["created"]
    highlights = refresh_highlights(
        db,
        session.workspace_id,
        session.project_id,
        lookback_days=payload.lookback_days,
    )
    db.commit()
    result["highlights"] = len(highlights)
    return result


@sentiment_obs_router.get("/{obs_id}")
def sentiment_get_observation(
    obs_id: UUID,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    obs = resolve_observation(db, session.workspace_id, session.project_id, obs_id)
    return serialize_observation(db, obs, requested_id=obs_id)


@sentiment_obs_router.get("/{obs_id}/evidence")
def sentiment_observation_evidence(
    obs_id: UUID,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    obs = resolve_observation(db, session.workspace_id, session.project_id, obs_id)
    return observation_evidence(db, obs)


@curation_router.get("")
def curation_list(
    theme_id: str | None = None,
    dataset_type: str | None = "owned",
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    return {
        "observations": list_observations(
            db, session.workspace_id, session.project_id, theme_id=theme_id, dataset_type=dataset_type
        )
    }


@curation_router.get("/merge-hints")
def curation_merge_hints(
    observation_id: UUID,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    obs = resolve_observation(db, session.workspace_id, session.project_id, observation_id)
    return {"observation_id": str(obs.obs_id), "hints": merge_hints(db, obs)}


@curation_router.post("/merge")
def curation_merge(
    body: MergeObservationsRequest,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    payload = merge_observations(
        db,
        workspace_id=session.workspace_id,
        project_id=session.project_id,
        source_id=body.source_id,
        target_id=body.target_id,
        actor_id=session.user_id,
        reason=body.reason,
    )
    db.commit()
    return payload


@curation_router.get("/{obs_id}")
def curation_get(
    obs_id: UUID,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    obs = resolve_observation(db, session.workspace_id, session.project_id, obs_id)
    payload = serialize_observation(db, obs, requested_id=obs_id)
    payload["evidence"] = observation_evidence(db, obs)["evidence"]
    payload["merge_hints"] = merge_hints(db, obs)
    payload["revisions"] = list_revisions(db, obs)
    return payload


@curation_router.get("/{obs_id}/merge-hints")
def curation_observation_merge_hints(
    obs_id: UUID,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    obs = resolve_observation(db, session.workspace_id, session.project_id, obs_id)
    return {"observation_id": str(obs.obs_id), "hints": merge_hints(db, obs)}


@curation_router.patch("/{obs_id}")
def curation_rename(
    obs_id: UUID,
    body: RenameObservationRequest,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    if body.title is None and body.lookback_days is None:
        raise HTTPException(status_code=400, detail="PATCH requires a title or lookback_days")
    obs = resolve_observation(db, session.workspace_id, session.project_id, obs_id)
    payload = rename_observation(
        db,
        obs,
        body.title,
        session.user_id,
        body.reason,
        lookback_days=body.lookback_days,
    )
    db.commit()
    return payload


@curation_router.post("/{obs_id}/link")
def curation_link(
    obs_id: UUID,
    body: LinkObservationRequest,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    obs = resolve_observation(db, session.workspace_id, session.project_id, obs_id)
    payload = link_feedback(db, obs, body.feedback_id, session.user_id, body.reason, body.quote_text)
    db.commit()
    return payload


@curation_router.post("/{obs_id}/exclude-snippet")
def curation_exclude(
    obs_id: UUID,
    body: ExcludeSnippetRequest,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    obs = resolve_observation(db, session.workspace_id, session.project_id, obs_id)
    payload = exclude_snippet(db, obs, body.feedback_id, session.user_id, body.reason, excluded=True)
    db.commit()
    return payload


@curation_router.post("/{obs_id}/restore-snippet")
def curation_restore(
    obs_id: UUID,
    body: ExcludeSnippetRequest,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    obs = resolve_observation(db, session.workspace_id, session.project_id, obs_id)
    payload = exclude_snippet(db, obs, body.feedback_id, session.user_id, body.reason, excluded=False)
    db.commit()
    return payload


@curation_router.get("/{obs_id}/revisions")
def curation_revisions(
    obs_id: UUID,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    obs = resolve_observation(db, session.workspace_id, session.project_id, obs_id)
    return {"revisions": list_revisions(db, obs)}


@curation_router.post("/{obs_id}/rollback/{rev_id}")
def curation_rollback(
    obs_id: UUID,
    rev_id: UUID,
    body: RollbackRequest | None = None,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    payload = rollback_revision(
        db,
        workspace_id=session.workspace_id,
        project_id=session.project_id,
        obs_id=obs_id,
        rev_id=rev_id,
        actor_id=session.user_id,
        reason=(body.reason if body else "rollback"),
    )
    db.commit()
    return payload


@curation_router.put("/{obs_id}/lookback")
def curation_lookback(
    obs_id: UUID,
    body: LookbackRequest,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    obs = resolve_observation(db, session.workspace_id, session.project_id, obs_id)
    payload = set_lookback(db, obs, body.lookback_days, session.user_id, body.reason)
    db.commit()
    return payload
