"""Returns import, listing, QA inspections, and return-count analytics."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from app.core.auth import SessionContext, get_session
from app.core.db import get_db
from app.features.ingestion.storage import save_upload_file
from app.features.returns.reasons import REASON_CATEGORIES
from app.features.returns.service import (
    flatten_return_payload,
    get_return,
    list_inspections,
    list_returns,
    list_unmapped,
    parse_return_datetime,
    parse_return_file,
    patch_return,
    patch_return_item,
    preview_or_import_returns,
    returns_analytics,
    start_or_create_inspection,
    update_inspection,
)
from app.models import ProductReturnItem

router = APIRouter(prefix="/v1/returns", tags=["returns"])


def _parse_window(value: str | None) -> datetime | None:
    if not value:
        return None
    return parse_return_datetime(value)


async def _json_or_file(request: Request, file: UploadFile | None) -> tuple[Any, bytes | None, str | None]:
    if file is not None:
        return None, await file.read(), file.filename
    content_type = (request.headers.get("content-type") or "").lower()
    if "application/json" in content_type:
        return await request.json(), None, None
    return None, None, None


@router.post("/import")
async def import_returns(
    request: Request,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
    file: UploadFile | None = File(default=None),
    source: str | None = Form(default=None),
    dry_run: bool = Form(default=False),
    column_map: str | None = Form(default=None),
):
    body, payload, filename = await _json_or_file(request, file)
    file_meta = None
    mapping = None
    if column_map:
        parsed_map = json.loads(column_map)
        if not isinstance(parsed_map, dict):
            raise HTTPException(status_code=400, detail="column_map must be a JSON object")
        mapping = {str(k): str(v) for k, v in parsed_map.items() if str(v).strip()}
    try:
        if payload is not None:
            name = (filename or "").lower()
            if not (name.endswith(".csv") or name.endswith(".json")):
                raise HTTPException(status_code=400, detail="Only CSV and JSON return files are supported")
            rows = parse_return_file(filename, payload)
            preview_only = dry_run
            if not preview_only:
                file_meta = save_upload_file(filename, payload, fallback_ext="json" if name.endswith(".json") else "csv")
            resolved_source = source or ("json" if name.endswith(".json") else "csv")
        elif isinstance(body, dict):
            rows = flatten_return_payload(body)
            resolved_source = str(body.get("source") or source or "json")
            preview_only = bool(body.get("dry_run") or dry_run)
            if mapping is None and isinstance(body.get("column_map"), dict):
                mapping = {str(k): str(v) for k, v in body["column_map"].items() if str(v).strip()}
        elif isinstance(body, list):
            rows = flatten_return_payload(body)
            resolved_source = source or "json"
            preview_only = dry_run
        else:
            raise HTTPException(status_code=400, detail="Upload a CSV/JSON file or a JSON body")
        result = preview_or_import_returns(
            db,
            workspace_id=session.workspace_id,
            project_id=session.project_id,
            rows=rows,
            source=resolved_source,
            dry_run=preview_only,
            column_map=mapping,
            file_meta=None
            if file_meta is None
            else {"file_name": file_meta.file_name, "file_size": file_meta.file_size, "file_path": file_meta.file_path},
        )
        if preview_only:
            db.rollback()
        else:
            db.commit()
        return result
    except HTTPException:
        db.rollback()
        raise
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except json.JSONDecodeError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="JSON file could not be parsed") from exc


@router.get("/analytics")
def get_returns_analytics(
    start_date: str | None = None,
    end_date: str | None = None,
    brand: str | None = None,
    category_name: str | None = None,
    sku: str | None = None,
    reason: str | None = None,
    qa_status: str | None = None,
    defect_type: str | None = None,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    return returns_analytics(
        db,
        session.workspace_id,
        session.project_id,
        start=_parse_window(start_date),
        end=_parse_window(end_date),
        brand=brand,
        category_name=category_name,
        sku=sku,
        reason=reason,
        qa_status=qa_status,
        defect_type=defect_type,
    )


@router.get("/unmapped")
def get_unmapped_returns(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    return {"items": list_unmapped(db, session.workspace_id, session.project_id)}


@router.get("/reasons")
def get_return_reasons():
    return {"categories": {key: list(values) for key, values in REASON_CATEGORIES.items()}}


@router.get("/inspections")
def get_inspections(
    status: str | None = None,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    return {"inspections": list_inspections(db, session.workspace_id, session.project_id, status=status)}


@router.patch("/inspections/{inspection_id}")
def patch_inspection(
    inspection_id: UUID,
    body: dict[str, Any],
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    try:
        payload = update_inspection(
            db,
            workspace_id=session.workspace_id,
            project_id=session.project_id,
            inspection_id=inspection_id,
            actor_id=session.user_id,
            body=body,
        )
        db.commit()
        return payload
    except KeyError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/unmapped/{item_id}/map")
def map_unmapped_return_item(
    item_id: UUID,
    body: dict[str, Any],
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    item = db.get(ProductReturnItem, item_id)
    if item is None or item.workspace_id != session.workspace_id or item.project_id != session.project_id:
        raise HTTPException(status_code=404, detail="Return item not found")
    try:
        patch_return_item(db, session.workspace_id, session.project_id, item, body)
        db.commit()
        from app.features.returns.service import _item_payload

        return _item_payload(db, item)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("")
def get_returns(
    q: str | None = None,
    brand: str | None = None,
    category_name: str | None = None,
    sku: str | None = None,
    reason: str | None = None,
    qa_status: str | None = None,
    defect_type: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    page: int = 1,
    page_size: int = 25,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    return list_returns(
        db,
        session.workspace_id,
        session.project_id,
        q=q,
        brand=brand,
        category_name=category_name,
        sku=sku,
        reason=reason,
        qa_status=qa_status,
        defect_type=defect_type,
        start=_parse_window(start_date),
        end=_parse_window(end_date),
        page=page,
        page_size=page_size,
    )


@router.get("/{return_id}")
def get_return_detail(
    return_id: UUID,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    payload = get_return(db, session.workspace_id, session.project_id, return_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Return not found")
    return payload


@router.patch("/{return_id}")
def patch_return_detail(
    return_id: UUID,
    body: dict[str, Any],
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    try:
        payload = patch_return(db, session.workspace_id, session.project_id, return_id, body)
        db.commit()
        return payload
    except KeyError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{return_id}/inspections")
def create_return_inspection(
    return_id: UUID,
    body: dict[str, Any] | None = None,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    body = body or {}
    item_id = body.get("return_item_id")
    try:
        payload = start_or_create_inspection(
            db,
            workspace_id=session.workspace_id,
            project_id=session.project_id,
            return_id=return_id,
            return_item_id=UUID(str(item_id)) if item_id else None,
            actor_id=session.user_id,
        )
        db.commit()
        return payload
    except KeyError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
