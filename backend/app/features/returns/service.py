"""Module 13.5 own returns, order cohorts, deterministic return-rate math, QA tasks, and isolated competitor benchmark."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.features.catalog.resolver import infer_defect_code, invalidate_catalog_matcher
from app.features.ingestion.service import (
    get_or_create_source,
    ingest_canonical_records,
    write_import_error,
)
from app.features.ingestion.storage import LocalFileMeta
from app.features.pii_redaction.engine import load_tenant_rules, redact_text
from app.features.returns.catalog import (
    build_sku_lookup,
    get_or_create_category,
    infer_category_name,
    normalize_aliases,
    normalize_sku,
    resolve_or_register_sku,
)
from app.features.sentiment.pipeline import analyze_item, analyze_items, refresh_insights
from app.features.sentiment.taxonomy import get_active_taxonomy
from app.models import (
    AspectLabel,
    CompetitorDataset,
    EligibleOrderCohort,
    FeedbackItem,
    FeedbackProductLink,
    ProductCatalogSku,
    ProductOrderCohort,
    ProductReturn,
    QaTask,
)


def _parse_dt(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _parse_date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    dt = _parse_dt(value)
    if dt is not None:
        return dt.date()
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _norm(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return str(value).strip()


def upsert_catalog_rows(db: Session, workspace_id: UUID, project_id: UUID, rows: list[dict]) -> int:
    saved = 0
    for row in rows:
        sku = normalize_sku(row.get("sku"))
        if not sku:
            continue
        variant = _norm(row.get("variant"))
        size = _norm(row.get("size"))
        product_name = _norm(row.get("product_name") or row.get("name"))
        brand = _norm(row.get("brand") or row.get("company_name"))
        category_name = _norm(row.get("category_name") or row.get("category"))
        aliases = normalize_aliases(row.get("aliases")) if row.get("aliases") is not None else []
        codes = row.get("defect_codes") or row.get("defect_code") or []
        if isinstance(codes, str):
            codes = [part.strip() for part in codes.split("|") if part.strip()]
        existing = db.scalar(
            select(ProductCatalogSku).where(
                ProductCatalogSku.project_id == project_id,
                func.upper(ProductCatalogSku.sku) == sku,
                func.coalesce(ProductCatalogSku.variant, "") == (variant or ""),
                func.coalesce(ProductCatalogSku.size, "") == (size or ""),
            )
        )
        chosen_cat = get_or_create_category(
            db,
            workspace_id,
            project_id,
            category_name=category_name or infer_category_name(sku, product_name),
        )
        if existing:
            existing.defect_codes = list(codes)
            existing.active = True
            if product_name:
                existing.product_name = product_name
            if brand:
                existing.brand = brand
                existing.company_name = brand
            if aliases:
                existing.aliases = normalize_aliases(list(existing.aliases or []) + aliases)
            if category_name or not existing.category_id:
                existing.category_id = chosen_cat.id
                existing.category_name = chosen_cat.name
        else:
            db.add(
                ProductCatalogSku(
                    workspace_id=workspace_id,
                    project_id=project_id,
                    sku=sku,
                    product_name=product_name,
                    category_id=chosen_cat.id,
                    category_name=chosen_cat.name,
                    brand=brand,
                    company_name=brand,
                    aliases=aliases,
                    variant=variant,
                    size=size,
                    defect_codes=list(codes),
                    active=True,
                )
            )
        saved += 1
    db.flush()
    if saved:
        invalidate_catalog_matcher(workspace_id, project_id)
    return saved


def _match_catalog(db: Session, project_id: UUID, sku: str, variant: str | None, size: str | None) -> ProductCatalogSku | None:
    norm_sku = normalize_sku(sku)
    if not norm_sku:
        return None
    rows = list(
        db.scalars(
            select(ProductCatalogSku).where(
                ProductCatalogSku.project_id == project_id,
                func.upper(ProductCatalogSku.sku) == norm_sku,
                ProductCatalogSku.active.is_(True),
            )
        )
    )
    for row in rows:
        if (row.variant or None) == variant and (row.size or None) == size:
            return row
    for row in rows:
        if variant and (row.variant or None) not in (None, variant):
            continue
        if size and (row.size or None) not in (None, size):
            continue
        return row
    return None


def _match_legacy_cohort(
    db: Session,
    project_id: UUID,
    sku: str | None,
    variant: str | None,
    size: str | None,
    returned_at: datetime | None,
) -> EligibleOrderCohort | None:
    norm_sku = normalize_sku(sku)
    if not norm_sku:
        return None
    rows = list(
        db.scalars(
            select(EligibleOrderCohort).where(
                EligibleOrderCohort.project_id == project_id,
                func.upper(EligibleOrderCohort.sku) == norm_sku,
            )
        )
    )
    for row in rows:
        if variant and row.variant not in (None, variant):
            continue
        if size and row.size not in (None, size):
            continue
        if returned_at and row.window_start and returned_at < row.window_start:
            continue
        if returned_at and row.window_end and returned_at > row.window_end:
            continue
        return row
    return rows[0] if rows else None


def _match_order_cohort(
    db: Session,
    project_id: UUID,
    sku_id: UUID | None,
    returned_at: datetime | None,
) -> ProductOrderCohort | None:
    if sku_id is None:
        return None
    rows = list(
        db.scalars(
            select(ProductOrderCohort)
            .where(
                ProductOrderCohort.project_id == project_id,
                ProductOrderCohort.sku_id == sku_id,
            )
            .order_by(ProductOrderCohort.cohort_start.desc())
        )
    )
    ret_date = returned_at.date() if returned_at else None
    for row in rows:
        if ret_date and row.cohort_start <= ret_date <= row.cohort_end:
            return row
    return rows[0] if rows else None


def import_cohorts(db: Session, workspace_id: UUID, project_id: UUID, rows: list[dict]) -> int:
    """Import legacy eligible_order_cohorts rows (backwards-compatible)."""
    saved = 0
    for row in rows:
        sku = normalize_sku(row.get("sku"))
        db.add(
            EligibleOrderCohort(
                workspace_id=workspace_id,
                project_id=project_id,
                sku=sku,
                variant=_norm(row.get("variant")),
                size=_norm(row.get("size")),
                cohort_label=_norm(row.get("cohort_label") or row.get("label")),
                window_start=_parse_dt(row.get("window_start")),
                window_end=_parse_dt(row.get("window_end")),
                eligible_orders=int(row["eligible_orders"]) if row.get("eligible_orders") not in (None, "") else None,
            )
        )
        saved += 1
    db.flush()
    return saved


def upsert_order_cohorts(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    rows: list[dict],
) -> dict:
    """Idempotent upsert into `product_order_cohorts` on (workspace_id, project_id, sku_id, cohort_start, cohort_end, channel)."""
    saved = 0
    errors: list[dict] = []
    cohorts_out: list[dict] = []

    for idx, raw in enumerate(rows, start=1):
        sku_id_val = raw.get("sku_id")
        sku_code = normalize_sku(raw.get("sku") or raw.get("product_sku"))
        sku_row: ProductCatalogSku | None = None
        if sku_id_val:
            sku_row = db.get(ProductCatalogSku, UUID(str(sku_id_val)))
        elif sku_code:
            sku_row = resolve_or_register_sku(db, workspace_id, project_id, sku=sku_code)
        if sku_row is None or sku_row.workspace_id != workspace_id or sku_row.project_id != project_id:
            errors.append({"row_number": idx, "error_reason": "Valid sku or sku_id is required"})
            continue

        c_start = _parse_date(raw.get("cohort_start") or raw.get("window_start")) or date.today().replace(day=1)
        c_end = _parse_date(raw.get("cohort_end") or raw.get("window_end")) or date.today()
        if c_end < c_start:
            errors.append({"row_number": idx, "error_reason": "cohort_end cannot precede cohort_start"})
            continue

        try:
            elig = int(raw.get("eligible_orders"))
            if elig < 0:
                raise ValueError("eligible_orders must be >= 0")
        except (TypeError, ValueError):
            errors.append({"row_number": idx, "error_reason": "eligible_orders must be a non-negative integer"})
            continue

        channel = (_norm(raw.get("channel")) or "all").lower()
        stmt = (
            pg_insert(ProductOrderCohort)
            .values(
                workspace_id=workspace_id,
                project_id=project_id,
                sku_id=sku_row.id,
                cohort_start=c_start,
                cohort_end=c_end,
                channel=channel,
                eligible_orders=elig,
            )
            .on_conflict_do_update(
                constraint="product_order_cohorts_uidx",
                set_={
                    "eligible_orders": elig,
                    "updated_at": datetime.now(timezone.utc),
                },
            )
            .returning(ProductOrderCohort)
        )
        cohort_obj = db.scalar(stmt)
        assert cohort_obj is not None
        saved += 1
        cohorts_out.append(
            {
                "id": str(cohort_obj.id),
                "sku_id": str(sku_row.id),
                "sku": sku_row.sku,
                "product_name": sku_row.product_name,
                "cohort_start": cohort_obj.cohort_start.isoformat(),
                "cohort_end": cohort_obj.cohort_end.isoformat(),
                "channel": cohort_obj.channel,
                "eligible_orders": cohort_obj.eligible_orders,
            }
        )
    db.flush()
    return {"accepted": saved, "rejected": len(errors), "cohorts": cohorts_out, "errors": errors}


def list_order_cohorts(db: Session, workspace_id: UUID, project_id: UUID, sku: str | None = None) -> list[dict]:
    by_id, _ = build_sku_lookup(db, workspace_id, project_id)
    norm_sku = normalize_sku(sku)
    out: list[dict] = []
    for ch in db.scalars(
        select(ProductOrderCohort)
        .where(
            ProductOrderCohort.workspace_id == workspace_id,
            ProductOrderCohort.project_id == project_id,
        )
        .order_by(ProductOrderCohort.cohort_start.desc())
    ):
        info = by_id.get(ch.sku_id) or {}
        code = info.get("product_sku") or ""
        if norm_sku and code.upper() != norm_sku:
            continue
        out.append(
            {
                "id": str(ch.id),
                "sku_id": str(ch.sku_id),
                "sku": code,
                "product_name": info.get("product_name"),
                "category_name": info.get("category_name"),
                "cohort_start": ch.cohort_start.isoformat(),
                "cohort_end": ch.cohort_end.isoformat(),
                "channel": ch.channel,
                "eligible_orders": ch.eligible_orders,
            }
        )
    for ch in db.scalars(
        select(EligibleOrderCohort)
        .where(
            EligibleOrderCohort.workspace_id == workspace_id,
            EligibleOrderCohort.project_id == project_id,
        )
        .order_by(EligibleOrderCohort.created_at.desc())
    ):
        if norm_sku and (ch.sku or "").upper() != norm_sku:
            continue
        out.append(
            {
                "id": str(ch.id),
                "sku_id": None,
                "sku": ch.sku,
                "product_name": None,
                "category_name": None,
                "cohort_start": ch.window_start.date().isoformat() if ch.window_start else None,
                "cohort_end": ch.window_end.date().isoformat() if ch.window_end else None,
                "channel": "all",
                "eligible_orders": ch.eligible_orders,
            }
        )
    return out


def import_returns(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    actor_id: UUID,
    returns: list[dict],
    catalog: list[dict] | None = None,
    cohorts: list[dict] | None = None,
    file_meta: LocalFileMeta | None = None,
    auto_register_sku: bool = False,
) -> dict:
    if catalog:
        upsert_catalog_rows(db, workspace_id, project_id, catalog)
    if cohorts:
        import_cohorts(db, workspace_id, project_id, cohorts)
    source = get_or_create_source(
        db,
        workspace_id=workspace_id,
        project_id=project_id,
        source_type="internal",
        source_id=None,
        display_name="returns-upload",
        dataset_type="owned",
        file_meta=file_meta,
    )
    rules = load_tenant_rules(db, workspace_id, project_id)
    get_active_taxonomy(db, workspace_id, project_id)
    batch_id = uuid4()
    accepted = 0
    updated = 0
    errors: list[dict] = []
    classified = 0

    # Prefetch tenant catalog, cohorts, and existing order returns in bulk (4 queries instead of 4*N!)
    catalog_by_sku: dict[str, list[ProductCatalogSku]] = {}
    for crow in db.scalars(
        select(ProductCatalogSku).where(
            ProductCatalogSku.project_id == project_id,
            ProductCatalogSku.active.is_(True),
        )
    ):
        catalog_by_sku.setdefault(crow.sku.upper(), []).append(crow)

    order_cohorts_by_sku_id: dict[UUID, list[ProductOrderCohort]] = {}
    for ch in db.scalars(
        select(ProductOrderCohort)
        .where(ProductOrderCohort.project_id == project_id)
        .order_by(ProductOrderCohort.cohort_start.desc())
    ):
        order_cohorts_by_sku_id.setdefault(ch.sku_id, []).append(ch)

    legacy_cohorts_by_sku: dict[str, list[EligibleOrderCohort]] = {}
    for ch in db.scalars(
        select(EligibleOrderCohort).where(EligibleOrderCohort.project_id == project_id)
    ):
        if ch.sku:
            legacy_cohorts_by_sku.setdefault(ch.sku.upper(), []).append(ch)

    existing_returns_by_key: dict[tuple[str, UUID], ProductReturn] = {}
    for er in db.scalars(
        select(ProductReturn).where(
            ProductReturn.workspace_id == workspace_id,
            ProductReturn.project_id == project_id,
            ProductReturn.order_id.is_not(None),
            ProductReturn.catalog_sku_id.is_not(None),
        )
    ):
        if er.order_id and er.catalog_sku_id:
            existing_returns_by_key[(er.order_id, er.catalog_sku_id)] = er

    def _match_catalog_cached(sku_code: str, variant_val: str | None, size_val: str | None) -> ProductCatalogSku | None:
        candidates = catalog_by_sku.get(sku_code, [])
        for crow in candidates:
            if (crow.variant or None) == variant_val and (crow.size or None) == size_val:
                return crow
        for crow in candidates:
            if variant_val and (crow.variant or None) not in (None, variant_val):
                continue
            if size_val and (crow.size or None) not in (None, size_val):
                continue
            return crow
        return None

    def _match_order_cohort_cached(sku_id_val: UUID | None, ret_dt: datetime | None) -> ProductOrderCohort | None:
        if sku_id_val is None:
            return None
        candidates = order_cohorts_by_sku_id.get(sku_id_val, [])
        ret_d = ret_dt.date() if ret_dt else None
        for ch in candidates:
            if ret_d and ch.cohort_start <= ret_d <= ch.cohort_end:
                return ch
        return candidates[0] if candidates else None

    def _match_legacy_cohort_cached(
        sku_code: str, variant_val: str | None, size_val: str | None, ret_dt: datetime | None
    ) -> EligibleOrderCohort | None:
        candidates = legacy_cohorts_by_sku.get(sku_code, [])
        for ch in candidates:
            if variant_val and ch.variant not in (None, variant_val):
                continue
            if size_val and ch.size not in (None, size_val):
                continue
            if ret_dt and ch.window_start and ret_dt < ch.window_start:
                continue
            if ret_dt and ch.window_end and ret_dt > ch.window_end:
                continue
            return ch
        return candidates[0] if candidates else None

    for index, raw in enumerate(returns, start=1):
        sku = normalize_sku(raw.get("sku") or raw.get("product_sku"))
        variant = _norm(raw.get("variant"))
        size = _norm(raw.get("size"))
        explicit_defect = _norm(raw.get("defect_code") or raw.get("defect"))
        order_id = _norm(raw.get("order_id"))
        external_id = _norm(raw.get("external_id")) or order_id or f"return-{uuid4().hex[:8]}-{index}"
        if not sku:
            errors.append(
                write_import_error(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    source_id=source.id,
                    batch_id=batch_id,
                    row_number=index,
                    external_id=external_id,
                    error_code="schema",
                    error_reason=f"Row {index}: SKU is required",
                    tenant_rules=rules,
                )
            )
            continue
        catalog_row = _match_catalog_cached(sku, variant, size)
        if catalog_row is None and auto_register_sku:
            catalog_row = resolve_or_register_sku(
                db,
                workspace_id,
                project_id,
                sku=sku,
                product_name=_norm(raw.get("product_name")),
                brand=_norm(raw.get("brand") or raw.get("company_name")),
                category_name=_norm(raw.get("category_name") or raw.get("category")),
                variant=variant,
                size=size,
                defect_codes=[explicit_defect] if explicit_defect else [],
            )
            if catalog_row is not None:
                catalog_by_sku.setdefault(catalog_row.sku.upper(), []).append(catalog_row)
        if catalog_row is None:
            errors.append(
                write_import_error(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    source_id=source.id,
                    batch_id=batch_id,
                    row_number=index,
                    external_id=external_id,
                    error_code="schema",
                    error_reason=f"Row {index}: SKU {sku} is not in the tenant catalog",
                    tenant_rules=rules,
                )
            )
            continue
        if variant and catalog_row.variant and catalog_row.variant != variant:
            errors.append(
                write_import_error(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    source_id=source.id,
                    batch_id=batch_id,
                    row_number=index,
                    external_id=external_id,
                    error_code="schema",
                    error_reason=f"Row {index}: variant {variant} is not valid for SKU {sku}",
                    tenant_rules=rules,
                )
            )
            continue
        if size and catalog_row.size and catalog_row.size != size:
            errors.append(
                write_import_error(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    source_id=source.id,
                    batch_id=batch_id,
                    row_number=index,
                    external_id=external_id,
                    error_code="schema",
                    error_reason=f"Row {index}: size {size} is not valid for SKU {sku}",
                    tenant_rules=rules,
                )
            )
            continue
        allowed_defects = [code for code in (catalog_row.defect_codes or []) if code]
        if explicit_defect and allowed_defects and explicit_defect not in allowed_defects and not auto_register_sku:
            errors.append(
                write_import_error(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    source_id=source.id,
                    batch_id=batch_id,
                    row_number=index,
                    external_id=external_id,
                    error_code="schema",
                    error_reason=f"Row {index}: defect code {explicit_defect} is not valid for SKU {sku}",
                    tenant_rules=rules,
                )
            )
            continue

        # Check idempotent deduplication on (workspace_id, project_id, order_id, catalog_sku_id)
        existing_return: ProductReturn | None = (
            existing_returns_by_key.get((order_id, catalog_row.id)) if order_id else None
        )

        comment = raw.get("return_reason_text") or raw.get("comment") or raw.get("text") or raw.get("review")
        feedback_id = existing_return.feedback_id if existing_return else None
        comment_redacted = existing_return.comment_redacted if existing_return else None
        inferred_defect: str | None = None

        if isinstance(comment, str) and comment.strip():
            redaction = redact_text(comment, tenant_rules=rules, vault_originals=False)
            comment_redacted = redaction.redacted_text
            ingest = ingest_canonical_records(
                db,
                workspace_id=workspace_id,
                project_id=project_id,
                actor_id=actor_id,
                source=source,
                rows=[
                    {
                        "external_id": f"return-{order_id or external_id}-{sku}",
                        "text": comment,
                        "product_sku": sku,
                        "record_type": "return",
                    }
                ],
                dataset_type="owned",
                record_type="return",
            )
            if ingest.get("items"):
                feedback_id = UUID(str(ingest["items"][0]["id"]))
                item = db.get(FeedbackItem, feedback_id)
                if item:
                    job = analyze_item(db, item)
                    classified += 1
                    if job and isinstance(job.pipeline_trace, dict):
                        inferred_defect = job.pipeline_trace.get("inferred_defect_code")
            if not inferred_defect:
                inferred_defect = infer_defect_code(comment_redacted)

        if explicit_defect:
            final_defect = explicit_defect
            defect_source = "explicit"
        elif inferred_defect:
            final_defect = inferred_defect
            defect_source = "inferred_nlp"
        else:
            final_defect = None
            defect_source = "explicit"

        returned_at = _parse_dt(raw.get("returned_at") or raw.get("timestamp"))
        order_cohort = _match_order_cohort_cached(catalog_row.id, returned_at)
        legacy_cohort = _match_legacy_cohort_cached(sku, variant, size, returned_at)
        if order_cohort is None and legacy_cohort is None and raw.get("eligible_orders") not in (None, ""):
            new_cohort = EligibleOrderCohort(
                workspace_id=workspace_id,
                project_id=project_id,
                sku=sku,
                variant=variant,
                size=size,
                eligible_orders=int(raw["eligible_orders"]),
            )
            db.add(new_cohort)
            db.flush()
            legacy_cohort = new_cohort
            legacy_cohorts_by_sku.setdefault(sku, []).append(new_cohort)

        qa_task_id = raw.get("qa_task_id")
        if existing_return is not None:
            existing_return.variant = variant or existing_return.variant
            existing_return.size = size or existing_return.size
            existing_return.defect_code = final_defect or existing_return.defect_code
            existing_return.defect_source = defect_source
            existing_return.returned_at = returned_at or existing_return.returned_at
            existing_return.eligible_cohort_id = legacy_cohort.id if legacy_cohort else existing_return.eligible_cohort_id
            existing_return.cohort_id = order_cohort.id if order_cohort else existing_return.cohort_id
            existing_return.feedback_id = feedback_id
            existing_return.comment_redacted = comment_redacted
            existing_return.updated_at = datetime.now(timezone.utc)
            updated += 1
        else:
            new_ret = ProductReturn(
                workspace_id=workspace_id,
                project_id=project_id,
                catalog_sku_id=catalog_row.id,
                sku=sku,
                variant=variant,
                size=size,
                defect_code=final_defect,
                defect_source=defect_source,
                order_id=order_id,
                returned_at=returned_at,
                eligible_cohort_id=legacy_cohort.id if legacy_cohort else None,
                cohort_id=order_cohort.id if order_cohort else None,
                qa_task_id=UUID(str(qa_task_id)) if qa_task_id else None,
                dataset_type="owned",
                feedback_id=feedback_id,
                comment_redacted=comment_redacted,
            )
            db.add(new_ret)
            if order_id:
                existing_returns_by_key[(order_id, catalog_row.id)] = new_ret
        accepted += 1
    refresh_insights(db, workspace_id, project_id, dataset_types={"owned"})
    db.flush()
    return {
        "accepted": accepted,
        "updated": updated,
        "rejected": len(errors),
        "classified_comments": classified,
        "errors": errors,
        "source_id": str(source.id),
        "import_batch_id": str(batch_id),
    }


def return_rate_summary(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    *,
    sku: str | None = None,
    brand: str | None = None,
    category_name: str | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> dict:
    norm_sku = normalize_sku(sku)
    sku_by_id, sku_by_code = build_sku_lookup(db, workspace_id, project_id)

    new_cohorts = list(
        db.scalars(
            select(ProductOrderCohort).where(
                ProductOrderCohort.workspace_id == workspace_id,
                ProductOrderCohort.project_id == project_id,
            )
        )
    )
    legacy_cohorts = list(
        db.scalars(
            select(EligibleOrderCohort).where(
                EligibleOrderCohort.workspace_id == workspace_id,
                EligibleOrderCohort.project_id == project_id,
            )
        )
    )
    returns = list(
        db.scalars(
            select(ProductReturn).where(
                ProductReturn.workspace_id == workspace_id,
                ProductReturn.project_id == project_id,
                ProductReturn.dataset_type == "owned",
            )
        )
    )

    def _sku_code_for_new_cohort(ch: ProductOrderCohort) -> str:
        return (sku_by_id.get(ch.sku_id) or {}).get("product_sku", "").upper()

    if norm_sku:
        new_cohorts = [c for c in new_cohorts if _sku_code_for_new_cohort(c) == norm_sku]
        legacy_cohorts = [c for c in legacy_cohorts if (c.sku or "").upper() == norm_sku]
        returns = [r for r in returns if (r.sku or "").upper() == norm_sku]

    if brand:
        target_brand = brand.strip().lower()
        matching = {code for code, info in sku_by_code.items() if (info.get("brand") or "").lower() == target_brand}
        new_cohorts = [c for c in new_cohorts if _sku_code_for_new_cohort(c) in matching]
        legacy_cohorts = [c for c in legacy_cohorts if (c.sku or "").upper() in matching]
        returns = [r for r in returns if (r.sku or "").upper() in matching]

    if category_name:
        target_cat = category_name.strip().lower()
        matching = {code for code, info in sku_by_code.items() if (info.get("category_name") or "").lower() == target_cat}
        new_cohorts = [c for c in new_cohorts if _sku_code_for_new_cohort(c) in matching]
        legacy_cohorts = [c for c in legacy_cohorts if (c.sku or "").upper() in matching]
        returns = [r for r in returns if (r.sku or "").upper() in matching]

    w_start_d = window_start.date() if window_start else None
    w_end_d = window_end.date() if window_end else None
    if window_start:
        new_cohorts = [c for c in new_cohorts if c.cohort_end >= w_start_d]
        legacy_cohorts = [c for c in legacy_cohorts if c.window_end is None or c.window_end >= window_start]
        returns = [r for r in returns if r.returned_at is None or r.returned_at >= window_start]
    if window_end:
        new_cohorts = [c for c in new_cohorts if c.cohort_start <= w_end_d]
        legacy_cohorts = [c for c in legacy_cohorts if c.window_start is None or c.window_start <= window_end]
        returns = [r for r in returns if r.returned_at is None or r.returned_at <= window_end]

    eligible_values = [int(c.eligible_orders) for c in new_cohorts] + [
        int(c.eligible_orders) for c in legacy_cohorts if c.eligible_orders is not None
    ]
    eligible_orders = sum(eligible_values) if eligible_values else 0
    returned_orders = len({(r.order_id or str(r.id), (r.sku or "").upper()) for r in returns})
    if not eligible_values or eligible_orders == 0:
        rate = None
        status = "Unavailable"
    else:
        rate = round(100.0 * returned_orders / eligible_orders, 2)
        status = "ok"

    # Per-SKU, per-Brand, per-Category, and per-(SKU, variant, size, defect_code) deterministic breakdowns
    by_sku_map: dict[str, dict] = {}
    variant_defect_map: dict[tuple[str, str, str, str], dict] = {}

    def _ensure_sku_entry(code: str) -> dict:
        info = sku_by_code.get(code) or {}
        return by_sku_map.setdefault(
            code,
            {
                "sku": code,
                "sku_id": info.get("catalog_sku_id"),
                "product_name": info.get("product_name"),
                "brand": info.get("brand") or "Unassigned Brand",
                "category_name": info.get("category_name") or "Uncategorized",
                "order_keys": set(),
                "eligible_orders": 0,
                "has_cohort": False,
                "defects": {},
            },
        )

    for r in returns:
        code = (r.sku or "UNKNOWN").upper()
        entry = _ensure_sku_entry(code)
        entry["order_keys"].add(r.order_id or str(r.id))
        if r.defect_code:
            entry["defects"][r.defect_code] = entry["defects"].get(r.defect_code, 0) + 1
        vd_key = (code, r.variant or "—", r.size or "—", r.defect_code or "unspecified")
        vd_row = variant_defect_map.setdefault(
            vd_key,
            {
                "sku": code,
                "product_name": entry["product_name"],
                "brand": entry["brand"],
                "variant": r.variant,
                "size": r.size,
                "defect_code": r.defect_code or "unspecified",
                "return_count": 0,
                "inferred_count": 0,
            },
        )
        vd_row["return_count"] += 1
        if r.defect_source == "inferred_nlp":
            vd_row["inferred_count"] += 1

    for ch in new_cohorts:
        code = _sku_code_for_new_cohort(ch)
        if not code:
            continue
        entry = _ensure_sku_entry(code)
        entry["has_cohort"] = True
        entry["eligible_orders"] += int(ch.eligible_orders)

    for ch in legacy_cohorts:
        if not ch.sku:
            continue
        code = ch.sku.upper()
        entry = _ensure_sku_entry(code)
        if ch.eligible_orders is not None:
            entry["has_cohort"] = True
            entry["eligible_orders"] += int(ch.eligible_orders)

    by_sku = []
    by_brand_acc: dict[str, dict] = {}
    by_cat_acc: dict[str, dict] = {}

    for code, entry in sorted(by_sku_map.items()):
        ret_cnt = len(entry["order_keys"])
        elig = entry["eligible_orders"]
        sku_rate = round(100.0 * ret_cnt / elig, 2) if (entry["has_cohort"] and elig > 0) else None
        by_sku.append(
            {
                "sku": code,
                "sku_id": entry["sku_id"],
                "product_name": entry["product_name"],
                "brand": entry["brand"],
                "category_name": entry["category_name"],
                "returned_orders": ret_cnt,
                "eligible_orders": elig if entry["has_cohort"] else None,
                "n": elig if entry["has_cohort"] else 0,
                "return_rate": sku_rate,
                "return_rate_pct": sku_rate,
                "return_rate_status": "ok" if sku_rate is not None else "Unavailable",
                "return_rate_note": None if sku_rate is not None else "Unavailable — add order cohort",
                "defects": entry["defects"],
            }
        )
        for acc_map, key_name, key_val in (
            (by_brand_acc, "brand", entry["brand"]),
            (by_cat_acc, "category_name", entry["category_name"]),
        ):
            b = acc_map.setdefault(
                key_val,
                {key_name: key_val, "returned_orders": 0, "eligible_orders": 0, "has_cohort": False},
            )
            b["returned_orders"] += ret_cnt
            if entry["has_cohort"]:
                b["has_cohort"] = True
                b["eligible_orders"] += elig

    def _finalize_group(acc_map: dict[str, dict], key_name: str) -> list[dict]:
        rows_out = []
        for k, b in sorted(acc_map.items()):
            r_pct = (
                round(100.0 * b["returned_orders"] / b["eligible_orders"], 2)
                if (b["has_cohort"] and b["eligible_orders"] > 0)
                else None
            )
            rows_out.append(
                {
                    key_name: k,
                    "returned_orders": b["returned_orders"],
                    "eligible_orders": b["eligible_orders"] if b["has_cohort"] else None,
                    "n": b["eligible_orders"] if b["has_cohort"] else 0,
                    "return_rate": r_pct,
                    "return_rate_pct": r_pct,
                    "return_rate_status": "ok" if r_pct is not None else "Unavailable",
                }
            )
        return rows_out

    owned_feedback = db.scalar(
        select(func.count()).select_from(FeedbackItem).where(
            FeedbackItem.workspace_id == workspace_id,
            FeedbackItem.project_id == project_id,
            FeedbackItem.dataset_type == "owned",
            FeedbackItem.status == "accepted",
        )
    )
    return {
        "sku": norm_sku,
        "brand": brand,
        "category_name": category_name,
        "returned_orders": returned_orders,
        "eligible_orders": eligible_orders if eligible_values else None,
        "n": eligible_orders if eligible_values else 0,
        "return_rate": rate,
        "return_rate_pct": rate,
        "return_rate_status": status,
        "return_rate_note": None if rate is not None else "Unavailable — add order cohort",
        "owned_feedback_total": int(owned_feedback or 0),
        "by_sku": by_sku,
        "by_brand": _finalize_group(by_brand_acc, "brand"),
        "by_category": _finalize_group(by_cat_acc, "category_name"),
        "by_variant_defect": sorted(variant_defect_map.values(), key=lambda x: (-x["return_count"], x["sku"])),
        "formula": "100.0 * distinct_returned_orders / eligible_orders",
    }


def list_qa_tasks(db: Session, workspace_id: UUID, project_id: UUID, sku: str | None = None) -> list[dict]:
    stmt = (
        select(QaTask)
        .where(
            QaTask.workspace_id == workspace_id,
            QaTask.project_id == project_id,
        )
        .order_by(QaTask.created_at.desc())
    )
    norm_sku = normalize_sku(sku)
    if norm_sku:
        stmt = stmt.where(func.upper(QaTask.sku) == norm_sku)
    rows = list(db.scalars(stmt))
    _, sku_by_code = build_sku_lookup(db, workspace_id, project_id)
    return [
        {
            "id": str(row.id),
            "sku": row.sku,
            "sku_id": str(row.catalog_sku_id) if row.catalog_sku_id else None,
            "product_name": (sku_by_code.get(row.sku.upper()) or {}).get("product_name"),
            "brand": (sku_by_code.get(row.sku.upper()) or {}).get("brand"),
            "category_name": (sku_by_code.get(row.sku.upper()) or {}).get("category_name") or "Uncategorized",
            "defect_code": row.defect_code,
            "title": row.title,
            "description": row.description,
            "severity": row.severity or "medium",
            "status": row.status,
            "return_rate_pct": float(row.return_rate_pct) if row.return_rate_pct is not None else None,
            "evidence_feedback_ids": [str(fid) for fid in (row.evidence_feedback_ids or [])],
            "linked_feedback_ids": list(row.linked_feedback_ids or [str(fid) for fid in (row.evidence_feedback_ids or [])]),
            "linked_return_ids": list(row.linked_return_ids or []),
            "evidence_quotes": row.evidence_quotes or [],
            "created_by": str(row.created_by) if row.created_by else None,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            "resolved_at": row.resolved_at.isoformat() if row.resolved_at else None,
        }
        for row in rows
    ]


def create_qa_task(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    actor_id: UUID,
    sku: str,
    title: str,
    defect_code: str | None = None,
    description: str | None = None,
    severity: str = "medium",
    evidence_feedback_ids: list[UUID] | None = None,
) -> dict:
    norm_sku = normalize_sku(sku)
    if not norm_sku:
        raise ValueError("sku is required")
    if severity not in {"low", "medium", "high", "critical"}:
        raise ValueError("severity must be one of: low, medium, high, critical")
    catalog_row = resolve_or_register_sku(db, workspace_id, project_id, sku=norm_sku)

    # Current verified return rate for this SKU
    sku_summary = return_rate_summary(db, workspace_id, project_id, sku=norm_sku)
    current_rate = sku_summary.get("return_rate_pct")

    # Auto-link return records for this SKU (+ defect if specified)
    ret_stmt = select(ProductReturn).where(
        ProductReturn.workspace_id == workspace_id,
        ProductReturn.project_id == project_id,
        func.upper(ProductReturn.sku) == norm_sku,
    )
    if defect_code:
        ret_stmt = ret_stmt.where(ProductReturn.defect_code == defect_code)
    matched_returns = list(db.scalars(ret_stmt.order_by(ProductReturn.created_at.desc()).limit(10)))
    linked_return_ids = [str(r.id) for r in matched_returns]

    fids = list(evidence_feedback_ids or [])
    quotes: list[dict] = []
    if fids:
        items = list(
            db.scalars(
                select(FeedbackItem).where(
                    FeedbackItem.workspace_id == workspace_id,
                    FeedbackItem.project_id == project_id,
                    FeedbackItem.id.in_(fids),
                )
            )
        )
        for it in items:
            quotes.append({"feedback_id": str(it.id), "quote": it.redacted_original})
    else:
        # Gather from M:N feedback_product_links + return feedback_ids
        candidate_fids = list(
            db.scalars(
                select(FeedbackProductLink.feedback_id)
                .where(
                    FeedbackProductLink.workspace_id == workspace_id,
                    FeedbackProductLink.project_id == project_id,
                    func.upper(FeedbackProductLink.sku_code) == norm_sku,
                )
                .limit(10)
            )
        )
        for r in matched_returns:
            if r.feedback_id and r.feedback_id not in candidate_fids:
                candidate_fids.append(r.feedback_id)
        if candidate_fids:
            sku_items = list(
                db.scalars(
                    select(FeedbackItem)
                    .where(
                        FeedbackItem.id.in_(candidate_fids),
                        FeedbackItem.dataset_type == "owned",
                    )
                    .order_by(FeedbackItem.created_at.desc())
                    .limit(5)
                )
            )
        else:
            sku_items = list(
                db.scalars(
                    select(FeedbackItem)
                    .where(
                        FeedbackItem.workspace_id == workspace_id,
                        FeedbackItem.project_id == project_id,
                        FeedbackItem.dataset_type == "owned",
                        func.upper(FeedbackItem.product_sku) == norm_sku,
                    )
                    .order_by(FeedbackItem.created_at.desc())
                    .limit(5)
                )
            )
        fids = [it.id for it in sku_items]
        quotes = [{"feedback_id": str(it.id), "quote": it.redacted_original} for it in sku_items]
        # Also include redacted return comments if no feedback quotes yet
        if not quotes:
            for r in matched_returns[:5]:
                if r.comment_redacted:
                    quotes.append({"feedback_id": str(r.feedback_id or r.id), "quote": r.comment_redacted})

    row = QaTask(
        workspace_id=workspace_id,
        project_id=project_id,
        sku=norm_sku,
        catalog_sku_id=catalog_row.id if catalog_row else None,
        defect_code=_norm(defect_code),
        title=title.strip(),
        description=_norm(description),
        severity=severity,
        status="open",
        return_rate_pct=current_rate,
        evidence_feedback_ids=fids,
        linked_feedback_ids=[str(fid) for fid in fids],
        linked_return_ids=linked_return_ids,
        evidence_quotes=quotes,
        created_by=actor_id,
    )
    db.add(row)
    db.flush()
    return {
        "id": str(row.id),
        "sku": row.sku,
        "sku_id": str(catalog_row.id) if catalog_row else None,
        "product_name": catalog_row.product_name if catalog_row else None,
        "brand": (catalog_row.brand or catalog_row.company_name) if catalog_row else None,
        "category_name": catalog_row.category_name if catalog_row else "Uncategorized",
        "defect_code": row.defect_code,
        "title": row.title,
        "description": row.description,
        "severity": row.severity,
        "status": row.status,
        "return_rate_pct": current_rate,
        "evidence_feedback_ids": [str(fid) for fid in fids],
        "linked_feedback_ids": [str(fid) for fid in fids],
        "linked_return_ids": linked_return_ids,
        "evidence_quotes": quotes,
        "created_by": str(actor_id),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "resolved_at": None,
    }


def update_qa_task_status(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    task_id: UUID,
    status: str | None = None,
    severity: str | None = None,
    title: str | None = None,
    description: str | None = None,
) -> dict:
    row = db.get(QaTask, task_id)
    if row is None or row.workspace_id != workspace_id or row.project_id != project_id:
        raise KeyError("QA task not found")
    if status is not None:
        if status not in {"open", "in_progress", "resolved"}:
            raise ValueError("status must be one of: open, in_progress, resolved")
        row.status = status
        row.resolved_at = datetime.now(timezone.utc) if status == "resolved" else None
    if severity is not None:
        if severity not in {"low", "medium", "high", "critical"}:
            raise ValueError("severity must be one of: low, medium, high, critical")
        row.severity = severity
    if title is not None and title.strip():
        row.title = title.strip()
    if description is not None:
        row.description = description.strip() or None
    row.updated_at = datetime.now(timezone.utc)
    db.flush()
    return {
        "id": str(row.id),
        "sku": row.sku,
        "defect_code": row.defect_code,
        "title": row.title,
        "description": row.description,
        "severity": row.severity,
        "status": row.status,
        "return_rate_pct": float(row.return_rate_pct) if row.return_rate_pct is not None else None,
        "evidence_feedback_ids": [str(fid) for fid in (row.evidence_feedback_ids or [])],
        "linked_feedback_ids": list(row.linked_feedback_ids or []),
        "linked_return_ids": list(row.linked_return_ids or []),
        "evidence_quotes": row.evidence_quotes or [],
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "resolved_at": row.resolved_at.isoformat() if row.resolved_at else None,
    }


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
) -> dict:
    comp_brand = (competitor_name or name or "competitor").strip()
    source = get_or_create_source(
        db,
        workspace_id=workspace_id,
        project_id=project_id,
        source_type="json" if (not file_meta or file_meta.file_name.endswith(".json")) else "csv",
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
        rows=rows,
        dataset_type="competitor",
        competitor_name=comp_brand,
    )
    db.add(
        CompetitorDataset(
            workspace_id=workspace_id,
            project_id=project_id,
            source_id=source.id,
            name=name,
            permission_scope="all_users",
            license_note=license_note,
        )
    )
    db.flush()
    item_ids = [UUID(str(row["id"])) for row in result.get("items") or []]
    if item_ids:
        analyze_items(db, workspace_id, project_id, item_ids)
    result["dataset_type"] = "competitor"
    result["name"] = name
    result["competitor_name"] = comp_brand
    return result


def _sentiment_and_theme_dist(
    db: Session,
    workspace_id: UUID,
    items: list[FeedbackItem],
) -> tuple[dict[str, int], dict[str, int]]:
    sent = {"positive": 0, "negative": 0, "neutral": 0, "mixed": 0}
    themes: dict[str, int] = {}
    if not items:
        return sent, themes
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
    return sent, themes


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
    sku_by_id, sku_by_code = build_sku_lookup(db, workspace_id, project_id)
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
            # Check M:N links, catalog_sku_id, or metadata category_name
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
                # Match by category row name when metadata only has category_name
                from app.models import ProductCategory

                cat_obj = db.get(ProductCategory, category_id)
                if cat_obj and meta_cat == cat_obj.name.lower():
                    return True
            return False

        items = [it for it in items if _matches_cat(it)]

    owned = [it for it in items if it.dataset_type == "owned"]
    competitor = [it for it in items if it.dataset_type == "competitor"]
    if competitor_name:
        target_comp = competitor_name.strip().lower()
        competitor = [it for it in competitor if (it.competitor_name or "").strip().lower() == target_comp]

    owned_sent, owned_themes = _sentiment_and_theme_dist(db, workspace_id, owned)
    comp_sent, comp_themes = _sentiment_and_theme_dist(db, workspace_id, competitor)

    # Breakdown by competitor_name
    by_comp_name: dict[str, list[FeedbackItem]] = {}
    for it in competitor:
        by_comp_name.setdefault(it.competitor_name or "Unnamed Competitor", []).append(it)
    competitors_by_name = []
    for cname, citems in sorted(by_comp_name.items()):
        cs, ct = _sentiment_and_theme_dist(db, workspace_id, citems)
        competitors_by_name.append(
            {
                "competitor_name": cname,
                "n_competitor": len(citems),
                "sentiment_split": cs,
                "theme_distribution": ct,
                "competitor_return_rate": None,
            }
        )

    resolved_cat_name = category_name
    if not resolved_cat_name and category_id is not None:
        from app.models import ProductCategory

        cat_obj = db.get(ProductCategory, category_id)
        if cat_obj is not None:
            resolved_cat_name = cat_obj.name

    owned_summary = return_rate_summary(
        db,
        workspace_id,
        project_id,
        category_name=resolved_cat_name,
        window_start=window_start,
        window_end=window_end,
    )
    sample_notes = []
    if len(owned) < 10:
        sample_notes.append(f"Small owned sample (n_owned={len(owned)}): interpret percentages cautiously.")
    if len(competitor) < 10:
        sample_notes.append(f"Small competitor sample (n_competitor={len(competitor)}): interpret percentages cautiously.")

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
        "owned": {
            "feedback_count": len(owned),
            "n_feedback": len(owned),
            "sentiment_split": owned_sent,
            "theme_distribution": owned_themes,
            "returned_orders": owned_summary["returned_orders"],
            "eligible_orders": owned_summary["eligible_orders"],
            "n": owned_summary["n"],
            "return_rate": owned_summary["return_rate"],
            "return_rate_status": owned_summary["return_rate_status"],
        },
        "competitor": {
            "feedback_count": len(competitor),
            "n_feedback": len(competitor),
            "sentiment_split": comp_sent,
            "theme_distribution": comp_themes,
            "return_rate": None,
            "competitor_return_rate": None,
            "return_rate_status": "Unavailable",
            "note": "Private competitor return/sales rates are not measured. Separate denominator n_competitor applies.",
        },
        "competitors_by_name": competitors_by_name,
    }
