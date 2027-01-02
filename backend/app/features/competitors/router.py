"""Competitor review import, datasets, analytics, and isolated comparison API."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from app.core.auth import SessionContext, get_session
from app.core.db import get_db
from app.features.competitors.service import (
    compare_owned_and_competitor,
    competitor_analytics,
    competitor_themes,
    delete_dataset,
    import_competitor_reviews,
    list_competitors,
    list_datasets,
)
from app.features.ingestion.service import parse_csv_bytes, parse_json_payload
from app.features.ingestion.storage import save_upload_file

router = APIRouter(prefix="/v1/feedback", tags=["competitors"])


def _parse_window(value: str | None) -> datetime | None:
    if not value:
        return None
    if len(value) == 10:
        return datetime.fromisoformat(value + "T00:00:00+00:00")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


async def _json_or_file(request: Request, file: UploadFile | None) -> tuple[Any, bytes | None, str | None]:
    if file is not None:
        return None, await file.read(), file.filename
    content_type = (request.headers.get("content-type") or "").lower()
    if "application/json" in content_type:
        return await request.json(), None, None
    return None, None, None


@router.post("/competitors/import")
async def competitors_import(
    request: Request,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
    file: UploadFile | None = File(default=None),
    name: str | None = Form(default=None),
    competitor_name: str | None = Form(default=None),
    source_platform: str | None = Form(default=None),
    channel: str | None = Form(default=None),
    category_name: str | None = Form(default=None),
    column_map: str | None = Form(default=None),
    dry_run: bool = Form(default=False),
):
    body, payload, filename = await _json_or_file(request, file)
    file_meta = None
    mapping = None
    preview_only = dry_run
    if column_map:
        parsed_map = json.loads(column_map)
        if not isinstance(parsed_map, dict):
            raise HTTPException(status_code=400, detail="column_map must be a JSON object")
        mapping = {str(k): str(v) for k, v in parsed_map.items() if str(v).strip()}
    try:
        if payload is not None:
            fname = (filename or "").lower()
            if not (fname.endswith(".csv") or fname.endswith(".json")):
                raise HTTPException(status_code=400, detail="Only CSV and JSON competitor files are supported")
            ext = "json" if fname.endswith(".json") else "csv"
            rows = parse_json_payload(payload) if ext == "json" else parse_csv_bytes(payload)
            if not preview_only:
                file_meta = save_upload_file(filename, payload, fallback_ext=ext)
            dataset_name = name or competitor_name or "competitor-upload"
            comp_brand = competitor_name or name or dataset_name
            license_note = None
            platform = source_platform
            ch = channel
            cat = category_name
        elif isinstance(body, dict):
            rows = body.get("items") or body.get("reviews") or []
            dataset_name = body.get("name") or name or body.get("competitor_name") or "competitor-upload"
            comp_brand = body.get("competitor_name") or competitor_name or dataset_name
            license_note = body.get("license_note")
            platform = body.get("source_platform") or source_platform
            ch = body.get("channel") or channel
            cat = body.get("category_name") or category_name
            preview_only = bool(body.get("dry_run") or dry_run)
            if mapping is None and isinstance(body.get("column_map"), dict):
                mapping = {str(k): str(v) for k, v in body["column_map"].items() if str(v).strip()}
        elif isinstance(body, list):
            rows = body
            dataset_name = name or competitor_name or "competitor-upload"
            comp_brand = competitor_name or name or dataset_name
            license_note = None
            platform = source_platform
            ch = channel
            cat = category_name
        else:
            raise HTTPException(status_code=400, detail="Upload a CSV/JSON file or a JSON body")
        result = import_competitor_reviews(
            db,
            workspace_id=session.workspace_id,
            project_id=session.project_id,
            actor_id=session.user_id,
            rows=rows,
            name=dataset_name,
            competitor_name=comp_brand,
            license_note=license_note,
            file_meta=file_meta,
            source_platform=platform,
            channel=ch,
            category_name=cat,
            column_map=mapping,
            dry_run=preview_only,
        )
        if preview_only:
            db.rollback()
            return result
        db.commit()
        result["source_id"] = str(result["source_id"])
        result["import_batch_id"] = str(result["import_batch_id"])
        return result
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/competitors")
def competitors_overview(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    return list_competitors(db, session.workspace_id, session.project_id)


@router.get("/competitors/datasets")
def competitors_datasets(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    return {"datasets": list_datasets(db, session.workspace_id, session.project_id)}


@router.get("/competitors/themes")
def competitors_themes(
    competitor_name: str | None = None,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    return competitor_themes(db, session.workspace_id, session.project_id, competitor_name=competitor_name)


@router.get("/competitors/compare")
def competitors_compare(
    window_start: str | None = None,
    window_end: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    competitor_name: str | None = None,
    category_id: UUID | None = None,
    category_name: str | None = None,
    channel: str | None = None,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    return compare_owned_and_competitor(
        db,
        session.workspace_id,
        session.project_id,
        window_start=_parse_window(window_start or start_date),
        window_end=_parse_window(window_end or end_date),
        competitor_name=competitor_name,
        category_id=category_id,
        category_name=category_name,
        channel=channel,
    )


@router.delete("/competitors/datasets/{dataset_id}")
def competitors_delete_dataset(
    dataset_id: UUID,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    try:
        payload = delete_dataset(db, session.workspace_id, session.project_id, dataset_id)
        db.commit()
        return payload
    except KeyError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/competitors/{name}/analytics")
def competitors_name_analytics(
    name: str,
    start_date: str | None = None,
    end_date: str | None = None,
    category_name: str | None = None,
    channel: str | None = None,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    return competitor_analytics(
        db,
        session.workspace_id,
        session.project_id,
        name,
        window_start=_parse_window(start_date),
        window_end=_parse_window(end_date),
        category_name=category_name,
        channel=channel,
    )
