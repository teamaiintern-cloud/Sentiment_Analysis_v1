"""Feedback Ingestion, Sources, Items & Import Errors API (Module 13.1, no RBAC)."""

import json
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import SessionContext, get_session
from app.core.db import get_db, get_session_factory
from app.features.ingestion.service import (
    advance_cursor_after_commit,
    get_or_create_source,
    ingest_canonical_records,
    parse_csv_bytes,
    parse_json_payload,
    revoke_or_delete_source,
)
from app.features.ingestion.storage import LocalFileMeta, delete_local_file, save_upload_file
from app.features.catalog.service import build_sku_lookup, normalize_sku
from app.features.sentiment.overrides import apply_aspect_override, apply_signal_override, latest_override
from app.features.sentiment.pipeline import analyze_items, get_job_map
from app.features.sentiment.taxonomy import get_active_taxonomy
from app.models import (
    AspectLabel,
    FeedbackItem,
    FeedbackProductLink,
    FeedbackSource,
    FeedbackTranslation,
    ImportErrorRow,
    SignalLabel,
)

router = APIRouter(prefix="/v1/feedback", tags=["feedback"])


def _column_map(raw: str | None) -> dict[str, str] | None:
    if not raw:
        return None
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=400, detail="column_map must be a JSON object")
    return {str(k): str(v) for k, v in parsed.items()}


@router.post("/imports")
async def import_feedback(
    request: Request,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
    file: UploadFile | None = File(default=None),
    source_id: UUID | None = Form(default=None),
    display_name: str | None = Form(default=None),
    column_map: str | None = Form(default=None),
    dataset_type: str | None = Form(default=None),
    competitor_name: str | None = Form(default=None),
):
    content_type = (request.headers.get("content-type") or "").lower()
    rows: list
    source_type = "csv"
    ingest_mode = "file"
    mapping = _column_map(column_map)
    file_meta: LocalFileMeta | None = None
    resolved_dataset = dataset_type if dataset_type in {"owned", "competitor"} else "owned"
    resolved_competitor = (competitor_name or "").strip() or None

    if file is not None:
        payload = await file.read()
        filename = (file.filename or "").lower()
        try:
            if filename.endswith((".json", ".jsonl", ".ndjson")) or (file.content_type or "").endswith("json"):
                rows = parse_json_payload(payload)
                source_type = "json"
                file_meta = save_upload_file(file.filename, payload, fallback_ext="json")
            else:
                rows = parse_csv_bytes(payload)
                source_type = "csv"
                file_meta = save_upload_file(file.filename, payload, fallback_ext="csv")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    elif "application/json" in content_type:
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Malformed JSON request body") from exc
        if isinstance(body, dict) and body.get("source_id") and source_id is None:
            source_id = UUID(str(body["source_id"]))
        if isinstance(body, dict) and body.get("display_name") and display_name is None:
            display_name = str(body["display_name"])
        if isinstance(body, dict) and body.get("column_map") and mapping is None:
            mapping = {str(k): str(v) for k, v in body["column_map"].items()}
        if isinstance(body, dict) and body.get("dataset_type") in {"owned", "competitor"}:
            resolved_dataset = str(body["dataset_type"])
        if isinstance(body, dict) and body.get("competitor_name") and not resolved_competitor:
            resolved_competitor = str(body["competitor_name"]).strip() or None
        if isinstance(body, dict) and isinstance(body.get("text"), str) and "items" not in body and "records" not in body:
            row = {"text": body["text"]}
            for meta_key in (
                "external_id",
                "channel",
                "product_sku",
                "product_skus",
                "sku",
                "skus",
                "product_id",
                "product_name",
                "brand",
                "company_name",
                "category",
                "category_name",
                "dataset_type",
                "competitor_name",
                "record_type",
                "region",
                "timestamp",
                "app_version",
                "customer_tier",
            ):
                if body.get(meta_key) not in (None, ""):
                    row[meta_key] = body[meta_key]
            rows = [row]
            source_type = "text"
            ingest_mode = "text"
            display_name = display_name or "direct-text"
        else:
            try:
                rows = parse_json_payload(body)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            source_type = "json"
            raw_bytes = json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")
            file_meta = save_upload_file(display_name or "import.json", raw_bytes, fallback_ext="json")
    else:
        raise HTTPException(status_code=400, detail="Upload a CSV/JSON file or submit a JSON body")

    try:
        source = get_or_create_source(
            db,
            workspace_id=session.workspace_id,
            project_id=session.project_id,
            source_type=source_type,
            source_id=source_id,
            display_name=display_name,
            dataset_type=resolved_dataset,
            file_meta=file_meta,
        )
        result = ingest_canonical_records(
            db,
            workspace_id=session.workspace_id,
            project_id=session.project_id,
            actor_id=session.user_id,
            source=source,
            rows=rows,
            column_map=mapping,
            dataset_type=resolved_dataset,
            competitor_name=resolved_competitor,
            ingest_mode=ingest_mode,
        )
        item_ids = list(dict.fromkeys(UUID(str(row["id"])) for row in result.get("items") or []))
        if item_ids:
            analysis = analyze_items(db, session.workspace_id, session.project_id, item_ids)
            by_id = {row["feedback_id"]: row for row in analysis.get("items") or []}
            # Refresh links in case Stage 3 LLM added new product links
            sku_by_id, _ = build_sku_lookup(db, session.workspace_id, session.project_id)
            refreshed_links: dict[str, list[dict]] = {}
            for lnk in db.scalars(
                select(FeedbackProductLink).where(FeedbackProductLink.feedback_id.in_(item_ids))
            ):
                cinfo = sku_by_id.get(lnk.sku_id) if lnk.sku_id else None
                refreshed_links.setdefault(str(lnk.feedback_id), []).append(
                    {
                        "id": str(lnk.id),
                        "sku_id": str(lnk.sku_id) if lnk.sku_id else None,
                        "sku_code": lnk.sku_code,
                        "product_name": cinfo["product_name"] if cinfo else None,
                        "brand": cinfo["brand"] if cinfo else None,
                        "category_id": cinfo["category_id"] if cinfo else None,
                        "category_name": cinfo["category_name"] if cinfo else None,
                        "raw_product_mention": lnk.raw_product_mention,
                        "match_source": lnk.match_source,
                        "confidence": float(lnk.confidence or 0),
                    }
                )
            for item_payload in result["items"]:
                summary = by_id.get(item_payload["id"])
                if summary:
                    item_payload["analysis_status"] = summary["analysis_status"]
                    item_payload["overall_sentiment"] = summary["overall_sentiment"]
                    item_payload["analysis_tier"] = summary["analysis_tier"]
                    item_payload["offering_type"] = summary.get("offering_type") or item_payload.get("offering_type")
                    item_payload["pipeline_trace"] = summary["pipeline_trace"]
                if item_payload["id"] in refreshed_links:
                    item_payload["product_links"] = refreshed_links[item_payload["id"]]
        db.commit()
    except PermissionError as exc:
        db.rollback()
        if file_meta:
            delete_local_file(file_meta.file_path)
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        if file_meta:
            delete_local_file(file_meta.file_path)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        db.rollback()
        if file_meta:
            delete_local_file(file_meta.file_path)
        if "GEMINI_API_KEY" in str(exc):
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        raise
    except Exception:
        db.rollback()
        if file_meta:
            delete_local_file(file_meta.file_path)
        raise

    follow = get_session_factory()()
    try:
        advance_cursor_after_commit(follow, result["source_id"], result["cursor_state"])
        follow.commit()
    finally:
        follow.close()

    result["source_id"] = str(result["source_id"])
    result["import_batch_id"] = str(result["import_batch_id"])
    return result


@router.get("/sources")
def list_sources(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    rows = list(
        db.scalars(
            select(FeedbackSource)
            .where(
                FeedbackSource.workspace_id == session.workspace_id,
                FeedbackSource.project_id == session.project_id,
            )
            .order_by(FeedbackSource.created_at.desc())
        )
    )
    return {
        "sources": [
            {
                "id": str(row.id),
                "type": row.type,
                "status": row.status,
                "display_name": row.display_name,
                "dataset_type": row.dataset_type,
                "file_name": row.file_name,
                "file_size": row.file_size,
                "file_path": row.file_path,
                "row_counts": row.row_counts or {},
                "last_sync_at": row.last_sync_at.isoformat() if row.last_sync_at else None,
                "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ]
    }


@router.get("/sources/{source_id}")
def get_source(
    source_id: UUID,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    source = db.get(FeedbackSource, source_id)
    if source is None or source.workspace_id != session.workspace_id or source.project_id != session.project_id:
        raise HTTPException(status_code=404, detail="Source not found")
    items = list(
        db.scalars(
            select(FeedbackItem)
            .where(
                FeedbackItem.workspace_id == session.workspace_id,
                FeedbackItem.project_id == session.project_id,
                FeedbackItem.source_id == source.id,
            )
            .order_by(FeedbackItem.created_at.desc())
        )
    )
    translations = {
        row.feedback_id: row
        for row in db.scalars(
            select(FeedbackTranslation).where(
                FeedbackTranslation.workspace_id == session.workspace_id,
                FeedbackTranslation.feedback_id.in_([item.id for item in items] or [source.id]),
                FeedbackTranslation.target_lang == "en",
            )
        )
    }
    errors = list(
        db.scalars(
            select(ImportErrorRow)
            .where(
                ImportErrorRow.workspace_id == session.workspace_id,
                ImportErrorRow.project_id == session.project_id,
                ImportErrorRow.source_id == source.id,
            )
            .order_by(ImportErrorRow.created_at.desc())
        )
    )
    return {
        "id": str(source.id),
        "type": source.type,
        "status": source.status,
        "display_name": source.display_name,
        "dataset_type": source.dataset_type,
        "file_name": source.file_name,
        "file_size": source.file_size,
        "file_path": source.file_path,
        "row_counts": source.row_counts or {},
        "last_sync_at": source.last_sync_at.isoformat() if source.last_sync_at else None,
        "revoked_at": source.revoked_at.isoformat() if source.revoked_at else None,
        "created_at": source.created_at.isoformat() if source.created_at else None,
        "item_count": len(items),
        "items": [
            {
                "id": str(item.id),
                "external_id": item.external_id,
                "detected_language": item.lang,
                "lang": item.lang,
                "status": item.status,
                "analysis_status": item.analysis_status,
                "overall_sentiment": item.overall_sentiment,
                "analysis_tier": item.analysis_tier,
                "dataset_type": item.dataset_type,
                "original_text": item.redacted_original,
                "redacted_original": item.redacted_original,
                "translated_text": translations[item.id].translated_text if item.id in translations else None,
                "english_text": translations[item.id].translated_text if item.id in translations else None,
                "was_translated": item.id in translations,
                "observed_at": item.observed_at.isoformat() if item.observed_at else None,
                "created_at": item.created_at.isoformat() if item.created_at else None,
                "metadata": {
                    key: value
                    for key, value in (item.metadata_json or {}).items()
                    if key
                    in {
                        "channel",
                        "product_sku",
                        "region",
                        "app_version",
                        "customer_tier",
                        "translation_status",
                        "is_duplicate_content",
                        "duplicate_of_id",
                    }
                },
            }
            for item in items
        ],
        "errors": [
            {
                "id": str(row.id),
                "row_number": row.row_number,
                "external_id": row.external_id,
                "error_code": row.error_code,
                "error_reason": row.error_reason,
            }
            for row in errors
        ],
    }


@router.get("/items")
def list_items(
    dataset_type: str | None = None,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    stmt = (
        select(FeedbackItem)
        .where(
            FeedbackItem.workspace_id == session.workspace_id,
            FeedbackItem.project_id == session.project_id,
            FeedbackItem.status == "accepted",
        )
        .order_by(FeedbackItem.created_at.desc())
    )
    if dataset_type in {"owned", "competitor"}:
        stmt = stmt.where(FeedbackItem.dataset_type == dataset_type)
    rows = list(db.scalars(stmt))
    translations = {
        row.feedback_id: row
        for row in db.scalars(
            select(FeedbackTranslation).where(
                FeedbackTranslation.workspace_id == session.workspace_id,
                FeedbackTranslation.project_id == session.project_id,
                FeedbackTranslation.target_lang == "en",
            )
        )
    }
    sources = {
        row.id: row
        for row in db.scalars(
            select(FeedbackSource).where(
                FeedbackSource.workspace_id == session.workspace_id,
                FeedbackSource.project_id == session.project_id,
            )
        )
    }
    taxonomy = get_active_taxonomy(db, session.workspace_id, session.project_id)
    labels_by_item: dict[UUID, list[dict]] = {}
    for label in db.scalars(
        select(AspectLabel).where(
            AspectLabel.workspace_id == session.workspace_id,
            AspectLabel.project_id == session.project_id,
            AspectLabel.taxonomy_ver == taxonomy.version,
        )
    ):
        labels_by_item.setdefault(label.feedback_id, []).append(
            apply_aspect_override(label, latest_override(db, session.workspace_id, "aspect_labels", label.id))
        )
    signals_by_item: dict[UUID, dict] = {}
    for sig in db.scalars(
        select(SignalLabel).where(
            SignalLabel.workspace_id == session.workspace_id,
            SignalLabel.project_id == session.project_id,
        )
    ):
        signals_by_item[sig.feedback_id] = apply_signal_override(
            sig, latest_override(db, session.workspace_id, "signal_labels", sig.id)
        )
    jobs_by_item = get_job_map(db, session.workspace_id, session.project_id, taxonomy.version)
    sku_by_id, sku_by_code = build_sku_lookup(db, session.workspace_id, session.project_id)
    links_by_item: dict[UUID, list[dict]] = {}
    for lnk in db.scalars(
        select(FeedbackProductLink)
        .where(
            FeedbackProductLink.workspace_id == session.workspace_id,
            FeedbackProductLink.project_id == session.project_id,
        )
        .order_by(FeedbackProductLink.created_at.asc())
    ):
        cinfo = sku_by_id.get(lnk.sku_id) if lnk.sku_id else None
        links_by_item.setdefault(lnk.feedback_id, []).append(
            {
                "id": str(lnk.id),
                "sku_id": str(lnk.sku_id) if lnk.sku_id else None,
                "sku_code": (cinfo["product_sku"] if cinfo else None) or lnk.sku_code,
                "product_name": cinfo["product_name"] if cinfo else None,
                "brand": cinfo["brand"] if cinfo else None,
                "category_id": cinfo["category_id"] if cinfo else None,
                "category_name": cinfo["category_name"] if cinfo else None,
                "raw_product_mention": lnk.raw_product_mention,
                "match_source": lnk.match_source,
                "confidence": float(lnk.confidence or 0),
            }
        )

    items_payload = []
    for item in rows:
        tr = translations.get(item.id)
        was_translated = tr is not None and bool(tr.translated_text) and item.lang != "en"
        job = jobs_by_item.get(item.id)
        trace = (job.pipeline_trace or job.path_json) if job else None
        item_labels = labels_by_item.get(item.id, [])
        overall = item.overall_sentiment
        if item_labels:
            pols = {row["polarity"] for row in item_labels if row.get("polarity")}
            if "positive" in pols and "negative" in pols:
                overall = "mixed"
            elif "negative" in pols:
                overall = "negative"
            elif "positive" in pols:
                overall = "positive"
            elif "mixed" in pols:
                overall = "mixed"
            elif not overall:
                overall = "neutral"

        item_links = links_by_item.get(item.id, [])
        if item.dataset_type == "competitor":
            first_mapped = None
            cat_info = None
            resolved_sku = None
            resolved_product_name = (item.metadata_json or {}).get("competitor_product_name") or (item.metadata_json or {}).get("product_name")
            resolved_brand = item.competitor_name
            resolved_category_id = None
            resolved_category_name = (item.metadata_json or {}).get("category_name")
        else:
            first_mapped = next((l for l in item_links if l.get("sku_id")), None)
            raw_sku = normalize_sku(item.product_sku or (item.metadata_json or {}).get("product_sku"))
            cat_info = (sku_by_id.get(item.catalog_sku_id) if item.catalog_sku_id else None) or (
                sku_by_code.get(raw_sku) if raw_sku else None
            )
            resolved_sku = (first_mapped["sku_code"] if first_mapped else None) or (cat_info["product_sku"] if cat_info else None) or raw_sku
            resolved_product_name = (first_mapped["product_name"] if first_mapped else None) or (cat_info["product_name"] if cat_info else None) or (item.metadata_json or {}).get("product_name")
            resolved_brand = (first_mapped["brand"] if first_mapped else None) or (cat_info["brand"] if cat_info else None) or (item.metadata_json or {}).get("brand")
            resolved_category_id = (first_mapped["category_id"] if first_mapped else None) or (cat_info["category_id"] if cat_info else None)
            resolved_category_name = (
                (first_mapped["category_name"] if first_mapped else None)
                or (cat_info["category_name"] if cat_info else None)
                or (item.metadata_json or {}).get("category_name")
            )

        items_payload.append(
            {
                "id": str(item.id),
                "external_id": item.external_id,
                "source_id": str(item.source_id),
                "source_name": (sources[item.source_id].display_name if item.source_id in sources else None)
                or (sources[item.source_id].type if item.source_id in sources else None),
                "detected_language": item.lang,
                "lang": item.lang,
                "original_text": item.redacted_original,
                "redacted_original": item.redacted_original,
                "translated_text": tr.translated_text if was_translated else None,
                "english_text": tr.translated_text if was_translated else None,
                "is_translated": was_translated,
                "was_translated": was_translated,
                "translation_status": (item.metadata_json or {}).get("translation_status")
                or ("translated" if was_translated else "not_needed_english"),
                "analysis_status": item.analysis_status,
                "overall_sentiment": overall or "neutral",
                "overall_confidence": float(item.overall_confidence) if item.overall_confidence is not None else (float(job.confidence) if job and job.confidence is not None else None),
                "analysis_tier": item.analysis_tier or (job.tier if job else None),
                "pipeline_trace": trace,
                "dataset_type": item.dataset_type,
                "offering_type": item.offering_type or "general_brand",
                "record_type": item.record_type or "feedback",
                "competitor_name": item.competitor_name,
                "product_sku": resolved_sku,
                "product_name": resolved_product_name,
                "brand": resolved_brand,
                "category_id": resolved_category_id,
                "category_name": resolved_category_name,
                "product_links": item_links,
                "observed_at": item.observed_at.isoformat() if item.observed_at else None,
                "created_at": item.created_at.isoformat() if item.created_at else None,
                "metadata": {
                    key: value
                    for key, value in (item.metadata_json or {}).items()
                    if key
                    in {
                        "channel",
                        "product_sku",
                        "product_name",
                        "category_name",
                        "region",
                        "app_version",
                        "customer_tier",
                        "translation_status",
                        "is_duplicate_content",
                        "duplicate_of_id",
                    }
                },
                "labels": item_labels,
                "signals": signals_by_item.get(item.id),
            }
        )
    return {"items": items_payload}


@router.get("/import-errors")
def list_import_errors(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    rows = list(
        db.scalars(
            select(ImportErrorRow)
            .where(
                ImportErrorRow.workspace_id == session.workspace_id,
                ImportErrorRow.project_id == session.project_id,
            )
            .order_by(ImportErrorRow.created_at.desc())
        )
    )
    return {
        "errors": [
            {
                "id": str(row.id),
                "source_id": str(row.source_id),
                "import_batch_id": str(row.import_batch_id),
                "row_number": row.row_number,
                "external_id": row.external_id,
                "error_code": row.error_code,
                "error_reason": row.error_reason,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ]
    }


@router.post("/sources/{source_id}/sync")
def sync_source(
    source_id: UUID,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    source = db.get(FeedbackSource, source_id)
    if source is None or source.workspace_id != session.workspace_id or source.project_id != session.project_id:
        raise HTTPException(status_code=404, detail="Source not found")
    return {
        "source_id": str(source.id),
        "status": "noop",
        "detail": "File/text sources are manual imports. Re-upload to POST /v1/feedback/imports to update.",
        "cursor_state": source.cursor_state,
        "last_sync_at": source.last_sync_at.isoformat() if source.last_sync_at else None,
    }


@router.delete("/sources/{source_id}")
def delete_source(
    source_id: UUID,
    hard_delete: bool = False,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    try:
        payload = revoke_or_delete_source(
            db,
            workspace_id=session.workspace_id,
            project_id=session.project_id,
            source_id=source_id,
            hard_delete=hard_delete,
        )
        db.commit()
        return payload
    except KeyError:
        db.rollback()
        raise HTTPException(status_code=404, detail="Source not found")
