"""Product catalog, categories, SKU aliases, and rollup API."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import SessionContext, get_session
from app.core.db import get_db
from app.features.catalog.resolver import invalidate_catalog_matcher
from app.features.catalog.service import (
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
from app.models import ProductCatalogSku, ProductCategory

catalog_router = APIRouter(prefix="/v1/catalog", tags=["catalog"])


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
