"""Local TF-IDF clustering for precision observations (Module 14.4)."""

from __future__ import annotations

import os
from datetime import datetime
from uuid import UUID

import numpy as np
from sklearn.cluster import DBSCAN, AgglomerativeClustering
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.features.insights.theme_metrics import (
    DEFAULT_LOOKBACK_DAYS,
    in_window,
    labeled_aspects,
    parse_window,
    sync_themes,
)
from app.features.insights.track_b import embed_aspect_phrases, track_b_enabled
from app.features.sentiment.taxonomy import get_active_taxonomy
from app.models import Observation, ObservationMember

MAX_FEATURES = 2048
DENSE_CLUSTER_LIMIT = 250
TWO_DOC_SIMILARITY = 0.35


def _vectorizer() -> TfidfVectorizer:
    return TfidfVectorizer(
        ngram_range=(1, 3),
        min_df=1,
        max_features=MAX_FEATURES,
        dtype=np.float32,
    )


def cluster_algorithm(requested: str | None = None) -> str:
    raw = (requested or os.getenv("INSIGHTS_CLUSTER_ALGORITHM") or "agglomerative").strip().lower()
    return raw if raw in {"agglomerative", "dbscan"} else "agglomerative"


def _cluster_labels(matrix, algorithm: str | None = None) -> np.ndarray:
    n = int(matrix.shape[0])
    if n <= 0:
        return np.array([], dtype=int)
    if n == 1:
        return np.array([0])
    if n == 2:
        sim = float(cosine_similarity(matrix[0:1], matrix[1:2])[0][0])
        return np.array([0, 0] if sim >= TWO_DOC_SIMILARITY else [0, 1])

    algo = cluster_algorithm(algorithm)
    # Cosine agglomerative / DBSCAN need a dense view. Cap features and only
    # densify the current theme's documents so Track A stays CPU/RAM bounded.
    dense = matrix.astype(np.float32, copy=False).toarray()
    if algo == "dbscan" or n > DENSE_CLUSTER_LIMIT:
        labels = DBSCAN(eps=0.55, min_samples=2, metric="cosine").fit_predict(dense)
        next_id = int(labels.max()) + 1 if labels.size and labels.max() >= 0 else 0
        remapped = []
        for label in labels:
            if int(label) < 0:
                remapped.append(next_id)
                next_id += 1
            else:
                remapped.append(int(label))
        return np.array(remapped, dtype=int)

    model = AgglomerativeClustering(
        n_clusters=None,
        distance_threshold=0.65,
        metric="cosine",
        linkage="average",
    )
    return model.fit_predict(dense)


def _title_from_centroid(vectorizer: TfidfVectorizer, centroid: np.ndarray, fallback: str) -> str:
    names = vectorizer.get_feature_names_out()
    if centroid.size == 0 or not names.size:
        return fallback[:80]
    order = np.argsort(centroid)[::-1]
    terms = [str(names[i]) for i in order[:3] if centroid[i] > 0]
    return " / ".join(terms) if terms else fallback[:80]


def _centroid_payload(vectorizer: TfidfVectorizer, centroid: np.ndarray) -> dict:
    names = vectorizer.get_feature_names_out()
    weights = {str(names[i]): float(centroid[i]) for i in range(len(names)) if centroid[i] > 0}
    return {"terms": weights, "track": "A"}


def centroid_similarity(left: dict | None, right: dict | None) -> float:
    left_terms = (left or {}).get("terms") or {}
    right_terms = (right or {}).get("terms") or {}
    keys = sorted(set(left_terms) | set(right_terms))
    if not keys:
        return 0.0
    a = np.array([float(left_terms.get(k, 0.0)) for k in keys])
    b = np.array([float(right_terms.get(k, 0.0)) for k in keys])
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom == 0:
        return 0.0
    return float(np.dot(a, b) / denom)


def recompute_centroid(quotes: list[str]) -> dict | None:
    texts = [q for q in quotes if q and q.strip()]
    if not texts:
        return None
    vectorizer = _vectorizer()
    try:
        matrix = vectorizer.fit_transform(texts)
    except ValueError:
        return None
    centroid = np.asarray(matrix.mean(axis=0)).ravel()
    return _centroid_payload(vectorizer, centroid)


def _maybe_track_b_vectors(docs: list[str]):
    if not track_b_enabled():
        return None
    return embed_aspect_phrases(docs)


def rebuild_observations(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    *,
    theme_id: str | None = None,
    lookback_days: int | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    dataset_type: str = "owned",
    algorithm: str | None = None,
) -> dict:
    sync_themes(db, workspace_id, project_id)
    taxonomy = get_active_taxonomy(db, workspace_id, project_id)
    start, end, _, _ = parse_window(
        window_start=window_start,
        window_end=window_end,
        lookback_days=lookback_days or DEFAULT_LOOKBACK_DAYS,
    )
    aspects = [
        row
        for row in labeled_aspects(
            db, workspace_id, project_id, dataset_type=dataset_type, start=start, end=end
        )
        if in_window(row["item"], start, end) and (theme_id is None or row["theme_id"] == theme_id)
    ]
    by_theme: dict[str, list[dict]] = {}
    for row in aspects:
        by_theme.setdefault(row["theme_id"], []).append(row)

    active = list(
        db.scalars(
            select(Observation).where(
                Observation.workspace_id == workspace_id,
                Observation.project_id == project_id,
                Observation.status == "active",
                Observation.dataset_type == dataset_type,
            )
        )
    )
    for obs in active:
        if theme_id and obs.theme_id != theme_id:
            continue
        obs.status = "archived"

    created = []
    used_algorithm = cluster_algorithm(algorithm)
    for current_theme, rows in by_theme.items():
        docs = []
        unique_rows = []
        seen = set()
        for row in rows:
            quote = (row["quote_text"] or row["item"].redacted_original or "").strip()
            if not quote:
                continue
            key = (row["feedback_id"], quote)
            if key in seen:
                continue
            seen.add(key)
            unique_rows.append(row)
            docs.append(quote)
        if not docs:
            continue
        # Track B embeddings are opt-in and unused unless a client is wired.
        _maybe_track_b_vectors(docs)
        vectorizer = _vectorizer()
        try:
            matrix = vectorizer.fit_transform(docs)
        except ValueError:
            continue
        if matrix.shape[1] == 0:
            continue
        labels = _cluster_labels(matrix, used_algorithm)
        for cluster_id in sorted(set(int(x) for x in labels)):
            indexes = [i for i, lab in enumerate(labels) if int(lab) == cluster_id]
            cluster_matrix = matrix[indexes]
            centroid = np.asarray(cluster_matrix.mean(axis=0)).ravel()
            fallback = docs[indexes[0]]
            obs = Observation(
                workspace_id=workspace_id,
                project_id=project_id,
                theme_id=current_theme,
                title=_title_from_centroid(vectorizer, centroid, fallback),
                tfidf_centroid=_centroid_payload(vectorizer, centroid),
                status="active",
                lookback_days=lookback_days or DEFAULT_LOOKBACK_DAYS,
                window_start=start,
                window_end=end,
                taxonomy_ver=taxonomy.version,
                dataset_type=dataset_type,
            )
            db.add(obs)
            db.flush()
            members_seen = set()
            for i in indexes:
                row = unique_rows[i]
                if row["feedback_id"] in members_seen:
                    continue
                members_seen.add(row["feedback_id"])
                db.add(
                    ObservationMember(
                        workspace_id=workspace_id,
                        project_id=project_id,
                        obs_id=obs.obs_id,
                        feedback_id=row["feedback_id"],
                        quote_text=row["quote_text"],
                        aspect_label_id=row["label_id"],
                        excluded=False,
                    )
                )
            obs.unique_count = len(members_seen)
            created.append(str(obs.obs_id))
    db.flush()
    return {
        "created": len(created),
        "observation_ids": created,
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "algorithm": used_algorithm,
        "track": "B" if track_b_enabled() else "A",
    }


def active_members(db: Session, obs_id: UUID, include_excluded: bool = False) -> list[ObservationMember]:
    stmt = select(ObservationMember).where(ObservationMember.obs_id == obs_id)
    if not include_excluded:
        stmt = stmt.where(ObservationMember.excluded.is_(False))
    return list(db.scalars(stmt))


def unique_member_count(db: Session, obs_id: UUID) -> int:
    return len({row.feedback_id for row in active_members(db, obs_id)})
