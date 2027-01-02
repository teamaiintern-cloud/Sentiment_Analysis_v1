"""Import returns, map SKUs, run QA inspections, and compute return counts."""

from __future__ import annotations

import csv
import io
import json
import logging
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.features.catalog.service import normalize_sku
from app.features.ingestion.service import normalize_field_key
from app.features.returns.reasons import CODE_TO_CATEGORY, classify_return_reason
from app.models import (
    FeedbackItem,
    ProductCatalogSku,
    ProductReturn,
    ProductReturnItem,
    QaInspection,
    QaInspectionEvent,
    ReturnImportError,
)

logger = logging.getLogger(__name__)

RETURN_ALIASES = {
    "external_return_id": ["external_return_id", "return_id", "rma", "rma_id", "return_number"],
    "external_item_id": ["external_item_id", "return_item_id", "line_id", "item_id"],
    "order_id": ["order_id", "order_number", "order"],
    "return_date": ["return_date", "returned_at", "date", "created_at"],
    "return_status": ["return_status", "status"],
    "sku": ["sku", "sku_code", "product_sku", "item_sku"],
    "quantity": ["quantity", "qty", "units"],
    "variant": ["variant", "color", "colour"],
    "size": ["size"],
    "customer_reason": ["customer_reason", "reason", "return_reason", "comment", "notes"],
    "return_reason_code": ["return_reason_code", "reason_code"],
    "feedback_id": ["feedback_id"],
    "source": ["source"],
}

QA_RESULTS = {"defect_confirmed", "no_defect_found", "unable_to_verify", "needs_further_inspection"}
QA_DISPOSITIONS = {"repair", "replacement", "refund", "restock", "scrap", "return_to_customer", "other"}
QA_STATUSES = {"pending", "in_progress", "completed"}
RETURN_STATUSES = {"received", "inspecting", "closed", "cancelled"}


def _pick(row: dict[str, Any], field: str, column_map: dict[str, str] | None = None) -> Any:
    lookup = {normalize_field_key(k): v for k, v in row.items()}
    if column_map and field in column_map and column_map[field]:
        wanted = column_map[field]
        if wanted in row and row[wanted] not in (None, ""):
            return row[wanted]
        value = lookup.get(normalize_field_key(wanted))
        if value not in (None, ""):
            return value
    for alias in RETURN_ALIASES[field]:
        value = lookup.get(normalize_field_key(alias))
        if value not in (None, ""):
            return value
    return None


def parse_return_datetime(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).strip()
    if len(text) == 10:
        text = text + "T00:00:00+00:00"
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Invalid date: {value}") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def parse_quantity(value: Any) -> int:
    if value in (None, ""):
        return 1
    try:
        qty = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid quantity: {value}") from exc
    if qty <= 0:
        raise ValueError("Quantity must be greater than 0")
    return qty


def flatten_return_payload(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        rows: list[dict[str, Any]] = []
        for entry in payload:
            rows.extend(flatten_return_payload(entry))
        return rows
    if not isinstance(payload, dict):
        raise ValueError("Each return record must be an object")
    nested = payload.get("returns") or payload.get("items") or payload.get("records")
    if isinstance(nested, list) and ("external_return_id" in payload or "return_id" in payload or payload.get("items")):
        header = {k: v for k, v in payload.items() if k not in {"items", "returns", "records"}}
        if payload.get("items") and isinstance(payload.get("items"), list):
            out = []
            for item in payload["items"]:
                if not isinstance(item, dict):
                    raise ValueError("Return items must be objects")
                merged = dict(header)
                merged.update(item)
                out.append(merged)
            return out
    if isinstance(nested, list) and not any(k in payload for k in ("sku", "product_sku", "sku_code")):
        return flatten_return_payload(nested)
    return [payload]


def parse_return_file(filename: str | None, payload: bytes) -> list[dict[str, Any]]:
    name = (filename or "").lower()
    if name.endswith(".json"):
        parsed = json.loads(payload.decode("utf-8-sig"))
        return flatten_return_payload(parsed)
    if name.endswith(".csv") or not name:
        text = payload.decode("utf-8-sig")
        sample = text[:2048]
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t") if sample.strip() else csv.excel
        reader = csv.DictReader(io.StringIO(text), dialect=dialect)
        rows = [dict(row) for row in reader]
        if not rows:
            raise ValueError("CSV file has no data rows")
        return rows
    raise ValueError("Only CSV and JSON return files are supported")


def _sku_lookup(db: Session, workspace_id: UUID, project_id: UUID) -> dict[str, ProductCatalogSku]:
    rows = list(
        db.scalars(
            select(ProductCatalogSku).where(
                ProductCatalogSku.workspace_id == workspace_id,
                ProductCatalogSku.project_id == project_id,
                ProductCatalogSku.active.is_(True),
            )
        )
    )
    out: dict[str, ProductCatalogSku] = {}
    for row in rows:
        out[row.sku.upper()] = row
        for alias in row.aliases or []:
            if alias:
                out[str(alias).strip().upper()] = row
    return out


def _record_error(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    batch_id: UUID,
    row_number: int | None,
    external_return_id: str | None,
    error_code: str,
    error_reason: str,
) -> dict[str, Any]:
    db.add(
        ReturnImportError(
            workspace_id=workspace_id,
            project_id=project_id,
            import_batch_id=batch_id,
            row_number=row_number,
            external_return_id=external_return_id,
            error_code=error_code,
            error_reason=error_reason,
        )
    )
    return {
        "row_number": row_number,
        "external_return_id": external_return_id,
        "error_code": error_code,
        "error_reason": error_reason,
    }


def preview_or_import_returns(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    rows: list[dict[str, Any]],
    source: str,
    dry_run: bool = False,
    file_meta: dict[str, Any] | None = None,
    column_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    batch_id = uuid4()
    sku_map = _sku_lookup(db, workspace_id, project_id)
    accepted = 0
    duplicates = 0
    unmapped = 0
    rejected = 0
    errors: list[dict[str, Any]] = []
    preview: list[dict[str, Any]] = []
    created_returns: dict[str, ProductReturn] = {}

    for index, raw in enumerate(rows, start=1):
        if not isinstance(raw, dict):
            rejected += 1
            errors.append(
                _record_error(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    batch_id=batch_id,
                    row_number=index,
                    external_return_id=None,
                    error_code="malformed",
                    error_reason=f"Row {index}: record must be an object",
                )
            )
            continue
        external_return_id = str(_pick(raw, "external_return_id", column_map) or "").strip()
        sku_code = normalize_sku(_pick(raw, "sku", column_map))
        try:
            if not external_return_id:
                raise ValueError("external_return_id is required")
            if not sku_code:
                raise ValueError("sku is required")
            quantity = parse_quantity(_pick(raw, "quantity", column_map))
            return_date = parse_return_datetime(_pick(raw, "return_date", column_map))
        except ValueError as exc:
            rejected += 1
            errors.append(
                _record_error(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    batch_id=batch_id,
                    row_number=index,
                    external_return_id=external_return_id or None,
                    error_code="validation",
                    error_reason=str(exc),
                )
            )
            continue

        row_source = str(_pick(raw, "source", column_map) or source or "csv").strip().lower() or "csv"
        existing = db.scalar(
            select(ProductReturn).where(
                ProductReturn.workspace_id == workspace_id,
                ProductReturn.project_id == project_id,
                ProductReturn.source == row_source,
                ProductReturn.external_return_id == external_return_id,
            )
        )
        item_ext = str(_pick(raw, "external_item_id", column_map) or f"{external_return_id}:{sku_code}:{index}").strip()
        if existing is not None:
            dup_item = db.scalar(
                select(ProductReturnItem).where(
                    ProductReturnItem.return_id == existing.id,
                    ProductReturnItem.external_item_id == item_ext,
                )
            )
            if dup_item is not None:
                duplicates += 1
                preview.append(
                    {
                        "row_number": index,
                        "external_return_id": external_return_id,
                        "sku": sku_code,
                        "status": "duplicate",
                    }
                )
                continue

        sku_row = sku_map.get(sku_code)
        classified = classify_return_reason(
            str(_pick(raw, "customer_reason", column_map) or "") or None,
            str(_pick(raw, "return_reason_code", column_map) or "") or None,
        )
        feedback_id = None
        raw_feedback = _pick(raw, "feedback_id", column_map)
        if raw_feedback:
            try:
                candidate = UUID(str(raw_feedback))
            except ValueError:
                rejected += 1
                errors.append(
                    _record_error(
                        db,
                        workspace_id=workspace_id,
                        project_id=project_id,
                        batch_id=batch_id,
                        row_number=index,
                        external_return_id=external_return_id,
                        error_code="validation",
                        error_reason="feedback_id must be a UUID",
                    )
                )
                continue
            fb = db.get(FeedbackItem, candidate)
            if (
                fb is None
                or fb.workspace_id != workspace_id
                or fb.project_id != project_id
                or fb.dataset_type != "owned"
            ):
                rejected += 1
                errors.append(
                    _record_error(
                        db,
                        workspace_id=workspace_id,
                        project_id=project_id,
                        batch_id=batch_id,
                        row_number=index,
                        external_return_id=external_return_id,
                        error_code="feedback_link",
                        error_reason="feedback_id must refer to an owned feedback record in this project",
                    )
                )
                continue
            feedback_id = fb.id

        status = "unmapped" if sku_row is None else "received"
        preview.append(
            {
                "row_number": index,
                "external_return_id": external_return_id,
                "sku": sku_code,
                "quantity": quantity,
                "return_reason_code": classified["return_reason_code"],
                "status": status if sku_row else "unmapped",
                "mapped_sku_id": str(sku_row.id) if sku_row else None,
            }
        )
        if dry_run:
            if sku_row is None:
                unmapped += 1
            else:
                accepted += 1
            continue

        ret = existing or created_returns.get(f"{row_source}:{external_return_id}")
        if ret is None:
            ret = ProductReturn(
                workspace_id=workspace_id,
                project_id=project_id,
                external_return_id=external_return_id,
                order_id=str(_pick(raw, "order_id", column_map) or "").strip() or None,
                return_date=return_date,
                return_status=str(_pick(raw, "return_status", column_map) or "received").strip().lower()
                if str(_pick(raw, "return_status", column_map) or "received").strip().lower() in RETURN_STATUSES
                else "received",
                source=row_source,
                source_metadata={
                    "import_batch_id": str(batch_id),
                    "file": file_meta or {},
                    "original_row": {str(k): (None if v is None else str(v)) for k, v in raw.items()},
                },
            )
            db.add(ret)
            db.flush()
            created_returns[f"{row_source}:{external_return_id}"] = ret

        item = ProductReturnItem(
            workspace_id=workspace_id,
            project_id=project_id,
            return_id=ret.id,
            sku_id=sku_row.id if sku_row else None,
            sku_code=sku_code,
            external_item_id=item_ext,
            quantity=quantity,
            variant=str(_pick(raw, "variant", column_map) or (sku_row.variant if sku_row else "") or "").strip() or None,
            size=str(_pick(raw, "size", column_map) or (sku_row.size if sku_row else "") or "").strip() or None,
            customer_reason=classified["customer_reason"],
            return_reason_code=classified["return_reason_code"],
            reason_category=classified["reason_category"],
            defect_code=classified["defect_code"],
            item_status=status,
            feedback_id=feedback_id,
        )
        db.add(item)
        db.flush()
        if sku_row is None:
            unmapped += 1
        else:
            accepted += 1
            inspection = QaInspection(
                workspace_id=workspace_id,
                project_id=project_id,
                return_item_id=item.id,
                inspection_status="pending",
            )
            db.add(inspection)
            db.flush()
            db.add(
                QaInspectionEvent(
                    workspace_id=workspace_id,
                    project_id=project_id,
                    inspection_id=inspection.id,
                    action="created",
                    after_json={"inspection_status": "pending"},
                )
            )

    db.flush()
    return {
        "import_batch_id": str(batch_id),
        "dry_run": dry_run,
        "accepted": accepted,
        "unmapped": unmapped,
        "duplicates": duplicates,
        "rejected": rejected,
        "errors": errors,
        "preview": preview,
        "note": "Unknown SKUs are queued for manual mapping. New catalog products are not created from return files.",
    }


def _item_payload(db: Session, item: ProductReturnItem) -> dict[str, Any]:
    sku = db.get(ProductCatalogSku, item.sku_id) if item.sku_id else None
    inspections = list(
        db.scalars(
            select(QaInspection)
            .where(QaInspection.return_item_id == item.id)
            .order_by(QaInspection.created_at.desc())
        )
    )
    latest = inspections[0] if inspections else None
    feedback = db.get(FeedbackItem, item.feedback_id) if item.feedback_id else None
    return {
        "id": str(item.id),
        "return_id": str(item.return_id),
        "sku_id": str(item.sku_id) if item.sku_id else None,
        "sku_code": item.sku_code,
        "product_name": sku.product_name if sku else None,
        "brand": sku.brand if sku else None,
        "category_name": sku.category_name if sku else None,
        "variant": item.variant or (sku.variant if sku else None),
        "size": item.size or (sku.size if sku else None),
        "quantity": item.quantity,
        "customer_reason": item.customer_reason,
        "return_reason_code": item.return_reason_code,
        "reason_category": item.reason_category,
        "defect_code": item.defect_code,
        "qa_confirmed_defect_code": item.qa_confirmed_defect_code,
        "item_status": item.item_status,
        "feedback_id": str(item.feedback_id) if item.feedback_id else None,
        "linked_feedback": None
        if feedback is None
        else {
            "id": str(feedback.id),
            "external_id": feedback.external_id,
            "text": feedback.redacted_original,
            "overall_sentiment": feedback.overall_sentiment,
            "dataset_type": feedback.dataset_type,
        },
        "inspection": None if latest is None else inspection_payload(db, latest),
        "created_at": item.created_at.isoformat() if item.created_at else None,
    }


def inspection_payload(db: Session, row: QaInspection) -> dict[str, Any]:
    events = list(
        db.scalars(
            select(QaInspectionEvent)
            .where(QaInspectionEvent.inspection_id == row.id)
            .order_by(QaInspectionEvent.created_at.asc())
        )
    )
    return {
        "id": str(row.id),
        "return_item_id": str(row.return_item_id),
        "inspection_status": row.inspection_status,
        "inspected_at": row.inspected_at.isoformat() if row.inspected_at else None,
        "qa_result": row.qa_result,
        "confirmed_defect_code": row.confirmed_defect_code,
        "qa_notes": row.qa_notes,
        "disposition": row.disposition,
        "history": [
            {
                "id": str(ev.id),
                "action": ev.action,
                "before": ev.before_json,
                "after": ev.after_json,
                "created_at": ev.created_at.isoformat() if ev.created_at else None,
            }
            for ev in events
        ],
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def return_payload(db: Session, row: ProductReturn) -> dict[str, Any]:
    items = list(
        db.scalars(
            select(ProductReturnItem)
            .where(ProductReturnItem.return_id == row.id)
            .order_by(ProductReturnItem.created_at.asc())
        )
    )
    return {
        "id": str(row.id),
        "external_return_id": row.external_return_id,
        "order_id": row.order_id,
        "return_date": row.return_date.isoformat() if row.return_date else None,
        "return_status": row.return_status,
        "source": row.source,
        "source_metadata": row.source_metadata or {},
        "items": [_item_payload(db, item) for item in items],
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def list_returns(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    *,
    q: str | None = None,
    brand: str | None = None,
    category_name: str | None = None,
    sku: str | None = None,
    reason: str | None = None,
    qa_status: str | None = None,
    defect_type: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    page: int = 1,
    page_size: int = 25,
) -> dict[str, Any]:
    stmt = select(ProductReturn).where(
        ProductReturn.workspace_id == workspace_id,
        ProductReturn.project_id == project_id,
    )
    if start:
        stmt = stmt.where(or_(ProductReturn.return_date.is_(None), ProductReturn.return_date >= start))
    if end:
        stmt = stmt.where(or_(ProductReturn.return_date.is_(None), ProductReturn.return_date <= end))
    rows = list(db.scalars(stmt.order_by(ProductReturn.created_at.desc())))
    payloads = [return_payload(db, row) for row in rows]

    def _keep(payload: dict[str, Any]) -> bool:
        items = payload["items"]
        if q:
            blob = " ".join(
                [
                    payload.get("external_return_id") or "",
                    payload.get("order_id") or "",
                    *[
                        " ".join(
                            str(it.get(k) or "")
                            for k in ("sku_code", "product_name", "customer_reason", "return_reason_code")
                        )
                        for it in items
                    ],
                ]
            ).lower()
            if q.lower() not in blob:
                return False
        if brand and not any((it.get("brand") or "").lower() == brand.lower() for it in items):
            return False
        if category_name and not any((it.get("category_name") or "").lower() == category_name.lower() for it in items):
            return False
        if sku and not any((it.get("sku_code") or "").upper() == sku.upper() for it in items):
            return False
        if reason and not any((it.get("return_reason_code") or "") == reason for it in items):
            return False
        if defect_type and not any((it.get("defect_code") or "") == defect_type or (it.get("qa_confirmed_defect_code") or "") == defect_type for it in items):
            return False
        if qa_status and not any(((it.get("inspection") or {}).get("inspection_status") == qa_status) for it in items):
            return False
        return True

    filtered = [row for row in payloads if _keep(row)]
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    start_idx = (page - 1) * page_size
    return {
        "total": len(filtered),
        "page": page,
        "page_size": page_size,
        "returns": filtered[start_idx : start_idx + page_size],
    }


def get_return(db: Session, workspace_id: UUID, project_id: UUID, return_id: UUID) -> dict[str, Any] | None:
    row = db.get(ProductReturn, return_id)
    if row is None or row.workspace_id != workspace_id or row.project_id != project_id:
        return None
    return return_payload(db, row)


def patch_return(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    return_id: UUID,
    body: dict[str, Any],
) -> dict[str, Any]:
    row = db.get(ProductReturn, return_id)
    if row is None or row.workspace_id != workspace_id or row.project_id != project_id:
        raise KeyError("Return not found")
    if body.get("return_status"):
        status = str(body["return_status"]).strip().lower()
        if status not in RETURN_STATUSES:
            raise ValueError("Invalid return_status")
        row.return_status = status
    if "order_id" in body:
        row.order_id = str(body.get("order_id") or "").strip() or None
    items = body.get("items") or []
    for patch in items:
        item_id = UUID(str(patch.get("id")))
        item = db.get(ProductReturnItem, item_id)
        if item is None or item.return_id != row.id:
            raise KeyError("Return item not found")
        patch_return_item(db, workspace_id, project_id, item, patch)
    row.updated_at = datetime.now(timezone.utc)
    db.flush()
    return return_payload(db, row)


def patch_return_item(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    item: ProductReturnItem,
    patch: dict[str, Any],
) -> ProductReturnItem:
    if item.workspace_id != workspace_id or item.project_id != project_id:
        raise KeyError("Return item not found")
    if "return_reason_code" in patch and patch["return_reason_code"]:
        code = str(patch["return_reason_code"]).strip()
        if code not in CODE_TO_CATEGORY:
            raise ValueError("Unknown return_reason_code")
        item.return_reason_code = code
        item.reason_category = CODE_TO_CATEGORY[code]
    if "feedback_id" in patch:
        raw = patch.get("feedback_id")
        if not raw:
            item.feedback_id = None
        else:
            fb = db.get(FeedbackItem, UUID(str(raw)))
            if fb is None or fb.workspace_id != workspace_id or fb.project_id != project_id or fb.dataset_type != "owned":
                raise ValueError("feedback_id must refer to an owned feedback record in this project")
            item.feedback_id = fb.id
    if patch.get("sku_id") or patch.get("sku"):
        sku_row = None
        if patch.get("sku_id"):
            sku_row = db.get(ProductCatalogSku, UUID(str(patch["sku_id"])))
        elif patch.get("sku"):
            sku_row = db.scalar(
                select(ProductCatalogSku).where(
                    ProductCatalogSku.workspace_id == workspace_id,
                    ProductCatalogSku.project_id == project_id,
                    ProductCatalogSku.sku == normalize_sku(patch.get("sku")),
                )
            )
        if sku_row is None or sku_row.workspace_id != workspace_id or sku_row.project_id != project_id:
            raise ValueError("SKU was not found in this project's catalog")
        item.sku_id = sku_row.id
        item.sku_code = sku_row.sku
        item.variant = item.variant or sku_row.variant
        item.size = item.size or sku_row.size
        if item.item_status == "unmapped":
            item.item_status = "received"
            existing_open = db.scalar(
                select(QaInspection).where(
                    QaInspection.return_item_id == item.id,
                    QaInspection.inspection_status.in_(("pending", "in_progress")),
                )
            )
            if existing_open is None:
                inspection = QaInspection(
                    workspace_id=workspace_id,
                    project_id=project_id,
                    return_item_id=item.id,
                    inspection_status="pending",
                )
                db.add(inspection)
                db.flush()
                db.add(
                    QaInspectionEvent(
                        workspace_id=workspace_id,
                        project_id=project_id,
                        inspection_id=inspection.id,
                        action="created_after_mapping",
                        after_json={"inspection_status": "pending"},
                    )
                )
    item.updated_at = datetime.now(timezone.utc)
    db.flush()
    return item


def list_unmapped(db: Session, workspace_id: UUID, project_id: UUID) -> list[dict[str, Any]]:
    rows = list(
        db.scalars(
            select(ProductReturnItem).where(
                ProductReturnItem.workspace_id == workspace_id,
                ProductReturnItem.project_id == project_id,
                ProductReturnItem.item_status == "unmapped",
            )
        )
    )
    return [_item_payload(db, row) for row in rows]


def start_or_create_inspection(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    return_id: UUID,
    return_item_id: UUID | None,
    actor_id: UUID | None,
) -> dict[str, Any]:
    ret = db.get(ProductReturn, return_id)
    if ret is None or ret.workspace_id != workspace_id or ret.project_id != project_id:
        raise KeyError("Return not found")
    items = list(db.scalars(select(ProductReturnItem).where(ProductReturnItem.return_id == ret.id)))
    if return_item_id:
        item = next((row for row in items if row.id == return_item_id), None)
    elif len(items) == 1:
        item = items[0]
    else:
        raise ValueError("return_item_id is required when a return has multiple products")
    if item is None:
        raise KeyError("Return item not found")
    if item.item_status == "unmapped" or item.sku_id is None:
        raise ValueError("Map the SKU before starting a QA inspection")
    open_row = db.scalar(
        select(QaInspection).where(
            QaInspection.return_item_id == item.id,
            QaInspection.inspection_status.in_(("pending", "in_progress")),
        )
    )
    if open_row is None:
        completed = db.scalar(
            select(QaInspection).where(
                QaInspection.return_item_id == item.id,
                QaInspection.inspection_status == "completed",
            )
        )
        if completed is not None:
            raise ValueError("This item already has a completed inspection")
        open_row = QaInspection(
            workspace_id=workspace_id,
            project_id=project_id,
            return_item_id=item.id,
            inspection_status="pending",
        )
        db.add(open_row)
        db.flush()
    before = {"inspection_status": open_row.inspection_status}
    if open_row.inspection_status == "pending":
        open_row.inspection_status = "in_progress"
        open_row.updated_at = datetime.now(timezone.utc)
        item.item_status = "inspecting"
        ret.return_status = "inspecting"
        db.add(
            QaInspectionEvent(
                workspace_id=workspace_id,
                project_id=project_id,
                inspection_id=open_row.id,
                actor_id=actor_id,
                action="started",
                before_json=before,
                after_json={"inspection_status": "in_progress"},
            )
        )
    db.flush()
    return inspection_payload(db, open_row)


def update_inspection(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    inspection_id: UUID,
    actor_id: UUID | None,
    body: dict[str, Any],
) -> dict[str, Any]:
    row = db.get(QaInspection, inspection_id)
    if row is None or row.workspace_id != workspace_id or row.project_id != project_id:
        raise KeyError("Inspection not found")
    item = db.get(ProductReturnItem, row.return_item_id)
    before = inspection_payload(db, row)
    next_status = str(body.get("inspection_status") or row.inspection_status).strip().lower()
    if next_status not in QA_STATUSES:
        raise ValueError("Invalid inspection_status")
    if row.inspection_status == "completed" and next_status != "completed":
        raise ValueError("Completed inspections cannot be reopened")
    if row.inspection_status == "pending" and next_status == "completed":
        raise ValueError("Start the inspection before completing it")
    if "qa_result" in body and body["qa_result"] is not None:
        result = str(body["qa_result"]).strip().lower()
        if result not in QA_RESULTS:
            raise ValueError("Invalid qa_result")
        row.qa_result = result
    if "disposition" in body and body["disposition"] is not None:
        disposition = str(body["disposition"]).strip().lower()
        if disposition not in QA_DISPOSITIONS:
            raise ValueError("Invalid disposition")
        row.disposition = disposition
    if "confirmed_defect_code" in body:
        row.confirmed_defect_code = str(body.get("confirmed_defect_code") or "").strip() or None
    if "qa_notes" in body:
        row.qa_notes = str(body.get("qa_notes") or "").strip() or None
    if next_status == "in_progress" and row.inspection_status == "pending":
        row.inspection_status = "in_progress"
    if next_status == "completed":
        if not row.qa_result:
            raise ValueError("qa_result is required to complete an inspection")
        if not row.disposition:
            raise ValueError("disposition is required to complete an inspection")
        if row.qa_result == "defect_confirmed" and not row.confirmed_defect_code:
            row.confirmed_defect_code = item.defect_code if item else None
        if row.qa_result == "no_defect_found":
            row.confirmed_defect_code = None
        row.inspection_status = "completed"
        row.inspected_at = datetime.now(timezone.utc)
        if item:
            item.qa_confirmed_defect_code = row.confirmed_defect_code
            item.item_status = "closed"
            siblings = list(db.scalars(select(ProductReturnItem).where(ProductReturnItem.return_id == item.return_id)))
            if all(s.item_status in {"closed", "unmapped"} or s.id == item.id for s in siblings):
                ret = db.get(ProductReturn, item.return_id)
                if ret:
                    ret.return_status = "closed"
    row.updated_at = datetime.now(timezone.utc)
    db.add(
        QaInspectionEvent(
            workspace_id=workspace_id,
            project_id=project_id,
            inspection_id=row.id,
            actor_id=actor_id,
            action="updated",
            before_json={k: before.get(k) for k in ("inspection_status", "qa_result", "disposition", "confirmed_defect_code")},
            after_json={
                "inspection_status": row.inspection_status,
                "qa_result": row.qa_result,
                "disposition": row.disposition,
                "confirmed_defect_code": row.confirmed_defect_code,
            },
        )
    )
    db.flush()
    return inspection_payload(db, row)


def list_inspections(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    status: str | None = None,
) -> list[dict[str, Any]]:
    stmt = select(QaInspection).where(
        QaInspection.workspace_id == workspace_id,
        QaInspection.project_id == project_id,
    )
    if status:
        stmt = stmt.where(QaInspection.inspection_status == status)
    rows = list(db.scalars(stmt.order_by(QaInspection.created_at.desc())))
    out = []
    for row in rows:
        payload = inspection_payload(db, row)
        item = db.get(ProductReturnItem, row.return_item_id)
        payload["item"] = _item_payload(db, item) if item else None
        out.append(payload)
    return out


def _count_map(pairs: list[tuple[Any, int]]) -> dict[str, int]:
    return {str(key or "unknown"): int(value) for key, value in pairs}


def returns_analytics(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    brand: str | None = None,
    category_name: str | None = None,
    sku: str | None = None,
    reason: str | None = None,
    qa_status: str | None = None,
    defect_type: str | None = None,
) -> dict[str, Any]:
    returns = list(
        db.scalars(
            select(ProductReturn).where(
                ProductReturn.workspace_id == workspace_id,
                ProductReturn.project_id == project_id,
            )
        )
    )
    if start:
        returns = [r for r in returns if r.return_date is None or r.return_date >= start]
    if end:
        returns = [r for r in returns if r.return_date is None or r.return_date <= end]
    return_ids = [r.id for r in returns]
    items = []
    if return_ids:
        items = list(
            db.scalars(
                select(ProductReturnItem).where(
                    ProductReturnItem.workspace_id == workspace_id,
                    ProductReturnItem.project_id == project_id,
                    ProductReturnItem.return_id.in_(return_ids),
                )
            )
        )
    sku_rows = {
        row.id: row
        for row in db.scalars(
            select(ProductCatalogSku).where(
                ProductCatalogSku.workspace_id == workspace_id,
                ProductCatalogSku.project_id == project_id,
            )
        )
    }
    inspections = []
    if items:
        inspections = list(
            db.scalars(
                select(QaInspection).where(
                    QaInspection.workspace_id == workspace_id,
                    QaInspection.return_item_id.in_([i.id for i in items]),
                )
            )
        )
    latest_insp = {}
    for insp in inspections:
        prev = latest_insp.get(insp.return_item_id)
        if prev is None or (insp.created_at or datetime.min.replace(tzinfo=timezone.utc)) >= (
            prev.created_at or datetime.min.replace(tzinfo=timezone.utc)
        ):
            latest_insp[insp.return_item_id] = insp

    filtered_items = []
    for item in items:
        sku_row = sku_rows.get(item.sku_id) if item.sku_id else None
        if brand and (not sku_row or (sku_row.brand or "").lower() != brand.lower()):
            continue
        if category_name and (not sku_row or (sku_row.category_name or "").lower() != category_name.lower()):
            continue
        if sku and (item.sku_code or "").upper() != sku.upper():
            continue
        if reason and item.return_reason_code != reason:
            continue
        if defect_type and item.defect_code != defect_type and item.qa_confirmed_defect_code != defect_type:
            continue
        insp = latest_insp.get(item.id)
        if qa_status and (insp is None or insp.inspection_status != qa_status):
            continue
        filtered_items.append(item)

    filtered_return_ids = {item.return_id for item in filtered_items}
    by_reason: dict[str, int] = {}
    by_sku: dict[str, int] = {}
    by_category: dict[str, int] = {}
    by_brand: dict[str, int] = {}
    by_variant: dict[str, int] = {}
    by_size: dict[str, int] = {}
    by_defect: dict[str, int] = {}
    by_qa_defect: dict[str, int] = {}
    by_disposition: dict[str, int] = {}
    qa_pending = 0
    qa_completed = 0
    qa_in_progress = 0
    units = 0
    trend: dict[str, int] = {}
    returns_by_id = {r.id: r for r in returns}

    for item in filtered_items:
        units += item.quantity
        by_reason[item.return_reason_code or "unknown"] = by_reason.get(item.return_reason_code or "unknown", 0) + 1
        by_sku[item.sku_code or "unmapped"] = by_sku.get(item.sku_code or "unmapped", 0) + item.quantity
        sku_row = sku_rows.get(item.sku_id) if item.sku_id else None
        cat = (sku_row.category_name if sku_row else None) or "Unmapped"
        brand_name = (sku_row.brand if sku_row else None) or "Unknown"
        by_category[cat] = by_category.get(cat, 0) + item.quantity
        by_brand[brand_name] = by_brand.get(brand_name, 0) + item.quantity
        if item.variant:
            by_variant[item.variant] = by_variant.get(item.variant, 0) + item.quantity
        if item.size:
            by_size[item.size] = by_size.get(item.size, 0) + item.quantity
        if item.defect_code:
            by_defect[item.defect_code] = by_defect.get(item.defect_code, 0) + 1
        if item.qa_confirmed_defect_code:
            by_qa_defect[item.qa_confirmed_defect_code] = by_qa_defect.get(item.qa_confirmed_defect_code, 0) + 1
        insp = latest_insp.get(item.id)
        if insp:
            if insp.inspection_status == "pending":
                qa_pending += 1
            elif insp.inspection_status == "in_progress":
                qa_in_progress += 1
            elif insp.inspection_status == "completed":
                qa_completed += 1
            if insp.disposition:
                by_disposition[insp.disposition] = by_disposition.get(insp.disposition, 0) + 1
        ret = returns_by_id.get(item.return_id)
        day = (ret.return_date or ret.created_at)
        if day:
            key = day.date().isoformat()
            trend[key] = trend.get(key, 0) + 1

    top_reason = max(by_reason.items(), key=lambda kv: kv[1])[0] if by_reason else None
    return {
        "total_returns": len(filtered_return_ids),
        "total_returned_units": units,
        "most_common_return_reason": top_reason,
        "qa_confirmed_defects": sum(by_qa_defect.values()),
        "pending_inspections": qa_pending + qa_in_progress,
        "return_reasons": by_reason,
        "by_sku": by_sku,
        "by_category": by_category,
        "by_brand": by_brand,
        "by_variant": by_variant,
        "by_size": by_size,
        "reported_defects": by_defect,
        "qa_confirmed_defect_breakdown": by_qa_defect,
        "qa_status": {"pending": qa_pending, "in_progress": qa_in_progress, "completed": qa_completed},
        "dispositions": by_disposition,
        "trend": [{"date": day, "return_count": count} for day, count in sorted(trend.items())],
        "return_rate": None,
        "return_rate_note": "Return counts are not return rates. A return rate needs a shipped-unit or sales denominator.",
        "filters": {
            "brand": brand,
            "category_name": category_name,
            "sku": sku,
            "reason": reason,
            "qa_status": qa_status,
            "defect_type": defect_type,
            "start": start.isoformat() if start else None,
            "end": end.isoformat() if end else None,
        },
    }
