"""Import competitor reviews and compare themes/sentiment against owned feedback."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.features.catalog.resolver import upsert_product_link
from app.features.catalog.service import build_sku_lookup
from app.features.ingestion.service import get_or_create_source, ingest_canonical_records, map_row
from app.features.ingestion.storage import LocalFileMeta
from app.features.sentiment.pipeline import analyze_items
from app.models import (
    AspectLabel,
    CompetitorDataset,
    CompetitorProduct,
    FeedbackItem,
    FeedbackProductLink,
    FeedbackSource,
    ProductCategory,
)


def associate_competitor_product(
    db: Session,
    *,
    item: FeedbackItem,
    competitor_name: str,
    product_name: str | None,
    category_name: str | None,
    source_product_id: str | None,
) -> list[FeedbackProductLink]:
    """Keep competitor product references off the owned SKU catalog."""
    item.catalog_sku_id = None
    name = (product_name or "").strip()
    if not name:
        db.flush()
        return []
    existing = db.scalar(
        select(CompetitorProduct).where(
            CompetitorProduct.workspace_id == item.workspace_id,
            CompetitorProduct.project_id == item.project_id,
            CompetitorProduct.competitor_name == competitor_name,
            CompetitorProduct.product_name == name,
        )
    )
    if existing is None:
        existing = CompetitorProduct(
            workspace_id=item.workspace_id,
            project_id=item.project_id,
            competitor_name=competitor_name,
            product_name=name,
            category_name=(category_name or "").strip() or None,
            source_product_id=(source_product_id or "").strip() or None,
        )
        db.add(existing)
        db.flush()
    elif category_name and not existing.category_name:
        existing.category_name = category_name.strip()
    meta = dict(item.metadata_json or {})
    meta["competitor_product_name"] = name
    meta["competitor_product_id"] = str(existing.id)
    if category_name:
        meta["category_name"] = category_name
    item.metadata_json = meta
    link = upsert_product_link(
        db,
        workspace_id=item.workspace_id,
        project_id=item.project_id,
        feedback_id=item.id,
        sku_id=None,
        sku_code=None,
        raw_product_mention=name,
        match_source="competitor_product",
        confidence=0.9,
    )
    db.flush()
    return [link]


def _existing_competitor_ids(db: Session, workspace_id: UUID, project_id: UUID, competitor_name: str) -> set[str]:
    rows = db.scalars(
        select(FeedbackItem.external_id).where(
            FeedbackItem.workspace_id == workspace_id,
            FeedbackItem.project_id == project_id,
            FeedbackItem.dataset_type == "competitor",
            FeedbackItem.competitor_name == competitor_name,
        )
    )
    return {str(value) for value in rows}


def import_competitor_reviews(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    actor_id: UUID,
    rows: list[dict],
    name: str,
    competitor_name: str | None = None,
    license_note: str | None = None,
    file_meta: LocalFileMeta | None = None,
    source_platform: str | None = None,
    channel: str | None = None,
    category_name: str | None = None,
    column_map: dict[str, str] | None = None,
    dry_run: bool = False,
) -> dict:
    comp_brand = (competitor_name or name or "").strip()
    if not comp_brand:
        raise ValueError("competitor_name is required")
    existing_ids = _existing_competitor_ids(db, workspace_id, project_id, comp_brand)
    filtered: list[dict] = []
    duplicates = 0
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            filtered.append(row)
            continue
        mapped = map_row(row, column_map)
        ext = str(mapped.get("external_id") or "").strip()
        if ext and (ext in existing_ids or ext in seen):
            duplicates += 1
            continue
        if ext:
            seen.add(ext)
        if not mapped.get("competitor_name"):
            row = dict(row)
            row["competitor_name"] = comp_brand
        if channel and not mapped.get("channel"):
            row = dict(row)
            row["channel"] = channel
        if category_name and not mapped.get("category_name"):
            row = dict(row)
            row["category_name"] = category_name
        filtered.append(row)

    if dry_run:
        preview = []
        rejected = 0
        for index, row in enumerate(filtered, start=1):
            if not isinstance(row, dict):
                rejected += 1
                preview.append({"row_number": index, "status": "malformed"})
                continue
            mapped = map_row(row, column_map)
            text = str(mapped.get("text") or "").strip()
            preview.append(
                {
                    "row_number": index,
                    "external_id": mapped.get("external_id"),
                    "status": "ready" if text else "missing_text",
                    "competitor_name": mapped.get("competitor_name") or comp_brand,
                }
            )
            if not text:
                rejected += 1
        return {
            "dry_run": True,
            "accepted": max(0, len(filtered) - rejected),
            "rejected": rejected,
            "duplicates": duplicates,
            "preview": preview,
            "competitor_name": comp_brand,
            "name": name,
        }

    source = get_or_create_source(
        db,
        workspace_id=workspace_id,
        project_id=project_id,
        source_type="json" if (not file_meta or str(file_meta.file_name).endswith(".json")) else "csv",
        source_id=None,
        display_name=name,
        dataset_type="competitor",
        file_meta=file_meta,
    )
    result = ingest_canonical_records(
        db,
        workspace_id=workspace_id,
        project_id=project_id,
        actor_id=actor_id,
        source=source,
        rows=filtered,
        dataset_type="competitor",
        competitor_name=comp_brand,
        column_map=column_map,
    )
    item_ids = [UUID(str(row["id"])) for row in result.get("items") or []]
    dates = []
    if item_ids:
        for item in db.scalars(select(FeedbackItem).where(FeedbackItem.id.in_(item_ids))):
            if item.observed_at:
                dates.append(item.observed_at)
            if item.catalog_sku_id is not None:
                item.catalog_sku_id = None
        analyze_items(db, workspace_id, project_id, item_ids)
    dataset = CompetitorDataset(
        workspace_id=workspace_id,
        project_id=project_id,
        source_id=source.id,
        name=name,
        permission_scope="all_users",
        license_note=license_note
        or "Imported as permitted public or authorized competitor feedback. Public visibility alone is not treated as permission.",
        competitor_name=comp_brand,
        source_platform=source_platform,
        channel=channel,
        category_name=category_name,
        collected_at=datetime.now(timezone.utc),
        review_date_start=min(dates) if dates else None,
        review_date_end=max(dates) if dates else None,
        record_count=int(result.get("accepted") or 0),
        import_status="imported" if result.get("accepted") else "empty",
        source_metadata={
            "file_name": file_meta.file_name if file_meta else None,
            "duplicates_skipped": duplicates,
        },
    )
    db.add(dataset)
    db.flush()
    result["dataset_type"] = "competitor"
    result["dataset_id"] = str(dataset.id)
    result["name"] = name
    result["competitor_name"] = comp_brand
    result["duplicates"] = duplicates
    result["note"] = "Competitor reviews stay separate from owned customer records and owned SKUs."
    return result


def _pct(count: int, total: int) -> float | None:
    if total <= 0:
        return None
    return round(100.0 * count / total, 1)


def _sentiment_and_theme_dist(
    db: Session,
    workspace_id: UUID,
    items: list[FeedbackItem],
) -> tuple[dict[str, int], dict[str, int], dict[str, float | None]]:
    sent = {"positive": 0, "negative": 0, "neutral": 0, "mixed": 0}
    themes: dict[str, int] = {}
    if not items:
        return sent, themes, {key: None for key in sent}
    for it in items:
        pol = (it.overall_sentiment or "neutral").lower()
        sent[pol if pol in sent else "neutral"] += 1
    item_ids = [it.id for it in items]
    seen_pairs: set[tuple[UUID, str]] = set()
    for lbl in db.scalars(
        select(AspectLabel).where(
            AspectLabel.workspace_id == workspace_id,
            AspectLabel.feedback_id.in_(item_ids),
        )
    ):
        pair = (lbl.feedback_id, lbl.theme_id)
        if pair not in seen_pairs:
            seen_pairs.add(pair)
            themes[lbl.theme_id] = themes.get(lbl.theme_id, 0) + 1
    percents = {key: _pct(value, len(items)) for key, value in sent.items()}
    return sent, themes, percents


def _item_category(it: FeedbackItem, links_by_fb, sku_by_id) -> str:
    meta_cat = str((it.metadata_json or {}).get("category_name") or "").strip()
    if meta_cat:
        return meta_cat
    for lnk in links_by_fb.get(it.id, []):
        if lnk.sku_id and lnk.sku_id in sku_by_id:
            return str(sku_by_id[lnk.sku_id].get("category_name") or "")
    return ""


def _filter_items(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    *,
    window_start: datetime | None,
    window_end: datetime | None,
    category_id: UUID | None,
    category_name: str | None,
    channel: str | None,
) -> tuple[list[FeedbackItem], dict[UUID, list[FeedbackProductLink]], dict]:
    sku_by_id, _sku_by_code = build_sku_lookup(db, workspace_id, project_id)
    items = list(
        db.scalars(
            select(FeedbackItem).where(
                FeedbackItem.workspace_id == workspace_id,
                FeedbackItem.project_id == project_id,
                FeedbackItem.status == "accepted",
            )
        )
    )
    links_by_fb: dict[UUID, list[FeedbackProductLink]] = {}
    if items:
        for lnk in db.scalars(
            select(FeedbackProductLink).where(
                FeedbackProductLink.workspace_id == workspace_id,
                FeedbackProductLink.feedback_id.in_([i.id for i in items]),
            )
        ):
            links_by_fb.setdefault(lnk.feedback_id, []).append(lnk)

    if window_start:
        items = [it for it in items if (it.observed_at or it.created_at) is None or (it.observed_at or it.created_at) >= window_start]
    if window_end:
        items = [it for it in items if (it.observed_at or it.created_at) is None or (it.observed_at or it.created_at) <= window_end]
    if channel:
        ch_low = channel.strip().lower()
        items = [it for it in items if str((it.metadata_json or {}).get("channel") or "").lower() == ch_low]

    if category_id is not None or (category_name and category_name.strip()):
        target_cat_id = str(category_id) if category_id else None
        target_cat_name = (category_name or "").strip().lower()

        def _matches_cat(it: FeedbackItem) -> bool:
            if it.dataset_type == "owned":
                for lnk in links_by_fb.get(it.id, []):
                    if lnk.sku_id and lnk.sku_id in sku_by_id:
                        info = sku_by_id[lnk.sku_id]
                        if target_cat_id and info.get("category_id") == target_cat_id:
                            return True
                        if target_cat_name and (info.get("category_name") or "").lower() == target_cat_name:
                            return True
                if it.catalog_sku_id and it.catalog_sku_id in sku_by_id:
                    info = sku_by_id[it.catalog_sku_id]
                    if target_cat_id and info.get("category_id") == target_cat_id:
                        return True
                    if target_cat_name and (info.get("category_name") or "").lower() == target_cat_name:
                        return True
            meta_cat = str((it.metadata_json or {}).get("category_name") or "").strip().lower()
            if target_cat_name and meta_cat == target_cat_name:
                return True
            if target_cat_id:
                cat_obj = db.get(ProductCategory, category_id)
                if cat_obj and meta_cat == cat_obj.name.lower():
                    return True
            return False

        items = [it for it in items if _matches_cat(it)]
    return items, links_by_fb, sku_by_id


def compare_owned_and_competitor(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    *,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    competitor_name: str | None = None,
    category_id: UUID | None = None,
    category_name: str | None = None,
    channel: str | None = None,
) -> dict:
    items, _links, _skus = _filter_items(
        db,
        workspace_id,
        project_id,
        window_start=window_start,
        window_end=window_end,
        category_id=category_id,
        category_name=category_name,
        channel=channel,
    )
    owned = [it for it in items if it.dataset_type == "owned"]
    competitor = [it for it in items if it.dataset_type == "competitor"]
    if competitor_name:
        target_comp = competitor_name.strip().lower()
        competitor = [it for it in competitor if (it.competitor_name or "").strip().lower() == target_comp]

    owned_sent, owned_themes, owned_pct = _sentiment_and_theme_dist(db, workspace_id, owned)
    comp_sent, comp_themes, comp_pct = _sentiment_and_theme_dist(db, workspace_id, competitor)

    by_comp_name: dict[str, list[FeedbackItem]] = {}
    for it in competitor:
        by_comp_name.setdefault(it.competitor_name or "Unnamed Competitor", []).append(it)
    competitors_by_name = []
    for cname, citems in sorted(by_comp_name.items()):
        cs, ct, cp = _sentiment_and_theme_dist(db, workspace_id, citems)
        competitors_by_name.append(
            {
                "competitor_name": cname,
                "n_competitor": len(citems),
                "sentiment_split": cs,
                "sentiment_percentages": cp,
                "theme_distribution": ct,
            }
        )

    theme_ids = sorted(set(owned_themes) | set(comp_themes))
    theme_comparison = [
        {
            "theme_id": theme_id,
            "owned_count": owned_themes.get(theme_id, 0),
            "competitor_count": comp_themes.get(theme_id, 0),
            "owned_pct": _pct(owned_themes.get(theme_id, 0), len(owned)),
            "competitor_pct": _pct(comp_themes.get(theme_id, 0), len(competitor)),
        }
        for theme_id in theme_ids
    ]

    sample_notes = []
    if len(owned) < 10:
        sample_notes.append(f"Small owned sample (n_owned={len(owned)}): interpret percentages cautiously.")
    if len(competitor) < 10:
        sample_notes.append(f"Small competitor sample (n_competitor={len(competitor)}): interpret percentages cautiously.")
    if len(owned) == 0 or len(competitor) == 0:
        sample_notes.append("One side has no matching records. Missing records are not treated as zero sentiment.")

    fairness = []
    if not category_name and not category_id:
        fairness.append("No category filter is applied. Compare matching product categories before drawing conclusions.")
    if not channel:
        owned_channels = {str((it.metadata_json or {}).get("channel") or "").lower() for it in owned if (it.metadata_json or {}).get("channel")}
        comp_channels = {str((it.metadata_json or {}).get("channel") or "").lower() for it in competitor if (it.metadata_json or {}).get("channel")}
        if owned_channels and comp_channels and owned_channels != comp_channels:
            fairness.append("Owned and competitor channels differ. Treat this comparison as directional.")
        elif not owned_channels or not comp_channels:
            fairness.append("Channel is missing on one or both sides, so source comparability is limited.")
    if not window_start or not window_end:
        fairness.append("A shared date window was not fully specified.")
    fairness.append("Sentiment percentages use the same Module 14 analysis method. Marketplace star ratings are stored separately and are not mixed into these percentages.")

    return {
        "window_start": window_start.isoformat() if window_start else None,
        "window_end": window_end.isoformat() if window_end else None,
        "filters": {
            "competitor_name": competitor_name,
            "category_id": str(category_id) if category_id else None,
            "category_name": category_name,
            "channel": channel,
        },
        "n_owned": len(owned),
        "n_competitor": len(competitor),
        "small_sample_notes": sample_notes,
        "fairness_notes": fairness,
        "theme_comparison": theme_comparison,
        "owned": {
            "feedback_count": len(owned),
            "n_feedback": len(owned),
            "sentiment_split": owned_sent,
            "sentiment_percentages": owned_pct,
            "theme_distribution": owned_themes,
        },
        "competitor": {
            "feedback_count": len(competitor),
            "n_feedback": len(competitor),
            "sentiment_split": comp_sent,
            "sentiment_percentages": comp_pct,
            "theme_distribution": comp_themes,
            "note": "Competitor reviews are kept separate from customer records.",
        },
        "competitors_by_name": competitors_by_name,
    }


def list_competitors(db: Session, workspace_id: UUID, project_id: UUID) -> dict:
    items = list(
        db.scalars(
            select(FeedbackItem).where(
                FeedbackItem.workspace_id == workspace_id,
                FeedbackItem.project_id == project_id,
                FeedbackItem.dataset_type == "competitor",
                FeedbackItem.status == "accepted",
            )
        )
    )
    datasets = list(
        db.scalars(
            select(CompetitorDataset).where(
                CompetitorDataset.workspace_id == workspace_id,
                CompetitorDataset.project_id == project_id,
            )
        )
    )
    by_name: dict[str, dict] = {}
    for item in items:
        name = item.competitor_name or "unknown-competitor"
        row = by_name.setdefault(name, {"competitor_name": name, "review_count": 0, "dataset_count": 0})
        row["review_count"] += 1
    for ds in datasets:
        name = ds.competitor_name or ds.name
        row = by_name.setdefault(name, {"competitor_name": name, "review_count": 0, "dataset_count": 0})
        row["dataset_count"] += 1
    sent, themes, pct = _sentiment_and_theme_dist(db, workspace_id, items)
    return {
        "competitor_count": len(by_name),
        "dataset_count": len(datasets),
        "review_count": len(items),
        "sentiment_split": sent,
        "sentiment_percentages": pct,
        "theme_distribution": themes,
        "competitors": sorted(by_name.values(), key=lambda row: row["competitor_name"].lower()),
    }


def dataset_payload(row: CompetitorDataset) -> dict:
    return {
        "id": str(row.id),
        "name": row.name,
        "competitor_name": row.competitor_name,
        "source_platform": row.source_platform,
        "channel": row.channel,
        "category_name": row.category_name,
        "collected_at": row.collected_at.isoformat() if row.collected_at else None,
        "review_date_start": row.review_date_start.isoformat() if row.review_date_start else None,
        "review_date_end": row.review_date_end.isoformat() if row.review_date_end else None,
        "record_count": row.record_count,
        "import_status": row.import_status,
        "license_note": row.license_note,
        "source_id": str(row.source_id) if row.source_id else None,
        "source_metadata": row.source_metadata or {},
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def list_datasets(db: Session, workspace_id: UUID, project_id: UUID) -> list[dict]:
    rows = list(
        db.scalars(
            select(CompetitorDataset)
            .where(
                CompetitorDataset.workspace_id == workspace_id,
                CompetitorDataset.project_id == project_id,
            )
            .order_by(CompetitorDataset.created_at.desc())
        )
    )
    return [dataset_payload(row) for row in rows]


def competitor_analytics(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    competitor_name: str,
    *,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    category_name: str | None = None,
    channel: str | None = None,
) -> dict:
    items, _links, _skus = _filter_items(
        db,
        workspace_id,
        project_id,
        window_start=window_start,
        window_end=window_end,
        category_id=None,
        category_name=category_name,
        channel=channel,
    )
    target = competitor_name.strip().lower()
    competitor = [
        it
        for it in items
        if it.dataset_type == "competitor" and (it.competitor_name or "").strip().lower() == target
    ]
    sent, themes, pct = _sentiment_and_theme_dist(db, workspace_id, competitor)
    by_category: dict[str, int] = {}
    by_channel: dict[str, int] = {}
    trend: dict[str, int] = {}
    ratings = []
    for it in competitor:
        cat = str((it.metadata_json or {}).get("category_name") or "Uncategorized")
        by_category[cat] = by_category.get(cat, 0) + 1
        ch = str((it.metadata_json or {}).get("channel") or "unknown")
        by_channel[ch] = by_channel.get(ch, 0) + 1
        day = it.observed_at or it.created_at
        if day:
            key = day.date().isoformat()
            trend[key] = trend.get(key, 0) + 1
        rating = (it.metadata_json or {}).get("rating")
        if rating not in (None, ""):
            try:
                ratings.append(float(rating))
            except (TypeError, ValueError):
                pass
    notes = []
    if len(competitor) < 10:
        notes.append(f"Small competitor sample (n_competitor={len(competitor)}).")
    return {
        "competitor_name": competitor_name,
        "n_competitor": len(competitor),
        "sentiment_split": sent,
        "sentiment_percentages": pct,
        "theme_distribution": themes,
        "by_category": by_category,
        "by_channel": by_channel,
        "trend": [{"date": day, "review_count": count} for day, count in sorted(trend.items())],
        "marketplace_rating_average": round(sum(ratings) / len(ratings), 2) if ratings else None,
        "marketplace_rating_note": "Star ratings are original marketplace scores and are not sentiment percentages.",
        "small_sample_notes": notes,
    }


def competitor_themes(db: Session, workspace_id: UUID, project_id: UUID, competitor_name: str | None = None) -> dict:
    items = list(
        db.scalars(
            select(FeedbackItem).where(
                FeedbackItem.workspace_id == workspace_id,
                FeedbackItem.project_id == project_id,
                FeedbackItem.dataset_type == "competitor",
                FeedbackItem.status == "accepted",
            )
        )
    )
    if competitor_name:
        target = competitor_name.strip().lower()
        items = [it for it in items if (it.competitor_name or "").strip().lower() == target]
    _sent, themes, _pcts = _sentiment_and_theme_dist(db, workspace_id, items)
    return {"n_competitor": len(items), "themes": themes}


def delete_dataset(db: Session, workspace_id: UUID, project_id: UUID, dataset_id: UUID) -> dict:
    row = db.get(CompetitorDataset, dataset_id)
    if row is None or row.workspace_id != workspace_id or row.project_id != project_id:
        raise KeyError("Competitor dataset not found")
    deleted_reviews = 0
    if row.source_id:
        source = db.get(FeedbackSource, row.source_id)
        if source and source.dataset_type == "competitor" and source.workspace_id == workspace_id:
            items = list(
                db.scalars(
                    select(FeedbackItem).where(
                        FeedbackItem.workspace_id == workspace_id,
                        FeedbackItem.project_id == project_id,
                        FeedbackItem.source_id == source.id,
                        FeedbackItem.dataset_type == "competitor",
                    )
                )
            )
            deleted_reviews = len(items)
            for item in items:
                db.delete(item)
            db.delete(source)
    db.delete(row)
    db.flush()
    return {"deleted": True, "dataset_id": str(dataset_id), "deleted_reviews": deleted_reviews}
