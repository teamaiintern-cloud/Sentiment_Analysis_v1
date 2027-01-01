"""Strategic theme metrics from aspect labels and human overrides (SQL counts only)."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.features.sentiment.overrides import apply_aspect_override
from app.features.sentiment.taxonomy import get_active_taxonomy
from app.models import (
    AspectLabel,
    EligibleOrderCohort,
    FeedbackItem,
    FeedbackSource,
    LabelOverride,
    ProductReturn,
    Theme,
)

DEFAULT_LOOKBACK_DAYS = 30
DRIVER_LIMIT = 5


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def parse_window(
    *,
    window_start: datetime | None,
    window_end: datetime | None,
    lookback_days: int | None,
) -> tuple[datetime, datetime, datetime, datetime]:
    end = window_end or utcnow()
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    days = lookback_days or DEFAULT_LOOKBACK_DAYS
    start = window_start or (end - timedelta(days=days))
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    span = end - start
    prior_end = start
    prior_start = start - span
    return start, end, prior_start, prior_end


def item_timestamp(item: FeedbackItem) -> datetime:
    stamp = item.observed_at or item.created_at
    if stamp.tzinfo is None:
        return stamp.replace(tzinfo=timezone.utc)
    return stamp


def in_window(item: FeedbackItem, start: datetime, end: datetime) -> bool:
    stamp = item_timestamp(item)
    return start <= stamp <= end


def item_stamp_expr():
    return func.coalesce(FeedbackItem.observed_at, FeedbackItem.created_at)


def sync_themes(db: Session, workspace_id: UUID, project_id: UUID) -> list[Theme]:
    taxonomy = get_active_taxonomy(db, workspace_id, project_id)
    existing = {
        row.theme_id: row
        for row in db.scalars(
            select(Theme).where(
                Theme.workspace_id == workspace_id,
                Theme.project_id == project_id,
                Theme.taxonomy_ver == taxonomy.version,
            )
        )
    }
    rows = []
    for theme in taxonomy.themes_json or []:
        theme_id = theme.get("theme_id")
        name = theme.get("name") or theme_id
        row = existing.get(theme_id)
        if row is None:
            row = Theme(
                workspace_id=workspace_id,
                project_id=project_id,
                theme_id=theme_id,
                name=name,
                taxonomy_ver=taxonomy.version,
            )
            db.add(row)
        else:
            row.name = name
        rows.append(row)
    db.flush()
    return rows


def latest_overrides_by_target(
    db: Session,
    workspace_id: UUID,
    target_table: str,
    target_ids: list[UUID],
) -> dict[UUID, LabelOverride]:
    if not target_ids:
        return {}
    rows = list(
        db.scalars(
            select(LabelOverride)
            .where(
                LabelOverride.workspace_id == workspace_id,
                LabelOverride.target_table == target_table,
                LabelOverride.target_id.in_(target_ids),
            )
            .order_by(LabelOverride.created_at.desc())
        )
    )
    latest: dict[UUID, LabelOverride] = {}
    for row in rows:
        latest.setdefault(row.target_id, row)
    return latest


def _visible_item_filters(
    workspace_id: UUID,
    project_id: UUID,
    dataset_type: str,
    start: datetime | None = None,
    end: datetime | None = None,
):
    filters = [
        FeedbackItem.workspace_id == workspace_id,
        FeedbackItem.project_id == project_id,
        FeedbackItem.status == "accepted",
        FeedbackItem.dataset_type == dataset_type,
        FeedbackSource.status != "revoked",
        FeedbackSource.revoked_at.is_(None),
    ]
    stamp = item_stamp_expr()
    if start is not None:
        filters.append(stamp >= start)
    if end is not None:
        filters.append(stamp <= end)
    return filters


def sql_theme_unique_counts(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    *,
    dataset_type: str = "owned",
    start: datetime | None = None,
    end: datetime | None = None,
) -> dict[str, int]:
    """COUNT(DISTINCT feedback_id) per stored theme_id before override remaps."""
    taxonomy = get_active_taxonomy(db, workspace_id, project_id)
    stmt = (
        select(AspectLabel.theme_id, func.count(func.distinct(AspectLabel.feedback_id)))
        .join(FeedbackItem, FeedbackItem.id == AspectLabel.feedback_id)
        .join(FeedbackSource, FeedbackSource.id == FeedbackItem.source_id)
        .where(
            AspectLabel.workspace_id == workspace_id,
            AspectLabel.project_id == project_id,
            AspectLabel.taxonomy_ver == taxonomy.version,
            *_visible_item_filters(workspace_id, project_id, dataset_type, start, end),
        )
        .group_by(AspectLabel.theme_id)
    )
    return {theme_id: int(count) for theme_id, count in db.execute(stmt).all()}


def sql_owned_feedback_volume(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    start: datetime,
    end: datetime,
) -> int:
    stmt = (
        select(func.count(func.distinct(FeedbackItem.id)))
        .join(FeedbackSource, FeedbackSource.id == FeedbackItem.source_id)
        .where(*_visible_item_filters(workspace_id, project_id, "owned", start, end))
    )
    return int(db.scalar(stmt) or 0)


def labeled_aspects(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    dataset_type: str = "owned",
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[dict]:
    taxonomy = get_active_taxonomy(db, workspace_id, project_id)
    rows = list(
        db.execute(
            select(AspectLabel, FeedbackItem)
            .join(FeedbackItem, FeedbackItem.id == AspectLabel.feedback_id)
            .join(FeedbackSource, FeedbackSource.id == FeedbackItem.source_id)
            .where(
                AspectLabel.workspace_id == workspace_id,
                AspectLabel.project_id == project_id,
                AspectLabel.taxonomy_ver == taxonomy.version,
                *_visible_item_filters(workspace_id, project_id, dataset_type, start, end),
            )
        ).all()
    )
    overrides = latest_overrides_by_target(
        db, workspace_id, "aspect_labels", [label.id for label, _item in rows]
    )
    payload = []
    for label, item in rows:
        applied = apply_aspect_override(label, overrides.get(label.id))
        payload.append(
            {
                "label_id": label.id,
                "feedback_id": item.id,
                "theme_id": applied["theme_id"],
                "polarity": applied["polarity"],
                "quote_text": applied.get("quote_text") or item.redacted_original,
                "quote_start": applied.get("quote_start"),
                "quote_end": applied.get("quote_end"),
                "item": item,
            }
        )
    return payload


def _comment_polarity(polarities: set[str]) -> str:
    if "positive" in polarities and "negative" in polarities:
        return "mixed"
    if "negative" in polarities:
        return "negative"
    if "positive" in polarities:
        return "positive"
    if "mixed" in polarities:
        return "mixed"
    return "neutral"


def _split_for(feedback_polarities: dict[UUID, set[str]]) -> dict[str, int]:
    split = {"positive": 0, "negative": 0, "neutral": 0, "mixed": 0}
    for polarities in feedback_polarities.values():
        split[_comment_polarity(polarities)] += 1
    return split


def _theme_bucket(aspects: list[dict], start: datetime, end: datetime) -> dict[str, dict[UUID, set[str]]]:
    buckets: dict[str, dict[UUID, set[str]]] = defaultdict(lambda: defaultdict(set))
    for row in aspects:
        if not in_window(row["item"], start, end):
            continue
        buckets[row["theme_id"]][row["feedback_id"]].add(row["polarity"] or "neutral")
    return buckets


def _metric_payload(unique_count: int | None, split: dict | None, prior_count: int | None, has_labels: bool) -> dict:
    if not has_labels:
        return {
            "unique_count": None,
            "sentiment_split": None,
            "period_delta": None,
            "status": "Unavailable",
        }
    delta = None if unique_count is None or prior_count is None else unique_count - prior_count
    return {
        "unique_count": unique_count,
        "sentiment_split": split,
        "period_delta": {
            "unique_count_delta": delta,
            "prior_unique_count": prior_count,
        },
        "status": "ok",
    }


def _driver_rows(aspects: list[dict], theme_id: str, polarity: str, start: datetime, end: datetime) -> list[dict]:
    grouped: dict[str, set[UUID]] = defaultdict(set)
    display: dict[str, str] = {}
    for row in aspects:
        if row["theme_id"] != theme_id or not in_window(row["item"], start, end):
            continue
        if (row["polarity"] or "neutral") != polarity:
            continue
        phrase = (row["quote_text"] or "").strip()
        if not phrase:
            continue
        key = " ".join(phrase.lower().split())
        grouped[key].add(row["feedback_id"])
        display.setdefault(key, phrase)
    ranked = sorted(grouped.items(), key=lambda item: (-len(item[1]), item[0]))[:DRIVER_LIMIT]
    return [{"phrase": display[key], "unique_count": len(ids), "polarity": polarity} for key, ids in ranked]


def _owned_return_links(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    feedback_ids: set[UUID],
) -> int:
    if not feedback_ids:
        return 0
    stmt = select(func.count(func.distinct(ProductReturn.feedback_id))).where(
        ProductReturn.workspace_id == workspace_id,
        ProductReturn.project_id == project_id,
        ProductReturn.dataset_type == "owned",
        ProductReturn.feedback_id.in_(feedback_ids),
    )
    return int(db.scalar(stmt) or 0)


def _eligible_order_volume(db: Session, workspace_id: UUID, project_id: UUID, start: datetime, end: datetime) -> int | None:
    rows = list(
        db.scalars(
            select(EligibleOrderCohort).where(
                EligibleOrderCohort.workspace_id == workspace_id,
                EligibleOrderCohort.project_id == project_id,
            )
        )
    )
    if not rows:
        return None
    total = 0
    matched = False
    for row in rows:
        cohort_start = row.window_start
        cohort_end = row.window_end
        if cohort_start and cohort_start.tzinfo is None:
            cohort_start = cohort_start.replace(tzinfo=timezone.utc)
        if cohort_end and cohort_end.tzinfo is None:
            cohort_end = cohort_end.replace(tzinfo=timezone.utc)
        if cohort_start and cohort_start > end:
            continue
        if cohort_end and cohort_end < start:
            continue
        matched = True
        total += int(row.eligible_orders or 0)
    return total if matched else None


def _cohort_kpis(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    *,
    unique_count: int | None,
    split: dict | None,
    feedback_ids: set[UUID],
    owned_volume: int,
    eligible_orders: int | None,
    has_labels: bool,
) -> dict | None:
    if not has_labels:
        return None
    return_linked = _owned_return_links(db, workspace_id, project_id, feedback_ids)
    positive = (split or {}).get("positive") or 0
    negative = (split or {}).get("negative") or 0
    denom = unique_count or 0
    return {
        "association_only": True,
        "owned_feedback_volume": owned_volume,
        "theme_unique_count": unique_count,
        "owned_return_linked_count": return_linked,
        "eligible_orders": eligible_orders,
        "positive_share": None if denom == 0 else round(100.0 * positive / denom, 1),
        "negative_share": None if denom == 0 else round(100.0 * negative / denom, 1),
        "return_association_rate": None if denom == 0 else round(100.0 * return_linked / denom, 1),
        "dataset_type": "owned",
    }


def list_theme_metrics(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    *,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    lookback_days: int | None = None,
) -> dict:
    themes = sync_themes(db, workspace_id, project_id)
    taxonomy = get_active_taxonomy(db, workspace_id, project_id)
    start, end, prior_start, prior_end = parse_window(
        window_start=window_start, window_end=window_end, lookback_days=lookback_days
    )
    aspects = labeled_aspects(db, workspace_id, project_id)
    has_labels = bool(aspects)
    current = _theme_bucket(aspects, start, end)
    prior = _theme_bucket(aspects, prior_start, prior_end)
    sql_current = sql_theme_unique_counts(
        db, workspace_id, project_id, dataset_type="owned", start=start, end=end
    )
    sql_prior = sql_theme_unique_counts(
        db, workspace_id, project_id, dataset_type="owned", start=prior_start, end=prior_end
    )
    owned_volume = sql_owned_feedback_volume(db, workspace_id, project_id, start, end)
    eligible_orders = _eligible_order_volume(db, workspace_id, project_id, start, end)
    rows = []
    for theme in themes:
        current_map = current.get(theme.theme_id, {})
        prior_map = prior.get(theme.theme_id, {})
        unique_count = len(current_map) if has_labels else None
        prior_has_data = any(prior.values())
        prior_count = len(prior_map) if has_labels and prior_has_data else None
        split = _split_for(current_map) if has_labels else None
        metrics = _metric_payload(unique_count, split, prior_count, has_labels)
        positive_drivers = _driver_rows(aspects, theme.theme_id, "positive", start, end) if has_labels else None
        negative_drivers = _driver_rows(aspects, theme.theme_id, "negative", start, end) if has_labels else None
        rows.append(
            {
                "theme_id": theme.theme_id,
                "name": theme.name,
                "taxonomy_ver": taxonomy.version,
                "window_start": start.isoformat(),
                "window_end": end.isoformat(),
                "prior_window_start": prior_start.isoformat(),
                "prior_window_end": prior_end.isoformat(),
                "sql_unique_count": sql_current.get(theme.theme_id, 0) if has_labels else None,
                "sql_prior_unique_count": sql_prior.get(theme.theme_id, 0) if has_labels and prior_has_data else None,
                "count_method": "count_distinct_feedback_id",
                "positive_drivers": positive_drivers,
                "negative_drivers": negative_drivers,
                "cohort_kpis": _cohort_kpis(
                    db,
                    workspace_id,
                    project_id,
                    unique_count=unique_count,
                    split=split,
                    feedback_ids=set(current_map),
                    owned_volume=owned_volume,
                    eligible_orders=eligible_orders,
                    has_labels=has_labels,
                ),
                **metrics,
            }
        )
    return {
        "taxonomy_ver": taxonomy.version,
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "prior_window_start": prior_start.isoformat(),
        "prior_window_end": prior_end.isoformat(),
        "themes": rows,
    }


def theme_detail(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    theme_id: str,
    *,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    lookback_days: int | None = None,
) -> dict | None:
    payload = list_theme_metrics(
        db,
        workspace_id,
        project_id,
        window_start=window_start,
        window_end=window_end,
        lookback_days=lookback_days,
    )
    theme = next((row for row in payload["themes"] if row["theme_id"] == theme_id), None)
    if theme is None:
        return None
    start, end, _, _ = parse_window(window_start=window_start, window_end=window_end, lookback_days=lookback_days)
    quotes = []
    seen = set()
    for row in labeled_aspects(db, workspace_id, project_id, start=start, end=end):
        if row["theme_id"] != theme_id:
            continue
        key = (row["feedback_id"], row["quote_text"])
        if key in seen:
            continue
        seen.add(key)
        quotes.append(
            {
                "feedback_id": str(row["feedback_id"]),
                "quote_text": row["quote_text"],
                "quote_start": row.get("quote_start"),
                "quote_end": row.get("quote_end"),
                "polarity": row["polarity"],
                "redacted_text": row["item"].redacted_original,
            }
        )
    theme["quotes"] = quotes
    return theme
