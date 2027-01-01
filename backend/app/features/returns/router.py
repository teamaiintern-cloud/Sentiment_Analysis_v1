"""Module 13.5 Multi-Brand Product Catalog, Categories, Cohorts, Returns, QA Tasks & Competitor Benchmark API."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import SessionContext, get_session
from app.core.db import get_db
from app.features.catalog.resolver import invalidate_catalog_matcher
from app.features.ingestion.service import parse_csv_bytes, parse_json_payload
from app.features.ingestion.storage import save_upload_file
from app.features.returns.catalog import (
    get_or_create_category,
    list_catalog_skus,
    list_categories,
    map_unmapped_link,
    normalize_aliases,
    normalize_sku,
    product_category_rollup,
    resolve_or_register_sku,
    slugify,
)
from app.features.returns.service import (
    compare_owned_and_competitor,
    create_qa_task,
    import_competitor_reviews,
    import_returns,
    list_order_cohorts,
    list_qa_tasks,
    return_rate_summary,
    update_qa_task_status,
    upsert_order_cohorts,
)
from app.models import ProductCatalogSku, ProductCategory, ProductReturn

router = APIRouter(prefix="/v1/feedback", tags=["returns"])
catalog_router = APIRouter(prefix="/v1/catalog", tags=["catalog"])
returns_compat_router = APIRouter(prefix="/v1/returns", tags=["returns"])


class CategoryIn(BaseModel):
    name: str
    offering_type: str = "physical_product"
    description: str | None = None


class SkuUpsertIn(BaseModel):
    sku: str
    product_name: str | None = None
    category_id: UUID | None = None
    category_name: str | None = None
    brand: str | None = None
    company_name: str | None = None
    aliases: list[str] | str | None = None
    variant: str | None = None
    size: str | None = None
    defect_codes: list[str] | None = None
    active: bool = True


class SkuPatchIn(BaseModel):
    product_name: str | None = None
    category_id: UUID | None = None
    category_name: str | None = None
    brand: str | None = None
    company_name: str | None = None
    aliases: list[str] | str | None = None
    variant: str | None = None
    size: str | None = None
    defect_codes: list[str] | None = None
    active: bool | None = None


class MapLinkIn(BaseModel):
    sku_id: UUID | None = None
    new_sku: str | None = None
    product_name: str | None = None
    brand: str | None = None
    category_id: UUID | None = None
    category_name: str | None = None
    add_as_alias: bool = True


class QaTaskCreateIn(BaseModel):
    sku: str
    title: str
    defect_code: str | None = None
    description: str | None = None
    severity: str = "medium"
    evidence_feedback_ids: list[UUID] | None = None


class QaTaskPatchIn(BaseModel):
    status: str | None = None
    severity: str | None = None
    title: str | None = None
    description: str | None = None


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


# ---------------------------------------------------------------------------
# Product Categories, Multi-Brand SKUs, Aliases & Unmapped Link Mapping (/v1/catalog)
# ---------------------------------------------------------------------------


@catalog_router.get("/categories")
def get_categories(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    rows = list_categories(db, session.workspace_id, session.project_id)
    db.commit()
    return {"categories": rows}


@catalog_router.post("/categories")
def create_category(
    body: CategoryIn,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    if not body.name.strip():
        raise HTTPException(status_code=400, detail="Category name is required")
    cat = get_or_create_category(
        db,
        session.workspace_id,
        session.project_id,
        category_name=body.name.strip(),
        offering_type=body.offering_type,
        description=body.description,
    )
    if body.description is not None:
        cat.description = body.description.strip() or None
    db.commit()
    return {
        "id": str(cat.id),
        "name": cat.name,
        "slug": cat.slug,
        "offering_type": cat.offering_type,
        "description": cat.description,
    }


@catalog_router.patch("/categories/{category_id}")
def update_category(
    category_id: UUID,
    body: CategoryIn,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    cat = db.get(ProductCategory, category_id)
    if cat is None or cat.workspace_id != session.workspace_id or cat.project_id != session.project_id:
        raise HTTPException(status_code=404, detail="Category not found")
    if body.name.strip():
        cat.name = body.name.strip()
        cat.slug = slugify(cat.name)
        for sku_row in db.scalars(
            select(ProductCatalogSku).where(
                ProductCatalogSku.workspace_id == session.workspace_id,
                ProductCatalogSku.category_id == cat.id,
            )
        ):
            sku_row.category_name = cat.name
    if body.offering_type in {"physical_product", "service"}:
        cat.offering_type = body.offering_type
    if body.description is not None:
        cat.description = body.description.strip() or None
    db.commit()
    return {
        "id": str(cat.id),
        "name": cat.name,
        "slug": cat.slug,
        "offering_type": cat.offering_type,
        "description": cat.description,
    }


@catalog_router.get("/skus")
def get_skus(
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    rows = list_catalog_skus(db, session.workspace_id, session.project_id)
    db.commit()
    return {"skus": rows}


@catalog_router.post("/skus")
def create_or_update_sku(
    body: SkuUpsertIn,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    norm = normalize_sku(body.sku)
    if not norm:
        raise HTTPException(status_code=400, detail="SKU code is required")
    row = resolve_or_register_sku(
        db,
        session.workspace_id,
        session.project_id,
        sku=norm,
        product_name=body.product_name,
        category_id=body.category_id,
        category_name=body.category_name,
        brand=body.brand or body.company_name,
        company_name=body.company_name or body.brand,
        aliases=body.aliases,
        variant=body.variant,
        size=body.size,
        defect_codes=body.defect_codes,
        overwrite_existing=True,
    )
    assert row is not None
    row.active = body.active
    db.commit()
    invalidate_catalog_matcher(session.workspace_id, session.project_id)
    return {
        "id": str(row.id),
        "sku": row.sku,
        "product_name": row.product_name,
        "category_id": str(row.category_id) if row.category_id else None,
        "category_name": row.category_name or "Uncategorized",
        "brand": row.brand or row.company_name,
        "company_name": row.company_name or row.brand,
        "aliases": list(row.aliases or []),
        "variant": row.variant,
        "size": row.size,
        "defect_codes": row.defect_codes or [],
        "active": row.active,
    }


@catalog_router.patch("/skus/{sku_id}")
def patch_sku(
    sku_id: UUID,
    body: SkuPatchIn,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    row = db.get(ProductCatalogSku, sku_id)
    if row is None or row.workspace_id != session.workspace_id or row.project_id != session.project_id:
        raise HTTPException(status_code=404, detail="SKU not found")
    if body.product_name is not None:
        row.product_name = body.product_name.strip() or None
    if body.brand is not None or body.company_name is not None:
        clean_b = (body.brand or body.company_name or "").strip() or None
        row.brand = clean_b
        row.company_name = clean_b
    if body.aliases is not None:
        row.aliases = normalize_aliases(body.aliases)
    if body.variant is not None:
        row.variant = body.variant.strip() or None
    if body.size is not None:
        row.size = body.size.strip() or None
    if body.defect_codes is not None:
        row.defect_codes = [c.strip() for c in body.defect_codes if c.strip()]
    if body.active is not None:
        row.active = body.active
    if body.category_id is not None or (body.category_name and body.category_name.strip()):
        cat = get_or_create_category(
            db,
            session.workspace_id,
            session.project_id,
            category_id=body.category_id,
            category_name=body.category_name,
        )
        row.category_id = cat.id
        row.category_name = cat.name
    db.commit()
    invalidate_catalog_matcher(session.workspace_id, session.project_id)
    return {
        "id": str(row.id),
        "sku": row.sku,
        "product_name": row.product_name,
        "category_id": str(row.category_id) if row.category_id else None,
        "category_name": row.category_name or "Uncategorized",
        "brand": row.brand or row.company_name,
        "company_name": row.company_name or row.brand,
        "aliases": list(row.aliases or []),
        "variant": row.variant,
        "size": row.size,
        "defect_codes": row.defect_codes or [],
        "active": row.active,
    }


@catalog_router.delete("/skus/{sku_id}")
def delete_sku(
    sku_id: UUID,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    row = db.get(ProductCatalogSku, sku_id)
    if row is None or row.workspace_id != session.workspace_id or row.project_id != session.project_id:
        raise HTTPException(status_code=404, detail="SKU not found")
    sku_code = row.sku
    db.delete(row)
    db.commit()
    invalidate_catalog_matcher(session.workspace_id, session.project_id)
    return {"deleted_sku_id": str(sku_id), "sku": sku_code}


@catalog_router.post("/links/{link_id}/map")
def map_product_link_endpoint(
    link_id: UUID,
    body: MapLinkIn,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    try:
        payload = map_unmapped_link(
            db,
            workspace_id=session.workspace_id,
            project_id=session.project_id,
            link_id=link_id,
            sku_id=body.sku_id,
            new_sku=body.new_sku,
            product_name=body.product_name,
            brand=body.brand,
            category_id=body.category_id,
            category_name=body.category_name,
            add_as_alias=body.add_as_alias,
        )
        db.commit()
        return payload
    except KeyError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@catalog_router.get("/rollup")
def get_catalog_rollup(
    dataset_type: str = "owned",
    brand: str | None = None,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    payload = product_category_rollup(
        db,
        session.workspace_id,
        session.project_id,
        dataset_type=dataset_type if dataset_type in {"owned", "competitor"} else "owned",
        brand=brand,
    )
    db.commit()
    return payload


# ---------------------------------------------------------------------------
# Order Cohorts, Returns, QA Tasks & Competitor Benchmark
# ---------------------------------------------------------------------------


@router.get("/returns/cohorts")
def get_return_cohorts(
    sku: str | None = None,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    return {"cohorts": list_order_cohorts(db, session.workspace_id, session.project_id, sku=sku)}


@router.post("/returns/cohorts")
async def post_return_cohorts(
    request: Request,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
    file: UploadFile | None = File(default=None),
):
    body, payload, filename = await _json_or_file(request, file)
    rows: list[dict] = []
    file_meta = None
    try:
        if payload is not None:
            ext = "json" if (filename or "").lower().endswith(".json") else "csv"
            rows = parse_json_payload(payload) if ext == "json" else parse_csv_bytes(payload)
            file_meta = save_upload_file(filename, payload, fallback_ext=ext)
        elif isinstance(body, list):
            rows = body
        elif isinstance(body, dict):
            rows = body.get("cohorts") or body.get("items") or ([body] if (body.get("sku") or body.get("sku_id")) else [])
        result = upsert_order_cohorts(db, session.workspace_id, session.project_id, rows)
        db.commit()
        if file_meta:
            result["file_metadata"] = {
                "file_name": file_meta.file_name,
                "file_size": file_meta.file_size,
                "file_path": file_meta.file_path,
                "stored_locally": True,
            }
        return result
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/returns/import")
async def returns_import(
    request: Request,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
    file: UploadFile | None = File(default=None),
    cohorts_file: UploadFile | None = File(default=None),
    catalog_file: UploadFile | None = File(default=None),
):
    body, payload, filename = await _json_or_file(request, file)
    catalog: list[dict] = []
    cohorts: list[dict] = []
    returns: list[dict] = []
    auto_register = False
    file_meta = None
    try:
        if payload is not None:
            name = (filename or "").lower()
            ext = "json" if name.endswith(".json") else "csv"
            returns = parse_json_payload(payload) if ext == "json" else parse_csv_bytes(payload)
            file_meta = save_upload_file(filename, payload, fallback_ext=ext)
        elif isinstance(body, dict):
            returns = body.get("returns") or body.get("items") or []
            if not returns and (body.get("sku") or body.get("product_sku")):
                returns = [body]
                auto_register = bool(body.get("auto_register_sku", True))
            catalog = body.get("catalog") or []
            cohorts = body.get("cohorts") or []
            if "auto_register_sku" in body:
                auto_register = bool(body["auto_register_sku"])
        elif isinstance(body, list):
            returns = body
        if cohorts_file is not None:
            cohort_bytes = await cohorts_file.read()
            save_upload_file(cohorts_file.filename, cohort_bytes, fallback_ext="csv")
            cohorts = (
                parse_json_payload(cohort_bytes)
                if (cohorts_file.filename or "").lower().endswith(".json")
                else parse_csv_bytes(cohort_bytes)
            )
        if catalog_file is not None:
            catalog_bytes = await catalog_file.read()
            save_upload_file(catalog_file.filename, catalog_bytes, fallback_ext="csv")
            catalog = (
                parse_json_payload(catalog_bytes)
                if (catalog_file.filename or "").lower().endswith(".json")
                else parse_csv_bytes(catalog_bytes)
            )
        result = import_returns(
            db,
            workspace_id=session.workspace_id,
            project_id=session.project_id,
            actor_id=session.user_id,
            returns=returns,
            catalog=catalog,
            cohorts=cohorts,
            file_meta=file_meta,
            auto_register_sku=auto_register,
        )
        db.commit()
        if file_meta:
            result["file_metadata"] = {
                "file_name": file_meta.file_name,
                "file_size": file_meta.file_size,
                "file_path": file_meta.file_path,
                "stored_locally": True,
            }
        return result
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/returns")
def list_returns(
    sku: str | None = None,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    stmt = (
        select(ProductReturn)
        .where(
            ProductReturn.workspace_id == session.workspace_id,
            ProductReturn.project_id == session.project_id,
            ProductReturn.dataset_type == "owned",
        )
        .order_by(ProductReturn.created_at.desc())
    )
    norm_sku = normalize_sku(sku)
    if norm_sku:
        stmt = stmt.where(ProductReturn.sku == norm_sku)
    rows = list(db.scalars(stmt))
    return {
        "returns": [
            {
                "id": str(row.id),
                "sku": row.sku,
                "sku_id": str(row.catalog_sku_id) if row.catalog_sku_id else None,
                "order_id": row.order_id,
                "variant": row.variant,
                "size": row.size,
                "defect_code": row.defect_code,
                "defect_source": row.defect_source,
                "returned_at": row.returned_at.isoformat() if row.returned_at else None,
                "feedback_id": str(row.feedback_id) if row.feedback_id else None,
                "comment_redacted": row.comment_redacted,
                "dataset_type": row.dataset_type,
            }
            for row in rows
        ]
    }


@router.get("/returns/summary")
def returns_summary(
    sku: str | None = None,
    brand: str | None = None,
    category_name: str | None = None,
    window_start: str | None = None,
    window_end: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    return return_rate_summary(
        db,
        session.workspace_id,
        session.project_id,
        sku=sku,
        brand=brand,
        category_name=category_name,
        window_start=_parse_window(window_start or start_date),
        window_end=_parse_window(window_end or end_date),
    )


@router.get("/qa-tasks")
@returns_compat_router.get("/qa-tasks")
def get_qa_tasks(
    sku: str | None = None,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    return {"tasks": list_qa_tasks(db, session.workspace_id, session.project_id, sku=sku)}


@router.post("/qa-tasks")
@returns_compat_router.post("/qa-tasks")
def post_qa_task(
    body: QaTaskCreateIn,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    try:
        payload = create_qa_task(
            db,
            workspace_id=session.workspace_id,
            project_id=session.project_id,
            actor_id=session.user_id,
            sku=body.sku,
            title=body.title,
            defect_code=body.defect_code,
            description=body.description,
            severity=body.severity,
            evidence_feedback_ids=body.evidence_feedback_ids,
        )
        db.commit()
        return payload
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/qa-tasks/{task_id}")
@returns_compat_router.patch("/qa-tasks/{task_id}")
def patch_qa_task(
    task_id: UUID,
    body: QaTaskPatchIn,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
):
    try:
        payload = update_qa_task_status(
            db,
            workspace_id=session.workspace_id,
            project_id=session.project_id,
            task_id=task_id,
            status=body.status,
            severity=body.severity,
            title=body.title,
            description=body.description,
        )
        db.commit()
        return payload
    except KeyError:
        db.rollback()
        raise HTTPException(status_code=404, detail="QA task not found")
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/competitors/import")
async def competitors_import(
    request: Request,
    db: Session = Depends(get_db),
    session: SessionContext = Depends(get_session),
    file: UploadFile | None = File(default=None),
    name: str | None = Form(default=None),
    competitor_name: str | None = Form(default=None),
):
    body, payload, filename = await _json_or_file(request, file)
    file_meta = None
    try:
        if payload is not None:
            ext = "json" if (filename or "").lower().endswith(".json") else "csv"
            rows = parse_json_payload(payload) if ext == "json" else parse_csv_bytes(payload)
            file_meta = save_upload_file(filename, payload, fallback_ext=ext)
            dataset_name = name or competitor_name or "competitor-upload"
            comp_brand = competitor_name or name or dataset_name
            license_note = None
        elif isinstance(body, dict):
            rows = body.get("items") or body.get("reviews") or []
            dataset_name = body.get("name") or name or body.get("competitor_name") or "competitor-upload"
            comp_brand = body.get("competitor_name") or competitor_name or dataset_name
            license_note = body.get("license_note")
        elif isinstance(body, list):
            rows = body
            dataset_name = name or competitor_name or "competitor-upload"
            comp_brand = competitor_name or name or dataset_name
            license_note = None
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
        )
        db.commit()
        result["source_id"] = str(result["source_id"])
        result["import_batch_id"] = str(result["import_batch_id"])
        return result
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/competitors/compare")
@returns_compat_router.get("/competitors/compare")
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
